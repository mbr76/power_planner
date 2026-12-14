import os
import io
import asyncio
import pytest
import flet as ft
import flet.controls.events as ev
from PIL import Image

import power_planner_flet as ppf


class MockPage:
    def __init__(self, is_web=False):
        self.theme_mode = ft.ThemeMode.DARK
        self.window = type('Window', (), {'min_width': 0, 'min_height': 0})()
        self.overlay = []
        self.services = []
        self._dialogs = type('Dialogs', (), {'controls': []})()
        self.appbar = None
        self.navigation_bar = None
        self.controls = []
        self.padding = 0
        self.scroll = None
        self.title = ''
        self.web = is_web

    def show_dialog(self, dialog):
        self._dialogs.controls.append(dialog)

    def pop_dialog(self):
        if self._dialogs.controls:
            return self._dialogs.controls.pop()
        return None

    def update(self):
        pass

    def add(self, *c):
        self.controls.extend(c)


def test_app_initialization():
    """Test full Flet application controller bootstrap and initial calculation state."""
    async def run():
        page = MockPage()
        await ppf.main(page)
        
        assert page.title.startswith("🚴‍♂️ Power-Planner")
        assert len(page.controls) == 1
        assert page.appbar is not None
        assert page.navigation_bar is not None
        assert len(page.services) > 0  # FilePicker registered

    asyncio.run(run())


def test_slider_drag_and_release_lifecycle():
    """Test that on_change updates live text labels and on_change_end performs calculation."""
    async def run():
        page = MockPage()
        await ppf.main(page)
        
        tab_setup = page.controls[0].content
        test_ctrls = tab_setup.test_controls
        
        # 1. FTP Slider: Drag to 350, release at 350
        ftp_slider = test_ctrls["ftp_slider"]
        ftp_slider.on_change(ev.Event(name='change', control=ftp_slider, data='350.0'))
        ftp_slider.on_change_end(ev.Event(name='change_end', control=ftp_slider, data='350.0'))
        assert test_ctrls["rider_chip"].content.controls[1].value == "350 W"
        
        # 2. Target Factor Slider: Drag to 0.88, release at 0.88
        tf_slider = test_ctrls["target_f_slider"]
        tf_slider.on_change(ev.Event(name='change', control=tf_slider, data='0.88'))
        tf_slider.on_change_end(ev.Event(name='change_end', control=tf_slider, data='0.88'))
        
        # 3. Rider Weight Slider: Drag to 80.0
        rider_w_slider = test_ctrls["rider_w_slider"]
        rider_w_slider.on_change(ev.Event(name='change', control=rider_w_slider, data='80.0'))
        rider_w_slider.on_change_end(ev.Event(name='change_end', control=rider_w_slider, data='80.0'))

    asyncio.run(run())


def test_lazy_tab_navigation():
    """Test that charts are lazily evaluated and rendered when switching to Analysis tab."""
    async def run():
        page = MockPage()
        await ppf.main(page)
        
        # Switch to Tab 2 (Analyse & Charts)
        page.navigation_bar.selected_index = 1
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='1'))
        
        # Switch to Tab 3 (Karoo Sync)
        page.navigation_bar.selected_index = 2
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='2'))
        
        # Switch back to Tab 1 (Setup)
        page.navigation_bar.selected_index = 0
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='0'))

    asyncio.run(run())


def test_normalize_karoo_url():
    """Test standardizing various user-provided Karoo URLs and IP inputs."""
    assert ppf.normalize_karoo_url("192.168.1.50:8080") == "http://192.168.1.50:8080/upload"
    assert ppf.normalize_karoo_url("http://192.168.1.50:8080/") == "http://192.168.1.50:8080/upload"
    assert ppf.normalize_karoo_url("http://192.168.1.50:8080/upload?token=ABCDEF") == "http://192.168.1.50:8080/upload?token=ABCDEF"


def test_decode_qr_image_bytes():
    """Test QR decoding function handling both raw bytes and invalid images gracefully."""
    # Blank white image should safely return None without crashing
    img = Image.new('RGB', (100, 100), color='white')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    
    res = ppf.decode_qr_image(buf.getvalue())
    assert res is None


