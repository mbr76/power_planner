"""
charts.py — Map tile engine, Alpine pass detection, Coggan zone colorization,
and Matplotlib chart renderers for Power-Planner.

Pure visualization & geometry layer with zero Flet UI dependencies.
"""

import base64
import io
import math
import os
import tempfile
import urllib.request
from typing import Callable, Optional, Tuple

from PIL import Image

# Ensure writable matplotlib config directory in all sandboxes/platforms
os.environ.setdefault("MPLCONFIGDIR", tempfile.gettempdir())
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from i18n import t


def deg2num(lat_deg: float, lon_deg: float, zoom: int) -> Tuple[int, int]:
    lat_rad = math.radians(lat_deg)
    n = 2.0 ** zoom
    xtile = int((lon_deg + 180.0) / 360.0 * n)
    ytile = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return (xtile, ytile)


def num2deg(xtile: int, ytile: int, zoom: int) -> Tuple[float, float]:
    n = 2.0 ** zoom
    lon_deg = xtile / n * 360.0 - 180.0
    lat_rad = math.atan(math.sinh(math.pi * (1 - 2 * ytile / n)))
    lat_deg = math.degrees(lat_rad)
    return (lat_deg, lon_deg)


_map_tile_cache = {}


def fetch_map_background(min_lat, max_lat, min_lon, max_lon, zoom=None, is_dark=False):
    try:
        # Dynamic zoom: target between 4 and 16 tiles for optimal sharpness and speed
        if zoom is None:
            for z in range(13, 6, -1):
                x0, y0 = deg2num(max_lat, min_lon, z)
                x1, y1 = deg2num(min_lat, max_lon, z)
                if (abs(x1 - x0) + 1) * (abs(y1 - y0) + 1) <= 16:
                    zoom = z
                    break
            if zoom is None:
                zoom = 8

        x0, y0 = deg2num(max_lat, min_lon, zoom)
        x1, y1 = deg2num(min_lat, max_lon, zoom)

        tile_w, tile_h = 256, 256
        num_x = abs(x1 - x0) + 1
        num_y = abs(y1 - y0) + 1

        if num_x * num_y > 36 and zoom > 6:
            return fetch_map_background(min_lat, max_lat, min_lon, max_lon, zoom - 1, is_dark)

        combined = Image.new("RGB", (num_x * tile_w, num_y * tile_h))

        if is_dark:
            base_url = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile"
        else:
            base_url = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile"

        for i, x in enumerate(range(min(x0, x1), max(x0, x1) + 1)):
            for j, y in enumerate(range(min(y0, y1), max(y0, y1) + 1)):
                cache_key = (base_url, zoom, y, x)
                if cache_key in _map_tile_cache:
                    combined.paste(_map_tile_cache[cache_key], (i * tile_w, j * tile_h))
                    continue

                url = f"{base_url}/{zoom}/{y}/{x}"
                req = urllib.request.Request(url, headers={"User-Agent": "PowerPlanner/2.0 (cycling-app)"})
                try:
                    with urllib.request.urlopen(req, timeout=3.0) as resp:
                        tile_img = Image.open(io.BytesIO(resp.read())).convert("RGB")
                        _map_tile_cache[cache_key] = tile_img
                        combined.paste(tile_img, (i * tile_w, j * tile_h))
                except Exception:
                    try:
                        osm_url = f"https://tile.openstreetmap.org/{zoom}/{x}/{y}.png"
                        osm_req = urllib.request.Request(osm_url, headers={"User-Agent": "PowerPlanner/2.0 (cycling-app)"})
                        with urllib.request.urlopen(osm_req, timeout=3.0) as osm_resp:
                            tile_img = Image.open(io.BytesIO(osm_resp.read())).convert("RGB")
                            _map_tile_cache[cache_key] = tile_img
                            combined.paste(tile_img, (i * tile_w, j * tile_h))
                    except Exception:
                        pass

        nw_lat, nw_lon = num2deg(min(x0, x1), min(y0, y1), zoom)
        se_lat, se_lon = num2deg(max(x0, x1) + 1, max(y0, y1) + 1, zoom)
        extent = [nw_lon, se_lon, se_lat, nw_lat]
        return combined, extent
    except Exception:
        return None, None


