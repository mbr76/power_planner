import os
import pytest
from pacing_optimizer import AdvancedPacingOptimizer
import charts
import power_planner_flet as ppf

_STATIC_GPX_CACHE = {}
_ORIG_PARSE_GPX = AdvancedPacingOptimizer.parse_gpx


@pytest.fixture(autouse=True)
def isolate_power_planner_settings(tmp_path, monkeypatch):
    """Ensure every test runs with an isolated, clean settings environment."""
    test_settings_file = str(tmp_path / "test_power_planner_settings.json")
    monkeypatch.setenv("POWER_PLANNER_SETTINGS_FILE", test_settings_file)
    yield test_settings_file


@pytest.fixture(autouse=True)
def fast_offline_map_tiles_and_cached_default_gpx(monkeypatch):
    """
    1. Avoid external HTTP requests to Esri/OSM map tile servers during tests.
    2. Cache parsing of the static `oetztaler_route.gpx` file across tests
       (first call parses via real `gpxpy`, subsequent calls receive a fresh DataFrame copy).
       Bytes inputs, inline XML strings, and custom test GPX files always run uncached.
    """
    monkeypatch.setattr(charts, "fetch_map_background", lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(ppf, "fetch_map_background", lambda *args, **kwargs: (None, None))

    def cached_parse_gpx(self, gpx_source, auto_fetch_elevation=True, elevation_timeout=40.0, progress_callback=None):
        if (
            isinstance(gpx_source, str)
            and os.path.basename(gpx_source) == "oetztaler_route.gpx"
            and "<gpx" not in gpx_source
            and "<?xml" not in gpx_source
            and auto_fetch_elevation is True
            and progress_callback is None
        ):
            key = os.path.abspath(ppf.resolve_path(gpx_source))
            if os.path.isfile(key):
                if key not in _STATIC_GPX_CACHE:
                    df = _ORIG_PARSE_GPX(
                        self,
                        gpx_source,
                        auto_fetch_elevation=auto_fetch_elevation,
                        elevation_timeout=elevation_timeout,
                        progress_callback=progress_callback,
                    )
                    _STATIC_GPX_CACHE[key] = (df, self.elevation_source, self.elevation_error)
                cached_df, ele_src, ele_err = _STATIC_GPX_CACHE[key]
                self.elevation_source = ele_src
                self.elevation_error = ele_err
                return cached_df.copy(deep=True)

        return _ORIG_PARSE_GPX(
            self,
            gpx_source,
            auto_fetch_elevation=auto_fetch_elevation,
            elevation_timeout=elevation_timeout,
            progress_callback=progress_callback,
        )

    monkeypatch.setattr(AdvancedPacingOptimizer, "parse_gpx", cached_parse_gpx)