def test_decode_qr_image_valid_code():
    """Test QR decoding function successfully extracting text from real QR code."""
    import qrcode
    test_url = "http://192.168.1.45:8080/upload?token=PRDUTX"
    qr_img = qrcode.make(test_url)
    buf = io.BytesIO()
    qr_img.save(buf, format='PNG')
    
    # Test bytes decoding
    res = ppf.decode_qr_image(buf.getvalue())
    assert res == test_url
    
    # Test PIL Image / numpy decoding
    res_pil = ppf.decode_qr_image(qr_img)
    assert res_pil == test_url


def test_ui_qr_camera_and_gpx_controls():
    """Test that GPX selector and QR camera scanner controls are configured properly in UI."""
    async def run():
        page = MockPage()
        await ppf.main(page)
        
        # Check Setup tab for GPX picker button
        tab_setup = page.controls[0].content
        assert tab_setup is not None
        
        # Check Sync tab
        page.navigation_bar.selected_index = 2
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='2'))
        tab_sync = page.controls[0].content
        assert tab_sync is not None
        
    asyncio.run(run())


def test_gearing_and_cadence_controls():
    """Test gearing dropdowns, cadence sliders, and live speed badges in Flet UI."""
    async def run():
        page = MockPage()
        await ppf.main(page)
        
        tab_setup = page.controls[0].content
        test_ctrls = tab_setup.test_controls
        
        low_gear_dd = test_ctrls["lowest_gear_dropdown"]
        high_gear_dd = test_ctrls["highest_gear_dropdown"]
        min_cad_slider = test_ctrls["min_cadence_slider"]
        max_cad_slider = test_ctrls["max_cadence_slider"]
        
        bike_dialog = test_ctrls["bike_dialog"]
        gearing_badge = bike_dialog.content.content.controls[-1]
        assert gearing_badge is not None
        
        # Check defaults
        assert low_gear_dd.value == "33/34"
        assert high_gear_dd.value == "46/10"
        assert min_cad_slider.value == 75.0
        assert max_cad_slider.value == 105.0
        
        # Change lowest gear to 30/34 (GRX subcompact)
        low_gear_dd.on_select(ev.Event(name='select', control=low_gear_dd, data='30/34'))
        assert low_gear_dd.value == "30/34"
        
        # Change highest gear to 50/11
        high_gear_dd.on_select(ev.Event(name='select', control=high_gear_dd, data='50/11'))
        assert high_gear_dd.value == "50/11"
        
        # Change min cadence to 80 rpm
        min_cad_slider.on_change(ev.Event(name='change', control=min_cad_slider, data='80.0'))
        min_cad_slider.on_change_end(ev.Event(name='change_end', control=min_cad_slider, data='80.0'))
        
        # Change max cadence to 110 rpm
        max_cad_slider.on_change(ev.Event(name='change', control=max_cad_slider, data='110.0'))
        max_cad_slider.on_change_end(ev.Event(name='change_end', control=max_cad_slider, data='110.0'))

    asyncio.run(run())