KNOWN_PASSES = [
    # Ötztaler & Tirol
    (47.214, 11.020, "Kühtai"),
    (47.006, 11.506, "Brenner"),
    (46.840, 11.319, "Jaufenpass"),
    (46.905, 11.097, "Timmelsjoch"),
    (47.290, 10.651, "Hahntennjoch"),
    (47.129, 10.209, "Arlbergpass"),
    (47.157, 10.163, "Flexenpass"),
    (47.280, 10.128, "Hochtannbergpass"),
    (47.273, 9.907, "Faschinajoch"),
    (46.918, 10.092, "Silvretta Bielerhöhe"),
    (47.243, 12.122, "Gerlospass"),
    (47.083, 12.843, "Großglockner"),
    (47.472, 12.431, "Kitzbüheler Horn"),
    (46.928, 10.938, "Ötztaler Gletscherstraße"),
    # Dolomiten & Italien
    (46.508, 11.767, "Sellajoch"),
    (46.550, 11.809, "Grödnerjoch"),
    (46.488, 11.812, "Pordoijoch"),
    (46.520, 11.874, "Campolongo"),
    (46.483, 12.054, "Passo Giau"),
    (46.519, 12.009, "Falzarego"),
    (46.528, 11.990, "Valparola"),
    (46.529, 10.453, "Stilfser Joch"),
    (46.346, 10.488, "Passo di Gavia"),
    (46.248, 10.300, "Passo del Mortirolo"),
    (46.260, 10.583, "Passo del Tonale"),
    (46.457, 11.868, "Passo Fedaia"),
    (46.617, 12.298, "Drei Zinnen"),
    (46.480, 12.937, "Monte Zoncolan"),
    (45.051, 7.054, "Colle delle Finestre"),
    # Schweiz
    (46.556, 8.568, "Gotthardpass"),
    (46.572, 8.415, "Furkapass"),
    (46.561, 8.337, "Grimselpass"),
    (46.729, 8.448, "Sustenpass"),
    (46.478, 8.385, "Nufenenpass"),
    (46.659, 8.671, "Oberalppass"),
    (46.868, 8.855, "Klausenpass"),
    (46.584, 9.838, "Albulapass"),
    (46.411, 10.024, "Berninapass"),
    (46.750, 9.948, "Flüelapass"),
    (46.473, 9.718, "Julierpass"),
    (46.505, 9.330, "Splügenpass"),
    (46.496, 9.171, "San Bernardino"),
    (46.250, 8.033, "Simplonpass"),
    # Frankreich & Pyrenäen
    (45.064, 6.408, "Col du Galibier"),
    (45.035, 6.428, "Col du Lautaret"),
    (45.092, 6.069, "Alpe d'Huez"),
    (45.435, 6.376, "Col de la Madeleine"),
    (45.227, 6.204, "Col de la Croix de Fer"),
    (45.240, 6.175, "Col du Glandon"),
    (44.820, 6.735, "Col d'Izoard"),
    (44.539, 6.703, "Col de Vars"),
    (44.321, 6.807, "Cime de la Bonette"),
    (45.417, 7.031, "Col de l'Iseran"),
    (45.692, 6.690, "Cormet de Roselend"),
    (44.174, 5.279, "Mont Ventoux"),
    (42.908, 0.145, "Col du Tourmalet"),
    (42.929, 0.334, "Col d'Aspin"),
    (42.802, 0.453, "Col de Peyresourde"),
    (42.955, -0.098, "Hautacam"),
]


