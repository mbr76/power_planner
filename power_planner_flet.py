"""
Power-Planner (Flet Edition)
Cross-platform Pacing & Nutrition Strategy App for Desktop (macOS/Windows/Linux) 
and Mobile (iOS/Android/iPadOS).
"""

import asyncio
import sys
import os
import io
import math
import time
import json
import base64
import tempfile
import subprocess
from urllib.parse import urlparse, urlunparse
from PIL import Image

# Ensure writable matplotlib config directory in all sandboxes/platforms
os.environ['MPLCONFIGDIR'] = tempfile.gettempdir()
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import pandas as pd

import types
import flet as ft
import flet.controls.events as _ft_events

# Upstream Flet 1.1.4 hotfix: Dart sends "ofo" for LongPressMoveUpdateDetails.offsetFromOrigin,
# whereas Python's LongPressMoveUpdateEvent had a typo `data_field="of"`.
_lp_ofo_field = getattr(_ft_events.LongPressMoveUpdateEvent, "__dataclass_fields__", {}).get("offset_from_origin")
if _lp_ofo_field is not None and _lp_ofo_field.metadata.get("data_field") == "of":
    _lp_ofo_field.metadata = types.MappingProxyType({**_lp_ofo_field.metadata, "data_field": "ofo"})
from pacing_optimizer import AdvancedPacingOptimizer
from gpx_exporter import generate_gpx_from_pacing_track
from hammerhead_client import HammerheadClient, BrowserAuthSession
from i18n import (
    t,
    set_language,
    get_language,
    detect_system_language,
    get_guide_sections,
    SUPPORTED_LANGUAGES,
)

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


# App Version & Build Metadata (geladen aus generierter _build_meta.py, damit Git sauber bleibt)
APP_VERSION = "1.0.0"
try:
    from _build_meta import BUILD_NUMBER, BUILD_TIMESTAMP
except ImportError:
    BUILD_NUMBER = "dev"
    BUILD_TIMESTAMP = "local"

from charts import (
    KNOWN_PASSES,
    _map_tile_cache,
    build_elevation_chart,
    build_energy_chart,
    build_route_map_chart,
    compute_route_segment_colors,
    deg2num,
    fetch_map_background,
    num2deg,
    power_to_zone_color,
    rotate_base64_image,
)
from karoo_sync import (
    decode_qr_image,
    format_to_iso_duration,
    normalize_karoo_url,
    push_to_karoo_adb,
    push_to_karoo_http,
)
from settings_store import (
    DEFAULT_BIKE_SETTINGS,
    DEFAULT_RIDER_SETTINGS,
    DEFAULT_SETTINGS,
    DEFAULT_STRATEGY_SETTINGS,
    DEFAULT_SYNC_SETTINGS,
    GEAR_RATIOS_HIGH,
    GEAR_RATIOS_LOW,
    apply_settings,
    get_available_gpx_files,
    get_settings_file_path,
    is_mobile_device,
    load_settings,
    resolve_path,
    save_settings,
)


# ==========================================
# MAIN FLET APPLICATION CONTROLLER
# ==========================================