def test_unified_kpi_overview_on_all_three_tabs():
    """Test that all 3 tabs display the identical Übersicht & Leistungs-KPIs section with 6 cards."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        expected_labels = [
            "Dauer",
            "Systemgewicht",
            "Rel. FTP",
            "Ø Leistung",
            "NP (Coggan)",
            "Gesamtanstieg"
        ]

        def check_tab_kpis(tab_container):
            col = tab_container.content
            kpi_section = col.controls[0]
            if hasattr(kpi_section, "content") and isinstance(kpi_section.content, ft.Column) and len(kpi_section.content.controls) > 0 and isinstance(kpi_section.content.controls[0], ft.Column):
                kpi_col = kpi_section.content.controls[0]
            else:
                kpi_col = kpi_section

            # Header
            header_row = kpi_col.controls[0]
            assert "Übersicht & Leistungs-KPIs" in header_row.controls[1].value

            # ResponsiveRow with 6 KPI Cards
            cards_row = kpi_col.controls[1]
            assert len(cards_row.controls) == 6
            card_labels = [c.content.controls[0].controls[1].value for c in cards_row.controls]
            assert card_labels == expected_labels
            card_values = [c.content.controls[1].value for c in cards_row.controls]
            for v in card_values:
                assert v != "-" and len(v) > 0
            for c in cards_row.controls:
                assert c.min_height == 68
                assert c.tooltip is not None and len(c.tooltip) > 0

        # Check Tab 1
        check_tab_kpis(page.controls[0].content)

        # Switch to Tab 2
        page.navigation_bar.selected_index = 1
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='1'))
        check_tab_kpis(page.controls[0].content)

        # Switch to Tab 3
        page.navigation_bar.selected_index = 2
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='2'))
        check_tab_kpis(page.controls[0].content)

    asyncio.run(run())


def test_settings_persistence_save_and_reload():
    """Test that adjusting sliders and dropdowns persists settings to JSON and reloads them on next startup."""
    async def run():
        # First session
        page1 = MockPage()
        await ppf.main(page1)

        tab_setup = page1.controls[0].content
        test_ctrls = tab_setup.test_controls

        # 1. Adjust FTP slider to 340
        ftp_slider = test_ctrls["ftp_slider"]
        ftp_slider.on_change(ev.Event(name='change', control=ftp_slider, data='340.0'))
        ftp_slider.on_change_end(ev.Event(name='change_end', control=ftp_slider, data='340.0'))

        # 2. Adjust Rider Weight slider to 82.5
        rider_w_slider = test_ctrls["rider_w_slider"]
        rider_w_slider.on_change(ev.Event(name='change', control=rider_w_slider, data='82.5'))
        rider_w_slider.on_change_end(ev.Event(name='change_end', control=rider_w_slider, data='82.5'))

        # 3. Adjust Lowest Gear dropdown to 30/34
        low_gear_dd = test_ctrls["lowest_gear_dropdown"]
        low_gear_dd.on_select(ev.Event(name='select', control=low_gear_dd, data='30/34'))

        # Check that settings were saved to file with both grouped and flat keys
        saved = ppf.load_settings()
        assert saved["initial_ftp"] == 340
        assert saved["rider_w"] == 82.5
        assert saved["lowest_gear_key"] == "30/34"
        assert saved["rider"]["initial_ftp"] == 340
        assert saved["rider"]["rider_w"] == 82.5
        assert saved["bike"]["lowest_gear_key"] == "30/34"

        # Second session: new page bootstrap
        page2 = MockPage()
        await ppf.main(page2)

        # Verify that loaded state reflects saved values
        tab_setup2 = page2.controls[0].content
        test_ctrls2 = tab_setup2.test_controls

        assert test_ctrls2["ftp_slider"].value == 340
        assert test_ctrls2["rider_w_slider"].value == 82.5
        assert test_ctrls2["lowest_gear_dropdown"].value == "30/34"

    asyncio.run(run())


def test_settings_reset_to_defaults():
    """Test that independent resets only reset their respective domain."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        tab_setup = page.controls[0].content
        main_col = tab_setup.content
        test_ctrls = tab_setup.test_controls

        # 1. Modify Rider setting (FTP -> 380)
        ftp_slider = test_ctrls["ftp_slider"]
        ftp_slider.on_change(ev.Event(name='change', control=ftp_slider, data='380.0'))
        ftp_slider.on_change_end(ev.Event(name='change_end', control=ftp_slider, data='380.0'))

        # 2. Modify Bike setting (Bike Weight -> 11.5)
        bike_w_slider = test_ctrls["bike_w_slider"]
        bike_w_slider.on_change(ev.Event(name='change', control=bike_w_slider, data='11.5'))
        bike_w_slider.on_change_end(ev.Event(name='change_end', control=bike_w_slider, data='11.5'))

        # 3. Modify Strategy setting (Carbs -> 50)
        carbs_slider = test_ctrls["carbs_slider"]
        carbs_slider.on_change(ev.Event(name='change', control=carbs_slider, data='50.0'))
        carbs_slider.on_change_end(ev.Event(name='change_end', control=carbs_slider, data='50.0'))

        assert ppf.load_settings()["initial_ftp"] == 380
        assert ppf.load_settings()["bike_w"] == 11.5
        assert ppf.load_settings()["carbs_per_hour"] == 50

        # Click reset button in hero_dashboard header (Tab 1 Strategy Reset)
        hero_dashboard = main_col.controls[0]
        header_row = hero_dashboard.content.controls[2].content  # Row inside collapsible header container
        strategy_reset_btn = header_row.controls[2]  # ft.IconButton
        assert strategy_reset_btn.icon == ft.Icons.RESTART_ALT
        strategy_reset_btn.on_click(ev.Event(name='click', control=strategy_reset_btn))

        # Strategy should be reset to default (90), but Rider and Bike MUST remain customized!
        saved_after_strat = ppf.load_settings()
        assert saved_after_strat["carbs_per_hour"] == 90
        assert saved_after_strat["initial_ftp"] == 380
        assert saved_after_strat["bike_w"] == 11.5

        # Trigger Rider Reset in Rider Dialog
        rider_dialog = test_ctrls["rider_dialog"]
        rider_reset_btn = rider_dialog.actions[0]
        assert "Fahrer" in str(rider_reset_btn.content)
        rider_reset_btn.on_click(ev.Event(name='click', control=rider_reset_btn))

        # Rider is reset to default (310), Bike remains customized!
        saved_after_rider = ppf.load_settings()
        assert saved_after_rider["initial_ftp"] == 310
        assert saved_after_rider["bike_w"] == 11.5

        # Trigger Bike Reset in Bike Dialog
        bike_dialog = test_ctrls["bike_dialog"]
        bike_reset_btn = bike_dialog.actions[0]
        assert "Rad" in str(bike_reset_btn.content)
        bike_reset_btn.on_click(ev.Event(name='click', control=bike_reset_btn))

        # Bike is reset to default (8.0)
        saved_after_bike = ppf.load_settings()
        assert saved_after_bike["bike_w"] == 8.0

    asyncio.run(run())


