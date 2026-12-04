"""
karoo_sync.py — Hammerhead Karoo Wi-Fi HTTP upload, ADB USB push,
URL normalization, and QR-Code image decoding (ZXing-C++ / OpenCV).
"""

import io
import os
import subprocess
import tempfile
import time
from urllib.parse import urlparse, urlunparse
from PIL import Image

try:
    import zxingcpp
except ImportError:
    zxingcpp = None

try:
    import cv2
except ImportError:
    cv2 = None

try:
    import numpy as np
except ImportError:
    np = None


def format_to_iso_duration(minutes):
    total_seconds = int(float(minutes) * 60)
    hours = total_seconds // 3600
    minutes_rem = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    if hours > 0:
        return f"{hours:02d}:{minutes_rem:02d}:{seconds:02d}"
    return f"{minutes_rem:02d}:{seconds:02d}"


def normalize_karoo_url(url: str) -> str:
    url = url.strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "http://" + url
    parsed = urlparse(url)
    path = parsed.path
    if not path or path == "/":
        path = "/upload"
    elif not path.endswith("/upload"):
        path = path.rstrip("/") + "/upload"
    return urlunparse((parsed.scheme, parsed.netloc, path, parsed.params, parsed.query, parsed.fragment))


def push_to_karoo_http(url, json_str, target_filename, log_cb=None, max_retries=2, timeout=6):
    import requests
    logs = []

    def emit(msg):
        logs.append(msg)
        if log_cb:
            log_cb(msg)

    normalized_url = normalize_karoo_url(url)
    payload_bytes = json_str.encode("utf-8")

    emit(f"[{time.strftime('%H:%M:%S')}] 📥 Eingabe-URL: {url.strip()}")
    emit(f"[{time.strftime('%H:%M:%S')}] 🎯 Ziel-Endpoint: {normalized_url}")
    emit(f"[{time.strftime('%H:%M:%S')}] 📦 Datei: {target_filename} ({len(payload_bytes)/1024:.1f} KB)")

    for attempt in range(1, max_retries + 1):
        try:
            emit(f"[{time.strftime('%H:%M:%S')}] 📡 Sende HTTP POST (Versuch {attempt}/{max_retries}, Timeout: {timeout}s)...")
            response = requests.post(
                normalized_url,
                data=payload_bytes,
                headers={
                    "Content-Type": "application/json; charset=utf-8",
                    "X-Filename": target_filename,
                    "Content-Length": str(len(payload_bytes)),
                },
                timeout=timeout,
            )
            emit(f"[{time.strftime('%H:%M:%S')}] 📥 Status-Code: {response.status_code}")
            if response.text:
                emit(f"[{time.strftime('%H:%M:%S')}] 📥 Server-Antwort: {response.text.strip()[:300]}")

            if response.status_code == 200:
                emit(f"[{time.strftime('%H:%M:%S')}] ✅ Übertragung erfolgreich bestätigt!")
                return True, f"HTTP 200 OK — {response.text.strip() or 'Erfolgreich übertragen'}", logs
            else:
                emit(f"[{time.strftime('%H:%M:%S')}] ⚠️ Server meldete Fehlercode {response.status_code}")
                if attempt == max_retries:
                    return False, f"Server meldete HTTP {response.status_code}: {response.text.strip()}", logs
        except requests.exceptions.Timeout:
            emit(f"[{time.strftime('%H:%M:%S')}] ⏱️ Timeout bei Versuch {attempt}: Karoo hat nach {timeout}s nicht geantwortet.")
            if attempt == max_retries:
                return False, "Zeitüberschreitung: Karoo hat nach mehreren Versuchen nicht geantwortet.", logs
        except requests.exceptions.ConnectionError:
            emit(f"[{time.strftime('%H:%M:%S')}] ❌ Verbindungsfehler bei Versuch {attempt}: Karoo nicht erreichbar.")
            if attempt == max_retries:
                return False, "Verbindungsfehler: Karoo unter dieser IP/Port nicht erreichbar.", logs
        except Exception as e:
            emit(f"[{time.strftime('%H:%M:%S')}] 💥 Unerwarteter Fehler: {e}")
            return False, str(e), logs

        time.sleep(0.5)
    return False, "Alle Übertragungsversuche fehlgeschlagen.", logs


def push_to_karoo_adb(json_str, target_filename):
    try:
        subprocess.run(["adb", "shell", "mkdir", "-p", "/sdcard/PowerTracks/"], check=True, capture_output=True, text=True)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
            tmp.write(json_str)
            tmp_path = tmp.name

        dest_path = f"/sdcard/PowerTracks/{target_filename}"
        result = subprocess.run(["adb", "push", tmp_path, dest_path], capture_output=True, text=True, check=True)
        os.remove(tmp_path)
        return True, result.stdout.strip()
    except subprocess.CalledProcessError as e:
        return False, e.stderr.strip() or str(e)
    except FileNotFoundError:
        return False, "ADB wurde auf dem System nicht gefunden (nicht im PATH)."


def decode_qr_image(file_path_or_bytes):
    if zxingcpp:
        try:
            if isinstance(file_path_or_bytes, (bytes, bytearray)):
                pil_img = Image.open(io.BytesIO(file_path_or_bytes))
            elif isinstance(file_path_or_bytes, str):
                pil_img = Image.open(file_path_or_bytes)
            elif hasattr(file_path_or_bytes, "convert"):
                pil_img = file_path_or_bytes
            else:
                pil_img = None
                res = zxingcpp.read_barcode(file_path_or_bytes)
                if res and res.text:
                    return res.text.strip()

            if pil_img is not None:
                if pil_img.mode not in ("RGB", "RGBA", "L"):
                    pil_img = pil_img.convert("RGB")
                res = zxingcpp.read_barcode(pil_img)
                if res and res.text:
                    return res.text.strip()
        except Exception:
            pass

    if cv2:
        try:
            cv_img = None
            if isinstance(file_path_or_bytes, (bytes, bytearray)) and np is not None:
                arr = np.frombuffer(file_path_or_bytes, np.uint8)
                cv_img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            elif isinstance(file_path_or_bytes, str):
                cv_img = cv2.imread(file_path_or_bytes)
            elif hasattr(file_path_or_bytes, "shape"):
                cv_img = file_path_or_bytes
            if cv_img is not None:
                detector = cv2.QRCodeDetector()
                data, _, _ = detector.detectAndDecode(cv_img)
                if data:
                    return data.strip()
        except Exception:
            pass

    return None