def rotate_base64_image(b64_str: str, degrees: int = 90) -> str:
    """Rotates a base64-encoded PNG image by the specified degrees (90 = 90° clockwise) so pixel dimensions swap."""
    if not b64_str or (degrees % 360) == 0:
        return b64_str
    try:
        raw_bytes = base64.b64decode(b64_str)
        with Image.open(io.BytesIO(raw_bytes)) as img:
            deg = degrees % 360
            if deg == 90:
                rotated = img.transpose(Image.Transpose.ROTATE_270)
            elif deg == 180:
                rotated = img.transpose(Image.Transpose.ROTATE_180)
            elif deg == 270:
                rotated = img.transpose(Image.Transpose.ROTATE_90)
            else:
                rotated = img.rotate(-deg, expand=True)
            buf = io.BytesIO()
            rotated.save(buf, format="PNG")
            return base64.b64encode(buf.getvalue()).decode("utf-8")
    except Exception:
        return b64_str


def power_to_zone_color(target_watt: float, ftp: float) -> str:
    """Maps a suggested power value (Watts) relative to FTP into its high-contrast Coggan zone hex color."""
    ftp_ref = max(1.0, float(ftp))
    pct = (float(target_watt) / ftp_ref) * 100.0
    if pct < 55.0:
        return "#64748B"  # Z1 Recovery / Coasting (Slate)
    elif pct < 75.0:
        return "#0284C7"  # Z2 Endurance (Sky Blue)
    elif pct < 90.0:
        return "#16A34A"  # Z3 Tempo (Emerald Green)
    elif pct < 105.0:
        return "#F59E0B"  # Z4 Threshold (Amber)
    elif pct < 120.0:
        return "#EA580C"  # Z5 VO2Max (Orange)
    else:
        return "#DC2626"  # Z6 Anaerobic (Crimson Red)


def compute_route_segment_colors(powers, ftp: float) -> list[str]:
    """Computes the per-segment Coggan zone color list for a sequence of point power values."""
    arr = np.asarray(powers, dtype=float)
    if len(arr) < 2:
        return []
    seg_powers = 0.5 * (arr[:-1] + arr[1:])
    return [power_to_zone_color(p, ftp) for p in seg_powers]