def test_card2_badge_order():
    """Test that in card2, carbs + gi_badge are followed by target_f + pace_badge."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        tab_setup = page.controls[0].content
        main_col = tab_setup.content
        card2_col = main_col.controls[3].content.content

        # Check carbs slider at 1, gi_badge at 2
        assert isinstance(card2_col.controls[1], ft.Slider)
        gi_badge_container = card2_col.controls[2]
        gi_text = gi_badge_container.content.controls[0].value
        assert "Magen" in gi_text or "g/h" in gi_text

        # Divider at 3
        assert isinstance(card2_col.controls[3], ft.Divider)

        # Target factor slider at 5, pace_badge at 6
        assert isinstance(card2_col.controls[5], ft.Slider)
        pace_badge_container = card2_col.controls[6]
        pace_text = pace_badge_container.content.controls[0].value
        assert "% FTP" in pace_text

    asyncio.run(run())


def test_help_dialogs_and_nutrition_shopping_list():
    """Test that global help, contextual info dialogs, and the nutrition shopping list are active."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        # 1. Check AppBar help button
        assert page.appbar is not None
        actions = page.appbar.actions
        help_btn = actions[3]
        assert help_btn.icon == ft.Icons.HELP_OUTLINE
        assert "Hilfe" in help_btn.tooltip

        # Click global help button
        help_btn.on_click(ev.Event(name='click', control=help_btn))
        assert len(page._dialogs.controls) > 0
        latest_dlg = page._dialogs.controls[-1]
        assert "Hilfe" in latest_dlg.title.controls[1].value

        # 2. Check slider contextual help icon button in rider dialog
        tab_setup = page.controls[0].content
        rider_dialog = tab_setup.test_controls["rider_dialog"]
        card1_col = rider_dialog.content.content
        ftp_header = card1_col.controls[0]
        # In make_slider_header, Row controls: [Icon, Label, InfoBtn]
        ftp_info_btn = ftp_header.controls[0].controls[2]
        assert ftp_info_btn.icon == ft.Icons.INFO_OUTLINE
        assert "Start-FTP" in ftp_info_btn.tooltip
        ftp_info_btn.on_click(ev.Event(name='click', control=ftp_info_btn))
        assert len(page._dialogs.controls) > 1

        # 3. Check Tab 2 Sportnahrungs-Einkaufsliste
        page.navigation_bar.selected_index = 1
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='1'))
        tab_analysis = page.controls[0].content
        analysis_col = tab_analysis.content
        shopping_header = analysis_col.controls[9].content
        assert "Sportnahrungs-Einkaufsliste" in shopping_header.controls[1].value
        shopping_card = analysis_col.controls[10]
        shopping_items_row = shopping_card.content.content.controls[1]
        assert len(shopping_items_row.controls) == 3
        iso_box = shopping_items_row.controls[0].content.value
        gels_box = shopping_items_row.controls[1].content.value
        bars_box = shopping_items_row.controls[2].content.value
        assert "Iso" in iso_box
        assert "Gels" in gels_box
        assert "Sportriegel" in bars_box

    asyncio.run(run())


