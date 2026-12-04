"""
settings_store.py — Cross-platform settings persistence, gearing presets,
route path resolution, and mobile platform detection for Power-Planner.
"""

import json
import os
import sys
import tempfile

from i18n import SUPPORTED_LANGUAGES, set_language

# Übersetzungs-Presets für Berggänge (kleinste Übersetzung) und Abfahrten (größte Übersetzung)
GEAR_RATIOS_LOW = {
    "33/34": ("33 / 34 (0.97) — SRAM AXS Berg (z.B. 46/33 × 10-34)", 33.0 / 34.0),
    "34/34": ("34 / 34 (1.00) — Shimano Compact Berg (34 × 34)", 34.0 / 34.0),
    "30/34": ("30 / 34 (0.88) — Shimano GRX Subcompact (30 × 34)", 30.0 / 34.0),
    "34/32": ("34 / 32 (1.06) — Shimano Compact Standard (34 × 32)", 34.0 / 32.0),
    "36/30": ("36 / 30 (1.20) — Semi-Compact Berg (36 × 30)", 36.0 / 30.0),
    "39/28": ("39 / 28 (1.39) — Klassisch Standard (39 × 28)", 39.0 / 28.0),
    "38/44": ("38 / 44 (0.86) — 1x Gravel Berg (38 × 10-44)", 38.0 / 44.0),
    "40/44": ("40 / 44 (0.91) — 1x Gravel Berg (40 × 10-44)", 40.0 / 44.0),
}

GEAR_RATIOS_HIGH = {
    "46/10": ("46 / 10 (4.60) — SRAM AXS Allroad (46 × 10)", 46.0 / 10.0),
    "48/10": ("48 / 10 (4.80) — SRAM AXS Road (48 × 10)", 48.0 / 10.0),
    "50/10": ("50 / 10 (5.00) — SRAM AXS Aero (50 × 10)", 50.0 / 10.0),
    "50/11": ("50 / 11 (4.55) — Shimano Compact (50 × 11)", 50.0 / 11.0),
    "52/11": ("52 / 11 (4.73) — Shimano Semi-Compact (52 × 11)", 52.0 / 11.0),
    "54/11": ("54 / 11 (4.91) — Shimano Pro / TT (54 × 11)", 54.0 / 11.0),
    "40/10": ("40 / 10 (4.00) — 1x Gravel Speed (40 × 10)", 40.0 / 10.0),
}

DEFAULT_RIDER_SETTINGS = {
    "initial_ftp": 310,
    "w_prime": 20000,
    "rider_w": 76.0,
}

DEFAULT_BIKE_SETTINGS = {
    "bike_w": 8.0,
    "lowest_gear_key": "33/34",
    "highest_gear_key": "46/10",
    "min_climb_cadence": 75.0,
    "max_pedal_cadence": 105.0,
}

DEFAULT_STRATEGY_SETTINGS = {
    "carbs_per_hour": 90,
    "target_f": 0.82,
    "pacing_mode": "dynamic",
    "gpx_path": "oetztaler_route.gpx",
    "language": "de",
}

DEFAULT_SYNC_SETTINGS = {
    "karoo_ip": "",
    "karoo_token": "",
    "hh_token": "",
    "hh_refresh_token": "",
    "hh_user_id": "",
    "hh_email": "",
    "hh_auto_sync": True,
}

DEFAULT_SETTINGS = {
    **DEFAULT_RIDER_SETTINGS,
    **DEFAULT_BIKE_SETTINGS,
    **DEFAULT_STRATEGY_SETTINGS,
    **DEFAULT_SYNC_SETTINGS,
}


def resolve_path(p):
    if not isinstance(p, str):
        return p
    if os.path.isabs(p) and os.path.exists(p):
        return p
    if os.path.exists(p):
        return p

    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.join(script_dir, p)
    if os.path.exists(candidate):
        return candidate
    candidate_base = os.path.join(script_dir, os.path.basename(p))
    if os.path.exists(candidate_base):
        return candidate_base

    if hasattr(sys, "_MEIPASS"):
        bundled = os.path.join(sys._MEIPASS, p)
        if os.path.exists(bundled):
            return bundled
        bundled_base = os.path.join(sys._MEIPASS, os.path.basename(p))
        if os.path.exists(bundled_base):
            return bundled_base
    return p


