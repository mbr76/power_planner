# Technisches & Architektur-Backlog (Agent / Refactoring)

> **Hinweis:** Dieses Backlog ist bewusst getrennt vom fachlichen Feature-Backlog in `docs/backlog.md`. Es dokumentiert alle technischen Verbesserungen, Build-/Xcode-Härtungen, Aufräumarbeiten und Architektur-Refactorings aus der Projektanalyse vom 03.12.2026, damit kein Punkt verloren geht.

---

## Paket 1: iOS- & Xcode-Härtung (Build-Reproduzierbarkeit & Native Bridges)

Ziel: Ein `flet build --clear-cache` oder Rechnerwechsel darf niemals wieder manuelle Xcode-Einstellungen oder native Swift-/Kotlin-Erweiterungen zerstören.

- [x] **1.1 Deklarative iOS-Konfiguration in `pyproject.toml` verankern**
  - Unter `[tool.flet.ios]`: `team_id = "484VUK42DD"` hinterlegt.
  - Unter `[tool.flet.ios.info]` ergänzt:
    - `NSAppTransportSecurity = { NSAllowsArbitraryLoads = true }` (zwingend für lokalen HTTP-Upload an den Karoo unter `http://<ip>:8080/upload`).
    - `NSLocalNetworkUsageDescription` ergänzt (saubere iOS-14+-Berechtigung für lokales WLAN zum Karoo).
    - `LSApplicationCategoryType = "public.app-category.sports"`.
    - `UIRequiresFullScreen = true` (behebt sofort die Xcode-Validierungswarnung *"All interface orientations must be supported unless the app requires full screen"*).
  - Konsistentes `IPHONEOS_DEPLOYMENT_TARGET = 16.0` zwischen `Podfile`, Projekt und `Runner`-Target hergestellt.

- [x] **1.2 Native SRAM-OAuth2-WebView-Bridge wiederherstellen & versionieren**
  - Eigene `AppDelegate.swift` (mit `WKWebView` + Redirect-Interceptor für `/accounts/callback/sram?code=...`, 0 Compiler-Warnungen) und `MainActivity.kt` versionssicher unter `scripts/native/ios/AppDelegate.swift` bzw. `scripts/native/android/MainActivity.kt` im Projekt abgelegt.
  - Automatische Synchronisation in `scripts/sync_ios_app.sh` und `scripts/configure_ios_xcode.py` integriert.

- [x] **1.3 Reproduzierbares Xcode-Setup-Skript (`scripts/configure_ios_xcode.py`)**
  - Idempotentes Skript erstellt, das nach einem frischen `flet build` automatisch den Pre-Build-Hook (`sync_ios_app.sh`), Automatic Code Signing (`484VUK42DD`), Deployment-Targets, `Info.plist`-Keys und native Bridges einträgt.

- [x] **1.4 `scripts/sync_ios_app.sh` entkoppeln & updatesicher machen**
  - Dynamische Pfadauflösung (`serious_python_darwin-*`) implementiert.
  - `BUILD_NUMBER` und `BUILD_TIMESTAMP` in generierte `_build_meta.py` (in `.gitignore`) ausgelagert – kein `sed -i` mehr auf `power_planner_flet.py`.
  - Automatische Erkennung und Synchronisation aller aktiven `.py`-Module im Projekt-Root eingerichtet.

---

## Paket 2: Repository-Hygiene, Dependencies & Test-Geschwindigkeit

Ziel: Sauberes, vollständiges Git-Repository ohne Altlasten und deutlich schnellere Testläufe.

- [x] **2.1 App-Assets (`icon.png`, `splash.png`) in Git sichern**
  - In `.gitignore` gezielte Ausnahme `!assets/*.png` sowie `.DS_Store` und `_build_meta.py` ergänzt.
  - `assets/icon.png` und `assets/splash.png` für Git sichtbar gemacht; nicht mehr benötigte Entwürfe (`assets/icon_proposal_*`) entfernt.

- [x] **2.2 Altdateien & Prototypen aufräumen**
  - Alten Streamlit-Prototyp (`power-planner-app.py`), Editor-Backups (`*~`), alte PyInstaller-Artefakte (`PowerPlanner.spec`, `dist/`) sowie temporäre Debug-PNGs und Test-Exporte im Root entfernt (persönliche `.fit`-Aktivitätsdateien in `tests/` bewusst erhalten).

- [x] **2.3 Dependencies in `pyproject.toml` & `requirements.txt` bereinigen**
  - Doppelte Paketliste unter `[tool.flet.ios].dependencies` entfernt (`[project].dependencies` als Single Source of Truth).
  - `zxing-cpp` und `pytest` sauber unter `[project.optional-dependencies]` (`desktop` / `dev`) und in `requirements.txt` geführt, sodass iOS-/Android-Builds kompatibel zu Mobile-Forge bleiben.

- [x] **2.4 `pytest`-Laufzeit & App-Kaltstart massiv beschleunigen**
  - DataFrame-Hot-Loops in `pacing_optimizer.py` (`iterrows()` / `.iloc[i]` → direkte Array-/Listen-Iteration), echtes Lazy-Chart-Rendering beim App-Kaltstart in `power_planner_flet.py` sowie Offline-Tile-Stub und GPX-Cache in `tests/conftest.py` umgesetzt.

---

## Paket 3: Modulare Entflechtung von `power_planner_flet.py`

Ziel: Den 4.461-Zeilen-Monolithen (`async def main(page)` mit ~3.733 Zeilen und ~75 verschachtelten Closures) schrittweise und **100 % abwärtskompatibel** (alle 52 Tests + alle Regeln aus `docs/FEATURES.md` bleiben grün) in wartbare Module schneiden.