def test_headline_chips_and_modal_dialogs():
    """Test user, bike, and route chips in headline opening their respective modal dialogs."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        actions = page.appbar.actions
        rider_chip = actions[0]
        bike_chip = actions[1]
        route_chip = actions[2]

        # 1. Rider chip shows FTP
        assert "310 W" in rider_chip.content.controls[1].value
        rider_chip.on_click(ev.Event(name='click', control=rider_chip))
        assert len(page._dialogs.controls) == 1
        assert "Fahrereinstellungen" in page._dialogs.controls[-1].title.controls[1].value
        page.pop_dialog()

        # 2. Bike chip shows weight
        assert "8.0 kg" in bike_chip.content.controls[1].value
        bike_chip.on_click(ev.Event(name='click', control=bike_chip))
        assert len(page._dialogs.controls) == 1
        assert "Fahrrad" in page._dialogs.controls[-1].title.controls[1].value
        page.pop_dialog()

        # 3. Route chip is interactive and opens route dialog
        route_chip.on_click(ev.Event(name='click', control=route_chip))
        assert len(page._dialogs.controls) == 1
        assert "Streckenauswahl" in page._dialogs.controls[-1].title.controls[1].value
        page.pop_dialog()

    asyncio.run(run())


def test_i18n_language_switching():
    """Test switching languages between German and English updates UI labels and persists setting."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        # 1. Verify default is German
        assert page.navigation_bar.destinations[0].label == "Setup & Route"
        assert page.navigation_bar.destinations[1].label == "Analyse & Charts"

        tab_setup = page.controls[0].content
        rider_dialog = tab_setup.test_controls["rider_dialog"]
        assert rider_dialog.title.controls[1].value == "Fahrereinstellungen"
        assert rider_dialog.actions[0].content == "Fahrer-Standardwerte"
        assert rider_dialog.actions[1].content == "Fertig"

        # Check Settings Dropdown in AppBar
        actions = page.appbar.actions
        settings_menu = actions[4]
        assert isinstance(settings_menu, ft.PopupMenuButton)
        assert len(settings_menu.items) == 4
        # item 0: Theme toggle, item 2: DE (checked), item 3: EN (not checked)
        de_item = settings_menu.items[2]
        en_item = settings_menu.items[3]
        assert de_item.checked is True
        assert en_item.checked is False

        # 2. Switch to English
        en_item.on_click(ev.Event(name='click', control=en_item))

        # Check that UI labels switched to English
        assert page.navigation_bar.destinations[0].label == "Setup & Route"
        assert page.navigation_bar.destinations[1].label == "Analysis & Charts"
        assert rider_dialog.title.controls[1].value == "Rider Settings"
        assert rider_dialog.actions[0].content == "Default Rider Settings"
        assert rider_dialog.actions[1].content == "Done"

        # Check Settings Dropdown reflects English
        assert settings_menu.items[2].checked is False
        assert settings_menu.items[3].checked is True

        # Check persistence
        saved = ppf.load_settings()
        assert saved["language"] == "en"
        assert saved["strategy"]["language"] == "en"

        # 3. Switch back to German
        de_item.on_click(ev.Event(name='click', control=de_item))
        assert page.navigation_bar.destinations[1].label == "Analyse & Charts"
        assert rider_dialog.title.controls[1].value == "Fahrereinstellungen"
        saved = ppf.load_settings()
        assert saved["language"] == "de"

    asyncio.run(run())