def get_available_gpx_files():
    files = []
    search_dirs = ["."]
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir not in search_dirs and os.path.exists(script_dir):
        search_dirs.append(script_dir)
    if hasattr(sys, "_MEIPASS") and sys._MEIPASS not in search_dirs:
        search_dirs.append(sys._MEIPASS)
    for base_dir in search_dirs:
        for root, dirs, filenames in os.walk(base_dir):
            dirs[:] = [
                d
                for d in dirs
                if not d.startswith(".") and d not in ("pacing-env", "__pycache__", "build")
            ]
            for f in filenames:
                if f.lower().endswith(".gpx"):
                    name = os.path.basename(f)
                    if name not in files:
                        files.append(name)
    return sorted(files)


def get_settings_file_path() -> str:
    """Returns the persistent file path for storing user settings across platforms."""
    if "POWER_PLANNER_SETTINGS_FILE" in os.environ and os.environ["POWER_PLANNER_SETTINGS_FILE"]:
        return os.environ["POWER_PLANNER_SETTINGS_FILE"]

    candidates = []
    if "FLET_APP_STORAGE_DATA" in os.environ and os.environ["FLET_APP_STORAGE_DATA"]:
        candidates.append(os.path.join(os.environ["FLET_APP_STORAGE_DATA"], "power_planner_settings.json"))

    if "PYTHON_USER_DATA_DIR" in os.environ and os.environ["PYTHON_USER_DATA_DIR"]:
        candidates.append(os.path.join(os.environ["PYTHON_USER_DATA_DIR"], "power_planner_settings.json"))

    home = os.path.expanduser("~")
    docs_existing = os.path.join(home, "Documents", "power_planner_settings.json")
    try:
        if os.path.isfile(docs_existing):
            candidates.append(docs_existing)
    except Exception:
        pass

    app_support = os.path.join(home, "Library", "Application Support", "PowerPlanner")
    candidates.append(os.path.join(app_support, "settings.json"))

    config_dir = os.path.join(home, ".config", "power_planner")
    candidates.append(os.path.join(config_dir, "settings.json"))

    candidates.append(os.path.join(home, ".power_planner_settings.json"))
    candidates.append(os.path.join(tempfile.gettempdir(), "power_planner_settings.json"))

    for path in candidates:
        try:
            d = os.path.dirname(path)
            if d and not os.path.exists(d):
                os.makedirs(d, exist_ok=True)
            with open(path, "a", encoding="utf-8"):
                pass
            return path
        except Exception:
            continue

    return os.path.join(tempfile.gettempdir(), "power_planner_settings.json")


def load_settings() -> dict:
    """Loads saved settings from persistent storage."""
    path = get_settings_file_path()
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
    except Exception as e:
        print(f"[PowerPlanner] Settings load notice ({path}): {e}")
    return {}