def build_route_map_chart(
    df_route: pd.DataFrame,
    df_raw: Optional[pd.DataFrame] = None,
    ftp_val: float = 250.0,
    fullscreen: bool = False,
    tile_fetcher: Optional[Callable] = None,
) -> Tuple[str, Optional[dict]]:
    if df_route is None or "latitude" not in df_route.columns or "longitude" not in df_route.columns:
        return "", None

    min_lat, max_lat = df_route["latitude"].min(), df_route["latitude"].max()
    min_lon, max_lon = df_route["longitude"].min(), df_route["longitude"].max()

    fetcher = tile_fetcher or fetch_map_background
    bg_img, extent = fetcher(min_lat, max_lat, min_lon, max_lon, zoom=None, is_dark=False)

    fig_size = (10, 5.5) if fullscreen else (10, 5.2)
    fig_dpi = 140 if fullscreen else 110
    fig = plt.figure(figsize=fig_size, dpi=fig_dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    fig.patch.set_facecolor("#FFFFFF")
    ax.set_facecolor("#F8FAFC")

    if bg_img and extent:
        ax.imshow(bg_img, extent=extent, aspect="equal", origin="upper")

    lons = df_route["longitude"].values
    lats = df_route["latitude"].values
    ax.plot(lons, lats, color="#FFFFFF", linewidth=5.2, alpha=0.92, solid_capstyle="round", solid_joinstyle="round", zorder=3)

    ftp_f = float(ftp_val)
    if df_raw is not None and "target_power" in df_raw.columns and len(df_raw) == len(lons) and len(lons) >= 2:
        from matplotlib.collections import LineCollection
        from matplotlib.lines import Line2D

        powers = df_raw["target_power"].values
        seg_colors = compute_route_segment_colors(powers, ftp_f)
        points = np.column_stack([lons, lats]).reshape(-1, 1, 2)
        segments = np.concatenate([points[:-1], points[1:]], axis=1)
        lc = LineCollection(
            segments,
            colors=seg_colors,
            linewidths=3.2,
            alpha=0.96,
            capstyle="round",
            joinstyle="round",
            zorder=4,
        )
        ax.add_collection(lc)

        if not fullscreen:
            ftp_int = int(round(ftp_f))
            legend_items = [
                Line2D([0], [0], color="#64748B", lw=4, label=f"Z1 <{int(ftp_int * 0.55)}W"),
                Line2D([0], [0], color="#0284C7", lw=4, label=f"Z2 {int(ftp_int * 0.55)}–{int(ftp_int * 0.75)}W"),
                Line2D([0], [0], color="#16A34A", lw=4, label=f"Z3 {int(ftp_int * 0.75)}–{int(ftp_int * 0.90)}W"),
                Line2D([0], [0], color="#F59E0B", lw=4, label=f"Z4 {int(ftp_int * 0.90)}–{int(ftp_int * 1.05)}W"),
                Line2D([0], [0], color="#EA580C", lw=4, label=f"Z5 {int(ftp_int * 1.05)}–{int(ftp_int * 1.20)}W"),
                Line2D([0], [0], color="#DC2626", lw=4, label=f"Z6 >{int(ftp_int * 1.20)}W"),
            ]
            leg = ax.legend(
                handles=legend_items,
                title=t("chart.map_power_legend"),
                loc="upper center",
                bbox_to_anchor=(0.5, -0.015),
                ncol=3,
                fontsize=11,
                title_fontsize=11.5,
                frameon=True,
                facecolor="#FFFFFF",
                edgecolor="#CBD5E1",
                framealpha=0.95,
                handlelength=1.6,
                columnspacing=1.2,
                borderpad=0.5,
            )
            leg.set_zorder(10)
    else:
        ax.plot(lons, lats, color="#D97706", linewidth=2.8, alpha=0.95, zorder=4)

    # Automatic detection and annotation of significant mountain passes
    if "elevation" in df_route.columns and (df_route["elevation"].max() - df_route["elevation"].min() > 80):
        elev = df_route["elevation"].values
        n_pts = len(elev)
        w = max(5, n_pts // 100)
        smooth = pd.Series(elev).rolling(window=w, center=True).mean().bfill().ffill().values
        min_prom = max(120.0, (elev.max() - elev.min()) * 0.12)
        min_dist = max(10, n_pts // 25)

        candidates = [i for i in range(1, n_pts - 1) if smooth[i] > smooth[i - 1] and smooth[i] >= smooth[i + 1]]
        peak_indices = []
        for idx in sorted(candidates, key=lambda i: smooth[i], reverse=True):
            if any(abs(idx - chosen) < min_dist for chosen in peak_indices):
                continue
            start = max(0, idx - min_dist)
            end = min(n_pts, idx + min_dist)
            if smooth[idx] - np.min(smooth[start:end]) >= min_prom:
                peak_indices.append(idx)
        peak_indices.sort()

        span_lon = max_lon - min_lon
        for p_idx in peak_indices:
            plat = df_route.iloc[p_idx]["latitude"]
            plon = df_route.iloc[p_idx]["longitude"]
            pele = df_route.iloc[p_idx]["elevation"]

            pass_name = None
            for k_lat, k_lon, k_name in KNOWN_PASSES:
                if (plat - k_lat) ** 2 + (plon - k_lon) ** 2 < 0.04 ** 2:
                    pass_name = k_name
                    break

            ele_str = f"{int(round(pele)):,}".replace(",", ".")
            label = f"▲ {pass_name} ({ele_str} m)" if pass_name else f"▲ {ele_str} m"

            if span_lon > 0 and plon > max_lon - span_lon * 0.15:
                ha, offset = "right", (-10, 10)
            elif span_lon > 0 and plon < min_lon + span_lon * 0.15:
                ha, offset = "left", (10, 10)
            else:
                ha, offset = "center", (0, 12)

            ax.scatter(plon, plat, color="#EA580C", s=55, zorder=7, edgecolors="#FFFFFF", linewidths=1.8)
            ax.annotate(
                label,
                xy=(plon, plat),
                xytext=offset,
                textcoords="offset points",
                fontsize=8.5,
                fontweight="bold",
                color="#9A3412",
                ha=ha,
                va="bottom",
                zorder=8,
                bbox=dict(boxstyle="round,pad=0.35", facecolor="#FFFFFF", edgecolor="#FB923C", alpha=0.92, linewidth=1.2),
            )

    # Start and Ziel badges
    s_lon, s_lat = df_route["longitude"].iloc[0], df_route["latitude"].iloc[0]
    e_lon, e_lat = df_route["longitude"].iloc[-1], df_route["latitude"].iloc[-1]
    is_loop = ((s_lon - e_lon) ** 2 + (s_lat - e_lat) ** 2) < 0.015 ** 2

    if is_loop:
        ax.scatter(s_lon, s_lat, color="#059669", s=70, zorder=7, edgecolors="#FFFFFF", linewidths=2.0)
        ax.annotate(
            "Start / Ziel",
            xy=(s_lon, s_lat),
            xytext=(14, 0),
            textcoords="offset points",
            fontsize=9,
            fontweight="bold",
            color="#065F46",
            ha="left",
            va="center",
            zorder=8,
            bbox=dict(boxstyle="round,pad=0.35", facecolor="#ECFDF5", edgecolor="#10B981", alpha=0.95, linewidth=1.2),
        )
    else:
        ax.scatter(s_lon, s_lat, color="#059669", s=70, zorder=7, edgecolors="#FFFFFF", linewidths=2.0)
        ax.annotate(
            "Start",
            xy=(s_lon, s_lat),
            xytext=(12, 0),
            textcoords="offset points",
            fontsize=9,
            fontweight="bold",
            color="#065F46",
            ha="left",
            va="center",
            zorder=8,
            bbox=dict(boxstyle="round,pad=0.3", facecolor="#ECFDF5", edgecolor="#10B981", alpha=0.95, linewidth=1.2),
        )
        ax.scatter(e_lon, e_lat, color="#DC2626", s=70, zorder=7, edgecolors="#FFFFFF", linewidths=2.0)
        ax.annotate(
            "Ziel",
            xy=(e_lon, e_lat),
            xytext=(12, 0),
            textcoords="offset points",
            fontsize=9,
            fontweight="bold",
            color="#991B1B",
            ha="left",
            va="center",
            zorder=8,
            bbox=dict(boxstyle="round,pad=0.3", facecolor="#FEF2F2", edgecolor="#EF4444", alpha=0.95, linewidth=1.2),
        )

    pad_lon = (max_lon - min_lon) * 0.06 if max_lon > min_lon else 0.02
    pad_lat = (max_lat - min_lat) * 0.08 if max_lat > min_lat else 0.02
    ax.set_xlim(min_lon - pad_lon, max_lon + pad_lon)
    ax.set_ylim(min_lat - pad_lat, max_lat + pad_lat)

    ax.text(
        0.012,
        0.015,
        "© Esri Topo · OpenStreetMap",
        transform=ax.transAxes,
        color="#4B5563",
        fontsize=7.5,
        alpha=0.75,
        zorder=9,
        bbox=dict(boxstyle="round,pad=0.25", facecolor="#FFFFFF", edgecolor="none", alpha=0.65),
    )
    ax.set_axis_off()

    buf = io.BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight", pad_inches=0, facecolor=fig.get_facecolor())
    plt.close(fig)
    png_bytes = buf.getvalue()

    meta = None
    if fullscreen:
        x0, x1 = min_lon - pad_lon, max_lon + pad_lon
        y0, y1 = min_lat - pad_lat, max_lat + pad_lat
        u_arr = (lons - x0) / max(1e-9, (x1 - x0))
        v_arr = (y1 - lats) / max(1e-9, (y1 - y0))
        dist_arr = df_route["distance_km"].values.astype(float) if "distance_km" in df_route.columns else np.zeros(len(lons))
        power_arr = (
            df_raw["target_power"].values.astype(float)
            if (df_raw is not None and "target_power" in df_raw.columns and len(df_raw) == len(lons))
            else np.zeros(len(lons))
        )
        with Image.open(io.BytesIO(png_bytes)) as _im:
            unrot_w, unrot_h = _im.size
        meta = {
            "unrot_w": unrot_w,
            "unrot_h": unrot_h,
            "u": u_arr,
            "v": v_arr,
            "dist_km": dist_arr,
            "power_w": power_arr,
        }

    return base64.b64encode(png_bytes).decode("utf-8"), meta


def build_elevation_chart(
    df_raw: pd.DataFrame,
    df_route: pd.DataFrame,
    initial_ftp: float = 250.0,
    is_dark: bool = True,
    fullscreen: bool = False,
) -> Tuple[str, Optional[dict]]:
    bg_color = "#18181B" if is_dark else "#FFFFFF"
    plot_bg = "#1E1E24" if is_dark else "#F9FAFB"
    text_color = "#E4E4E7" if is_dark else "#1F2937"
    tick_color = "#A1A1AA" if is_dark else "#6B7280"
    grid_color = "#333338" if is_dark else "#E5E7EB"

    fig_size = (10, 5.5) if fullscreen else (10, 3.8)
    fig_dpi = 140 if fullscreen else 100
    fig, ax1 = plt.subplots(figsize=fig_size, dpi=fig_dpi)
    fig.patch.set_facecolor(bg_color)
    ax1.set_facecolor(plot_bg)

    ax1.fill_between(
        df_raw["distance_km"],
        df_raw["target_power"],
        step="mid",
        color="#F59E0B",
        alpha=0.55,
        label=t("chart.target_power_watt"),
        rasterized=True,
    )
    ax1.set_xlabel(t("chart.dist_km"), color=text_color, fontsize=11.5, fontweight="bold")
    ax1.set_ylabel(t("chart.target_power_watt"), color="#F59E0B", fontsize=11.5, fontweight="bold")
    ax1.tick_params(colors=tick_color, labelsize=10.5)
    ax1.set_ylim(0, max(450, int(initial_ftp * 1.4)))
    ax1.grid(True, linestyle="--", alpha=0.25, color=grid_color)

    ax2 = ax1.twinx()
    if "elevation" in df_route.columns and not df_route["elevation"].isna().all():
        y_ele = df_route["elevation"]
    else:
        y_ele = (df_route["slope"] * (df_route["segment_len_m"] / 100.0)).cumsum() + 1377

    ax2.plot(df_route["distance_km"], y_ele, color="#38BDF8", linewidth=2.0, label=t("chart.elevation_label"))
    ax2.fill_between(df_route["distance_km"], y_ele, alpha=0.15, color="#38BDF8", rasterized=True)
    ax2.set_ylabel(t("chart.elevation_m"), color="#38BDF8", fontsize=11.5, fontweight="bold")
    ax2.tick_params(colors=tick_color, labelsize=10.5)

    buf = io.BytesIO()
    plt.tight_layout()
    plt.savefig(buf, format="png", bbox_inches="tight", pad_inches=0.1, facecolor=fig.get_facecolor())
    png_bytes = buf.getvalue()

    meta = None
    if fullscreen:
        renderer = fig.canvas.get_renderer()
        tb = fig.get_tightbbox(renderer).padded(0.1)
        x0_px, y0_px = tb.x0 * fig.dpi, tb.y0 * fig.dpi
        w_px, h_px = max(1.0, tb.width * fig.dpi), max(1.0, tb.height * fig.dpi)
        dist_vals = df_raw["distance_km"].values.astype(float)
        ele_vals = np.asarray(y_ele, dtype=float)
        pts_disp = ax2.transData.transform(np.column_stack([dist_vals, ele_vals]))
        u_arr = (pts_disp[:, 0] - x0_px) / w_px
        v_arr = 1.0 - (pts_disp[:, 1] - y0_px) / h_px
        meta = {
            "unrot_w": int(round(w_px)),
            "unrot_h": int(round(h_px)),
            "u": u_arr,
            "v": v_arr,
            "dist_km": dist_vals,
            "power_w": df_raw["target_power"].values.astype(float),
            "elev_m": ele_vals,
        }

    plt.close(fig)
    return base64.b64encode(png_bytes).decode("utf-8"), meta


def build_energy_chart(
    df_raw: pd.DataFrame,
    is_dark: bool = True,
    fullscreen: bool = False,
) -> Tuple[str, Optional[dict]]:
    bg_color = "#18181B" if is_dark else "#FFFFFF"
    plot_bg = "#1E1E24" if is_dark else "#F9FAFB"
    text_color = "#E4E4E7" if is_dark else "#1F2937"
    tick_color = "#A1A1AA" if is_dark else "#6B7280"
    grid_color = "#333338" if is_dark else "#E5E7EB"

    fig_size = (10, 5.5) if fullscreen else (10, 3.4)
    fig_dpi = 140 if fullscreen else 100
    fig, ax = plt.subplots(figsize=fig_size, dpi=fig_dpi)
    fig.patch.set_facecolor(bg_color)
    ax.set_facecolor(plot_bg)

    ax.plot(df_raw["distance_km"], df_raw["w_prime_pct"], color="#EF4444", linewidth=2.0, label=t("chart.w_prime_label"))
    ax.plot(df_raw["distance_km"], df_raw["glycogen_pct"], color="#10B981", linewidth=2.2, linestyle="--", label=t("chart.glycogen_label"))
    if "effective_ftp_pct" in df_raw.columns:
        ax.plot(df_raw["distance_km"], df_raw["effective_ftp_pct"], color="#A855F7", linewidth=1.8, linestyle="-.", label=t("chart.effective_ftp_label"))

    ax.set_xlabel(t("chart.dist_km"), color=text_color, fontsize=11.5, fontweight="bold")
    ax.set_ylabel(t("chart.storage_pct"), color=text_color, fontsize=11.5, fontweight="bold")
    ax.set_ylim(0, 105)
    ax.tick_params(colors=tick_color, labelsize=10.5)
    ax.grid(True, linestyle="--", alpha=0.25, color=grid_color)
    ax.legend(facecolor=plot_bg, edgecolor=grid_color, labelcolor=text_color, loc="lower left", fontsize=11.5)

    buf = io.BytesIO()
    plt.tight_layout()
    plt.savefig(buf, format="png", bbox_inches="tight", pad_inches=0.1, facecolor=fig.get_facecolor())
    png_bytes = buf.getvalue()

    meta = None
    if fullscreen:
        renderer = fig.canvas.get_renderer()
        tb = fig.get_tightbbox(renderer).padded(0.1)
        x0_px, y0_px = tb.x0 * fig.dpi, tb.y0 * fig.dpi
        w_px, h_px = max(1.0, tb.width * fig.dpi), max(1.0, tb.height * fig.dpi)
        dist_vals = df_raw["distance_km"].values.astype(float)
        gly_vals = df_raw["glycogen_pct"].values.astype(float)
        pts_disp = ax.transData.transform(np.column_stack([dist_vals, gly_vals]))
        u_arr = (pts_disp[:, 0] - x0_px) / w_px
        v_arr = 1.0 - (pts_disp[:, 1] - y0_px) / h_px
        meta = {
            "unrot_w": int(round(w_px)),
            "unrot_h": int(round(h_px)),
            "u": u_arr,
            "v": v_arr,
            "dist_km": dist_vals,
            "w_prime_pct": df_raw["w_prime_pct"].values.astype(float),
            "glycogen_pct": gly_vals,
            "eff_ftp_pct": (
                df_raw["effective_ftp_pct"].values.astype(float)
                if "effective_ftp_pct" in df_raw.columns
                else np.full(len(df_raw), 100.0, dtype=float)
            ),
        }

    plt.close(fig)
    return base64.b64encode(png_bytes).decode("utf-8"), meta