def test_tab2_fullscreen_charts_and_mobile_rotation():
    """Test that all 3 graphics in Tab 2 (route map, elevation/power, energy) open fullscreen and rotate 90° on mobile."""
    import base64
    async def run():
        page = MockPage()
        page.platform = ft.PagePlatform.MACOS
        await ppf.main(page)

        # Navigate to Tab 2 (Analyse & Charts)
        page.navigation_bar.selected_index = 1
        page.navigation_bar.on_change(ev.Event(name='change', control=page.navigation_bar, data='1'))
        tab_analysis = page.controls[0].content
        tc = tab_analysis.test_controls

        # 1. Desktop: Click Route Map card -> opens fullscreen without rotation (landscape width > height)
        map_card = tc["map_card_container"]
        map_card.on_click(ev.Event(name='click', control=map_card))
        fs_dlg = tc["fullscreen_chart_dialog"]
        assert page._dialogs.controls[-1] is fs_dlg
        # Outer container must have alignment=None so InteractiveViewer receives tight full-screen constraints
        assert fs_dlg.content.alignment is None
        viewer = fs_dlg.content.content
        assert isinstance(viewer, ft.InteractiveViewer)
        assert viewer.min_scale == 1.0
        assert isinstance(viewer.content, ft.GestureDetector)
        assert tc["fullscreen_state"]["chart_key"] == "map"
        assert tc["fullscreen_state"]["rotated"] is False

        # Test mouse/finger hover over fullscreen map displays distance (km) and target power (W)
        from types import SimpleNamespace
        gd = tc["fullscreen_gesture_detector"]
        gd.on_hover(SimpleNamespace(local_position=ft.Offset(200.0, 200.0)))
        assert tc["fullscreen_map_marker"].visible is True
        assert tc["fullscreen_map_tooltip"].visible is True
        assert "km" in tc["fullscreen_tooltip_text"].value
        assert "W" in tc["fullscreen_tooltip_text"].value
        assert tc["fullscreen_state"]["hover_dist_km"] is not None
        assert tc["fullscreen_state"]["hover_power_w"] is not None
        with Image.open(io.BytesIO(base64.b64decode(tc["fullscreen_img"].src))) as im_desk:
            w_desk, h_desk = im_desk.size
            assert w_desk > h_desk
        page.pop_dialog()

        # 2. Mobile (iOS): Click all 3 graphics -> automatically rotated by 90° (portrait height > width)
        page.platform = ft.PagePlatform.IOS
        for key, card_ctrl in [
            ("map", tc["map_card_container"]),
            ("elevation", tc["elevation_card_container"]),
            ("energy", tc["energy_card_container"]),
        ]:
            card_ctrl.on_click(ev.Event(name='click', control=card_ctrl))
            assert page._dialogs.controls[-1] is tc["fullscreen_chart_dialog"]
            assert tc["fullscreen_state"]["chart_key"] == key
            assert tc["fullscreen_state"]["rotated"] is True

            # Test finger/mouse hover overlay works for all 3 charts (map, elevation, energy) in rotated mobile fullscreen
            gd.on_hover(SimpleNamespace(local_position=ft.Offset(180.0, 300.0)))
            assert tc["fullscreen_map_marker"].visible is True
            assert tc["fullscreen_map_tooltip"].visible is True
            assert "km" in tc["fullscreen_tooltip_text"].value
            if key == "elevation":
                assert "W" in tc["fullscreen_tooltip_text"].value
                assert "m" in tc["fullscreen_tooltip_text"].value
            elif key == "energy":
                assert "W'" in tc["fullscreen_tooltip_text"].value
                assert "%" in tc["fullscreen_tooltip_text"].value

            with Image.open(io.BytesIO(base64.b64decode(tc["fullscreen_img"].src))) as im_mob:
                w_mob, h_mob = im_mob.size
                assert h_mob > w_mob  # 90° rotated swaps dimensions so height > width

            # 3. Test manual rotation toggle button in fullscreen dialog
            rot_btn = tc["fullscreen_rotate_btn"]
            rot_btn.on_click(ev.Event(name='click', control=rot_btn))
            assert tc["fullscreen_state"]["rotated"] is False
            with Image.open(io.BytesIO(base64.b64decode(tc["fullscreen_img"].src))) as im_toggled:
                w_tog, h_tog = im_toggled.size
                assert w_tog > h_tog
            page.pop_dialog()

    asyncio.run(run())


def test_route_map_power_colorization():
    """Test Coggan power zone color mapping for route segments across all 6 zones."""
    ftp = 300.0
    # Z1 (<55% = <165W), Z2 (55-75% = 165-225W), Z3 (75-90% = 225-270W),
    # Z4 (90-105% = 270-315W), Z5 (105-120% = 315-360W), Z6 (>=120% = >=360W)
    assert ppf.power_to_zone_color(100, ftp) == "#64748B"  # Z1
    assert ppf.power_to_zone_color(200, ftp) == "#0284C7"  # Z2
    assert ppf.power_to_zone_color(250, ftp) == "#16A34A"  # Z3
    assert ppf.power_to_zone_color(300, ftp) == "#F59E0B"  # Z4
    assert ppf.power_to_zone_color(340, ftp) == "#EA580C"  # Z5
    assert ppf.power_to_zone_color(400, ftp) == "#DC2626"  # Z6

    colors = ppf.compute_route_segment_colors([0, 120, 200, 260, 300, 350, 420], ftp)
    assert len(colors) == 6
    assert colors == ["#64748B", "#64748B", "#16A34A", "#F59E0B", "#EA580C", "#DC2626"]