def save_settings(state: dict) -> bool:
    """Saves current sliders, dropdowns and settings into persistent storage, separated into profile groups."""
    path = get_settings_file_path()
    try:
        d = os.path.dirname(path)
        if d and not os.path.exists(d):
            os.makedirs(d, exist_ok=True)

        rider_data = {
            "initial_ftp": int(state.get("initial_ftp", DEFAULT_RIDER_SETTINGS["initial_ftp"])),
            "w_prime": int(state.get("w_prime", DEFAULT_RIDER_SETTINGS["w_prime"])),
            "rider_w": round(float(state.get("rider_w", DEFAULT_RIDER_SETTINGS["rider_w"])), 1),
        }
        bike_data = {
            "bike_w": round(float(state.get("bike_w", DEFAULT_BIKE_SETTINGS["bike_w"])), 1),
            "lowest_gear_key": str(state.get("lowest_gear_key", DEFAULT_BIKE_SETTINGS["lowest_gear_key"])),
            "highest_gear_key": str(state.get("highest_gear_key", DEFAULT_BIKE_SETTINGS["highest_gear_key"])),
            "min_climb_cadence": round(float(state.get("min_climb_cadence", DEFAULT_BIKE_SETTINGS["min_climb_cadence"])), 1),
            "max_pedal_cadence": round(float(state.get("max_pedal_cadence", DEFAULT_BIKE_SETTINGS["max_pedal_cadence"])), 1),
        }
        strategy_data = {
            "carbs_per_hour": int(state.get("carbs_per_hour", DEFAULT_STRATEGY_SETTINGS["carbs_per_hour"])),
            "target_f": round(float(state.get("target_f", DEFAULT_STRATEGY_SETTINGS["target_f"])), 2),
            "pacing_mode": str(state.get("pacing_mode", DEFAULT_STRATEGY_SETTINGS["pacing_mode"])),
            "gpx_path": str(state.get("gpx_path", DEFAULT_STRATEGY_SETTINGS["gpx_path"])),
            "language": str(state.get("language", DEFAULT_STRATEGY_SETTINGS["language"])),
        }
        sync_data = {
            "karoo_ip": str(state.get("karoo_ip", "")),
            "karoo_token": str(state.get("karoo_token", "")),
            "hh_token": str(state.get("hh_token", "")),
            "hh_refresh_token": str(state.get("hh_refresh_token", "")),
            "hh_user_id": str(state.get("hh_user_id", "")),
            "hh_email": str(state.get("hh_email", "")),
            "hh_auto_sync": bool(state.get("hh_auto_sync", True)),
        }

        data = {
            "rider": rider_data,
            "bike": bike_data,
            "strategy": strategy_data,
            "sync": sync_data,
            **rider_data,
            **bike_data,
            **strategy_data,
            **sync_data,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return True
    except Exception as e:
        print(f"[PowerPlanner] Settings save notice ({path}): {e}")
        return False


def apply_settings(state: dict, saved: dict):
    """Safely updates state with loaded persistent values (supports grouped and flat formats)."""
    if not isinstance(saved, dict):
        return

    rider_src = saved.get("rider") if isinstance(saved.get("rider"), dict) else saved
    bike_src = saved.get("bike") if isinstance(saved.get("bike"), dict) else saved
    strat_src = saved.get("strategy") if isinstance(saved.get("strategy"), dict) else saved
    sync_src = saved.get("sync") if isinstance(saved.get("sync"), dict) else saved

    if "initial_ftp" in rider_src and isinstance(rider_src["initial_ftp"], (int, float)) and 100 <= rider_src["initial_ftp"] <= 500:
        state["initial_ftp"] = int(rider_src["initial_ftp"])
    if "w_prime" in rider_src and isinstance(rider_src["w_prime"], (int, float)) and 10000 <= rider_src["w_prime"] <= 30000:
        state["w_prime"] = int(rider_src["w_prime"])
    if "rider_w" in rider_src and isinstance(rider_src["rider_w"], (int, float)) and 40.0 <= rider_src["rider_w"] <= 130.0:
        state["rider_w"] = round(float(rider_src["rider_w"]), 1)

    if "bike_w" in bike_src and isinstance(bike_src["bike_w"], (int, float)) and 5.0 <= bike_src["bike_w"] <= 20.0:
        state["bike_w"] = round(float(bike_src["bike_w"]), 1)
    if "lowest_gear_key" in bike_src and bike_src["lowest_gear_key"] in GEAR_RATIOS_LOW:
        state["lowest_gear_key"] = bike_src["lowest_gear_key"]
        state["lowest_gear_ratio"] = GEAR_RATIOS_LOW[bike_src["lowest_gear_key"]][1]
    if "highest_gear_key" in bike_src and bike_src["highest_gear_key"] in GEAR_RATIOS_HIGH:
        state["highest_gear_key"] = bike_src["highest_gear_key"]
        state["highest_gear_ratio"] = GEAR_RATIOS_HIGH[bike_src["highest_gear_key"]][1]
    if "min_climb_cadence" in bike_src and isinstance(bike_src["min_climb_cadence"], (int, float)) and 60.0 <= bike_src["min_climb_cadence"] <= 90.0:
        state["min_climb_cadence"] = round(float(bike_src["min_climb_cadence"]), 1)
    if "max_pedal_cadence" in bike_src and isinstance(bike_src["max_pedal_cadence"], (int, float)) and 90.0 <= bike_src["max_pedal_cadence"] <= 125.0:
        state["max_pedal_cadence"] = round(float(bike_src["max_pedal_cadence"]), 1)

    if "carbs_per_hour" in strat_src and isinstance(strat_src["carbs_per_hour"], (int, float)) and 20 <= strat_src["carbs_per_hour"] <= 120:
        state["carbs_per_hour"] = int(strat_src["carbs_per_hour"])
    if "target_f" in strat_src and isinstance(strat_src["target_f"], (int, float)) and 0.60 <= strat_src["target_f"] <= 1.00:
        state["target_f"] = round(float(strat_src["target_f"]), 2)
    if "pacing_mode" in strat_src and strat_src["pacing_mode"] in ("dynamic", "steady"):
        state["pacing_mode"] = strat_src["pacing_mode"]
    if "language" in strat_src and strat_src["language"] in SUPPORTED_LANGUAGES:
        state["language"] = strat_src["language"]
        set_language(state["language"])
    elif "language" in saved and saved["language"] in SUPPORTED_LANGUAGES:
        state["language"] = saved["language"]
        set_language(state["language"])
    if "gpx_path" in strat_src and isinstance(strat_src["gpx_path"], str) and strat_src["gpx_path"]:
        resolved = resolve_path(strat_src["gpx_path"])
        if resolved and os.path.exists(resolved):
            state["gpx_path"] = strat_src["gpx_path"]
            state["base_filename"] = os.path.splitext(os.path.basename(strat_src["gpx_path"]))[0]

    if "karoo_ip" in sync_src and isinstance(sync_src["karoo_ip"], str):
        state["karoo_ip"] = sync_src["karoo_ip"]
    if "karoo_token" in sync_src and isinstance(sync_src["karoo_token"], str):
        state["karoo_token"] = sync_src["karoo_token"]
    if "hh_token" in sync_src and isinstance(sync_src["hh_token"], str):
        state["hh_token"] = sync_src["hh_token"]
    if "hh_refresh_token" in sync_src and isinstance(sync_src["hh_refresh_token"], str):
        state["hh_refresh_token"] = sync_src["hh_refresh_token"]
    if "hh_user_id" in sync_src and isinstance(sync_src["hh_user_id"], str):
        state["hh_user_id"] = sync_src["hh_user_id"]
    if "hh_email" in sync_src and isinstance(sync_src["hh_email"], str):
        state["hh_email"] = sync_src["hh_email"]
    if "hh_auto_sync" in sync_src and isinstance(sync_src["hh_auto_sync"], bool):
        state["hh_auto_sync"] = sync_src["hh_auto_sync"]


def is_mobile_device(page=None) -> bool:
    """Detects whether the app is running on a mobile device (iOS / Android) or mobile portrait viewport."""
    flet_platform = (os.environ.get("FLET_PLATFORM") or "").lower()
    if (
        flet_platform in ("ios", "ipados", "android")
        or sys.platform in ("ios", "android")
        or "ANDROID_DATA" in os.environ
    ):
        return True
    if page is not None:
        plat = getattr(page, "platform", None)
        if plat is not None:
            plat_str = str(getattr(plat, "value", plat)).lower()
            if "ios" in plat_str or "android" in plat_str:
                return True
        w = getattr(page, "width", None)
        h = getattr(page, "height", None)
        if isinstance(w, (int, float)) and isinstance(h, (int, float)) and 0 < w < h and w <= 600:
            return True
    return False