async def main(page: ft.Page):
    page.title = t("app.title")
    page.theme_mode = ft.ThemeMode.DARK
    page.padding = 0
    page.scroll = None
    page.window.min_width = 380
    page.window.min_height = 650
    page.update()

    def safe_show_dialog(dlg):
        dialogs_list = getattr(getattr(page, "_dialogs", None), "controls", None)
        if isinstance(dialogs_list, list) and dlg in dialogs_list:
            if getattr(dlg, "open", False):
                return
            try:
                dialogs_list.remove(dlg)
            except ValueError:
                pass
        page.show_dialog(dlg)

    def show_snack(text: str, bgcolor=ft.Colors.GREEN_700, icon=None):
        page.show_dialog(
            ft.SnackBar(
                content=ft.Row([
                    ft.Icon(icon, color=ft.Colors.WHITE, size=18) if icon else ft.Container(width=0),
                    ft.Text(text, color=ft.Colors.WHITE, weight=ft.FontWeight.W_500, expand=True)
                ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                bgcolor=bgcolor,
                duration=ft.Duration(seconds=4),
                show_close_icon=True
            )
        )

    def show_help_dialog(title: str, text: str):
        dlg = ft.AlertDialog(
            modal=False,
            inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
            title=ft.Row([
                ft.Icon(ft.Icons.INFO_OUTLINE, color=ft.Colors.AMBER_400, size=22),
                ft.Text(title, size=16, weight=ft.FontWeight.BOLD, expand=True),
            ], spacing=10),
            content=ft.Container(
                content=ft.Column([
                    ft.Text(text, size=13, color=ft.Colors.GREY_300, selectable=True),
                ], tight=True, spacing=8, scroll=ft.ScrollMode.AUTO),
                width=420,
            ),
            actions=[
                ft.TextButton(t("dialog.close"), on_click=lambda _: page.pop_dialog()),
            ],
        )
        safe_show_dialog(dlg)

    def open_full_help_dialog(_=None):
        guide_sections = get_guide_sections(state.get("language"))

        dlg = ft.AlertDialog(
            modal=False,
            inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
            title=ft.Row([
                ft.Icon(ft.Icons.HELP_OUTLINE, color=ft.Colors.AMBER_400, size=24),
                ft.Text(t("dialog.help_title"), size=16, weight=ft.FontWeight.BOLD, expand=True),
            ], spacing=10),
            content=ft.Container(
                content=ft.Column([
                    ft.Text(t("dialog.help_subtitle"), size=12, color=ft.Colors.GREY_400),
                    ft.Divider(height=10, color=ft.Colors.GREY_800),
                    *[
                        ft.Container(
                            content=ft.Column([
                                ft.Text(title, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_300),
                                ft.Text(body, size=12, color=ft.Colors.GREY_300),
                            ], spacing=4, tight=True),
                            padding=ft.Padding.only(bottom=8),
                        )
                        for title, body in guide_sections
                    ],
                ], scroll=ft.ScrollMode.AUTO, spacing=10),
                width=480,
                height=420,
            ),
            actions=[
                ft.TextButton(t("dialog.close"), on_click=lambda _: page.pop_dialog()),
            ],
        )
        safe_show_dialog(dlg)

    # Application State
    state = dict(DEFAULT_SETTINGS)
    state.update({
        "gpx_content": None,
        "base_filename": os.path.splitext(os.path.basename(DEFAULT_SETTINGS["gpx_path"]))[0],
        "df_route": None,
        "calc": None,
        "logs": [],
        "lowest_gear_ratio": GEAR_RATIOS_LOW[DEFAULT_SETTINGS["lowest_gear_key"]][1],
        "highest_gear_ratio": GEAR_RATIOS_HIGH[DEFAULT_SETTINGS["highest_gear_key"]][1],
        "wheel_circumference_m": 2.12,
    })
    apply_settings(state, load_settings())
    if "language" in state:
        set_language(state["language"])
    page.title = t("app.title")

    def format_chip_route(path):
        base = os.path.splitext(os.path.basename(path))[0]
        words = base.replace("-", " ").replace("_", " ").split()
        title = " ".join(w.capitalize() for w in words)
        return title[:12] + "…" if len(title) > 13 else title

    # ----------------------------------------------------
    # Calculation & Chart Rendering Engine (Ultra-Fast)
    # ----------------------------------------------------
    elevation_progress_bar = ft.ProgressBar(value=0.0, color=ft.Colors.TEAL_400, bgcolor=ft.Colors.GREY_800)
    elevation_progress_text = ft.Text(t("dialog.elevation_connecting"), size=12, color=ft.Colors.GREY_300)
    elevation_dialog_desc = ft.Text(t("dialog.elevation_desc"), size=13, color=ft.Colors.GREY_400)
    elevation_dialog_title = ft.Text(t("dialog.elevation_title"), size=16, weight=ft.FontWeight.BOLD, expand=True)
    elevation_dialog = ft.AlertDialog(
        modal=True,
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        title=ft.Row([
            ft.Icon(ft.Icons.TERRAIN, color=ft.Colors.TEAL_400, size=24),
            elevation_dialog_title,
        ], spacing=10),
        content=ft.Container(
            content=ft.Column([
                elevation_dialog_desc,
                ft.Container(height=6),
                elevation_progress_text,
                ft.Container(height=4),
                elevation_progress_bar,
            ], spacing=6, tight=True),
            width=380,
            padding=10
        )
    )

    state["is_elevation_dialog_open"] = False

    def on_elevation_progress(fraction: float, message: str):
        if not state.get("is_elevation_dialog_open", False):
            state["is_elevation_dialog_open"] = True
            page.show_dialog(elevation_dialog)
        elevation_progress_bar.value = max(0.0, min(1.0, fraction))
        elevation_progress_text.value = message
        page.update()

    def close_elevation_dialog():
        if state.get("is_elevation_dialog_open", False):
            page.pop_dialog()
            state["is_elevation_dialog_open"] = False
            page.update()

    def run_calculation():
        try:
            optimizer = AdvancedPacingOptimizer(
                initial_ftp=state["initial_ftp"],
                w_prime_max=state["w_prime"],
                target_factor=state["target_f"],
                carb_intake_per_hour=state["carbs_per_hour"],
                rider_weight=state["rider_w"],
                bike_weight=state["bike_w"],
                lowest_gear_ratio=state.get("lowest_gear_ratio", 33.0 / 34.0),
                highest_gear_ratio=state.get("highest_gear_ratio", 46.0 / 10.0),
                min_climb_cadence=state.get("min_climb_cadence", 75.0),
                max_pedal_cadence=state.get("max_pedal_cadence", 105.0),
                wheel_circumference_m=state.get("wheel_circumference_m", 2.12),
                pacing_mode=state.get("pacing_mode", "dynamic"),
            )
            if state["df_route"] is None:
                source = state.get("gpx_content") or resolve_path(state["gpx_path"])
                try:
                    state["df_route"] = optimizer.parse_gpx(source, progress_callback=on_elevation_progress)
                finally:
                    close_elevation_dialog()
                state["elevation_source"] = getattr(optimizer, "elevation_source", "gpx")
                state["elevation_error"] = getattr(optimizer, "elevation_error", None)
            df_route = state["df_route"]
            df_raw = optimizer.generate_raw_pacing_dataframe(df_route)
            df_intervals = optimizer._segment_intervals(df_raw)
            
            total_sec = df_raw['duration_sec'].sum()
            total_hours = total_sec / 3600.0
            h = math.floor(total_hours)
            m = round((total_hours % 1) * 60)
            sys_weight = state["rider_w"] + state["bike_w"]
            rel_ftp = state["initial_ftp"] / state["rider_w"]
            total_carbs = total_hours * state["carbs_per_hour"]

            # Duration-weighted average target power
            avg_target_power = float((df_raw['target_power'] * df_raw['duration_sec']).sum() / total_sec) if total_sec > 0 else 0.0

            # Normalized Power (NP)
            normalized_power = optimizer.calculate_normalized_power(df_raw) if hasattr(optimizer, "calculate_normalized_power") else avg_target_power

            total_km = float(df_raw['distance_km'].iloc[-1]) if not df_raw.empty else 0.0
            if 'elevation' in df_route.columns and not df_route['elevation'].isna().all():
                pos_ele = float(df_route['elevation'].diff().clip(lower=0).sum())
            else:
                pos_ele = float((df_route['slope'].clip(lower=0) * (df_route['segment_len_m'] / 100.0)).sum())

            pos_ele_str = f"{int(pos_ele):,} Hm".replace(",", ".") if pos_ele >= 1000 else f"{int(pos_ele)} Hm"

            state["calc"] = {
                "optimizer": optimizer,
                "df_raw": df_raw,
                "df_intervals": df_intervals,
                "total_hours": total_hours,
                "duration_str": f"{h:02d}:{m:02d} Std",
                "sys_weight_str": f"{sys_weight:.1f} kg",
                "rel_ftp_str": f"{rel_ftp:.2f} W/kg",
                "total_carbs_str": f"{total_carbs:.1f} g",
                "avg_power_str": f"{round(avg_target_power)} W",
                "np_str": f"{round(normalized_power)} W",
                "total_km": total_km,
                "pos_ele": pos_ele,
                "pos_ele_str": pos_ele_str,
            }
            return True, None
        except Exception as e:
            return False, str(e)

    def get_karoo_json():
        if state.get("karoo_json_str") is None and state.get("calc"):
            optimizer = state["calc"]["optimizer"]
            df_route = state["df_route"]
            state["karoo_json_str"] = optimizer.export_to_karoo_json(df_route, route_name=state["base_filename"])
        return state.get("karoo_json_str", "{}")

    def render_route_map(fullscreen: bool = False):
        if not state["calc"] or state["df_route"] is None:
            return ""
        df_raw = state["calc"].get("df_raw")
        b64, meta = build_route_map_chart(
            state["df_route"],
            df_raw=df_raw,
            ftp_val=float(state.get("initial_ftp", 250)),
            fullscreen=fullscreen,
            tile_fetcher=fetch_map_background,
        )
        if fullscreen and meta is not None:
            state["fullscreen_map_meta"] = meta
        return b64

    def render_elevation_chart(fullscreen: bool = False):
        if not state["calc"] or state["df_route"] is None:
            return ""
        b64, meta = build_elevation_chart(
            state["calc"]["df_raw"],
            state["df_route"],
            initial_ftp=float(state.get("initial_ftp", 250)),
            is_dark=(page.theme_mode == ft.ThemeMode.DARK),
            fullscreen=fullscreen,
        )
        if fullscreen and meta is not None:
            state["fullscreen_elevation_meta"] = meta
        return b64

    def render_energy_chart(fullscreen: bool = False):
        if not state["calc"]:
            return ""
        b64, meta = build_energy_chart(
            state["calc"]["df_raw"],
            is_dark=(page.theme_mode == ft.ThemeMode.DARK),
            fullscreen=fullscreen,
        )
        if fullscreen and meta is not None:
            state["fullscreen_energy_meta"] = meta
        return b64

    # Initial Calculation
    run_calculation()

    # ----------------------------------------------------
    # UI Component Builders
    # ----------------------------------------------------

    # Pace Traffic Light Label & Coach Pill
    pace_badge_text = ft.Text(size=12, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)
    pace_badge_subtext = ft.Text(size=10, color=ft.Colors.GREY_400, text_align=ft.TextAlign.CENTER)
    pace_badge = ft.Container(
        content=ft.Column([
            pace_badge_text,
            pace_badge_subtext,
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border_radius=12,
        alignment=ft.Alignment(0, 0),
    )

    def update_pace_badge():
        tf = state["target_f"]
        pct = int(tf * 100)
        if tf < 0.71:
            pace_badge_text.value = t("pace.very_defensive_title", pct=pct)
            pace_badge_subtext.value = t("pace.very_defensive_sub")
            pace_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.GREEN)
            pace_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.GREEN))
        elif tf < 0.78:
            pace_badge_text.value = t("pace.solid_endurance_title", pct=pct)
            pace_badge_subtext.value = t("pace.solid_endurance_sub")
            pace_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.GREEN)
            pace_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.GREEN))
        elif tf < 0.84:
            pace_badge_text.value = t("pace.ambitious_title", pct=pct)
            pace_badge_subtext.value = t("pace.ambitious_sub")
            pace_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.AMBER)
            pace_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.AMBER))
        else:
            pace_badge_text.value = t("pace.race_title", pct=pct)
            pace_badge_subtext.value = t("pace.race_sub")
            pace_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.RED)
            pace_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.RED))

    update_pace_badge()

    # GI / Carbohydrate Absorption Feedback Badge
    gi_badge_text = ft.Text(size=12, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.CENTER)
    gi_badge_subtext = ft.Text(size=10, color=ft.Colors.GREY_400, text_align=ft.TextAlign.CENTER)
    gi_badge = ft.Container(
        content=ft.Column([
            gi_badge_text,
            gi_badge_subtext,
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border_radius=12,
        alignment=ft.Alignment(0, 0),
    )

    def update_gi_badge():
        carbs = int(state.get("carbs_per_hour", 90))
        if carbs <= 80:
            gi_badge_text.value = t("gi.friendly_title", carbs=carbs)
            gi_badge_subtext.value = t("gi.friendly_sub")
            gi_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.GREEN)
            gi_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.GREEN))
        elif carbs <= 95:
            gi_badge_text.value = t("gi.limit_title", carbs=carbs)
            gi_badge_subtext.value = t("gi.limit_sub")
            gi_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.AMBER)
            gi_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.AMBER))
        else:
            gi_badge_text.value = t("gi.risk_title", carbs=carbs)
            gi_badge_subtext.value = t("gi.risk_sub")
            gi_badge.bgcolor = ft.Colors.with_opacity(0.15, ft.Colors.RED)
            gi_badge.border = ft.Border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.RED))

    update_gi_badge()

    # Gearing & Cadence Feedback Badge
    gearing_badge_climb_speed = ft.Text(size=12, weight=ft.FontWeight.BOLD, color=ft.Colors.PURPLE_200)
    gearing_badge_descent_speed = ft.Text(size=12, weight=ft.FontWeight.BOLD, color=ft.Colors.PURPLE_200)
    gearing_badge_climb_lbl = ft.Text(t("gearing.climb_speed"), size=11, color=ft.Colors.GREY_300)
    gearing_badge_descent_lbl = ft.Text(t("gearing.descent_speed"), size=11, color=ft.Colors.GREY_300)
    gearing_badge = ft.Container(
        content=ft.Row([
            ft.Row([
                ft.Icon(ft.Icons.TRENDING_UP, size=15, color=ft.Colors.PURPLE_400),
                gearing_badge_climb_lbl,
                gearing_badge_climb_speed,
            ], spacing=5, tight=True),
            ft.Row([
                ft.Icon(ft.Icons.TRENDING_DOWN, size=15, color=ft.Colors.DEEP_PURPLE_400),
                gearing_badge_descent_lbl,
                gearing_badge_descent_speed,
            ], spacing=5, tight=True),
        ], alignment=ft.MainAxisAlignment.SPACE_AROUND, run_spacing=6, wrap=True),
        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.PURPLE),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.25, ft.Colors.PURPLE)),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border_radius=10,
    )

    def update_gearing_badge():
        circ = state.get("wheel_circumference_m", 2.12)
        low_ratio = state.get("lowest_gear_ratio", 33.0 / 34.0)
        high_ratio = state.get("highest_gear_ratio", 46.0 / 10.0)
        min_cad = state.get("min_climb_cadence", 75.0)
        max_cad = state.get("max_pedal_cadence", 105.0)

        min_speed = min_cad * low_ratio * circ * 60.0 / 1000.0
        max_speed = max_cad * high_ratio * circ * 60.0 / 1000.0

        gearing_badge_climb_speed.value = f"{min_speed:.1f} km/h"
        gearing_badge_descent_speed.value = f"{max_speed:.1f} km/h"
        gearing_badge_climb_lbl.value = t("gearing.climb_speed")
        gearing_badge_descent_lbl.value = t("gearing.descent_speed")

    update_gearing_badge()

    # Dynamic KPI Controls for all 3 Tabs (Dauer, Systemgewicht, Rel. FTP, ø Leistung, Normalisierte Leistung, Gesamtanstieg)
    def create_tab_kpi_controls():
        val_kwargs = dict(
            size=16,
            weight=ft.FontWeight.BOLD,
            no_wrap=True,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        return {
            "time": ft.Text(state["calc"]["duration_str"] if state["calc"] else "-", color=ft.Colors.AMBER_400, **val_kwargs),
            "weight": ft.Text(state["calc"]["sys_weight_str"] if state["calc"] else "-", color=ft.Colors.BLUE_400, **val_kwargs),
            "rel_ftp": ft.Text(state["calc"]["rel_ftp_str"] if state["calc"] else "-", color=ft.Colors.GREEN_400, **val_kwargs),
            "avg_power": ft.Text(state["calc"]["avg_power_str"] if state["calc"] else "-", color=ft.Colors.LIGHT_BLUE_400, **val_kwargs),
            "np": ft.Text(state["calc"]["np_str"] if state["calc"] else "-", color=ft.Colors.ORANGE_400, **val_kwargs),
            "ele": ft.Text(state["calc"]["pos_ele_str"] if state["calc"] else "-", color=ft.Colors.PURPLE_400, **val_kwargs),
        }

    kpi_controls_t1 = create_tab_kpi_controls()
    kpi_controls_t2 = create_tab_kpi_controls()
    kpi_controls_t3 = create_tab_kpi_controls()
    all_kpi_sets = [kpi_controls_t1, kpi_controls_t2, kpi_controls_t3]

    # Backward-compatible references (for any older code or tests)
    kpi_time = kpi_controls_t2["time"]
    kpi_weight = kpi_controls_t2["weight"]
    kpi_rel_ftp = kpi_controls_t2["rel_ftp"]
    kpi_carbs = ft.Text(state["calc"]["total_carbs_str"] if state["calc"] else "-", size=16, weight=ft.FontWeight.BOLD, color=ft.Colors.PURPLE_400)
    hero_kpi_time = kpi_controls_t1["time"]
    hero_kpi_power = kpi_controls_t1["avg_power"]
    hero_kpi_rel_ftp = kpi_controls_t1["rel_ftp"]
    hero_kpi_carbs = kpi_carbs

    # Route summary badges for Setup Tab Route Card (plus dedicated copies for Route Modal Dialog)
    route_dist_badge = ft.Text(f"{state['calc']['total_km']:.1f} km" if state["calc"] and "total_km" in state["calc"] else "-", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_400)
    route_ele_badge = ft.Text(f"{int(state['calc']['pos_ele'])} hm" if state["calc"] and "pos_ele" in state["calc"] else "-", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.LIGHT_BLUE_400)
    route_name_badge = ft.Text(os.path.basename(state['gpx_path']), size=13, weight=ft.FontWeight.BOLD, no_wrap=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)

    route_dlg_dist_badge = ft.Text(route_dist_badge.value, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_400)
    route_dlg_ele_badge = ft.Text(route_ele_badge.value, size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.LIGHT_BLUE_400)
    route_dlg_name_badge = ft.Text(os.path.basename(state['gpx_path']), size=13, weight=ft.FontWeight.BOLD, no_wrap=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True)

    # Headline Badges & Profile Summaries
    _on_mobile = is_mobile_device(page)
    rider_chip_text = ft.Text(f"{state['initial_ftp']} W", size=11, weight=ft.FontWeight.BOLD, no_wrap=True, max_lines=1)
    rider_chip = ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.PERSON, size=13, color=ft.Colors.AMBER_400),
            rider_chip_text,
        ], spacing=3, tight=True, alignment=ft.MainAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=7 if _on_mobile else 8, vertical=4),
        margin=ft.Margin.only(right=4),
        border_radius=12,
        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.AMBER),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.28, ft.Colors.AMBER)),
        tooltip=t("appbar.rider_tooltip"),
        on_click=lambda _: open_rider_settings_dialog(),
    )

    bike_chip_text = ft.Text(f"{state['bike_w']:.1f} kg", size=11, weight=ft.FontWeight.BOLD, no_wrap=True, max_lines=1)
    bike_chip = ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.DIRECTIONS_BIKE, size=13, color=ft.Colors.CYAN_400),
            bike_chip_text,
        ], spacing=3, tight=True, alignment=ft.MainAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=7 if _on_mobile else 8, vertical=4),
        margin=ft.Margin.only(right=4),
        border_radius=12,
        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.CYAN),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.28, ft.Colors.CYAN)),
        tooltip=t("appbar.bike_tooltip"),
        on_click=lambda _: open_bike_settings_dialog(),
    )

    route_status_chip_text = ft.Text(
        format_chip_route(state['gpx_path']),
        size=11,
        weight=ft.FontWeight.W_600,
        no_wrap=True,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
        expand=True if _on_mobile else None,
        expand_loose=True if _on_mobile else False,
    )
    route_status_chip = ft.Container(
        content=ft.Row([
            ft.Icon(ft.Icons.LOCATION_ON, size=13, color=ft.Colors.LIGHT_BLUE_400),
            route_status_chip_text,
        ], spacing=2, tight=True, alignment=ft.MainAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=7 if _on_mobile else 8, vertical=4),
        margin=ft.Margin.only(right=2),
        max_width=106 if _on_mobile else None,
        border_radius=12,
        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.LIGHT_BLUE),
        border=ft.Border.all(1, ft.Colors.with_opacity(0.28, ft.Colors.LIGHT_BLUE)),
        tooltip=t("appbar.route_tooltip"),
        on_click=lambda _: open_route_picker_dialog(),
    )

    rider_summary_text = ft.Text(f"{state['initial_ftp']} W · {state['rider_w']:.1f} kg", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_400)
    rel_w = state['initial_ftp'] / state['rider_w'] if state['rider_w'] > 0 else 0
    rider_summary_subtext = ft.Text(f"{t('profile.w_prime_battery')}: {state['w_prime']:,} J · {t('profile.rel')}: {rel_w:.2f} W/kg", size=11, color=ft.Colors.GREY_400)

    bike_summary_text = ft.Text(f"{state['bike_w']:.1f} kg · {state['lowest_gear_key']}–{state['highest_gear_key']}", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.CYAN_400)
    bike_summary_subtext = ft.Text(f"{t('profile.cadence')}: {int(state['min_climb_cadence'])}–{int(state['max_pedal_cadence'])} rpm", size=11, color=ft.Colors.GREY_400)

    def update_profile_summaries():
        rider_chip_text.value = f"{state['initial_ftp']} W"
        bike_chip_text.value = f"{state['bike_w']:.1f} kg"
        route_status_chip_text.value = format_chip_route(state['gpx_path'])
        route_status_chip.tooltip = t("appbar.route_tooltip")
        rider_summary_text.value = f"{state['initial_ftp']} W · {state['rider_w']:.1f} kg"
        rel_calc = state['initial_ftp'] / state['rider_w'] if state['rider_w'] > 0 else 0
        rider_summary_subtext.value = f"{t('profile.w_prime_battery')}: {state['w_prime']:,} J · {t('profile.rel')}: {rel_calc:.2f} W/kg"
        bike_summary_text.value = f"{state['bike_w']:.1f} kg · {state['lowest_gear_key']}–{state['highest_gear_key']}"
        bike_summary_subtext.value = f"{t('profile.cadence')}: {int(state['min_climb_cadence'])}–{int(state['max_pedal_cadence'])} rpm"

    kpi_section_refs = []

    def make_kpi_card(icon, label, value_control, color, tooltip=None, col_span={"xs": 6, "sm": 4, "md": 2}, label_control=None):
        lbl_ctrl = label_control or ft.Text(
            label,
            size=11,
            color=ft.Colors.GREY_300,
            weight=ft.FontWeight.W_500,
            expand=True,
            no_wrap=True,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Container(
                        content=ft.Icon(icon, size=13, color=color),
                        bgcolor=ft.Colors.with_opacity(0.18, color),
                        padding=3,
                        border_radius=6,
                    ),
                    lbl_ctrl,
                ], spacing=5, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                value_control
            ], spacing=4, tight=True, alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
            min_height=68,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            border_radius=14,
            bgcolor=ft.Colors.with_opacity(0.10, color) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.05, color),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.22, color) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.12, color)),
            tooltip=tooltip,
            col=col_span,
        )

    def build_kpi_overview_section(ctrls):
        header_title = ft.Text(t("kpi.section_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
        lbl_kwargs = dict(size=11, color=ft.Colors.GREY_300, weight=ft.FontWeight.W_500, expand=True, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
        time_label = ft.Text(t("kpi.time"), **lbl_kwargs)
        weight_label = ft.Text(t("kpi.weight"), **lbl_kwargs)
        rel_ftp_label = ft.Text(t("kpi.rel_ftp"), **lbl_kwargs)
        avg_power_label = ft.Text(t("kpi.avg_power"), **lbl_kwargs)
        np_label = ft.Text(t("kpi.np"), **lbl_kwargs)
        ele_label = ft.Text(t("kpi.elevation"), **lbl_kwargs)

        time_card = make_kpi_card(ft.Icons.TIMER_OUTLINED, t("kpi.time"), ctrls["time"], ft.Colors.AMBER_400, tooltip=t("kpi.time_tooltip"), label_control=time_label)
        weight_card = make_kpi_card(ft.Icons.FITNESS_CENTER_OUTLINED, t("kpi.weight"), ctrls["weight"], ft.Colors.BLUE_400, tooltip=t("kpi.weight_tooltip"), label_control=weight_label)
        rel_ftp_card = make_kpi_card(ft.Icons.SPEED, t("kpi.rel_ftp"), ctrls["rel_ftp"], ft.Colors.GREEN_400, tooltip=t("kpi.rel_ftp_tooltip"), label_control=rel_ftp_label)
        avg_power_card = make_kpi_card(ft.Icons.BOLT, t("kpi.avg_power"), ctrls["avg_power"], ft.Colors.LIGHT_BLUE_400, tooltip=t("kpi.avg_power_tooltip"), label_control=avg_power_label)
        np_card = make_kpi_card(ft.Icons.SHOW_CHART, t("kpi.np"), ctrls["np"], ft.Colors.ORANGE_400, tooltip=t("kpi.np_tooltip"), label_control=np_label)
        ele_card = make_kpi_card(ft.Icons.LANDSCAPE, t("kpi.elevation"), ctrls["ele"], ft.Colors.PURPLE_400, tooltip=t("kpi.elevation_tooltip"), label_control=ele_label)

        kpi_section_refs.append({
            "header_title": header_title,
            "time_card": time_card,
            "time_label": time_label,
            "weight_card": weight_card,
            "weight_label": weight_label,
            "rel_ftp_card": rel_ftp_card,
            "rel_ftp_label": rel_ftp_label,
            "avg_power_card": avg_power_card,
            "avg_power_label": avg_power_label,
            "np_card": np_card,
            "np_label": np_label,
            "ele_card": ele_card,
            "ele_label": ele_label,
        })

        return ft.Column([
            ft.Row([
                ft.Container(
                    content=ft.Icon(ft.Icons.BAR_CHART, size=16, color=ft.Colors.AMBER_400),
                    bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.AMBER),
                    border_radius=8,
                    padding=6,
                ),
                header_title,
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.ResponsiveRow([
                time_card,
                weight_card,
                rel_ftp_card,
                avg_power_card,
                np_card,
                ele_card,
            ], spacing=8, run_spacing=8),
        ], spacing=10)

    # Chart Controls (Lazy-initialisiert beim Wechsel auf Tab 2 für schnellen App-Kaltstart)
    _placeholder_png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    img_map = ft.Image(src=_placeholder_png, fit=ft.BoxFit.CONTAIN, border_radius=8)
    img_elevation = ft.Image(src=_placeholder_png, fit=ft.BoxFit.CONTAIN, border_radius=8)
    img_energy = ft.Image(src=_placeholder_png, fit=ft.BoxFit.CONTAIN, border_radius=8)
    state["charts_dirty"] = True

    # Interval DataTable Builder
    intervals_column = ft.Column(spacing=8)

    def build_intervals_table():
        if not state["calc"]:
            return ft.Text("Keine Intervalldaten vorhanden.")
        df_inv = state["calc"]["df_intervals"]

        rows = []
        for _, row in df_inv.iterrows():
            pct = float(row['pct_ftp'])
            if pct < 55:
                z_color, z_name = ft.Colors.BLUE_GREY_400, "Z1 Recovery"
            elif pct < 75:
                z_color, z_name = ft.Colors.LIGHT_BLUE_400, "Z2 Endurance"
            elif pct < 90:
                z_color, z_name = ft.Colors.GREEN_400, "Z3 Tempo"
            elif pct < 105:
                z_color, z_name = ft.Colors.AMBER_400, "Z4 Threshold"
            elif pct < 120:
                z_color, z_name = ft.Colors.ORANGE_400, "Z5 VO2Max"
            else:
                z_color, z_name = ft.Colors.RED_400, "Z6 Anaerobic"

            dur_str = format_to_iso_duration(row['duration_min'])
            dist_km = row['end_km'] - row['start_km']
            rows.append(
                ft.Container(
                    content=ft.Row([
                        ft.Container(width=4, height=42, bgcolor=z_color, border_radius=2),
                        ft.Column([
                            ft.Row([
                                ft.Text(f"{row['start_km']:.1f} – {row['end_km']:.1f} km", size=13, weight=ft.FontWeight.BOLD, no_wrap=True),
                                ft.Text(f"({dist_km:.1f} km)", size=11, color=ft.Colors.GREY_400, no_wrap=True),
                            ], spacing=4, run_spacing=2, wrap=True),
                            ft.Text(f"⏱️ {dur_str}", size=11, color=ft.Colors.GREY_400, no_wrap=True),
                        ], spacing=2, tight=True, expand=True),
                        ft.Column([
                            ft.Text(f"{int(row['target_watt'])} W", size=15, weight=ft.FontWeight.BOLD, text_align=ft.TextAlign.RIGHT, no_wrap=True),
                            ft.Container(
                                content=ft.Text(f"{z_name} ({pct:.0f}%)", size=10, weight=ft.FontWeight.BOLD, color=z_color, no_wrap=True),
                                bgcolor=ft.Colors.with_opacity(0.12, z_color),
                                padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                                border_radius=6,
                            )
                        ], spacing=2, tight=True, horizontal_alignment=ft.CrossAxisAlignment.END)
                    ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    border_radius=12,
                    bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.WHITE) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.02, ft.Colors.BLACK),
                    border=ft.Border.all(1, ft.Colors.with_opacity(0.06, ft.Colors.WHITE) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.06, ft.Colors.BLACK)),
                )
            )
        return ft.Column(rows, spacing=8, tight=True)

    intervals_column.controls = [build_intervals_table()]

    def refresh_ui(route_changed=False, force_charts=False):
        state["karoo_json_str"] = None  # Invalidate lazy Karoo JSON on changes
        success, err = run_calculation()
        if success and state["calc"]:
            calc = state["calc"]
            for ctrls in all_kpi_sets:
                ctrls["time"].value = calc["duration_str"]
                ctrls["weight"].value = calc["sys_weight_str"]
                ctrls["rel_ftp"].value = calc["rel_ftp_str"]
                ctrls["avg_power"].value = calc["avg_power_str"]
                ctrls["np"].value = calc["np_str"]
                ctrls["ele"].value = calc["pos_ele_str"]
            
            kpi_carbs.value = calc["total_carbs_str"]

            route_dist_badge.value = f"{calc['total_km']:.1f} km"
            route_ele_badge.value = f"{int(calc['pos_ele'])} hm"
            route_dlg_dist_badge.value = route_dist_badge.value
            route_dlg_ele_badge.value = route_ele_badge.value
            if state.get("elevation_source") == "open-meteo":
                route_ele_badge.tooltip = f"{int(calc['pos_ele'])} Hm (via Open-Meteo API bezogen)"
            elif state.get("elevation_source") == "open-elevation":
                route_ele_badge.tooltip = f"{int(calc['pos_ele'])} Hm (via Open-Elevation API bezogen)"
            elif state.get("elevation_source") == "cache":
                route_ele_badge.tooltip = f"{int(calc['pos_ele'])} Hm (aus lokalem Höhendaten-Cache)"
            elif state.get("elevation_error"):
                route_ele_badge.tooltip = f"0 Hm (Fehler: {state['elevation_error']})"
            else:
                route_ele_badge.tooltip = f"{int(calc['pos_ele'])} Hm (aus GPX-Datei)"
            route_dlg_ele_badge.tooltip = route_ele_badge.tooltip

            route_name_badge.value = os.path.basename(state['gpx_path'])
            route_dlg_name_badge.value = route_name_badge.value
            
            if route_changed:
                if state.get("elevation_error"):
                    show_snack(f"⚠️ {state['elevation_error']}", bgcolor=ft.Colors.RED_800, icon=ft.Icons.ERROR_OUTLINE)
                elif state.get("elevation_source") == "open-meteo":
                    show_snack(f"⛰️ Höhendaten wurden via Open-Meteo bezogen ({int(calc['pos_ele'])} Hm ermittelt).", bgcolor=ft.Colors.TEAL_700, icon=ft.Icons.TERRAIN)
                elif state.get("elevation_source") == "open-elevation":
                    show_snack(f"⛰️ Höhendaten wurden via Open-Elevation bezogen ({int(calc['pos_ele'])} Hm ermittelt).", bgcolor=ft.Colors.TEAL_700, icon=ft.Icons.TERRAIN)
                elif state.get("elevation_source") == "cache":
                    show_snack(f"⚡ Höhendaten aus lokalem Cache geladen ({int(calc['pos_ele'])} Hm).", bgcolor=ft.Colors.TEAL_800, icon=ft.Icons.SAVED_SEARCH)

            if route_changed:
                state["map_bytes"] = None

            is_analysis_active = getattr(nav_bar, "selected_index", 0) == 1
            if is_analysis_active or force_charts:
                state["map_bytes"] = render_route_map()
                img_map.src = state["map_bytes"]
                img_elevation.src = render_elevation_chart()
                img_energy.src = render_energy_chart()
                intervals_column.controls = [build_intervals_table()]
                state["charts_dirty"] = False
            else:
                state["charts_dirty"] = True

            update_pace_badge()
            update_gi_badge()
            update_gearing_badge()
            update_shopping_list()
            update_profile_summaries()
            save_settings(state)
            page.update()
        else:
            show_snack(f"Fehler bei der Berechnung: {err}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)

    # ----------------------------------------------------
    # TAB 1: EINSTELLUNGEN & ROUTE
    # ----------------------------------------------------
    def on_ftp_change(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["initial_ftp"] = val
        ftp_val_text.value = f"{val} W"
        page.update()

    def on_ftp_change_end(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["initial_ftp"] = val
        ftp_val_text.value = f"{val} W"
        refresh_ui()

    def on_wprime_change(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["w_prime"] = val
        wprime_val_text.value = f"{val:,} J"
        page.update()

    def on_wprime_change_end(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["w_prime"] = val
        wprime_val_text.value = f"{val:,} J"
        refresh_ui()

    def on_rider_w_change(e):
        val = round(float(e.data), 1) if e.data is not None else float(e.control.value)
        state["rider_w"] = val
        rider_w_val_text.value = f"{val:.1f} kg"
        page.update()

    def on_rider_w_change_end(e):
        val = round(float(e.data), 1) if e.data is not None else float(e.control.value)
        state["rider_w"] = val
        rider_w_val_text.value = f"{val:.1f} kg"
        refresh_ui()

    def on_bike_w_change(e):
        val = round(float(e.data), 1) if e.data is not None else float(e.control.value)
        state["bike_w"] = val
        bike_w_val_text.value = f"{val:.1f} kg"
        page.update()

    def on_bike_w_change_end(e):
        val = round(float(e.data), 1) if e.data is not None else float(e.control.value)
        state["bike_w"] = val
        bike_w_val_text.value = f"{val:.1f} kg"
        refresh_ui()

    def on_carbs_change(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["carbs_per_hour"] = val
        carbs_val_text.value = f"{val} g/h"
        update_gi_badge()
        page.update()

    def on_carbs_change_end(e):
        val = int(float(e.data)) if e.data is not None else int(e.control.value)
        state["carbs_per_hour"] = val
        carbs_val_text.value = f"{val} g/h"
        refresh_ui()

    def on_target_f_change(e):
        val = round(float(e.data), 2) if e.data is not None else float(e.control.value)
        state["target_f"] = val
        target_f_val_text.value = f"{int(val * 100)} % FTP ({val:.2f})"
        update_pace_badge()
        page.update()

    def on_target_f_change_end(e):
        val = round(float(e.data), 2) if e.data is not None else float(e.control.value)
        state["target_f"] = val
        target_f_val_text.value = f"{int(val * 100)} % FTP ({val:.2f})"
        refresh_ui()

    ftp_val_text = ft.Text(f"{state['initial_ftp']} W", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.AMBER_400)
    wprime_val_text = ft.Text(f"{state['w_prime']:,} J", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.RED_400)
    rider_w_val_text = ft.Text(f"{state['rider_w']:.1f} kg", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.BLUE_400)
    bike_w_val_text = ft.Text(f"{state['bike_w']:.1f} kg", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.CYAN_400)
    carbs_val_text = ft.Text(f"{state['carbs_per_hour']} g/h", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.GREEN_400)
    target_f_val_text = ft.Text(f"{int(state['target_f'] * 100)} % FTP ({state['target_f']:.2f})", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.ORANGE_400)

    # Handlers & Controls for Gearing, Cadence & Pacing Mode
    def on_lowest_gear_change(e):
        key = getattr(e, "data", None) or getattr(e.control, "value", None)
        if key in GEAR_RATIOS_LOW:
            state["lowest_gear_key"] = key
            state["lowest_gear_ratio"] = GEAR_RATIOS_LOW[key][1]
            lowest_gear_dropdown.value = key
            update_gearing_badge()
            refresh_ui()

    def on_highest_gear_change(e):
        key = getattr(e, "data", None) or getattr(e.control, "value", None)
        if key in GEAR_RATIOS_HIGH:
            state["highest_gear_key"] = key
            state["highest_gear_ratio"] = GEAR_RATIOS_HIGH[key][1]
            highest_gear_dropdown.value = key
            update_gearing_badge()
            refresh_ui()

    def on_min_cadence_change(e):
        val = round(float(e.data)) if getattr(e, "data", None) is not None else int(e.control.value)
        state["min_climb_cadence"] = float(val)
        min_cadence_val_text.value = f"{val} rpm"
        update_gearing_badge()
        page.update()

    def on_min_cadence_change_end(e):
        val = round(float(e.data)) if getattr(e, "data", None) is not None else int(e.control.value)
        state["min_climb_cadence"] = float(val)
        min_cadence_val_text.value = f"{val} rpm"
        update_gearing_badge()
        refresh_ui()

    def on_max_cadence_change(e):
        val = round(float(e.data)) if getattr(e, "data", None) is not None else int(e.control.value)
        state["max_pedal_cadence"] = float(val)
        max_cadence_val_text.value = f"{val} rpm"
        update_gearing_badge()
        page.update()

    def on_max_cadence_change_end(e):
        val = round(float(e.data)) if getattr(e, "data", None) is not None else int(e.control.value)
        state["max_pedal_cadence"] = float(val)
        max_cadence_val_text.value = f"{val} rpm"
        update_gearing_badge()
        refresh_ui()

    min_cadence_val_text = ft.Text(f"{int(state['min_climb_cadence'])} rpm", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.PURPLE_300)
    max_cadence_val_text = ft.Text(f"{int(state['max_pedal_cadence'])} rpm", weight=ft.FontWeight.BOLD, size=14, color=ft.Colors.DEEP_PURPLE_300)

    lowest_gear_dropdown = ft.Dropdown(
        label="Kleinste Übersetzung (Berggang)",
        options=[ft.dropdown.Option(key=k, text=v[0]) for k, v in GEAR_RATIOS_LOW.items()],
        value=state["lowest_gear_key"],
        expand=True,
        on_select=on_lowest_gear_change,
    )

    highest_gear_dropdown = ft.Dropdown(
        label="Größte Übersetzung (Abfahrtsgang)",
        options=[ft.dropdown.Option(key=k, text=v[0]) for k, v in GEAR_RATIOS_HIGH.items()],
        value=state["highest_gear_key"],
        expand=True,
        on_select=on_highest_gear_change,
    )

    min_cadence_slider = ft.Slider(
        min=60, max=90, divisions=30, value=state["min_climb_cadence"],
        active_color=ft.Colors.PURPLE_400,
        on_change=on_min_cadence_change,
        on_change_end=on_min_cadence_change_end,
    )

    max_cadence_slider = ft.Slider(
        min=90, max=125, divisions=35, value=state["max_pedal_cadence"],
        active_color=ft.Colors.DEEP_PURPLE_400,
        on_change=on_max_cadence_change,
        on_change_end=on_max_cadence_change_end,
    )

    # FilePicker (Registered as a service in Flet 0.86+)
    file_picker = ft.FilePicker()
    page.services.append(file_picker)

    async def on_pick_gpx_click(_):
        try:
            files = await file_picker.pick_files(
                dialog_title="GPX-Streckendatei auswählen",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["gpx", "GPX"],
                with_data=True,
                cancel_upload_on_window_blur=False,
            )
            if files and len(files) > 0:
                picked_file = files[0]
                fname = picked_file.name or (os.path.basename(picked_file.path) if picked_file.path else "uploaded_route.gpx")
                if not fname.lower().endswith(".gpx"):
                    show_snack("⚠️ Bitte wähle eine gültige .gpx Streckendatei aus.", bgcolor=ft.Colors.AMBER_800, icon=ft.Icons.WARNING_AMBER)
                    return
                state["base_filename"] = os.path.splitext(fname)[0]
                if picked_file.bytes:
                    state["gpx_content"] = picked_file.bytes
                    state["gpx_path"] = fname
                elif picked_file.path:
                    state["gpx_path"] = picked_file.path
                    state["gpx_content"] = None
                
                state["df_route"] = None  # Force re-parse for new GPX
                state["map_bytes"] = None
                gpx_file_text.value = f"✅ Geladen: {fname}"
                show_snack(f"✅ Route geladen: {fname}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CHECK_CIRCLE)
                refresh_ui(route_changed=True, force_charts=True)
        except Exception as ex:
            show_snack(f"Dateiauswahl blockiert oder nicht unterstützt: {ex}. Nutze 'GPX-Code einfügen'!", bgcolor=ft.Colors.AMBER_800, icon=ft.Icons.INFO_OUTLINE)

    # GPX Paste Dialog for Safari/iOS Web
    paste_gpx_input = ft.TextField(
        label=t("route.paste_dialog_label"),
        hint_text=t("route.paste_dialog_hint"),
        multiline=True,
        min_lines=6,
        max_lines=12,
        text_size=12
    )

    def close_paste_dialog(_=None):
        page.pop_dialog()

    def on_paste_gpx_apply(_):
        text = (paste_gpx_input.value or "").strip()
        if not text:
            show_snack("Bitte GPX-Inhalt in das Textfeld einfügen.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
            return
        if "<gpx" not in text and "<?xml" not in text:
            show_snack("Ungültiges GPX-Format (fehlendes <gpx>-Tag).", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)
            return
        
        state["base_filename"] = "custom_pasted_route"
        state["gpx_content"] = text
        state["gpx_path"] = "custom_pasted_route.gpx"
        state["df_route"] = None
        state["map_bytes"] = None
        gpx_file_text.value = "✅ Eingefügter GPX-Track geladen"
        page.pop_dialog()
        refresh_ui(route_changed=True, force_charts=True)
        show_snack("✅ GPX-Track erfolgreich importiert!", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CHECK_CIRCLE)

    paste_dialog_title = ft.Text(t("route.paste_dialog_title"))
    paste_dialog_desc = ft.Text(t("route.paste_dialog_desc"), size=13, color=ft.Colors.GREY_400)
    paste_dialog_cancel_btn = ft.TextButton(t("dialog.cancel"), on_click=close_paste_dialog)
    paste_dialog_apply_btn = ft.FilledButton(t("route.paste_dialog_apply"), icon=ft.Icons.CHECK, on_click=on_paste_gpx_apply)

    paste_dialog = ft.AlertDialog(
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        title=paste_dialog_title,
        content=ft.Container(
            content=ft.Column([
                paste_dialog_desc,
                paste_gpx_input
            ], spacing=10, tight=True),
            width=500
        ),
        actions=[
            paste_dialog_cancel_btn,
            paste_dialog_apply_btn,
        ]
    )

    def open_paste_dialog(_):
        paste_gpx_input.value = ""
        safe_show_dialog(paste_dialog)

    # Local GPX Selector
    available_gpx = get_available_gpx_files()
    def on_select_local_gpx(e):
        selected = e.control.value
        if selected:
            state["gpx_path"] = selected
            state["gpx_content"] = None
            state["base_filename"] = os.path.splitext(os.path.basename(selected))[0]
            state["df_route"] = None
            state["map_bytes"] = None
            gpx_dropdown.value = selected
            route_dlg_gpx_dropdown.value = selected
            gpx_file_text.value = f"Streckendatei: {os.path.basename(selected)}"
            refresh_ui(route_changed=True, force_charts=True)
            show_snack(t("snack.route_changed", name=os.path.basename(selected)), bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CHECK_CIRCLE)

    _initial_gpx_val = state["gpx_path"] if state["gpx_path"] in available_gpx else (available_gpx[0] if available_gpx else None)
    gpx_dropdown = ft.Dropdown(
        label=t("route.from_folder"),
        options=[ft.dropdown.Option(key=f, text=f"📍 {f}") for f in available_gpx],
        value=_initial_gpx_val,
        expand=True,
        on_select=on_select_local_gpx
    )
    route_dlg_gpx_dropdown = ft.Dropdown(
        label=t("route.from_folder"),
        options=[ft.dropdown.Option(key=f, text=f"📍 {f}") for f in available_gpx],
        value=_initial_gpx_val,
        expand=True,
        on_select=on_select_local_gpx
    )
    gpx_file_text = ft.Text("Aktive GPS-Strecke", size=11, color=ft.Colors.GREY_400)

    def make_hero_card(icon, label, value_control, color):
        return ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Container(
                        content=ft.Icon(icon, size=13, color=color),
                        bgcolor=ft.Colors.with_opacity(0.18, color),
                        padding=3,
                        border_radius=6,
                    ),
                    ft.Text(label, size=11, color=ft.Colors.GREY_300, weight=ft.FontWeight.W_500, expand=True, no_wrap=False)
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                value_control
            ], spacing=2),
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            border_radius=14,
            bgcolor=ft.Colors.with_opacity(0.10, color) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.05, color),
            border=ft.Border.all(1, ft.Colors.with_opacity(0.22, color) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.12, color)),
            col={"xs": 6, "sm": 3},
        )

    ftp_slider = ft.Slider(min=100, max=500, divisions=80, value=state["initial_ftp"], active_color=ft.Colors.AMBER_400, on_change=on_ftp_change, on_change_end=on_ftp_change_end)
    wprime_slider = ft.Slider(min=10000, max=30000, divisions=20, value=state["w_prime"], active_color=ft.Colors.RED_400, on_change=on_wprime_change, on_change_end=on_wprime_change_end)
    rider_w_slider = ft.Slider(min=40, max=130, divisions=90, value=state["rider_w"], active_color=ft.Colors.BLUE_400, on_change=on_rider_w_change, on_change_end=on_rider_w_change_end)
    bike_w_slider = ft.Slider(min=5, max=20, divisions=30, value=state["bike_w"], active_color=ft.Colors.CYAN_400, on_change=on_bike_w_change, on_change_end=on_bike_w_change_end)
    carbs_slider = ft.Slider(min=20, max=120, divisions=20, value=state["carbs_per_hour"], active_color=ft.Colors.GREEN_400, on_change=on_carbs_change, on_change_end=on_carbs_change_end)
    target_f_slider = ft.Slider(min=0.60, max=1.00, divisions=40, value=state["target_f"], active_color=ft.Colors.ORANGE_400, on_change=on_target_f_change, on_change_end=on_target_f_change_end)

    # Independent Reset Handlers for each profile domain
    def on_reset_rider_settings(_=None):
        for k in DEFAULT_RIDER_SETTINGS:
            state[k] = DEFAULT_RIDER_SETTINGS[k]
        ftp_slider.value = state["initial_ftp"]
        wprime_slider.value = state["w_prime"]
        rider_w_slider.value = state["rider_w"]
        ftp_val_text.value = f"{state['initial_ftp']} W"
        wprime_val_text.value = f"{state['w_prime']:,} J"
        rider_w_val_text.value = f"{state['rider_w']:.1f} kg"
        update_profile_summaries()
        save_settings(state)
        refresh_ui()
        show_snack("Fahrer-Standardwerte wiederhergestellt.", bgcolor=ft.Colors.BLUE_GREY_800, icon=ft.Icons.RESTORE)

    def on_reset_bike_settings(_=None):
        for k in DEFAULT_BIKE_SETTINGS:
            state[k] = DEFAULT_BIKE_SETTINGS[k]
        state["lowest_gear_ratio"] = GEAR_RATIOS_LOW[DEFAULT_BIKE_SETTINGS["lowest_gear_key"]][1]
        state["highest_gear_ratio"] = GEAR_RATIOS_HIGH[DEFAULT_BIKE_SETTINGS["highest_gear_key"]][1]
        bike_w_slider.value = state["bike_w"]
        lowest_gear_dropdown.value = state["lowest_gear_key"]
        highest_gear_dropdown.value = state["highest_gear_key"]
        min_cadence_slider.value = state["min_climb_cadence"]
        max_cadence_slider.value = state["max_pedal_cadence"]
        bike_w_val_text.value = f"{state['bike_w']:.1f} kg"
        min_cadence_val_text.value = f"{int(state['min_climb_cadence'])} rpm"
        max_cadence_val_text.value = f"{int(state['max_pedal_cadence'])} rpm"
        update_gearing_badge()
        update_profile_summaries()
        save_settings(state)
        refresh_ui()
        show_snack("Rad-Standardwerte wiederhergestellt.", bgcolor=ft.Colors.BLUE_GREY_800, icon=ft.Icons.RESTORE)

    def on_reset_strategy_settings(_=None):
        for k in DEFAULT_STRATEGY_SETTINGS:
            if k != "gpx_path":
                state[k] = DEFAULT_STRATEGY_SETTINGS[k]
        carbs_slider.value = state["carbs_per_hour"]
        target_f_slider.value = state["target_f"]
        carbs_val_text.value = f"{state['carbs_per_hour']} g/h"
        target_f_val_text.value = f"{int(state['target_f'] * 100)} % FTP ({state['target_f']:.2f})"
        update_gi_badge()
        update_pace_badge()
        save_settings(state)
        refresh_ui()
        show_snack("Strategie-Standardwerte wiederhergestellt.", bgcolor=ft.Colors.BLUE_GREY_800, icon=ft.Icons.RESTORE)

    on_reset_settings_click = on_reset_strategy_settings

    setup_header_title = ft.Text(t("dashboard.setup_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    reset_strategy_btn = ft.IconButton(
        icon=ft.Icons.RESTART_ALT,
        icon_size=18,
        tooltip=t("dashboard.reset_tooltip"),
        icon_color=ft.Colors.GREY_400,
        on_click=on_reset_strategy_settings,
    )
    setup_help_btn = ft.IconButton(
        icon=ft.Icons.HELP_OUTLINE,
        icon_size=18,
        tooltip=t("dashboard.help_tooltip"),
        icon_color=ft.Colors.AMBER_400,
        on_click=open_full_help_dialog,
    )

    collapsible_sections = []

    def make_collapsible_header(
        icon_name,
        icon_color,
        icon_bg_base,
        title_control: ft.Text,
        body_control: ft.Control,
        extra_actions: list = None,
        initially_expanded: bool = True,
        section_key: str = "",
    ):
        sec_state = {"expanded": bool(initially_expanded)}
        body_control.visible = bool(initially_expanded)

        chevron_btn = ft.IconButton(
            icon=ft.Icons.EXPAND_LESS if initially_expanded else ft.Icons.EXPAND_MORE,
            icon_size=20,
            icon_color=ft.Colors.GREY_400,
            tooltip=t("section.collapse_tooltip") if initially_expanded else t("section.expand_tooltip"),
        )

        row_controls = [
            ft.Container(
                content=ft.Icon(icon_name, size=16, color=icon_color),
                bgcolor=ft.Colors.with_opacity(0.15, icon_bg_base),
                border_radius=8,
                padding=6,
            ),
            title_control,
        ]
        if extra_actions:
            row_controls.extend(extra_actions)
        row_controls.append(chevron_btn)

        header_container = ft.Container(
            content=ft.Row(
                row_controls,
                spacing=8,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.symmetric(horizontal=10, vertical=4),
            border_radius=12,
            ink=True,
        )

        def sync_visual_style():
            is_exp = sec_state["expanded"]
            is_dark = page.theme_mode == ft.ThemeMode.DARK
            body_control.visible = is_exp
            chevron_btn.icon = ft.Icons.EXPAND_LESS if is_exp else ft.Icons.EXPAND_MORE
            chevron_btn.tooltip = t("section.collapse_tooltip") if is_exp else t("section.expand_tooltip")
            if is_exp:
                header_container.bgcolor = ft.Colors.TRANSPARENT
                header_container.border = None
            else:
                header_container.bgcolor = (
                    ft.Colors.with_opacity(0.04, ft.Colors.WHITE)
                    if is_dark
                    else ft.Colors.with_opacity(0.03, ft.Colors.BLACK)
                )
                header_container.border = ft.Border.all(
                    1,
                    ft.Colors.with_opacity(0.08, ft.Colors.WHITE)
                    if is_dark
                    else ft.Colors.with_opacity(0.08, ft.Colors.BLACK),
                )

        def toggle_section(_=None):
            sec_state["expanded"] = not sec_state["expanded"]
            sync_visual_style()
            page.update()

        header_container.on_click = toggle_section
        chevron_btn.on_click = toggle_section
        sync_visual_style()

        entry = {
            "key": section_key,
            "state": sec_state,
            "header": header_container,
            "body": body_control,
            "chevron_btn": chevron_btn,
            "toggle": toggle_section,
            "sync_style": sync_visual_style,
        }
        collapsible_sections.append(entry)
        return header_container

    slider_headers = []

    def make_slider_header(icon, label, val_text_control, color, help_title=None, help_text=None, label_key=None, help_title_key=None, help_text_key=None):
        actual_label = t(label_key) if label_key else label
        lbl_control = ft.Text(actual_label, size=13, weight=ft.FontWeight.W_500, expand=True, no_wrap=False)
        header_row = [
            ft.Icon(icon, size=16, color=color),
            lbl_control,
        ]
        info_btn = None
        if help_text or help_text_key:
            h_title = (t(help_title_key) if help_title_key else help_title) or actual_label
            h_text = t(help_text_key) if help_text_key else help_text
            info_btn = ft.IconButton(
                icon=ft.Icons.INFO_OUTLINE,
                icon_size=15,
                icon_color=ft.Colors.GREY_400,
                tooltip=f"Info: {actual_label}",
                on_click=lambda _, tk=help_title_key, dt=h_title, dx=h_text, dk=help_text_key: show_help_dialog(t(tk) if tk else dt, t(dk) if dk else dx),
            )
            header_row.append(info_btn)

        slider_headers.append({
            "label_control": lbl_control,
            "label_key": label_key,
            "fallback_label": label,
            "info_btn": info_btn,
            "help_title_key": help_title_key,
            "help_text_key": help_text_key,
        })

        return ft.Column([
            ft.Row(header_row, spacing=4, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Row([
                ft.Container(
                    content=val_text_control,
                    bgcolor=ft.Colors.with_opacity(0.12, color),
                    border=ft.Border.all(1, ft.Colors.with_opacity(0.25, color)),
                    padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                    border_radius=8,
                )
            ]),
        ], spacing=4)

    # Compact Profile Summary Cards for Tab 1
    rider_profile_title = ft.Text(t("profile.rider_title"), size=13, weight=ft.FontWeight.BOLD, expand=True)
    rider_profile_btn = ft.TextButton(
        t("profile.customize"),
        icon=ft.Icons.TUNE,
        icon_color=ft.Colors.AMBER_400,
        on_click=lambda _: open_rider_settings_dialog(),
    )
    card_rider_profile = ft.Card(
        content=ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Container(
                        content=ft.Icon(ft.Icons.PERSON, size=15, color=ft.Colors.AMBER_400),
                        bgcolor=ft.Colors.with_opacity(0.18, ft.Colors.AMBER),
                        padding=4,
                        border_radius=6,
                    ),
                    rider_profile_title,
                    rider_profile_btn,
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                rider_summary_text,
                rider_summary_subtext,
            ], spacing=3),
            padding=12,
            border_radius=14,
        ),
        shape=ft.RoundedRectangleBorder(radius=14),
        col={"xs": 12, "md": 6},
    )

    bike_profile_title = ft.Text(t("profile.bike_title"), size=13, weight=ft.FontWeight.BOLD, expand=True)
    bike_profile_btn = ft.TextButton(
        t("profile.customize"),
        icon=ft.Icons.TUNE,
        icon_color=ft.Colors.CYAN_400,
        on_click=lambda _: open_bike_settings_dialog(),
    )
    card_bike_profile = ft.Card(
        content=ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Container(
                        content=ft.Icon(ft.Icons.DIRECTIONS_BIKE, size=15, color=ft.Colors.CYAN_400),
                        bgcolor=ft.Colors.with_opacity(0.18, ft.Colors.CYAN),
                        padding=4,
                        border_radius=6,
                    ),
                    bike_profile_title,
                    bike_profile_btn,
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                bike_summary_text,
                bike_summary_subtext,
            ], spacing=3),
            padding=12,
            border_radius=14,
        ),
        shape=ft.RoundedRectangleBorder(radius=14),
        col={"xs": 12, "md": 6},
    )

    card_profiles_row = ft.ResponsiveRow([
        card_rider_profile,
        card_bike_profile,
    ], spacing=10, run_spacing=10)

    setup_section_header = make_collapsible_header(
        ft.Icons.TUNE,
        ft.Colors.AMBER_400,
        ft.Colors.AMBER,
        setup_header_title,
        card_profiles_row,
        extra_actions=[reset_strategy_btn, setup_help_btn],
        initially_expanded=False,
        section_key="setup_profiles",
    )

    hero_dashboard = ft.Container(
        content=ft.Column([
            build_kpi_overview_section(kpi_controls_t1),
            ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
            setup_section_header,
        ], spacing=4),
    )

    # Modal Dialogs for Rider, Bike & Route Settings
    rider_dialog_title = ft.Text(t("dialog.rider_title"), size=16, weight=ft.FontWeight.BOLD, expand=True)
    rider_dialog_reset_btn = ft.TextButton(t("dialog.reset_rider"), icon=ft.Icons.RESTART_ALT, on_click=on_reset_rider_settings)
    rider_dialog_done_btn = ft.FilledButton(t("dialog.done"), on_click=lambda _: page.pop_dialog())

    rider_dialog = ft.AlertDialog(
        modal=False,
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        actions_overflow_button_spacing=8,
        title=ft.Row([
            ft.Icon(ft.Icons.PERSON, color=ft.Colors.AMBER_400, size=22),
            rider_dialog_title,
        ], spacing=10),
        content=ft.Container(
            content=ft.Column([
                make_slider_header(
                    ft.Icons.BOLT, "Start-FTP", ftp_val_text, ft.Colors.AMBER_400,
                    "Start-FTP (Functional Threshold Power)",
                    "Die maximale Dauerleistung in Watt, die du theoretisch 60 Minuten lang konstant halten kannst. Bildet die 100%-Referenz für alle Trainingszonen und aeroben Berechnungen.",
                    label_key="slider.ftp_label",
                    help_title_key="slider.ftp_help_title",
                    help_text_key="slider.ftp_help_text"
                ),
                ftp_slider,
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                make_slider_header(
                    ft.Icons.BATTERY_CHARGING_FULL, "W'-Kapazität (Akku)", wprime_val_text, ft.Colors.RED_400,
                    "W'-Kapazität (Anaerober Akku)",
                    "Dein anaerober Speicher in Joule. Jede Sekunde, in der du über deiner FTP fährst, leert diesen Tank. Fährst du unterhalb der FTP, lädt er sich wieder auf (typisch: 15.000 J für Einsteiger bis 25.000+ J für Sprinter/Profis).",
                    label_key="slider.wprime_label",
                    help_title_key="slider.wprime_help_title",
                    help_text_key="slider.wprime_help_text"
                ),
                wprime_slider,
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                make_slider_header(
                    ft.Icons.PERSON, "Fahrergewicht", rider_w_val_text, ft.Colors.BLUE_400,
                    "Fahrergewicht (kg)",
                    "Dein reines Körpergewicht ohne Ausrüstung. Maßgeblich für die Steigungsleistung am Berg und die Berechnung des Leistungsgewichts (W/kg).",
                    label_key="slider.rider_w_label",
                    help_title_key="slider.rider_w_help_title",
                    help_text_key="slider.rider_w_help_text"
                ),
                rider_w_slider,
            ], spacing=6, tight=True, scroll=ft.ScrollMode.AUTO),
            width=440,
        ),
        actions=[
            rider_dialog_reset_btn,
            rider_dialog_done_btn,
        ],
    )

    bike_dialog_title = ft.Text(t("dialog.bike_title"), size=16, weight=ft.FontWeight.BOLD, expand=True)
    bike_dialog_reset_btn = ft.TextButton(t("dialog.reset_bike"), icon=ft.Icons.RESTART_ALT, on_click=on_reset_bike_settings)
    bike_dialog_done_btn = ft.FilledButton(t("dialog.done"), on_click=lambda _: page.pop_dialog())

    bike_dialog = ft.AlertDialog(
        modal=False,
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        actions_overflow_button_spacing=8,
        title=ft.Row([
            ft.Icon(ft.Icons.DIRECTIONS_BIKE, color=ft.Colors.CYAN_400, size=22),
            bike_dialog_title,
        ], spacing=10),
        content=ft.Container(
            content=ft.Column([
                make_slider_header(
                    ft.Icons.DIRECTIONS_BIKE, "Fahrrad & Ausrüstung", bike_w_val_text, ft.Colors.CYAN_400,
                    "Fahrrad & Ausrüstung (kg)",
                    "Das Gesamtgewicht deines Fahrrads inklusive Trinkflaschen, Bekleidung, Helm, Schuhen, Werkzeug und Riegeln.",
                    label_key="slider.bike_w_label",
                    help_title_key="slider.bike_w_help_title",
                    help_text_key="slider.bike_w_help_text"
                ),
                bike_w_slider,
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                ft.Row([lowest_gear_dropdown]),
                ft.Container(height=4),
                make_slider_header(
                    ft.Icons.ROTATE_RIGHT, "Minimale Kletter-Kadenz", min_cadence_val_text, ft.Colors.PURPLE_300,
                    "Minimale Kletter-Kadenz (rpm)",
                    "Deine angestrebte Mindest-Trittfrequenz an steilen Rampen. Verhindert unphysiologisch schweres Treten.",
                    label_key="slider.min_cadence_label",
                    help_title_key="slider.min_cadence_help_title",
                    help_text_key="slider.min_cadence_help_text"
                ),
                min_cadence_slider,
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                ft.Row([highest_gear_dropdown]),
                ft.Container(height=4),
                make_slider_header(
                    ft.Icons.FAST_FORWARD, "Maximale Pedalier-Kadenz (Spin-Out)", max_cadence_val_text, ft.Colors.DEEP_PURPLE_300,
                    "Maximale Pedalier-Kadenz (Spin-Out)",
                    "Deine persönliche Grenze für schnelles Treten in Abfahrten. Sobald das Tempo im größten Gang diese Kadenz überschreitet, schaltet das Pacing auf 0 W.",
                    label_key="slider.max_cadence_label",
                    help_title_key="slider.max_cadence_help_title",
                    help_text_key="slider.max_cadence_help_text"
                ),
                max_cadence_slider,
                ft.Divider(height=8, color=ft.Colors.TRANSPARENT),
                gearing_badge,
            ], spacing=6, tight=True, scroll=ft.ScrollMode.AUTO),
            width=460,
        ),
        actions=[
            bike_dialog_reset_btn,
            bike_dialog_done_btn,
        ],
    )

    route_dialog_title = ft.Text(t("dialog.route_title"), size=16, weight=ft.FontWeight.BOLD, expand=True)
    route_dialog_select_prompt = ft.Text(t("route.dialog_select_prompt"), size=12, color=ft.Colors.GREY_400)
    route_dialog_folder_prompt = ft.Text(t("route.dialog_folder_prompt"), size=12, color=ft.Colors.GREY_400)

    async def on_route_dialog_pick_click(e):
        page.pop_dialog()
        await on_pick_gpx_click(e)

    def on_route_dialog_paste_click(e):
        page.pop_dialog()
        open_paste_dialog(e)

    route_dialog_pick_btn = ft.FilledButton(
        t("route.select_file"),
        icon=ft.Icons.UPLOAD_FILE,
        on_click=on_route_dialog_pick_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    route_dialog_paste_btn = ft.OutlinedButton(
        t("route.paste_code"),
        icon=ft.Icons.PASTE,
        on_click=on_route_dialog_paste_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    route_dialog_close_btn = ft.TextButton(t("dialog.close"), on_click=lambda _: page.pop_dialog())

    route_dialog = ft.AlertDialog(
        modal=False,
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        actions_overflow_button_spacing=8,
        title=ft.Row([
            ft.Icon(ft.Icons.MAP_OUTLINED, color=ft.Colors.LIGHT_BLUE_400, size=22),
            route_dialog_title,
        ], spacing=10),
        content=ft.Container(
            content=ft.Column([
                ft.Container(
                    content=ft.Column([
                        ft.Row([
                            ft.Icon(ft.Icons.LOCATION_ON, size=16, color=ft.Colors.LIGHT_BLUE_400),
                            route_dlg_name_badge,
                        ], spacing=6),
                        ft.Row([
                            ft.Container(
                                content=ft.Row([
                                    ft.Icon(ft.Icons.STRAIGHTEN, size=13, color=ft.Colors.AMBER_400),
                                    route_dlg_dist_badge,
                                ], spacing=4, tight=True),
                                bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.AMBER),
                                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                border_radius=8,
                            ),
                            ft.Container(
                                content=ft.Row([
                                    ft.Icon(ft.Icons.LANDSCAPE, size=13, color=ft.Colors.LIGHT_BLUE_400),
                                    route_dlg_ele_badge,
                                ], spacing=4, tight=True),
                                bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.LIGHT_BLUE),
                                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                border_radius=8,
                            ),
                        ], spacing=8, run_spacing=6, wrap=True),
                    ], spacing=6, tight=True),
                    padding=10,
                    border_radius=10,
                    bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.WHITE) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.04, ft.Colors.BLACK),
                ),
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                route_dialog_select_prompt,
                ft.Row([
                    route_dialog_pick_btn,
                    route_dialog_paste_btn,
                ], spacing=8, run_spacing=8, wrap=True),
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT) if available_gpx else ft.Container(),
                ft.Column([
                    route_dialog_folder_prompt,
                    ft.Row([route_dlg_gpx_dropdown]),
                ], spacing=4, tight=True) if available_gpx else ft.Container(),
            ], spacing=8, tight=True, scroll=ft.ScrollMode.AUTO),
            width=440,
        ),
        actions=[
            route_dialog_close_btn,
        ],
    )

    def open_rider_settings_dialog(_=None):
        safe_show_dialog(rider_dialog)

    def open_bike_settings_dialog(_=None):
        safe_show_dialog(bike_dialog)

    def open_route_picker_dialog(_=None):
        safe_show_dialog(route_dialog)

    # Backward-compatible references for tests
    card1 = rider_dialog
    card_gearing = bike_dialog

    section2_title = ft.Text(t("section.nutrition_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    section2_info_btn = ft.IconButton(
        icon=ft.Icons.INFO_OUTLINE,
        icon_size=16,
        icon_color=ft.Colors.GREY_400,
        tooltip=f"Info: {t('section.nutrition_title')}",
        on_click=lambda _: show_help_dialog(
            t("section.nutrition_help_title"),
            t("section.nutrition_help_text")
        ),
    )

    card2 = ft.Card(
        content=ft.Container(
            content=ft.Column([
                make_slider_header(
                    ft.Icons.RESTAURANT, "Kohlenhydrate (g/h)", carbs_val_text, ft.Colors.GREEN_400,
                    "Kohlenhydrate pro Stunde (g/h)",
                    "Die geplante Zufuhr an Kohlenhydraten pro Stunde. Schützt den körpereigenen Glykogenspeicher und verzögert den Hungerast. Für Marathons werden 80-100 g/h empfohlen; Werte über 90 g/h erfordern Dual-Source Fructose/Maltodextrin und Magen-Darm-Training.",
                    label_key="slider.carbs_label",
                    help_title_key="slider.carbs_help_title",
                    help_text_key="slider.carbs_help_text"
                ),
                carbs_slider,
                gi_badge,

                ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
                make_slider_header(
                    ft.Icons.SPEED, "Intensitätsfaktor (Target Factor)", target_f_val_text, ft.Colors.ORANGE_400,
                    "Intensitätsfaktor (Target Factor)",
                    "Der prozentuale Anteil deiner FTP, den du im flachen und leicht ansteigenden Gelände als Basis anstrebst (z. B. 0.82 = 82% FTP). Höhere Werte verringern die Fahrzeit, leeren aber die Energiespeicher deutlich rascher.",
                    label_key="slider.target_f_label",
                    help_title_key="slider.target_f_help_title",
                    help_text_key="slider.target_f_help_text"
                ),
                target_f_slider,
                pace_badge,
            ]),
            padding=16,
            border_radius=16,
        ),
        shape=ft.RoundedRectangleBorder(radius=16),
    )

    section2_header = make_collapsible_header(
        ft.Icons.ECO,
        ft.Colors.GREEN_400,
        ft.Colors.GREEN,
        section2_title,
        card2,
        extra_actions=[section2_info_btn],
        initially_expanded=True,
        section_key="nutrition",
    )

    section3_title = ft.Text(t("section.route_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    section3_info_btn = ft.IconButton(
        icon=ft.Icons.INFO_OUTLINE,
        icon_size=16,
        icon_color=ft.Colors.GREY_400,
        tooltip=f"Info: {t('section.route_title')}",
        on_click=lambda _: show_help_dialog(
            t("section.route_help_title"),
            t("section.route_help_text")
        ),
    )

    route_change_btn = ft.FilledTonalButton(
        t("route.change_button"),
        icon=ft.Icons.FOLDER_OPEN,
        on_click=lambda _: open_route_picker_dialog(),
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    route_card_pick_btn = ft.FilledButton(
        t("route.select_file"),
        icon=ft.Icons.UPLOAD_FILE,
        on_click=on_pick_gpx_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    route_card_paste_btn = ft.OutlinedButton(
        t("route.paste_code"),
        icon=ft.Icons.PASTE,
        on_click=open_paste_dialog,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )

    card3 = ft.Card(
        content=ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.MAP_OUTLINED, size=20, color=ft.Colors.LIGHT_BLUE_400),
                    ft.Column([
                        route_name_badge,
                        gpx_file_text,
                    ], spacing=2, expand=True),
                    route_change_btn,
                ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([
                    ft.Container(
                        content=ft.Row([
                            ft.Icon(ft.Icons.STRAIGHTEN, size=13, color=ft.Colors.AMBER_400),
                            route_dist_badge,
                        ], spacing=4, tight=True),
                        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.AMBER),
                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                        border_radius=8,
                    ),
                    ft.Container(
                        content=ft.Row([
                            ft.Icon(ft.Icons.LANDSCAPE, size=13, color=ft.Colors.LIGHT_BLUE_400),
                            route_ele_badge,
                        ], spacing=4, tight=True),
                        bgcolor=ft.Colors.with_opacity(0.12, ft.Colors.LIGHT_BLUE),
                        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
                        border_radius=8,
                    ),
                ], spacing=8, run_spacing=6, wrap=True),
                ft.Divider(height=6, color=ft.Colors.TRANSPARENT),
                ft.Row([
                    route_card_pick_btn,
                    route_card_paste_btn,
                ], wrap=True, spacing=8),
                ft.Divider(height=10, color=ft.Colors.TRANSPARENT) if available_gpx else ft.Container(),
                ft.Row([gpx_dropdown]) if available_gpx else ft.Container(),
            ], spacing=10),
            padding=16,
            border_radius=16,
        ),
        shape=ft.RoundedRectangleBorder(radius=16),
    )

    section3_header = make_collapsible_header(
        ft.Icons.ROUTE,
        ft.Colors.LIGHT_BLUE_400,
        ft.Colors.LIGHT_BLUE,
        section3_title,
        card3,
        extra_actions=[section3_info_btn],
        initially_expanded=False,
        section_key="route",
    )

    tab_setup_view = ft.Container(
        content=ft.Column([
            hero_dashboard,
            card_profiles_row,
            section2_header,
            card2,
            section3_header,
            card3,
        ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True),
        padding=16,
        expand=True
    )

    tab_setup_view.test_controls = {
        "ftp_slider": ftp_slider,
        "wprime_slider": wprime_slider,
        "rider_w_slider": rider_w_slider,
        "bike_w_slider": bike_w_slider,
        "carbs_slider": carbs_slider,
        "target_f_slider": target_f_slider,
        "lowest_gear_dropdown": lowest_gear_dropdown,
        "highest_gear_dropdown": highest_gear_dropdown,
        "min_cadence_slider": min_cadence_slider,
        "max_cadence_slider": max_cadence_slider,
        "rider_dialog": rider_dialog,
        "bike_dialog": bike_dialog,
        "route_dialog": route_dialog,
        "rider_chip": rider_chip,
        "bike_chip": bike_chip,
        "route_status_chip": route_status_chip,
    }

    # ----------------------------------------------------
    # TAB 2: ANALYSE & CHARTS & SPORTNAHRUNG
    # ----------------------------------------------------
    shopping_iso_text = ft.Text("-", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.CYAN_300)
    shopping_gels_text = ft.Text("-", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREEN_300)
    shopping_bars_text = ft.Text("-", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.AMBER_300)

    def update_shopping_list():
        if not state["calc"] or "total_hours" not in state["calc"]:
            return
        total_hours = max(0.5, float(state["calc"]["total_hours"]))
        carbs_h = float(state.get("carbs_per_hour", 90))
        iso_bottles = math.ceil(total_hours)
        remaining_carbs = max(0.0, (total_hours * carbs_h) - (iso_bottles * 35.0))
        standard_gels = math.ceil((remaining_carbs / 2.0) / 30.0)
        hydro_bars = math.ceil((remaining_carbs / 2.0) / 40.0)

        shopping_iso_text.value = t("shopping.iso", count=iso_bottles)
        shopping_gels_text.value = t("shopping.gels", count=standard_gels)
        shopping_bars_text.value = t("shopping.bars", count=hydro_bars)

    update_shopping_list()

    shopping_desc_text = ft.Text(t("tab2.shopping_subtitle"), size=12, color=ft.Colors.GREY_400)
    shopping_card = ft.Card(
        content=ft.Container(
            content=ft.Column([
                shopping_desc_text,
                ft.ResponsiveRow([
                    ft.Container(
                        content=shopping_iso_text,
                        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.CYAN),
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        border_radius=10,
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.20, ft.Colors.CYAN)),
                        col={"xs": 12, "sm": 4},
                    ),
                    ft.Container(
                        content=shopping_gels_text,
                        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.GREEN),
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        border_radius=10,
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.20, ft.Colors.GREEN)),
                        col={"xs": 12, "sm": 4},
                    ),
                    ft.Container(
                        content=shopping_bars_text,
                        bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.AMBER),
                        padding=ft.Padding.symmetric(horizontal=12, vertical=10),
                        border_radius=10,
                        border=ft.Border.all(1, ft.Colors.with_opacity(0.20, ft.Colors.AMBER)),
                        col={"xs": 12, "sm": 4},
                    ),
                ], spacing=8, run_spacing=8),
            ], spacing=8),
            padding=16,
            border_radius=16,
        ),
        shape=ft.RoundedRectangleBorder(radius=16),
    )

    map_section_title = ft.Text(t("tab2.map_preview"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    elevation_section_title = ft.Text(t("tab2.elevation_power"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    energy_section_title = ft.Text(t("tab2.energy_tanks"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    intervals_section_title = ft.Text(t("tab2.intervals_zones"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    shopping_section_title = ft.Text(t("tab2.shopping_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)

    # Fullscreen Chart & Map Viewer (automatically rotated 90° on mobile devices)
    fullscreen_state = {
        "chart_key": None,
        "base_src": "",
        "rotated": False,
        "viewer_w": 0.0,
        "viewer_h": 0.0,
        "zoom_scale": 1.0,
        "is_pinching": False,
        "selected_idx": None,
        "hover_dist_km": None,
        "hover_power_w": None,
    }
    fullscreen_dialog_icon = ft.Icon(ft.Icons.SHOW_CHART, color=ft.Colors.AMBER_400, size=20)
    fullscreen_dialog_title = ft.Text("", size=15, weight=ft.FontWeight.BOLD, expand=True, no_wrap=True, overflow=ft.TextOverflow.ELLIPSIS)
    fullscreen_img = ft.Image(src="", fit=ft.BoxFit.CONTAIN, expand=True)

    fullscreen_map_marker = ft.Container(
        width=18,
        height=18,
        border_radius=9,
        bgcolor="#F59E0B",
        border=ft.Border.all(3, "#FFFFFF"),
        visible=False,
        left=0,
        top=0,
        ignore_interactions=True,
    )
    fullscreen_tooltip_dot = ft.Container(width=10, height=10, border_radius=5, bgcolor="#F59E0B")
    fullscreen_tooltip_text = ft.Text("", size=12.5, weight=ft.FontWeight.BOLD, color="#FFFFFF", no_wrap=False)
    fullscreen_tooltip_pill = ft.Container(
        content=ft.Row(
            [fullscreen_tooltip_dot, fullscreen_tooltip_text],
            spacing=8,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.symmetric(horizontal=12, vertical=6),
        border_radius=10,
        bgcolor="#EB18181B",
        border=ft.Border.all(1.2, "#4B5563"),
    )
    # Fixed 520x520 transparent anchor container so the rotation center is always (left + 260, top + 260)
    # while the inner pill (fullscreen_tooltip_pill) has loose constraints up to 520px and never truncates text.
    TOOLTIP_ANCHOR_SIZE = 520.0
    TOOLTIP_ANCHOR_HALF = TOOLTIP_ANCHOR_SIZE * 0.5
    fullscreen_map_tooltip = ft.Container(
        content=fullscreen_tooltip_pill,
        width=TOOLTIP_ANCHOR_SIZE,
        height=TOOLTIP_ANCHOR_SIZE,
        alignment=ft.Alignment(0, 0),
        bgcolor=ft.Colors.TRANSPARENT,
        visible=False,
        left=0,
        top=0,
        ignore_interactions=True,
    )

    def get_fullscreen_viewer_box():
        box_w = float(fullscreen_state.get("viewer_w") or getattr(page, "width", None) or 390.0)
        box_h = float(fullscreen_state.get("viewer_h") or ((getattr(page, "height", None) or 844.0) - 56.0))
        return max(100.0, box_w), max(100.0, box_h)

    def get_active_fullscreen_meta():
        ck = fullscreen_state.get("chart_key")
        if ck == "map":
            return state.get("fullscreen_map_meta")
        elif ck == "elevation":
            return state.get("fullscreen_elevation_meta")
        elif ck == "energy":
            return state.get("fullscreen_energy_meta")
        return None

    def apply_fullscreen_point_by_index(idx: int, box_w: float, box_h: float):
        ck = fullscreen_state.get("chart_key")
        meta = get_active_fullscreen_meta()
        if not meta or len(meta["u"]) == 0:
            return
        idx = max(0, min(idx, len(meta["u"]) - 1))
        fullscreen_state["selected_idx"] = idx

        is_rot = bool(fullscreen_state.get("rotated", False))
        img_w = float(meta["unrot_h"] if is_rot else meta["unrot_w"])
        img_h = float(meta["unrot_w"] if is_rot else meta["unrot_h"])
        scale = min(box_w / max(1.0, img_w), box_h / max(1.0, img_h))
        drawn_w = img_w * scale
        drawn_h = img_h * scale
        offset_x = (box_w - drawn_w) / 2.0
        offset_y = (box_h - drawn_h) / 2.0

        u_pt = float(meta["u"][idx])
        v_pt = float(meta["v"][idx])
        if is_rot:
            u_disp = 1.0 - v_pt
            v_disp = u_pt
        else:
            u_disp = u_pt
            v_disp = v_pt

        px = offset_x + u_disp * drawn_w
        py = offset_y + v_disp * drawn_h

        dist_km = float(meta["dist_km"][idx])
        fullscreen_state["hover_dist_km"] = dist_km
        ftp_val = float(state.get("initial_ftp", 250))

        if ck == "map":
            power_w = int(round(float(meta["power_w"][idx])))
            fullscreen_state["hover_power_w"] = power_w
            z_color = power_to_zone_color(power_w, ftp_val)
            badge_text = f"{dist_km:.1f} km  •  {power_w} W"
            header_text = f"{t('tab2.map_preview')}  ({dist_km:.1f} km · {power_w} W)"
            half_span = 90.0
            pill_half_h = 18.0
            side_offset = 48.0
        elif ck == "elevation":
            power_w = int(round(float(meta["power_w"][idx])))
            elev_m = int(round(float(meta["elev_m"][idx])))
            fullscreen_state["hover_power_w"] = power_w
            z_color = power_to_zone_color(power_w, ftp_val)
            badge_text = f"{dist_km:.1f} km  •  {power_w} W  •  {elev_m} m"
            header_text = f"{t('tab2.elevation_power')}  ({dist_km:.1f} km · {power_w} W · {elev_m} m)"
            half_span = 140.0
            pill_half_h = 18.0
            side_offset = 48.0
        elif ck == "energy":
            w_pct = int(round(float(meta["w_prime_pct"][idx])))
            gly_pct = int(round(float(meta["glycogen_pct"][idx])))
            ftp_pct = int(round(float(meta["eff_ftp_pct"][idx])))
            fullscreen_state["hover_power_w"] = None
            z_color = "#EF4444" if w_pct < 35 else ("#F59E0B" if gly_pct < 30 else "#10B981")
            gly_lbl = "Glyk" if get_language() == "de" else "Glyc"
            badge_text = f"{dist_km:.1f} km  •  W': {w_pct}%\n{gly_lbl}: {gly_pct}%  •  FTP: {ftp_pct}%"
            header_text = f"{t('tab2.energy_tanks')}  ({dist_km:.1f} km · W' {w_pct}% · {gly_lbl} {gly_pct}% · FTP {ftp_pct}%)"
            half_span = 120.0
            pill_half_h = 28.0
            side_offset = 58.0
        else:
            return

        fullscreen_map_marker.bgcolor = z_color
        fullscreen_map_marker.left = round(px - 9.0, 1)
        fullscreen_map_marker.top = round(py - 9.0, 1)
        fullscreen_map_marker.visible = True

        fullscreen_tooltip_dot.bgcolor = z_color
        fullscreen_tooltip_text.value = badge_text

        chart_left = offset_x
        chart_right = offset_x + drawn_w
        chart_top = offset_y
        chart_bottom = offset_y + drawn_h

        if is_rot:
            fullscreen_map_tooltip.rotate = ft.Rotate(angle=math.pi / 2)
            mid_x = chart_left + drawn_w * 0.5
            if px > mid_x:
                target_cx = max(chart_left + pill_half_h + 8.0, px - side_offset)
            else:
                target_cx = min(chart_right - pill_half_h - 8.0, px + side_offset)

            min_cy = chart_top + half_span + 12.0
            max_cy = chart_bottom - half_span - 12.0
            if max_cy < min_cy:
                target_cy = (chart_top + chart_bottom) * 0.5
            else:
                target_cy = max(min_cy, min(max_cy, py))

            fullscreen_map_tooltip.left = round(target_cx - TOOLTIP_ANCHOR_HALF, 1)
            fullscreen_map_tooltip.top = round(target_cy - TOOLTIP_ANCHOR_HALF, 1)
        else:
            fullscreen_map_tooltip.rotate = ft.Rotate(angle=0)
            v_gap = pill_half_h + 22.0
            target_cy = py - v_gap if (py - chart_top) > (v_gap + pill_half_h + 8.0) else py + v_gap
            min_cx = chart_left + half_span + 10.0
            max_cx = chart_right - half_span - 10.0
            target_cx = (chart_left + chart_right) * 0.5 if max_cx < min_cx else max(min_cx, min(max_cx, px))
            min_cy = chart_top + pill_half_h + 8.0
            max_cy = max(min_cy, chart_bottom - pill_half_h - 8.0)
            target_cy = max(min_cy, min(max_cy, target_cy))
            fullscreen_map_tooltip.left = round(target_cx - TOOLTIP_ANCHOR_HALF, 1)
            fullscreen_map_tooltip.top = round(target_cy - TOOLTIP_ANCHOR_HALF, 1)
        fullscreen_map_tooltip.visible = True

        fullscreen_dialog_title.value = header_text
        page.update()

    def update_fullscreen_map_hover(local_x: float, local_y: float):
        ck = fullscreen_state.get("chart_key")
        meta = get_active_fullscreen_meta()
        if not meta or len(meta["u"]) == 0:
            return

        box_w, box_h = get_fullscreen_viewer_box()
        is_rot = bool(fullscreen_state.get("rotated", False))
        img_w = float(meta["unrot_h"] if is_rot else meta["unrot_w"])
        img_h = float(meta["unrot_w"] if is_rot else meta["unrot_h"])
        scale = min(box_w / max(1.0, img_w), box_h / max(1.0, img_h))
        drawn_w = img_w * scale
        drawn_h = img_h * scale
        offset_x = (box_w - drawn_w) / 2.0
        offset_y = (box_h - drawn_h) / 2.0

        u_arr = meta["u"]
        v_arr = meta["v"]
        if is_rot:
            rx = offset_x + (1.0 - v_arr) * drawn_w
            ry = offset_y + u_arr * drawn_h
        else:
            rx = offset_x + u_arr * drawn_w
            ry = offset_y + v_arr * drawn_h

        if ck == "map":
            dist_sq = (rx - local_x) ** 2 + (ry - local_y) ** 2
        else:
            # 1D X-axis charts (elevation & energy): snap purely along the chart's X-axis
            dist_sq = (ry - local_y) ** 2 if is_rot else (rx - local_x) ** 2
        best_idx = int(np.argmin(dist_sq))
        apply_fullscreen_point_by_index(best_idx, box_w, box_h)

    def extract_event_xy(e):
        pos = getattr(e, "local_position", None) or getattr(e, "local_focal_point", None)
        if pos is not None:
            if hasattr(pos, "x") and hasattr(pos, "y"):
                return float(pos.x), float(pos.y)
            if isinstance(pos, dict) and "x" in pos and "y" in pos:
                return float(pos["x"]), float(pos["y"])
        if hasattr(e, "local_x") and hasattr(e, "local_y"):
            return float(e.local_x), float(e.local_y)
        return None

    def on_fullscreen_map_pointer(e):
        if not fullscreen_state.get("chart_key"):
            return
        xy = extract_event_xy(e)
        if xy is not None:
            update_fullscreen_map_hover(xy[0], xy[1])

    def on_fullscreen_viewer_size_change(e):
        w = getattr(e, "width", None)
        h = getattr(e, "height", None)
        if w and h and w > 0 and h > 0:
            fullscreen_state["viewer_w"] = float(w)
            fullscreen_state["viewer_h"] = float(h)
            if fullscreen_state.get("selected_idx") is not None:
                apply_fullscreen_point_by_index(int(fullscreen_state["selected_idx"]), float(w), float(h))

    def on_viewer_interaction_start(e):
        p_count = getattr(e, "pointer_count", 1) or 1
        if p_count >= 2:
            fullscreen_state["is_pinching"] = True
        else:
            fullscreen_state["is_pinching"] = False
            if fullscreen_state.get("zoom_scale", 1.0) <= 1.05:
                xy = extract_event_xy(e)
                if xy is not None:
                    update_fullscreen_map_hover(xy[0], xy[1])

    def on_viewer_interaction_update(e):
        p_count = getattr(e, "pointer_count", 1) or 1
        sc = getattr(e, "scale", 1.0) or 1.0
        if p_count >= 2 or abs(sc - 1.0) > 0.02:
            fullscreen_state["is_pinching"] = True
            fullscreen_state["zoom_scale"] = max(1.0, min(6.0, float(sc)))
            return
        if not fullscreen_state.get("is_pinching", False) and fullscreen_state.get("zoom_scale", 1.0) <= 1.05:
            xy = extract_event_xy(e)
            if xy is not None:
                update_fullscreen_map_hover(xy[0], xy[1])

    def on_toggle_fullscreen_rotation(_=None):
        fullscreen_state["rotated"] = not fullscreen_state["rotated"]
        deg = 90 if fullscreen_state["rotated"] else 0
        fullscreen_img.src = rotate_base64_image(fullscreen_state["base_src"], deg)
        if fullscreen_state.get("selected_idx") is not None:
            box_w, box_h = get_fullscreen_viewer_box()
            apply_fullscreen_point_by_index(int(fullscreen_state["selected_idx"]), box_w, box_h)
        else:
            page.update()

    fullscreen_rotate_btn = ft.IconButton(
        icon=ft.Icons.SCREEN_ROTATION,
        icon_size=20,
        icon_color=ft.Colors.AMBER_400,
        tooltip=t("dialog.fullscreen_rotate"),
        on_click=on_toggle_fullscreen_rotation,
    )
    fullscreen_close_btn = ft.IconButton(
        icon=ft.Icons.CLOSE,
        icon_size=22,
        tooltip=t("dialog.fullscreen_close"),
        on_click=lambda _: page.pop_dialog(),
    )

    fullscreen_gesture_detector = ft.GestureDetector(
        content=ft.Stack(
            controls=[
                ft.Container(
                    content=fullscreen_img,
                    width=4000,
                    height=4000,
                    expand=True,
                    alignment=ft.Alignment(0, 0),
                ),
                fullscreen_map_marker,
                fullscreen_map_tooltip,
            ],
            clip_behavior=ft.ClipBehavior.NONE,
            expand=True,
        ),
        hover_interval=30,
        size_change_interval=50,
        on_size_change=on_fullscreen_viewer_size_change,
        on_hover=on_fullscreen_map_pointer,
        on_tap_down=on_fullscreen_map_pointer,
        on_tap_move=on_fullscreen_map_pointer,
        on_long_press_start=on_fullscreen_map_pointer,
        on_long_press_move_update=on_fullscreen_map_pointer,
        expand=True,
    )

    fullscreen_chart_dialog = ft.AlertDialog(
        modal=False,
        inset_padding=ft.Padding.all(0),
        title_padding=ft.Padding.symmetric(horizontal=14, vertical=6),
        content_padding=ft.Padding.all(0),
        actions_padding=ft.Padding.all(0),
        shape=ft.RoundedRectangleBorder(radius=0),
        title=ft.Row([
            fullscreen_dialog_icon,
            fullscreen_dialog_title,
            fullscreen_rotate_btn,
            fullscreen_close_btn,
        ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        content=ft.Container(
            content=ft.InteractiveViewer(
                content=fullscreen_gesture_detector,
                boundary_margin=ft.Margin.all(0),
                min_scale=1.0,
                max_scale=6.0,
                interaction_update_interval=40,
                on_interaction_start=on_viewer_interaction_start,
                on_interaction_update=on_viewer_interaction_update,
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
                expand=True,
            ),
            width=4000,
            height=4000,
            expand=True,
            padding=0,
        ),
    )

    def open_chart_fullscreen(chart_key: str):
        if chart_key == "map":
            base_b64 = render_route_map(fullscreen=True)
            if not base_b64:
                base_b64 = img_map.src
            title_str = t("tab2.map_preview")
            icon_name = ft.Icons.MAP
            icon_col = ft.Colors.LIGHT_BLUE_400
        elif chart_key == "elevation":
            base_b64 = render_elevation_chart(fullscreen=True)
            if not base_b64:
                base_b64 = img_elevation.src
            title_str = t("tab2.elevation_power")
            icon_name = ft.Icons.SHOW_CHART
            icon_col = ft.Colors.AMBER_400
        elif chart_key == "energy":
            base_b64 = render_energy_chart(fullscreen=True)
            if not base_b64:
                base_b64 = img_energy.src
            title_str = t("tab2.energy_tanks")
            icon_name = ft.Icons.BATTERY_CHARGING_FULL
            icon_col = ft.Colors.RED_400
        else:
            return

        should_rotate = is_mobile_device(page)
        fullscreen_state["chart_key"] = chart_key
        fullscreen_state["base_src"] = base_b64
        fullscreen_state["rotated"] = should_rotate
        fullscreen_state["zoom_scale"] = 1.0
        fullscreen_state["is_pinching"] = False
        fullscreen_state["selected_idx"] = None
        fullscreen_state["hover_dist_km"] = None
        fullscreen_state["hover_power_w"] = None
        fullscreen_map_marker.visible = False
        fullscreen_map_tooltip.visible = False

        fullscreen_dialog_icon.icon = icon_name
        fullscreen_dialog_icon.color = icon_col
        fullscreen_dialog_title.value = title_str
        fullscreen_img.src = rotate_base64_image(base_b64, 90 if should_rotate else 0)
        safe_show_dialog(fullscreen_chart_dialog)

    map_fullscreen_btn = ft.IconButton(
        icon=ft.Icons.FULLSCREEN,
        icon_size=18,
        icon_color=ft.Colors.GREY_400,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("map"),
    )
    elevation_fullscreen_btn = ft.IconButton(
        icon=ft.Icons.FULLSCREEN,
        icon_size=18,
        icon_color=ft.Colors.GREY_400,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("elevation"),
    )
    energy_fullscreen_btn = ft.IconButton(
        icon=ft.Icons.FULLSCREEN,
        icon_size=18,
        icon_color=ft.Colors.GREY_400,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("energy"),
    )

    map_card_container = ft.Container(
        content=img_map,
        padding=10,
        border_radius=16,
        ink=True,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("map"),
    )
    elevation_card_container = ft.Container(
        content=img_elevation,
        padding=10,
        border_radius=16,
        ink=True,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("elevation"),
    )
    energy_card_container = ft.Container(
        content=img_energy,
        padding=10,
        border_radius=16,
        ink=True,
        tooltip=t("tab2.fullscreen_tooltip"),
        on_click=lambda _: open_chart_fullscreen("energy"),
    )

    shopping_info_btn = ft.IconButton(
        icon=ft.Icons.INFO_OUTLINE,
        icon_size=16,
        icon_color=ft.Colors.GREY_400,
        tooltip=f"Info: {t('tab2.shopping_title')}",
        on_click=lambda _: show_help_dialog(
            t("tab2.shopping_title"),
            (
                "Berechnet deinen exakten Verpflegungsbedarf auf Basis der prognostizierten Fahrzeit und deiner eingestellten Kohlenhydrate pro Stunde:\n\n"
                "• Iso-Getränkepulver: 1 Flasche pro Rennstunde (ca. 35g KH).\n"
                "• Feste / halbfeste Nahrung: Der restliche Kohlenhydratbedarf wird zu 50% über schnelle Gels (30g KH) und zu 50% über Riegel/Hydro-Gels (40g KH) aufgeteilt."
            ) if get_language() == "de" else (
                "Calculates your exact race fueling demand based on predicted duration and configured hourly carbohydrate intake:\n\n"
                "• Electrolyte drink mix: 1 bottle per race hour (~35g carbs).\n"
                "• Solid / semi-solid fuel: Remaining carbs split 50% into fast energy gels (30g) and 50% into energy bars/hydro-gels (40g)."
            )
        ),
    )

    map_card = ft.Card(content=map_card_container, shape=ft.RoundedRectangleBorder(radius=16))
    elevation_card = ft.Card(content=elevation_card_container, shape=ft.RoundedRectangleBorder(radius=16))
    energy_card = ft.Card(content=energy_card_container, shape=ft.RoundedRectangleBorder(radius=16))
    intervals_card = ft.Card(content=ft.Container(content=intervals_column, padding=12), shape=ft.RoundedRectangleBorder(radius=16))

    map_section_header = make_collapsible_header(
        ft.Icons.MAP,
        ft.Colors.LIGHT_BLUE_400,
        ft.Colors.LIGHT_BLUE,
        map_section_title,
        map_card,
        extra_actions=[map_fullscreen_btn],
        initially_expanded=True,
        section_key="map",
    )
    elevation_section_header = make_collapsible_header(
        ft.Icons.SHOW_CHART,
        ft.Colors.AMBER_400,
        ft.Colors.AMBER,
        elevation_section_title,
        elevation_card,
        extra_actions=[elevation_fullscreen_btn],
        initially_expanded=True,
        section_key="elevation",
    )
    energy_section_header = make_collapsible_header(
        ft.Icons.BATTERY_CHARGING_FULL,
        ft.Colors.RED_400,
        ft.Colors.RED,
        energy_section_title,
        energy_card,
        extra_actions=[energy_fullscreen_btn],
        initially_expanded=True,
        section_key="energy",
    )
    intervals_section_header = make_collapsible_header(
        ft.Icons.FORMAT_LIST_BULLETED,
        ft.Colors.PURPLE_400,
        ft.Colors.PURPLE,
        intervals_section_title,
        intervals_card,
        initially_expanded=False,
        section_key="intervals",
    )
    shopping_section_header = make_collapsible_header(
        ft.Icons.SHOPPING_BAG,
        ft.Colors.GREEN_400,
        ft.Colors.GREEN,
        shopping_section_title,
        shopping_card,
        extra_actions=[shopping_info_btn],
        initially_expanded=False,
        section_key="shopping",
    )

    tab_analysis_view = ft.Container(
        content=ft.Column([
            build_kpi_overview_section(kpi_controls_t2),
            map_section_header,
            map_card,
            elevation_section_header,
            elevation_card,
            energy_section_header,
            energy_card,
            intervals_section_header,
            intervals_card,
            shopping_section_header,
            shopping_card,
        ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True),
        padding=16,
        expand=True
    )

    sections_by_key = {cs["key"]: cs for cs in collapsible_sections}
    tab_setup_view.test_controls["collapsible_sections"] = sections_by_key

    tab_analysis_view.test_controls = {
        "map_card_container": map_card_container,
        "elevation_card_container": elevation_card_container,
        "energy_card_container": energy_card_container,
        "map_fullscreen_btn": map_fullscreen_btn,
        "elevation_fullscreen_btn": elevation_fullscreen_btn,
        "energy_fullscreen_btn": energy_fullscreen_btn,
        "fullscreen_chart_dialog": fullscreen_chart_dialog,
        "fullscreen_img": fullscreen_img,
        "fullscreen_rotate_btn": fullscreen_rotate_btn,
        "fullscreen_close_btn": fullscreen_close_btn,
        "fullscreen_gesture_detector": fullscreen_gesture_detector,
        "fullscreen_map_marker": fullscreen_map_marker,
        "fullscreen_map_tooltip": fullscreen_map_tooltip,
        "fullscreen_tooltip_text": fullscreen_tooltip_text,
        "fullscreen_state": fullscreen_state,
        "collapsible_sections": sections_by_key,
    }

    # ----------------------------------------------------
    # TAB 3: KAROO-SYNC & EXPORTE
    # ----------------------------------------------------
    log_box = ft.TextField(
        multiline=True,
        read_only=True,
        min_lines=6,
        max_lines=10,
        text_size=12,
        value="[System bereit für Übertragungen]",
    )

    def log_message(msg):
        state["logs"].append(msg)
        log_box.value = "\n".join(state["logs"][-20:])
        page.update()

    # ----------------------------------------------------
    # HAMMERHEAD CLOUD SYNC & BROWSER LOGIN
    # ----------------------------------------------------
    hh_client = HammerheadClient(
        token=state.get("hh_token") or None,
        user_id=state.get("hh_user_id") or None,
        refresh_token=state.get("hh_refresh_token") or None,
    )
    if hh_client.user_id and not state.get("hh_user_id"):
        state["hh_user_id"] = hh_client.user_id

    auth_session_holder = {"session": None}

    hh_status_text = ft.Text("", size=12, weight=ft.FontWeight.W_600, expand=True)
    hh_status_icon = ft.Icon(ft.Icons.CLOUD_OFF, size=16, color=ft.Colors.GREY_400)
    hh_logout_btn = ft.OutlinedButton(
        "Abmelden",
        icon=ft.Icons.LOGOUT,
        visible=False,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )

    def refresh_hh_auth_ui():
        if hh_client.is_authenticated:
            ident = state.get("hh_email") or f"User-ID: {hh_client.user_id}"
            hh_status_text.value = f"Verbunden mit Hammerhead Cloud ({ident})"
            hh_status_text.color = ft.Colors.GREEN_300
            hh_status_icon.icon = ft.Icons.CLOUD_DONE
            hh_status_icon.color = ft.Colors.GREEN_400
            hh_logout_btn.visible = True
        else:
            hh_status_text.value = "Nicht bei Hammerhead Cloud angemeldet"
            hh_status_text.color = ft.Colors.GREY_400
            hh_status_icon.icon = ft.Icons.CLOUD_OFF
            hh_status_icon.color = ft.Colors.GREY_400
            hh_logout_btn.visible = False

    refresh_hh_auth_ui()

    def on_hh_auto_sync_change(e):
        state["hh_auto_sync"] = bool(e.control.value)
        save_settings(state)

    hh_auto_sync_switch = ft.Switch(
        label="Route (.gpx) nach erfolgreichem Karoo-Transfer automatisch an Hammerhead senden",
        value=bool(state.get("hh_auto_sync", True)),
        active_color=ft.Colors.AMBER_400,
        on_change=on_hh_auto_sync_change,
    )

    async def on_hh_browser_login_click(_):
        import webbrowser

        old_sess = auth_session_holder.get("session")
        if old_sess:
            old_sess.stop()

        loop = asyncio.get_running_loop()

        def on_auth_completed(token: str, user_id: str, identifier: str, refresh_token: str = None):
            def apply_on_main_thread():
                hh_client.set_token(token, user_id, refresh_token=refresh_token)
                state["hh_token"] = token
                state["hh_refresh_token"] = refresh_token or ""
                state["hh_user_id"] = user_id
                state["hh_email"] = identifier
                save_settings(state)
                refresh_hh_auth_ui()
                log_message(f"[{time.strftime('%H:%M:%S')}] ✅ Hammerhead Browser-Login erfolgreich ({identifier}, User-ID: {user_id}).")
                show_snack(f"☁️ Mit Hammerhead Cloud verbunden ({identifier})!", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CLOUD_DONE)
                page.update()

            loop.call_soon_threadsafe(apply_on_main_thread)

        sess = BrowserAuthSession(
            on_success=on_auth_completed,
            clear_session=bool(state.get("hh_clear_webview_session", False)),
        )
        state["hh_clear_webview_session"] = False
        auth_session_holder["session"] = sess
        login_url = sess.start()

        log_message(f"[{time.strftime('%H:%M:%S')}] 🌐 Öffne offizielles Hammerhead / SRAM Anmeldefenster (https://dashboard.hammerhead.io)...")
        launched_native = await asyncio.to_thread(sess.launch_native_hammerhead_browser)
        if not launched_native:
            opened = False
            try:
                await page.launch_url(login_url)
                opened = True
            except Exception:
                pass
            if not opened:
                try:
                    webbrowser.open(login_url)
                except Exception:
                    pass
        show_snack("🌐 Hammerhead / SRAM Anmeldefenster geöffnet.", bgcolor=ft.Colors.BLUE_700, icon=ft.Icons.OPEN_IN_BROWSER)

    def on_hh_logout_click(_):
        old_sess = auth_session_holder.get("session")
        if old_sess:
            old_sess.stop()
            auth_session_holder["session"] = None
        hh_client.clear_auth()
        state["hh_token"] = ""
        state["hh_refresh_token"] = ""
        state["hh_user_id"] = ""
        state["hh_email"] = ""
        state["hh_clear_webview_session"] = True
        save_settings(state)
        refresh_hh_auth_ui()
        log_message(f"[{time.strftime('%H:%M:%S')}] 🔒 Hammerhead Cloud-Verbindung getrennt.")
        show_snack("Von Hammerhead Cloud abgemeldet.", bgcolor=ft.Colors.BLUE_GREY_800, icon=ft.Icons.LOGOUT)
        page.update()

    hh_logout_btn.on_click = on_hh_logout_click

    async def do_push_gpx_to_hammerhead(json_str: str = None) -> bool:
        if not state["calc"]:
            show_snack("Keine Berechnungsdaten vorhanden.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
            return False
        if not hh_client.is_authenticated:
            log_message(f"[{time.strftime('%H:%M:%S')}] ⚠️ Hammerhead GPX-Upload nicht möglich: Bitte zuerst über das Browserfenster anmelden.")
            show_snack("Bitte zuerst bei Hammerhead im Browser anmelden.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.LOGIN)
            return False

        try:
            raw_json = json_str or get_karoo_json()
            data = json.loads(raw_json)
            meta = data.get("meta") or {}
            track = data.get("track") or []
            route_name = meta.get("route_name") or state["base_filename"]
            gpx_str = generate_gpx_from_pacing_track(meta, track)

            log_message(f"[{time.strftime('%H:%M:%S')}] ☁️ Sende Routendatei '{route_name}.gpx' an Hammerhead Cloud...")
            await asyncio.to_thread(hh_client.upload_gpx, gpx_str, route_name)
            if hh_client.token and hh_client.token != state.get("hh_token"):
                state["hh_token"] = hh_client.token
                state["hh_refresh_token"] = hh_client.refresh_token or ""
                save_settings(state)
            log_message(f"[{time.strftime('%H:%M:%S')}] ✅ Hammerhead Cloud: Route '{route_name}.gpx' erfolgreich übertragen!")
            show_snack(f"☁️ Route '{route_name}.gpx' an Hammerhead übertragen!", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CLOUD_DONE)
            return True
        except Exception as e:
            log_message(f"[{time.strftime('%H:%M:%S')}] ❌ Hammerhead Cloud Upload-Fehler: {e}")
            show_snack(f"❌ Hammerhead GPX-Upload fehlgeschlagen: {e}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.CLOUD_OFF)
            return False

    async def on_hh_manual_upload_click(_):
        await do_push_gpx_to_hammerhead()

    async def do_push_to_karoo(url):
        if not state["calc"]:
            show_snack("Keine Berechnungsdaten vorhanden.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
            return
        filename = f"{state['base_filename']}_power_track.json"
        json_str = get_karoo_json()
        
        log_message(f"🚀 Starte Karoo-Upload an: {url}")
        loop = asyncio.get_running_loop()

        def safe_log(msg):
            loop.call_soon_threadsafe(log_message, msg)

        success, msg, logs = await asyncio.to_thread(push_to_karoo_http, url, json_str, filename, safe_log)
            
        if success:
            show_snack(f"🎉 Erfolgreich auf Karoo übertragen ({filename})!", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.CHECK_CIRCLE)
            if state.get("hh_auto_sync", True):
                if hh_client.is_authenticated:
                    log_message(f"[{time.strftime('%H:%M:%S')}] 🔄 Karoo-Transfer abgeschlossen — übermittle GPX-Route an Hammerhead...")
                    await do_push_gpx_to_hammerhead(json_str)
                else:
                    log_message(f"[{time.strftime('%H:%M:%S')}] ℹ️ Hinweis: Automatischer Hammerhead-Routenupload ist aktiv, aber noch kein Konto angemeldet.")
        else:
            show_snack(f"❌ Übertragung fehlgeschlagen: {msg}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)

    # Transfer Inputs with continuous live state sync for Safari / Mobile
    def on_karoo_ip_change(e):
        state["karoo_ip"] = e.control.value.strip()
        save_settings(state)

    def on_karoo_token_change(e):
        state["karoo_token"] = e.control.value.strip().upper()
        save_settings(state)

    def on_karoo_url_change(e):
        state["karoo_url"] = e.control.value.strip()

    karoo_ip_input = ft.TextField(
        label="Karoo IP-Adresse", 
        hint_text="192.168.1.45", 
        prefix_icon=ft.Icons.ROUTER, 
        value=state.get("karoo_ip", ""),
        on_change=on_karoo_ip_change
    )
    karoo_token_input = ft.TextField(
        label="6-stelliger Code", 
        hint_text="PRDUTX", 
        prefix_icon=ft.Icons.PIN, 
        max_length=10, 
        value=state.get("karoo_token", ""),
        on_change=on_karoo_token_change
    )
    url_input = ft.TextField(
        label="Vollständige Karoo-URL", 
        hint_text="http://192.168.1.45:8080/upload?token=PRDUTX", 
        prefix_icon=ft.Icons.LINK, 
        expand=True,
        value=state.get("karoo_url", ""),
        on_change=on_karoo_url_change
    )

    async def on_send_code_click(_):
        ip = (karoo_ip_input.value or state.get("karoo_ip") or "").strip()
        token = (karoo_token_input.value or state.get("karoo_token") or "").strip().upper()
        if ip and token:
            state["karoo_ip"] = ip
            state["karoo_token"] = token
            save_settings(state)
            clean_ip = ip.replace("http://", "").replace("https://", "").split(":")[0].rstrip("/")
            full_url = f"http://{clean_ip}:8080/upload?token={token}"
            await do_push_to_karoo(full_url)
        else:
            show_snack("Bitte IP und 6-stelligen Code eingeben.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
            log_message("⚠️ Bitte IP und 6-stelligen Code eingeben.")

    async def on_send_url_click(_):
        url = (url_input.value or state.get("karoo_url") or "").strip()
        if url:
            await do_push_to_karoo(url)
        else:
            show_snack("Bitte eine Karoo-URL eingeben.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
            log_message("⚠️ Bitte eine Karoo-URL eingeben.")

    async def on_adb_push_click(_):
        if not state["calc"]:
            return
        filename = f"{state['base_filename']}_power_track.json"
        json_str = get_karoo_json()
        log_message("🔌 Starte lokalen ADB Push via USB...")
        success, msg = push_to_karoo_adb(json_str, filename)
        if success:
            log_message(f"✅ ADB Erfolg: {msg}")
            show_snack(f"✅ Per ADB nach /sdcard/PowerTracks/{filename} übertragen!", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.USB)
            if state.get("hh_auto_sync", True) and hh_client.is_authenticated:
                log_message(f"[{time.strftime('%H:%M:%S')}] 🔄 ADB-Transfer abgeschlossen — übermittle GPX-Route an Hammerhead...")
                await do_push_gpx_to_hammerhead(json_str)
        else:
            log_message(f"❌ ADB Fehler: {msg}")
            show_snack(f"❌ ADB Fehler: {msg}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)

    async def save_file_locally(content_str_or_bytes, default_name):
        try:
            raw_bytes = content_str_or_bytes.encode("utf-8") if isinstance(content_str_or_bytes, str) else content_str_or_bytes
            if getattr(page, "web", False):
                await file_picker.save_file(
                    dialog_title="Datei speichern",
                    file_name=default_name,
                    src_bytes=raw_bytes
                )
            else:
                with open(default_name, "wb" if isinstance(content_str_or_bytes, (bytes, bytearray)) else "w", encoding=None if isinstance(content_str_or_bytes, (bytes, bytearray)) else "utf-8") as f:
                    f.write(content_str_or_bytes)
                show_snack(f"💾 Datei lokal gespeichert: {default_name}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.SAVE)
        except Exception as e:
            show_snack(f"Fehler beim Speichern: {e}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)

    async def on_export_json_click(_):
        if state["calc"]:
            await save_file_locally(get_karoo_json(), f"{state['base_filename']}_power_track.json")

    async def on_export_zwift_click(_):
        if state["calc"]:
            fname = f"{state['base_filename']}_workout.zwo"
            state["calc"]["optimizer"].export_to_zwift(state["calc"]["df_intervals"], fname)
            if getattr(page, "web", False) and os.path.exists(fname):
                with open(fname, "rb") as f:
                    await save_file_locally(f.read(), fname)
            else:
                show_snack(f"💾 Zwift-Workout gespeichert: {fname}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.DIRECTIONS_BIKE)

    async def on_export_garmin_click(_):
        if state["calc"]:
            fname = f"{state['base_filename']}_workout.fit"
            state["calc"]["optimizer"].export_to_garmin_fit(state["calc"]["df_intervals"], fname)
            if getattr(page, "web", False) and os.path.exists(fname):
                with open(fname, "rb") as f:
                    await save_file_locally(f.read(), fname)
            else:
                show_snack(f"💾 Garmin-Workout gespeichert: {fname}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.WATCH)

    # ----------------------------------------------------
    # QR CAMERA SCANNER & IMAGE PICKER
    # ----------------------------------------------------
    cam_scanner_state = {"running": False, "cap": None}

    camera_image = ft.Image(
        src=b"",
        fit=ft.BoxFit.CONTAIN,
        width=440,
        height=330,
        border_radius=8,
    )

    scanner_status = ft.Text(
        "📷 Initialisiere Kamera...",
        size=13,
        color=ft.Colors.BLUE_200,
        text_align=ft.TextAlign.CENTER,
    )

    scanner_progress = ft.ProgressBar(color=ft.Colors.BLUE_400, visible=True)

    def close_qr_camera_scanner(_=None):
        cam_scanner_state["running"] = False
        cap = cam_scanner_state.get("cap")
        if cap:
            try:
                cap.release()
            except Exception:
                pass
        cam_scanner_state["cap"] = None
        page.pop_dialog()

    async def on_fallback_pick_image(_=None):
        close_qr_camera_scanner()
        await on_pick_qr_image_file()

    async def on_retry_camera_click(_=None):
        scanner_status.value = "📷 Kamera wird neu gestartet..."
        scanner_status.color = ft.Colors.BLUE_200
        scanner_progress.visible = True
        camera_error_box.visible = False
        camera_image.visible = True
        page.update()
        if hasattr(page, "run_task"):
            page.run_task(camera_scanner_loop)
        else:
            asyncio.create_task(camera_scanner_loop())

    camera_error_box = ft.Container(
        content=ft.Column([
            ft.Icon(ft.Icons.VIDEOCAM_OFF_OUTLINED, color=ft.Colors.AMBER_400, size=48),
            ft.Text(
                "Kamera nicht verfügbar oder Zugriff blockiert",
                size=14,
                weight=ft.FontWeight.BOLD,
                color=ft.Colors.AMBER_300,
                text_align=ft.TextAlign.CENTER,
            ),
            ft.Text(
                "Unter macOS: Bitte erlaube den Kamerazugriff in:\n„Systemeinstellungen > Datenschutz & Sicherheit > Kamera“.\n\nAlternativ kannst du ein QR-Code Foto laden.",
                size=12,
                color=ft.Colors.GREY_300,
                text_align=ft.TextAlign.CENTER,
            ),
            ft.Row([
                ft.FilledButton("🔄 Erneut versuchen", icon=ft.Icons.REFRESH, on_click=on_retry_camera_click),
                ft.OutlinedButton("📁 Bilddatei wählen", icon=ft.Icons.IMAGE, on_click=on_fallback_pick_image),
            ], alignment=ft.MainAxisAlignment.CENTER, spacing=10),
        ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=8),
        visible=False,
        padding=16,
        alignment=ft.Alignment(0, 0),
    )

    camera_viewport = ft.Container(
        content=ft.Stack([
            camera_image,
            camera_error_box,
        ], alignment=ft.Alignment(0, 0)),
        width=440,
        height=330,
        bgcolor=ft.Colors.BLACK,
        border_radius=10,
        border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
        alignment=ft.Alignment(0, 0),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )

    qr_camera_dialog = ft.AlertDialog(
        inset_padding=ft.Padding.symmetric(horizontal=16, vertical=24),
        title=ft.Row([
            ft.Icon(ft.Icons.QR_CODE_SCANNER, color=ft.Colors.BLUE_400, size=24),
            ft.Text("Karoo QR-Code scannen", size=18, weight=ft.FontWeight.BOLD, expand=True),
        ], spacing=10),
        content=ft.Container(
            content=ft.Column([
                scanner_status,
                scanner_progress,
                camera_viewport,
            ], spacing=10, tight=True, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            width=460,
        ),
        actions=[
            ft.TextButton("Abbrechen", icon=ft.Icons.CLOSE, on_click=close_qr_camera_scanner),
            ft.OutlinedButton("📁 Bilddatei wählen", icon=ft.Icons.IMAGE, on_click=on_fallback_pick_image),
        ],
        on_dismiss=close_qr_camera_scanner,
    )

    async def camera_scanner_loop():
        loop = asyncio.get_running_loop()
        cap = None
        try:
            if cv2:
                cap = await loop.run_in_executor(None, cv2.VideoCapture, 0)
        except Exception:
            cap = None

        if cap is None or not cap.isOpened():
            scanner_status.value = "⚠️ Kamera konnte nicht geöffnet werden oder Zugriff blockiert."
            scanner_status.color = ft.Colors.AMBER_400
            scanner_progress.visible = False
            camera_image.visible = False
            camera_error_box.visible = True
            page.update()
            if cap:
                try:
                    await loop.run_in_executor(None, cap.release)
                except Exception:
                    pass
            return

        cam_scanner_state["cap"] = cap
        scanner_status.value = "🎯 Richte die Kamera auf den QR-Code auf dem Karoo-Display..."
        scanner_status.color = ft.Colors.GREY_300
        scanner_progress.visible = False
        camera_image.visible = True
        camera_error_box.visible = False
        page.update()

        detected_url = None

        try:
            while cam_scanner_state["running"]:
                ret, frame = await loop.run_in_executor(None, cap.read)
                if not ret or frame is None:
                    await asyncio.sleep(0.04)
                    continue

                barcode_text = None
                barcode_points = None
                if zxingcpp:
                    try:
                        barcode = zxingcpp.read_barcode(frame)
                        if barcode and barcode.text:
                            barcode_text = barcode.text.strip()
                            if hasattr(barcode, "position") and barcode.position and np is not None:
                                barcode_points = np.array([
                                    [barcode.position.top_left.x, barcode.position.top_left.y],
                                    [barcode.position.top_right.x, barcode.position.top_right.y],
                                    [barcode.position.bottom_right.x, barcode.position.bottom_right.y],
                                    [barcode.position.bottom_left.x, barcode.position.bottom_left.y],
                                ], np.int32).reshape((-1, 1, 2))
                    except Exception:
                        pass

                if not barcode_text and cv2:
                    try:
                        detector = cv2.QRCodeDetector()
                        data, points, _ = detector.detectAndDecode(frame)
                        if data:
                            barcode_text = data.strip()
                            if points is not None and len(points) > 0 and np is not None:
                                barcode_points = points.astype(np.int32).reshape((-1, 1, 2))
                    except Exception:
                        pass

                if barcode_text:
                    txt = barcode_text
                    if "http" in txt or "token=" in txt or (len(txt) == 6 and txt.isalnum()):
                        detected_url = txt
                        try:
                            if barcode_points is not None and cv2:
                                cv2.polylines(frame, [barcode_points], True, (0, 255, 0), 4)
                        except Exception:
                            pass

                        _, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                        camera_image.src = buf.tobytes()
                        scanner_status.value = "✅ QR-Code erkannt! Übertrage an Karoo..."
                        scanner_status.color = ft.Colors.GREEN_400
                        page.update()
                        break

                _, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 55])
                camera_image.src = buf.tobytes()
                camera_image.update()
                await asyncio.sleep(0.04)
        except Exception as ex:
            log_message(f"Kamera-Scan Fehler: {ex}")
        finally:
            if cap:
                try:
                    await loop.run_in_executor(None, cap.release)
                except Exception:
                    pass
            cam_scanner_state["cap"] = None

        if detected_url and cam_scanner_state["running"]:
            cam_scanner_state["running"] = False
            await asyncio.sleep(0.35)
            page.pop_dialog()
            page.update()

            log_message(f"🎯 Karoo QR-Code erkannt: {detected_url}")
            url_input.value = detected_url
            state["karoo_url"] = detected_url

            if "token=" in detected_url and "://" in detected_url:
                try:
                    karoo_ip_input.value = detected_url.split("://")[1].split(":")[0]
                    karoo_token_input.value = detected_url.split("token=")[1].split("&")[0]
                except Exception:
                    pass
            elif len(detected_url) == 6 and detected_url.isalnum():
                karoo_token_input.value = detected_url

            show_snack(f"🎯 QR-Code erkannt: {detected_url}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.QR_CODE)
            page.update()
            await do_push_to_karoo(detected_url)

    async def open_qr_camera_scanner(_=None):
        if not cv2:
            show_snack("Kamera-Bibliothek (OpenCV) nicht verfügbar. Nutze Bildauswahl.", bgcolor=ft.Colors.AMBER_800, icon=ft.Icons.INFO_OUTLINE)
            await on_pick_qr_image_file()
            return

        cam_scanner_state["running"] = True
        scanner_status.value = "📷 Initialisiere Kamera..."
        scanner_status.color = ft.Colors.BLUE_200
        scanner_progress.visible = True
        camera_image.visible = True
        camera_error_box.visible = False

        safe_show_dialog(qr_camera_dialog)
        page.update()

        if hasattr(page, "run_task"):
            page.run_task(camera_scanner_loop)
        else:
            asyncio.create_task(camera_scanner_loop())

    async def on_pick_qr_image_file(_=None):
        try:
            files = await file_picker.pick_files(
                dialog_title="QR-Code Foto oder Bild auswählen",
                file_type=ft.FilePickerFileType.IMAGE,
                with_data=True,
                cancel_upload_on_window_blur=False,
            )
            if files and len(files) > 0:
                qr_file = files[0]
                fname = qr_file.name or (os.path.basename(qr_file.path) if qr_file.path else "qr_code.png")
                log_message(f"📷 QR-Code Bild geladen: {fname}")
                data_src = qr_file.bytes if qr_file.bytes else qr_file.path
                decoded = decode_qr_image(data_src)
                if decoded:
                    log_message(f"🎯 QR-Code erfolgreich erkannt: {decoded}")
                    url_input.value = decoded
                    state["karoo_url"] = decoded
                    if "token=" in decoded and "://" in decoded:
                        try:
                            karoo_ip_input.value = decoded.split("://")[1].split(":")[0]
                            karoo_token_input.value = decoded.split("token=")[1].split("&")[0]
                        except Exception:
                            pass
                    elif len(decoded) == 6 and decoded.isalnum():
                        karoo_token_input.value = decoded
                    show_snack(f"🎯 QR-Code erkannt: {decoded}", bgcolor=ft.Colors.GREEN_700, icon=ft.Icons.QR_CODE)
                    page.update()
                    await do_push_to_karoo(decoded)
                else:
                    log_message("⚠️ Kein QR-Code im Bild erkannt.")
                    show_snack("Kein QR-Code erkannt. Bitte Bild prüfen oder Code manuell eingeben.", bgcolor=ft.Colors.AMBER_700, icon=ft.Icons.WARNING_AMBER)
        except Exception as ex:
            show_snack(f"Fehler beim QR-Bild-Dialog: {ex}", bgcolor=ft.Colors.RED_700, icon=ft.Icons.ERROR_OUTLINE)

    sync_scan_title = ft.Text(t("sync.quick_scan"), size=14, weight=ft.FontWeight.BOLD, expand=True)
    sync_scan_desc = ft.Text(t("sync.quick_scan_desc"), size=12, color=ft.Colors.GREY_400)
    sync_scan_camera_btn = ft.FilledButton(
        t("sync.scan_camera_btn"),
        icon=ft.Icons.CAMERA_ALT,
        on_click=open_qr_camera_scanner,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    sync_pick_image_btn = ft.OutlinedButton(
        t("sync.pick_image_btn"),
        icon=ft.Icons.IMAGE,
        on_click=on_pick_qr_image_file,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    manual_entry_title = ft.Text(t("sync.manual_entry"), size=14, weight=ft.FontWeight.BOLD, expand=True)
    send_code_btn = ft.FilledTonalButton(t("sync.send_code_btn"), icon=ft.Icons.SEND, on_click=on_send_code_click, style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)))
    send_url_btn = ft.OutlinedButton(t("sync.send_url_btn"), icon=ft.Icons.WIFI_TETHERING, on_click=on_send_url_click, style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)))
    cloud_sync_title = ft.Text(t("sync.cloud_sync"), size=14, weight=ft.FontWeight.BOLD, expand=True)
    hh_browser_login_btn = ft.FilledTonalButton(
        t("sync.browser_login_btn"),
        icon=ft.Icons.OPEN_IN_BROWSER,
        on_click=on_hh_browser_login_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    hh_manual_upload_btn = ft.OutlinedButton(
        t("sync.manual_upload_btn"),
        icon=ft.Icons.CLOUD_UPLOAD_OUTLINED,
        on_click=on_hh_manual_upload_click,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10)),
    )
    exports_section_title = ft.Text(t("sync.exports_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    protocol_section_title = ft.Text(t("sync.protocol_title"), size=15, weight=ft.FontWeight.BOLD, expand=True)
    adb_push_btn = ft.OutlinedButton(t("sync.adb_push_btn"), icon=ft.Icons.USB, on_click=on_adb_push_click)

    tab_sync_view = ft.Container(
        content=ft.Column([
            build_kpi_overview_section(kpi_controls_t3),
            ft.Divider(height=10, color=ft.Colors.TRANSPARENT),
            ft.Row([
                ft.Container(
                    content=ft.Icon(ft.Icons.SEND_TO_MOBILE, size=16, color=ft.Colors.AMBER_400),
                    bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.AMBER),
                    border_radius=8,
                    padding=6,
                ),
                ft.Text("Hammerhead Karoo Live-Sync", size=15, weight=ft.FontWeight.BOLD, expand=True),
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),

            # Hero Card: QR-Code Live Scanner (Fastest mobile method)
            ft.Card(
                content=ft.Container(
                    content=ft.Column([
                        ft.Row([
                            ft.Icon(ft.Icons.QR_CODE_SCANNER, size=20, color=ft.Colors.AMBER_400),
                            sync_scan_title,
                        ], spacing=8),
                        sync_scan_desc,
                        ft.Row([
                            sync_scan_camera_btn,
                            sync_pick_image_btn,
                        ], spacing=10, wrap=True),
                    ], spacing=12),
                    padding=16,
                    border_radius=16,
                ),
                shape=ft.RoundedRectangleBorder(radius=16),
            ),

            # Secondary Card: Manual IP & Token Entry
            ft.Card(
                content=ft.Container(
                    content=ft.Column([
                        ft.Row([
                            ft.Icon(ft.Icons.KEYBOARD, size=18, color=ft.Colors.BLUE_400),
                            manual_entry_title,
                        ], spacing=8),
                        ft.ResponsiveRow([
                            ft.Column([karoo_ip_input], col={"xs": 12, "sm": 7}),
                            ft.Column([karoo_token_input], col={"xs": 12, "sm": 5}),
                        ], spacing=8, run_spacing=8),
                        send_code_btn,
                        ft.Divider(height=6, color=ft.Colors.TRANSPARENT),
                        ft.Row([url_input]),
                        send_url_btn,
                    ], spacing=10),
                    padding=16,
                    border_radius=16,
                ),
                shape=ft.RoundedRectangleBorder(radius=16),
            ),

            # Hammerhead Cloud Route-Sync Card
            ft.Card(
                content=ft.Container(
                    content=ft.Column([
                        ft.Row([
                            ft.Icon(ft.Icons.CLOUD_UPLOAD, size=18, color=ft.Colors.AMBER_400),
                            cloud_sync_title,
                        ], spacing=8),
                        ft.Container(
                            content=ft.Row([
                                hh_status_icon,
                                hh_status_text,
                            ], spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                            border_radius=10,
                            bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.WHITE),
                        ),
                        hh_auto_sync_switch,
                        ft.Row([
                            hh_browser_login_btn,
                            hh_logout_btn,
                            hh_manual_upload_btn,
                        ], spacing=8, wrap=True),
                    ], spacing=10),
                    padding=16,
                    border_radius=16,
                ),
                shape=ft.RoundedRectangleBorder(radius=16),
            ),

            # Section: Export Files
            ft.Row([
                ft.Container(
                    content=ft.Icon(ft.Icons.SAVE_ALT, size=16, color=ft.Colors.GREEN_400),
                    bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.GREEN),
                    border_radius=8,
                    padding=6,
                ),
                exports_section_title,
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.ResponsiveRow([
                ft.FilledTonalButton("💾 Karoo JSON", icon=ft.Icons.DOWNLOAD, col={"xs": 12, "sm": 4}, on_click=on_export_json_click),
                ft.FilledTonalButton("🚴 Zwift (.zwo)", icon=ft.Icons.DIRECTIONS_BIKE, col={"xs": 12, "sm": 4}, on_click=on_export_zwift_click),
                ft.FilledTonalButton("⌚ Garmin (.fit)", icon=ft.Icons.WATCH, col={"xs": 12, "sm": 4}, on_click=on_export_garmin_click),
            ], spacing=8, run_spacing=8),

            # Section: Protocol & Live-Log
            ft.Row([
                ft.Container(
                    content=ft.Icon(ft.Icons.RECEIPT_LONG, size=16, color=ft.Colors.PURPLE_400),
                    bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.PURPLE),
                    border_radius=8,
                    padding=6,
                ),
                protocol_section_title,
            ], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.Card(
                content=ft.Container(content=log_box, padding=12, border_radius=16),
                shape=ft.RoundedRectangleBorder(radius=16),
            ),

            ft.Container(
                content=adb_push_btn,
                margin=ft.Margin.only(top=4, bottom=4)
            ),

            ft.Container(
                content=ft.Column([
                    ft.Text(f"Build {BUILD_NUMBER} · v{APP_VERSION}", size=11, color=ft.Colors.GREY_500, text_align=ft.TextAlign.CENTER),
                    ft.Text(f"{BUILD_TIMESTAMP}", size=10, color=ft.Colors.GREY_500, text_align=ft.TextAlign.CENTER),
                ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=2),
                alignment=ft.Alignment(0, 0),
                margin=ft.Margin.only(top=6, bottom=24),
            )
        ], spacing=16, scroll=ft.ScrollMode.AUTO, expand=True),
        padding=16,
        expand=True
    )

    # ----------------------------------------------------
    # APP NAVIGATION & TOP BAR (WITH ANIMATED HORIZONTAL TAB SWIPE)
    # ----------------------------------------------------
    _ZERO_ANIM = ft.Animation(0, ft.AnimationCurve.LINEAR)
    tab_views_list = [tab_setup_view, tab_analysis_view, tab_sync_view]
    for tv in tab_views_list:
        tv.bgcolor = ft.Colors.TRANSPARENT
        tv.animate_offset = _ZERO_ANIM
        tv.animate_opacity = _ZERO_ANIM
        tv.offset = ft.Offset(0.0, 0.0)
        tv.opacity = 1.0

    tab_swipe_state = {
        "start_x": None,
        "last_x": None,
        "accum_dx": 0.0,
        "active_idx": 0,
        "anim_token": 0,
    }

    def get_swipe_event_x(e):
        for attr in ("global_position", "local_position"):
            pos = getattr(e, attr, None)
            if pos is not None:
                if hasattr(pos, "x"):
                    return float(pos.x)
                if isinstance(pos, dict) and "x" in pos:
                    return float(pos["x"])
        return None

    def snap_active_tab_home():
        active_ctrl = current_view_container.content
        if active_ctrl is not None:
            cur_off = getattr(active_ctrl, "offset", None)
            if (
                cur_off is not None
                and getattr(cur_off, "x", 0.0) == 0.0
                and getattr(cur_off, "y", 0.0) == 0.0
                and getattr(active_ctrl, "opacity", 1.0) == 1.0
            ):
                return
            active_ctrl.animate_offset = ft.Animation(190, ft.AnimationCurve.EASE_OUT_CUBIC)
            active_ctrl.animate_opacity = ft.Animation(160, ft.AnimationCurve.EASE_OUT)
            active_ctrl.offset = ft.Offset(0.0, 0.0)
            active_ctrl.opacity = 1.0
            page.update()

    async def _run_tab_enter_animation(target_ctrl: ft.Container, token: int):
        await asyncio.sleep(0.018)
        if tab_swipe_state["anim_token"] != token:
            return
        target_ctrl.animate_offset = ft.Animation(210, ft.AnimationCurve.EASE_OUT_CUBIC)
        target_ctrl.animate_opacity = ft.Animation(180, ft.AnimationCurve.EASE_OUT)
        target_ctrl.offset = ft.Offset(0.0, 0.0)
        target_ctrl.opacity = 1.0
        page.update()

    def switch_to_tab(idx: int):
        idx = max(0, min(2, int(idx)))
        prev_idx = int(tab_swipe_state.get("active_idx", 0))
        tab_swipe_state["active_idx"] = idx
        nav_bar.selected_index = idx

        # Reset outgoing tab transform cleanly (keep _ZERO_ANIM so Flutter preserves AnimatedOpacity/TweenAnimationBuilder tree shape)
        prev_ctrl = current_view_container.content
        if prev_ctrl is not None:
            prev_ctrl.animate_offset = _ZERO_ANIM
            prev_ctrl.animate_opacity = _ZERO_ANIM
            prev_ctrl.offset = ft.Offset(0.0, 0.0)
            prev_ctrl.opacity = 1.0

        if idx == 0:
            target_ctrl = tab_setup_view
        elif idx == 1:
            if state.get("charts_dirty", False):
                state["map_bytes"] = render_route_map()
                img_map.src = state["map_bytes"]
                img_elevation.src = render_elevation_chart()
                img_energy.src = render_energy_chart()
                intervals_column.controls = [build_intervals_table()]
                state["charts_dirty"] = False
            target_ctrl = tab_analysis_view
        else:
            target_ctrl = tab_sync_view

        current_view_container.content = target_ctrl

        if idx != prev_idx:
            dir_sign = 1.0 if idx > prev_idx else -1.0
            target_ctrl.animate_offset = _ZERO_ANIM
            target_ctrl.animate_opacity = _ZERO_ANIM
            target_ctrl.offset = ft.Offset(0.18 * dir_sign, 0.0)
            target_ctrl.opacity = 0.68
            page.update()

            tab_swipe_state["anim_token"] += 1
            my_token = tab_swipe_state["anim_token"]
            if hasattr(page, "run_task"):
                page.run_task(_run_tab_enter_animation, target_ctrl, my_token)
            else:
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(_run_tab_enter_animation(target_ctrl, my_token))
                except RuntimeError:
                    target_ctrl.offset = ft.Offset(0.0, 0.0)
                    target_ctrl.opacity = 1.0
                    page.update()
        else:
            target_ctrl.offset = ft.Offset(0.0, 0.0)
            target_ctrl.opacity = 1.0
            page.update()

    def on_nav_change(e):
        switch_to_tab(e.control.selected_index)

    def on_tab_swipe_start(e):
        x = get_swipe_event_x(e)
        tab_swipe_state["start_x"] = x
        tab_swipe_state["last_x"] = x
        tab_swipe_state["accum_dx"] = 0.0
        active_ctrl = current_view_container.content
        if active_ctrl is not None:
            active_ctrl.animate_offset = ft.Animation(35, ft.AnimationCurve.LINEAR)
            active_ctrl.animate_opacity = ft.Animation(35, ft.AnimationCurve.LINEAR)

    def on_tab_swipe_update(e):
        x = get_swipe_event_x(e)
        if x is not None:
            if tab_swipe_state["start_x"] is None:
                tab_swipe_state["start_x"] = x
            tab_swipe_state["last_x"] = x
        pd = getattr(e, "primary_delta", None)
        if pd is not None:
            tab_swipe_state["accum_dx"] += float(pd)

        if tab_swipe_state["start_x"] is not None and tab_swipe_state["last_x"] is not None:
            dx = tab_swipe_state["last_x"] - tab_swipe_state["start_x"]
        else:
            dx = tab_swipe_state["accum_dx"]

        curr_idx = int(tab_swipe_state.get("active_idx", 0))
        viewport_w = max(320.0, float(getattr(page, "width", None) or 390.0))
        raw_frac = dx / viewport_w

        # Rubber-band resistance at outer boundaries (left of Tab 0, right of Tab 2)
        if (curr_idx == 0 and raw_frac > 0) or (curr_idx == 2 and raw_frac < 0):
            frac_dx = max(-0.12, min(0.12, raw_frac * 0.22))
        else:
            frac_dx = max(-0.35, min(0.35, raw_frac * 0.55))

        active_ctrl = current_view_container.content
        if active_ctrl is not None:
            active_ctrl.offset = ft.Offset(round(frac_dx, 4), 0.0)
            active_ctrl.opacity = round(max(0.78, 1.0 - abs(frac_dx) * 0.45), 3)
            page.update()

    def on_tab_swipe_end(e):
        if tab_swipe_state["start_x"] is not None and tab_swipe_state["last_x"] is not None:
            dx = tab_swipe_state["last_x"] - tab_swipe_state["start_x"]
        else:
            dx = tab_swipe_state["accum_dx"]
        vx = float(getattr(e, "primary_velocity", 0.0) or 0.0)
        curr_idx = int(tab_swipe_state.get("active_idx", 0))

        switched = False
        # Swipe left -> next tab (0 -> 1 -> 2)
        if (vx < -320.0 and dx <= -15.0) or (dx < -65.0 and vx <= 150.0):
            if curr_idx < 2:
                switch_to_tab(curr_idx + 1)
                switched = True
        # Swipe right -> previous tab (2 -> 1 -> 0)
        elif (vx > 320.0 and dx >= 15.0) or (dx > 65.0 and vx >= -150.0):
            if curr_idx > 0:
                switch_to_tab(curr_idx - 1)
                switched = True

        if not switched:
            snap_active_tab_home()

        tab_swipe_state["start_x"] = None
        tab_swipe_state["last_x"] = None
        tab_swipe_state["accum_dx"] = 0.0

    def on_tab_swipe_cancel(_=None):
        snap_active_tab_home()
        tab_swipe_state["start_x"] = None
        tab_swipe_state["last_x"] = None
        tab_swipe_state["accum_dx"] = 0.0

    current_view_container = ft.GestureDetector(
        content=tab_setup_view,
        drag_interval=20,
        on_horizontal_drag_start=on_tab_swipe_start,
        on_horizontal_drag_update=on_tab_swipe_update,
        on_horizontal_drag_end=on_tab_swipe_end,
        on_horizontal_drag_cancel=on_tab_swipe_cancel,
        expand=True,
    )

    # Settings Menu (Theme Mode & Language Switching)
    settings_menu = ft.PopupMenuButton(
        icon=ft.Icons.SETTINGS_OUTLINED,
        icon_size=20 if _on_mobile else 22,
        padding=ft.Padding.all(5 if _on_mobile else 8),
        size_constraints=ft.BoxConstraints(min_width=32, min_height=32) if _on_mobile else None,
        tooltip=t("appbar.settings_tooltip"),
        items=[],
    )

    def update_settings_menu_items():
        curr_lang = state.get("language", "de")
        is_dark = page.theme_mode == ft.ThemeMode.DARK
        theme_label = t("settings.theme_light") if is_dark else t("settings.theme_dark")
        theme_icon = ft.Icons.LIGHT_MODE if is_dark else ft.Icons.DARK_MODE

        settings_menu.tooltip = t("appbar.settings_tooltip")
        settings_menu.items = [
            ft.PopupMenuItem(
                icon=theme_icon,
                content=theme_label,
                on_click=toggle_theme,
            ),
            ft.PopupMenuItem(
                content=ft.Divider(height=1),
                disabled=True,
            ),
            ft.PopupMenuItem(
                content=t("settings.language_de"),
                checked=(curr_lang == "de"),
                on_click=lambda _: on_change_language("de"),
            ),
            ft.PopupMenuItem(
                content=t("settings.language_en"),
                checked=(curr_lang == "en"),
                on_click=lambda _: on_change_language("en"),
            ),
        ]

    def toggle_theme(_=None):
        page.theme_mode = ft.ThemeMode.LIGHT if page.theme_mode == ft.ThemeMode.DARK else ft.ThemeMode.DARK
        app_bar.bgcolor = ft.Colors.with_opacity(0.04, ft.Colors.WHITE) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.02, ft.Colors.BLACK)
        for cs in collapsible_sections:
            cs["sync_style"]()
        update_settings_menu_items()
        refresh_ui(route_changed=True)

    def apply_ui_translations():
        page.title = t("app.title")
        app_bar.title.value = t("app.name")
        rider_chip.tooltip = t("appbar.rider_tooltip")
        bike_chip.tooltip = t("appbar.bike_tooltip")
        route_status_chip.tooltip = t("appbar.route_tooltip")
        help_btn.tooltip = t("appbar.help_tooltip")
        
        # Navigation
        nav_bar.destinations[0].label = t("nav.setup")
        nav_bar.destinations[1].label = t("nav.analysis")
        nav_bar.destinations[2].label = t("nav.sync")

        # KPIs
        for ref in kpi_section_refs:
            ref["header_title"].value = t("kpi.section_title")
            ref["time_label"].value = t("kpi.time")
            ref["time_card"].tooltip = t("kpi.time_tooltip")
            ref["weight_label"].value = t("kpi.weight")
            ref["weight_card"].tooltip = t("kpi.weight_tooltip")
            ref["rel_ftp_label"].value = t("kpi.rel_ftp")
            ref["rel_ftp_card"].tooltip = t("kpi.rel_ftp_tooltip")
            ref["avg_power_label"].value = t("kpi.avg_power")
            ref["avg_power_card"].tooltip = t("kpi.avg_power_tooltip")
            ref["np_label"].value = t("kpi.np")
            ref["np_card"].tooltip = t("kpi.np_tooltip")
            ref["ele_label"].value = t("kpi.elevation")
            ref["ele_card"].tooltip = t("kpi.elevation_tooltip")

        # Tab 1 Dashboard & Profiles
        setup_header_title.value = t("dashboard.setup_title")
        reset_strategy_btn.tooltip = t("dashboard.reset_tooltip")
        setup_help_btn.tooltip = t("dashboard.help_tooltip")
        rider_profile_title.value = t("profile.rider_title")
        rider_profile_btn.content = t("profile.customize")
        bike_profile_title.value = t("profile.bike_title")
        bike_profile_btn.content = t("profile.customize")

        # Slider headers
        for sh in slider_headers:
            actual = t(sh["label_key"]) if sh["label_key"] else sh["fallback_label"]
            sh["label_control"].value = actual
            if sh["info_btn"]:
                sh["info_btn"].tooltip = f"Info: {actual}"

        # Dialogs
        rider_dialog_title.value = t("dialog.rider_title")
        rider_dialog_reset_btn.content = t("dialog.reset_rider")
        rider_dialog_done_btn.content = t("dialog.done")

        bike_dialog_title.value = t("dialog.bike_title")
        bike_dialog_reset_btn.content = t("dialog.reset_bike")
        bike_dialog_done_btn.content = t("dialog.done")
        lowest_gear_dropdown.label = t("slider.lowest_gear_label")
        highest_gear_dropdown.label = t("slider.highest_gear_label")

        route_dialog_title.value = t("dialog.route_title")
        route_dialog_close_btn.content = t("dialog.close")
        route_dialog_select_prompt.value = t("route.dialog_select_prompt")
        if available_gpx:
            route_dialog_folder_prompt.value = t("route.dialog_folder_prompt")
            gpx_dropdown.label = t("route.from_folder")
            route_dlg_gpx_dropdown.label = t("route.from_folder")
        route_dialog_pick_btn.content = t("route.select_file")
        route_dialog_paste_btn.content = t("route.paste_code")

        paste_dialog_title.value = t("route.paste_dialog_title")
        paste_dialog_desc.value = t("route.paste_dialog_desc")
        paste_dialog_cancel_btn.content = t("dialog.cancel")
        paste_dialog_apply_btn.content = t("route.paste_dialog_apply")
        paste_gpx_input.label = t("route.paste_dialog_label")
        paste_gpx_input.hint_text = t("route.paste_dialog_hint")

        elevation_dialog_title.value = t("dialog.elevation_title")
        elevation_dialog_desc.value = t("dialog.elevation_desc")

        # Tab 1 Card 2 & Card 3
        section2_title.value = t("section.nutrition_title")
        section2_info_btn.tooltip = f"Info: {t('section.nutrition_title')}"
        section3_title.value = t("section.route_title")
        section3_info_btn.tooltip = f"Info: {t('section.route_title')}"
        route_change_btn.content = t("route.change_button")
        route_card_pick_btn.content = t("route.select_file")
        route_card_paste_btn.content = t("route.paste_code")

        # Tab 2
        map_section_title.value = t("tab2.map_preview")
        elevation_section_title.value = t("tab2.elevation_power")
        energy_section_title.value = t("tab2.energy_tanks")
        intervals_section_title.value = t("tab2.intervals_zones")
        map_fullscreen_btn.tooltip = t("tab2.fullscreen_tooltip")
        elevation_fullscreen_btn.tooltip = t("tab2.fullscreen_tooltip")
        energy_fullscreen_btn.tooltip = t("tab2.fullscreen_tooltip")
        map_card_container.tooltip = t("tab2.fullscreen_tooltip")
        elevation_card_container.tooltip = t("tab2.fullscreen_tooltip")
        energy_card_container.tooltip = t("tab2.fullscreen_tooltip")
        fullscreen_rotate_btn.tooltip = t("dialog.fullscreen_rotate")
        fullscreen_close_btn.tooltip = t("dialog.fullscreen_close")
        shopping_section_title.value = t("tab2.shopping_title")
        shopping_desc_text.value = t("tab2.shopping_subtitle")
        shopping_info_btn.tooltip = f"Info: {t('tab2.shopping_title')}"

        # Tab 3
        sync_scan_title.value = t("sync.quick_scan")
        sync_scan_desc.value = t("sync.quick_scan_desc")
        sync_scan_camera_btn.content = t("sync.scan_camera_btn")
        sync_pick_image_btn.content = t("sync.pick_image_btn")
        manual_entry_title.value = t("sync.manual_entry")
        send_code_btn.content = t("sync.send_code_btn")
        send_url_btn.content = t("sync.send_url_btn")
        cloud_sync_title.value = t("sync.cloud_sync")
        hh_browser_login_btn.content = t("sync.browser_login_btn")
        hh_logout_btn.content = t("sync.logout_btn")
        hh_manual_upload_btn.content = t("sync.manual_upload_btn")
        hh_auto_sync_switch.label = t("sync.auto_upload_switch")
        exports_section_title.value = t("sync.exports_title")
        protocol_section_title.value = t("sync.protocol_title")
        adb_push_btn.content = t("sync.adb_push_btn")

        for cs in collapsible_sections:
            cs["sync_style"]()
        update_pace_badge()
        update_gi_badge()
        update_gearing_badge()
        update_shopping_list()
        update_profile_summaries()
        update_settings_menu_items()

    def on_change_language(new_lang: str):
        if state.get("language") == new_lang:
            return
        state["language"] = new_lang
        set_language(new_lang)
        save_settings(state)
        apply_ui_translations()
        refresh_ui(force_charts=True)
        page.update()

    update_settings_menu_items()
    tab_setup_view.test_controls["settings_menu"] = settings_menu

    initial_tab = int(os.environ.get("POWER_PLANNER_TAB", "0"))
    tab_swipe_state["active_idx"] = initial_tab
    if initial_tab == 1:
        state["map_bytes"] = render_route_map()
        img_map.src = state["map_bytes"]
        img_elevation.src = render_elevation_chart()
        img_energy.src = render_energy_chart()
        intervals_column.controls = [build_intervals_table()]
        state["charts_dirty"] = False
        current_view_container.content = tab_analysis_view
    elif initial_tab == 2:
        current_view_container.content = tab_sync_view
    else:
        current_view_container.content = tab_setup_view

    nav_bar = ft.NavigationBar(
        selected_index=initial_tab,
        destinations=[
            ft.NavigationBarDestination(icon=ft.Icons.TUNE_OUTLINED, selected_icon=ft.Icons.TUNE, label=t("nav.setup")),
            ft.NavigationBarDestination(icon=ft.Icons.BAR_CHART_OUTLINED, selected_icon=ft.Icons.BAR_CHART, label=t("nav.analysis")),
            ft.NavigationBarDestination(icon=ft.Icons.SEND_TO_MOBILE_OUTLINED, selected_icon=ft.Icons.SEND_TO_MOBILE, label=t("nav.sync")),
        ],
        on_change=on_nav_change
    )

    help_btn = ft.IconButton(
        icon=ft.Icons.HELP_OUTLINE,
        icon_size=20 if _on_mobile else 22,
        padding=ft.Padding.all(5 if _on_mobile else 8),
        size_constraints=ft.BoxConstraints(min_width=32, min_height=32) if _on_mobile else None,
        tooltip=t("appbar.help_tooltip"),
        on_click=open_full_help_dialog,
    )

    app_bar_title = ft.Text(
        t("app.name"),
        size=16,
        weight=ft.FontWeight.BOLD,
        no_wrap=True,
        overflow=ft.TextOverflow.ELLIPSIS,
        visible=not _on_mobile,
    )

    app_bar = ft.AppBar(
        leading=None if _on_mobile else ft.Icon(ft.Icons.DIRECTIONS_BIKE, color=ft.Colors.AMBER_400, size=24),
        leading_width=0 if _on_mobile else 32,
        automatically_imply_leading=False,
        title_spacing=4 if _on_mobile else None,
        title=app_bar_title,
        actions=[
            rider_chip,
            bike_chip,
            route_status_chip,
            help_btn,
            settings_menu,
            ft.Container(width=2 if _on_mobile else 4),
        ],
        bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.WHITE) if page.theme_mode == ft.ThemeMode.DARK else ft.Colors.with_opacity(0.02, ft.Colors.BLACK),
    )

    page.appbar = app_bar
    page.navigation_bar = nav_bar
    page.add(current_view_container)


if __name__ == "__main__":
    import sys
    import socket
    is_web = "--web" in sys.argv
    port = int(os.environ.get("PORT", 9500)) if is_web else 0
    if is_web:
        host = "0.0.0.0"
        hostname = socket.gethostname()
        print(f"🚀 Starte Power-Planner Web/Mobile Server auf http://0.0.0.0:{port} (Hostname: {hostname})")
        ft.run(main, host=host, port=port, view=ft.AppView.WEB_BROWSER)
    else:
        ft.run(main)