def test_horizontal_tab_swipe_navigation():
    """Test swiping left and right between the 3 main tabs updates NavigationBar and active view."""
    from types import SimpleNamespace

    async def run():
        page = MockPage()
        await ppf.main(page)

        root_gd = page.controls[0]
        assert isinstance(root_gd, ft.GestureDetector)
        assert page.navigation_bar.selected_index == 0

        def simulate_swipe(start_x: float, end_x: float, velocity: float = 0.0):
            root_gd.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(start_x, 300.0)))
            root_gd.on_horizontal_drag_update(
                SimpleNamespace(global_position=ft.Offset(end_x, 300.0), primary_delta=end_x - start_x)
            )
            root_gd.on_horizontal_drag_end(SimpleNamespace(primary_velocity=velocity))

        # 1. Small accidental horizontal wiggle tracks finger during drag and snaps back to Offset(0, 0)
        root_gd.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(200.0, 300.0)))
        root_gd.on_horizontal_drag_update(SimpleNamespace(global_position=ft.Offset(182.0, 300.0), primary_delta=-18.0))
        assert root_gd.content.offset.x < 0.0
        root_gd.on_horizontal_drag_end(SimpleNamespace(primary_velocity=-50.0))
        assert page.navigation_bar.selected_index == 0
        assert root_gd.content.offset.x == 0.0

        # 2. Swipe left (0 -> 1: Analysis & Charts) enters from right (+0.18) and animates to 0.0
        simulate_swipe(320.0, 180.0, velocity=-450.0)
        assert page.navigation_bar.selected_index == 1
        assert "map_card_container" in root_gd.content.test_controls
        assert root_gd.content.offset.x > 0.0
        await asyncio.sleep(0.03)
        assert root_gd.content.offset.x == 0.0
        assert root_gd.content.opacity == 1.0

        # 3. Swipe left again (1 -> 2: Karoo Sync)
        simulate_swipe(320.0, 200.0, velocity=-100.0)
        assert page.navigation_bar.selected_index == 2

        # 4. Swipe left at right boundary (stays on Tab 2)
        simulate_swipe(320.0, 150.0, velocity=-600.0)
        assert page.navigation_bar.selected_index == 2

        # 5. Fast flick right (2 -> 1) and swipe right (1 -> 0)
        simulate_swipe(80.0, 120.0, velocity=500.0)
        assert page.navigation_bar.selected_index == 1
        simulate_swipe(80.0, 220.0, velocity=200.0)
        assert page.navigation_bar.selected_index == 0
        assert "ftp_slider" in root_gd.content.test_controls

        # 6. Swipe right at left boundary (stays on Tab 0)
        simulate_swipe(80.0, 250.0, velocity=600.0)
        assert page.navigation_bar.selected_index == 0

    asyncio.run(run())