- [x] **3.1 Schritt 3a – Karten & Charts auslagern (`charts.py`)**
  - `deg2num`, `num2deg`, `fetch_map_background`, `_map_tile_cache`, `KNOWN_PASSES`, `power_to_zone_color`, `compute_route_segment_colors`, `rotate_base64_image` sowie die drei Matplotlib-Renderer (`build_route_map_chart`, `build_elevation_chart`, `build_energy_chart`) nach `charts.py` ausgelagert.

- [x] **3.2 Schritt 3b – Settings-Persistenz & Karoo-Sync auslagern (`settings_store.py` & `karoo_sync.py`)**
  - `DEFAULT_*_SETTINGS`, `GEAR_RATIOS_*`, `resolve_path`, `get_available_gpx_files`, `get_settings_file_path`, `load_settings`, `save_settings`, `apply_settings`, `is_mobile_device` nach `settings_store.py` ausgelagert.
  - `format_to_iso_duration`, `normalize_karoo_url`, `push_to_karoo_http`, `push_to_karoo_adb`, `decode_qr_image` nach `karoo_sync.py` ausgelagert (inkl. Re-Exports in `power_planner_flet.py` für 100 % Testkompatibilität).

- [x] **3.3 Schritt 3c – Robuste UI-Referenzen**
  - Alle fragilen Control-Index-Ketten in `apply_ui_translations()` (`card.content.controls[0].controls[1].value`) durch direkte benannte Referenzen (`time_label`, `weight_label` etc.) ersetzt.
  - *(Optionale spätere Ausbaustufe bei Bedarf: Aufspaltung der 3 Tab-Views in eigene Builder-Module).*

---

## Paket 4: Gezieltes Framework-Upgrade auf Flet 1.1.x

Ziel: Nach abgeschlossener Modularisierung kontrolliert von `flet==0.86.5` auf den aktuellen Stable-Zweig (`flet==1.1.4`) aktualisieren.

- [x] **4.1 Upgrade auf `flet==1.1.4` & Prüfung der Xcode-Plugin-Warnungen**
  - `flet==1.1.4` (mit Flutter `3.47.9`, `serious_python_darwin-6.1.4` und CPython `3.14.10`) in `pacing-env`, `pyproject.toml` und `requirements.txt` aktualisiert.
  - Alle 55 Tests laufen unter Flet `1.1.4` fehlerfrei durch.
  - Frisches iOS-Build-Projekt erzeugt und via `configure_ios_xcode.py` + `sync_ios_app.sh` automatisch konfiguriert: **Alle 21 `file_picker`-Warnungen, die `share_plus`-Warnung, die Orientierungs-Validierungswarnung sowie verwaiste `AppIcon`-Warnungen sind komplett verschwunden** (Reduktion von **26 Warnungen auf nur noch 1 externe Plugin-Warnung** in `device_info_plus` + die 2 gewollten Run-Script-Hinweise).
  - SwiftPM-Geräte-Build & Release-Deployment in `configure_ios_xcode.py` abgesichert: `Runner.xcscheme` erhält automatisch das Flutter-3.47-Pre-Action-Skript (`xcode_backend.sh prepare`) sowie `buildConfiguration = "Release"` in `<LaunchAction>` (AOT-Kompilierung verhindert den Dart-JIT-`SIGBUS`/`KERN_CODESIGN_ERROR 0x32`-Crash unter iOS 26/27 und erlaubt das manuelle Starten der App auf dem iPhone ohne verbundenes Xcode).
  - Flet-1.1.4-Mobil-Layout & iOS-Dynamic-Type gehärtet (56/56 `pytest`-Tests + iOS-Simulator-Debug-Check ohne `RenderFlex`-Overflows):
    - `Dropdown(expand=True)` in `bike_dialog` & `route_dialog` horizontal in `ft.Row` gekapselt und geteilte Control-Instanzen zwischen `route_dialog` und Tab 1 entkoppelt (behebt unsichtbare/abstürzende Dialoge unter Flet 1.1.4).
    - KPI-Kacheln von starrer `height=68` auf `min_height=68` umgestellt, Pacing-Intervall-Zeilen mit `wrap=True` abgesichert und die mobile `AppBar` kompakt ohne überlaufendes Leading-Icon gestaltet.
    - `scripts/sync_ios_app.sh` synchronisiert jetzt zusätzlich direkt in Xcodes `BUILT_PRODUCTS_DIR` / `DerivedData`, sodass jede Python-Änderung sofort beim ersten `Cmd + R` auf dem iPhone landet.
    - Upstream-Bug in Flet `1.1.4` (`LongPressMoveUpdateEvent`: Dart sendet `"ofo"`, Python-SDK erwartete fälschlich `"of"`) per vorwärtskompatiblem Runtime-Hotfix in `power_planner_flet.py` behoben und für alle weiteren `GestureDetector`-/`InteractiveViewer`-Events gegengeprüft.

---

## Hinweis zu den 26 Xcode-Warnungen (Referenzstand 03.12.2026)

- **23 Warnungen** stammen aus Flets externen Flutter-Plugins im `.pub-cache` (`21× file_picker-11.0.3`, `1× device_info_plus-12.4.0`, `1× share_plus-12.0.2`) wegen veralteter UIKit-/UTType-APIs unter dem neuen iOS-SDK → **kein Handlungsbedarf im eigenen Code**, erledigt sich bei künftigem Flet-Upgrade.
- **1 Warnung** (`Runner` Orientation Validation) → wird durch **Punkt 1.1** (`UIRequiresFullScreen = true`) behoben.
- **2 Warnungen** (`Run Script` & `Thin Binary` ohne Dependency Analysis) → **bewusst beibehalten**, damit Xcode bei jedem Build zuverlässig synchronisiert.