def test_collapsible_sections_tab1_and_tab2():
    """Test collapsible sections and their default expanded/collapsed states on Tab 1 and Tab 2."""
    async def run():
        page = MockPage()
        await ppf.main(page)

        secs = page.controls[0].content.test_controls["collapsible_sections"]

        # Tab 1 defaults: Pacing & Strategy Setup and Route collapsed; Nutrition expanded
        assert secs["setup_profiles"]["body"].visible is False
        assert secs["setup_profiles"]["chevron_btn"].icon == ft.Icons.EXPAND_MORE
        assert secs["nutrition"]["body"].visible is True
        assert secs["nutrition"]["chevron_btn"].icon == ft.Icons.EXPAND_LESS
        assert secs["route"]["body"].visible is False
        assert secs["route"]["chevron_btn"].icon == ft.Icons.EXPAND_MORE

        # Tab 2 defaults: Map, Elevation, Energy expanded; Intervals & Shopping collapsed
        assert secs["map"]["body"].visible is True
        assert secs["elevation"]["body"].visible is True
        assert secs["energy"]["body"].visible is True
        assert secs["intervals"]["body"].visible is False
        assert secs["shopping"]["body"].visible is False

        # Toggling collapsed "route" expands it, and toggling again collapses it
        secs["route"]["header"].on_click(ev.Event(name='click', control=secs["route"]["header"]))
        assert secs["route"]["body"].visible is True
        assert secs["route"]["chevron_btn"].icon == ft.Icons.EXPAND_LESS

        secs["route"]["chevron_btn"].on_click(ev.Event(name='click', control=secs["route"]["chevron_btn"]))
        assert secs["route"]["body"].visible is False
        assert secs["route"]["chevron_btn"].icon == ft.Icons.EXPAND_MORE

        # Toggling Tab 2 "intervals" and "map"
        secs["intervals"]["header"].on_click(ev.Event(name='click', control=secs["intervals"]["header"]))
        assert secs["intervals"]["body"].visible is True
        secs["map"]["header"].on_click(ev.Event(name='click', control=secs["map"]["header"]))
        assert secs["map"]["body"].visible is False

    asyncio.run(run())


def test_flet_1_1_mobile_dialog_and_dynamic_type_safety():
    """Guard against Flet 1.1+ layout crashes (Dropdown expand in Column, shared dialog controls, rigid KPI heights)."""
    def walk_tree(ctrl, parent=None, visited=None):
        if visited is None:
            visited = []
        if ctrl is None or not isinstance(ctrl, ft.Control):
            return visited
        visited.append((ctrl, parent))
        for attr in ("content", "title", "leading"):
            child = getattr(ctrl, attr, None)
            if isinstance(child, ft.Control):
                walk_tree(child, ctrl, visited)
        for list_attr in ("controls", "actions"):
            children = getattr(ctrl, list_attr, None)
            if isinstance(children, list):
                for c in children:
                    if isinstance(c, ft.Control):
                        walk_tree(c, ctrl, visited)
        return visited

    async def run():
        page = MockPage()
        page.platform = ft.PagePlatform.IOS
        await ppf.main(page)

        # Mobile AppBar hides redundant leading bike icon & caps route chip width
        assert page.appbar.leading is None
        assert page.appbar.actions[2].max_width == 106

        tab_setup = page.controls[0].content
        tc = tab_setup.test_controls

        # KPI cards must use min_height (no rigid fixed height) for iOS Dynamic Type scaling
        kpi_cards = tab_setup.content.controls[0].content.controls[0].controls[1].controls
        assert len(kpi_cards) == 6
        for card in kpi_cards:
            assert card.height is None
            assert card.min_height == 68

        # Check all dialogs + tabs for Dropdown(expand=True) directly inside Column
        roots = [
            tab_setup,
            tc["rider_dialog"],
            tc["bike_dialog"],
            tc["route_dialog"],
        ]
        for root in roots:
            for node, parent in walk_tree(root):
                if isinstance(node, ft.Dropdown) and getattr(node, "expand", None):
                    assert not isinstance(parent, ft.Column), (
                        f"Dropdown '{node.label}' has expand=True directly inside a vertical Column!"
                    )

        # Ensure route_dialog does not share mounted Control instances with Tab 1 setup tree
        setup_ids = {id(node) for node, _ in walk_tree(tab_setup)}
        route_dlg_ids = {id(node) for node, _ in walk_tree(tc["route_dialog"])}
        assert setup_ids.isdisjoint(route_dlg_ids), "route_dialog shares Control instances with tab_setup_view!"

    asyncio.run(run())


def test_flet_1_1_4_long_press_move_update_hotfix():
    """Ensure Flet 1.1.4's Dart 'ofo' payload deserializes into LongPressMoveUpdateEvent without TypeError."""
    from flet.utils.from_dict import from_dict

    gd = ft.GestureDetector()
    evt = from_dict(
        ev.LongPressMoveUpdateEvent,
        {
            "name": "long_press_move_update",
            "control": gd,
            "l": {"x": 120.0, "y": 240.0},
            "g": {"x": 130.0, "y": 280.0},
            "ofo": {"x": 15.0, "y": -8.0},
            "lofo": {"x": 15.0, "y": -8.0},
        },
    )
    assert evt.offset_from_origin.x == 15.0
    assert evt.offset_from_origin.y == -8.0










