#!/usr/bin/env python3
"""
configure_ios_xcode.py — Reproduzierbare Konfiguration des Flet/Flutter iOS-Projekts für Xcode.

Stellt nach einem frischen `flet build` (oder `flet build --clear-cache`) alle Einstellungen
automatisch wieder her, die sonst manuell in Xcode geklickt werden müssten:
  1. Automatic Code Signing mit Personal/Developer Team-ID aus `pyproject.toml`
  2. Pre-Build-Hook (`scripts/sync_ios_app.sh`) in `Runner.xcodeproj/project.pbxproj`
  3. Deaktivierung von `ENABLE_USER_SCRIPT_SANDBOXING` für Build-Skripte
  4. Konsistentes `IPHONEOS_DEPLOYMENT_TARGET` über Projekt, Target, `Podfile` und SwiftPM
  5. `Runner.xcscheme` SwiftPM Pre-Action (`xcode_backend.sh prepare` für `Flutter.framework`)
  6. `Info.plist`-Einträge (ATS für Karoo-HTTP, Kamera, Lokales Netzwerk, UIRequiresFullScreen)
  7. Synchronisation der nativen Bridges (`AppDelegate.swift` & `MainActivity.kt`)
"""

import os
import plistlib
import re
import shutil
import sys
from pathlib import Path

DEPLOYMENT_TARGET = "16.0"


def load_team_and_info_from_pyproject(project_root: Path) -> tuple[str, dict]:
    pyproject_path = project_root / "pyproject.toml"
    team_id = "484VUK42DD"
    ios_info = {}

    if not pyproject_path.is_file():
        return team_id, ios_info

    try:
        import tomllib  # Python 3.11+
        with open(pyproject_path, "rb") as f:
            data = tomllib.load(f)
        flet_ios = data.get("tool", {}).get("flet", {}).get("ios", {})
        if flet_ios.get("team_id"):
            team_id = str(flet_ios["team_id"])
        if isinstance(flet_ios.get("info"), dict):
            ios_info = dict(flet_ios["info"])
    except Exception:
        text = pyproject_path.read_text(encoding="utf-8")
        m = re.search(r'team_id\s*=\s*"([^"]+)"', text)
        if m:
            team_id = m.group(1)

    return team_id, ios_info


def sync_file_if_changed(src: Path, dst: Path) -> bool:
    if not src.is_file() or not dst.parent.is_dir():
        return False
    if dst.is_file() and src.read_bytes() == dst.read_bytes():
        return False
    shutil.copy2(src, dst)
    return True


def configure_native_bridges(project_root: Path) -> None:
    ios_src = project_root / "scripts" / "native" / "ios" / "AppDelegate.swift"
    ios_dst = project_root / "build" / "flutter" / "ios" / "Runner" / "AppDelegate.swift"
    if sync_file_if_changed(ios_src, ios_dst):
        print(f"✅ Native iOS Bridge aktualisiert: {ios_dst.relative_to(project_root)}")

    android_src = project_root / "scripts" / "native" / "android" / "MainActivity.kt"
    android_dst = (
        project_root
        / "build"
        / "flutter"
        / "android"
        / "app"
        / "src"
        / "main"
        / "kotlin"
        / "com"
        / "pacing"
        / "powerplanner"
        / "MainActivity.kt"
    )
    if sync_file_if_changed(android_src, android_dst):
        print(f"✅ Native Android Bridge aktualisiert: {android_dst.relative_to(project_root)}")


def configure_info_plist(project_root: Path, ios_info: dict) -> None:
    plist_path = project_root / "build" / "flutter" / "ios" / "Runner" / "Info.plist"
    if not plist_path.is_file():
        return

    with open(plist_path, "rb") as f:
        plist = plistlib.load(f)

    changed = False
    defaults = {
        "NSCameraUsageDescription": (
            "Kamerazugriff wird benötigt, um den QR-Code vom Karoo Fahrradcomputer zu scannen."
        ),
        "NSLocalNetworkUsageDescription": (
            "Lokaler Netzwerkzugriff wird benötigt, um Pacing-Tracks direkt per WLAN an deinen Hammerhead Karoo zu übertragen."
        ),
        "LSApplicationCategoryType": "public.app-category.sports",
        "UIRequiresFullScreen": True,
        "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
    }
    merged = {**defaults, **ios_info}

    for key, val in merged.items():
        if plist.get(key) != val:
            plist[key] = val
            changed = True

    if changed:
        with open(plist_path, "wb") as f:
            plistlib.dump(plist, f, sort_keys=True)
        print(f"✅ Info.plist aktualisiert: {plist_path.relative_to(project_root)}")


def clean_unassigned_app_icons(project_root: Path) -> None:
    iconset_dir = (
        project_root
        / "build"
        / "flutter"
        / "ios"
        / "Runner"
        / "Assets.xcassets"
        / "AppIcon.appiconset"
    )
    contents_json = iconset_dir / "Contents.json"
    if not contents_json.is_file():
        return

    import json
    try:
        data = json.loads(contents_json.read_text(encoding="utf-8"))
        referenced = {
            img["filename"]
            for img in data.get("images", [])
            if isinstance(img, dict) and img.get("filename")
        }
        removed = 0
        for png in iconset_dir.glob("*.png"):
            if png.name not in referenced:
                png.unlink()
                removed += 1
        if removed:
            print(f"✅ {removed} verwaiste Icon-Dateien aus AppIcon.appiconset bereinigt.")
    except Exception:
        pass


def configure_podfile(project_root: Path) -> None:
    podfile_path = project_root / "build" / "flutter" / "ios" / "Podfile"
    if not podfile_path.is_file():
        return

    orig = podfile_path.read_text(encoding="utf-8")
    updated = re.sub(
        r"platform\s*:ios,\s*'[^']+'",
        f"platform :ios, '{DEPLOYMENT_TARGET}'",
        orig,
    )
    updated = re.sub(
        r"(\['IPHONEOS_DEPLOYMENT_TARGET'\]\s*=\s*)'[^']+'",
        rf"\g<1>'{DEPLOYMENT_TARGET}'",
        updated,
    )
    if updated != orig:
        podfile_path.write_text(updated, encoding="utf-8")
        print(f"✅ Podfile Deployment-Target auf iOS {DEPLOYMENT_TARGET} harmonisiert.")


def configure_swiftpm_deployment_target(project_root: Path) -> None:
    manifest_path = (
        project_root
        / "build"
        / "flutter"
        / "ios"
        / "Flutter"
        / "ephemeral"
        / "Packages"
        / "FlutterGeneratedPluginSwiftPackage"
        / "Package.swift"
    )
    if not manifest_path.is_file():
        return

    orig = manifest_path.read_text(encoding="utf-8")
    updated = re.sub(
        r'\.iOS\("[0-9]+\.[0-9]+"\)' ,
        f'.iOS("{DEPLOYMENT_TARGET}")',
        orig,
    )
    if updated != orig:
        manifest_path.write_text(updated, encoding="utf-8")
        print(f"✅ SwiftPM Package.swift Deployment-Target auf iOS {DEPLOYMENT_TARGET} harmonisiert.")


def configure_xcscheme(project_root: Path) -> None:
    scheme_path = (
        project_root
        / "build"
        / "flutter"
        / "ios"
        / "Runner.xcodeproj"
        / "xcshareddata"
        / "xcschemes"
        / "Runner.xcscheme"
    )
    if not scheme_path.is_file():
        return

    orig = scheme_path.read_text(encoding="utf-8")
    content = orig

    content = re.sub(
        r'LastUpgradeVersion\s*=\s*"1430"',
        'LastUpgradeVersion = "1510"',
        content,
    )

    if "xcode_backend.sh" not in content:
        ref_match = re.search(
            r'<BuildableReference\s+'
            r'BuildableIdentifier\s*=\s*"primary"\s+'
            r'BlueprintIdentifier\s*=\s*"97C146ED1CF9000F007C117D"\s+'
            r'BuildableName\s*=\s*"([^"]+)"\s+'
            r'BlueprintName\s*=\s*"([^"]+)"\s+'
            r'ReferencedContainer\s*=\s*"([^"]+)">',
            content,
        )
        buildable_name = ref_match.group(1) if ref_match else "power-planner.app"
        blueprint_name = ref_match.group(2) if ref_match else "Runner"
        referenced_container = ref_match.group(3) if ref_match else "container:Runner.xcodeproj"

        execution_action = (
            "         <ExecutionAction\n"
            '            ActionType = "Xcode.IDEStandardExecutionActionsCore.ExecutionActionType.ShellScriptAction">\n'
            "            <ActionContent\n"
            '               title = "Run Prepare Flutter Framework Script"\n'
            '               scriptText = "/bin/sh &quot;$FLUTTER_ROOT/packages/flutter_tools/bin/xcode_backend.sh&quot; prepare&#10;">\n'
            "               <EnvironmentBuildable>\n"
            "                  <BuildableReference\n"
            '                     BuildableIdentifier = "primary"\n'
            '                     BlueprintIdentifier = "97C146ED1CF9000F007C117D"\n'
            f'                     BuildableName = "{buildable_name}"\n'
            f'                     BlueprintName = "{blueprint_name}"\n'
            f'                     ReferencedContainer = "{referenced_container}">\n'
            "                  </BuildableReference>\n"
            "               </EnvironmentBuildable>\n"
            "            </ActionContent>\n"
            "         </ExecutionAction>"
        )

        if "<PreActions>" in content:
            content = content.replace("<PreActions>", f"<PreActions>\n{execution_action}", 1)
        elif "      <BuildActionEntries>" in content:
            pre_actions_block = f"      <PreActions>\n{execution_action}\n      </PreActions>\n"
            content = content.replace(
                "      <BuildActionEntries>",
                f"{pre_actions_block}      <BuildActionEntries>",
                1,
            )

    # Standardmäßig im Release-Modus (AOT) auf dem Gerät starten:
    # Verhindert den Dart-JIT-SIGBUS-Crash (KERN_CODESIGN_ERROR 0x32) unter iOS 26/27
    # und erlaubt das manuelle Starten der App auf dem iPhone ohne verbundenes Xcode.
    content = re.sub(
        r'(<LaunchAction\b[^>]*?\bbuildConfiguration\s*=\s*)"Debug"',
        r'\1"Release"',
        content,
        flags=re.DOTALL,
    )

    if content != orig:
        scheme_path.write_text(content, encoding="utf-8")
        print("✅ Runner.xcscheme aktualisiert (SwiftPM Pre-Action & LaunchAction 'Release' aktiv).")


def configure_pbxproj(project_root: Path, team_id: str) -> None:
    pbxproj_path = (
        project_root / "build" / "flutter" / "ios" / "Runner.xcodeproj" / "project.pbxproj"
    )
    if not pbxproj_path.is_file():
        print(f"ℹ️  Kein Xcode-Projekt unter {pbxproj_path} gefunden (noch kein `flet build` ausgeführt).")
        return

    orig = pbxproj_path.read_text(encoding="utf-8")
    content = orig

    # 1. Pre-Build Sync-Hook in Run Script Phase einhängen
    hook_cmd = r'/bin/sh \"$SRCROOT/../../scripts/sync_ios_app.sh\"'
    if "sync_ios_app.sh" not in content:
        content = content.replace(
            r'shellScript = "/bin/sh \"$FLUTTER_ROOT/packages/flutter_tools/bin/xcode_backend.sh\" build";',
            f'shellScript = "{hook_cmd}\\n/bin/sh \\"$FLUTTER_ROOT/packages/flutter_tools/bin/xcode_backend.sh\\" build";',
        )

    # 2. User Script Sandboxing deaktivieren (nötig für Xcode 15+)
    content = re.sub(
        r"ENABLE_USER_SCRIPT_SANDBOXING\s*=\s*YES;",
        "ENABLE_USER_SCRIPT_SANDBOXING = NO;",
        content,
    )

    # 3. Konsistentes IPHONEOS_DEPLOYMENT_TARGET (nur numerische Literale ersetzen, keine $(RECOMMENDED_...)-Makros)
    content = re.sub(
        r"IPHONEOS_DEPLOYMENT_TARGET\s*=\s*[0-9]+\.[0-9]+;",
        f"IPHONEOS_DEPLOYMENT_TARGET = {DEPLOYMENT_TARGET};",
        content,
    )

    # 4. Automatic Code Signing & Team-ID für alle Runner-Target-BuildConfigurations
    def patch_runner_config_block(match: re.Match) -> str:
        block = match.group(0)
        if "PRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;" not in block:
            return block

        block = re.sub(r"CODE_SIGN_STYLE\s*=\s*Manual;", "CODE_SIGN_STYLE = Automatic;", block)

        if "CODE_SIGN_STYLE =" not in block:
            block = block.replace(
                "PRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;",
                "CODE_SIGN_STYLE = Automatic;\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;",
            )

        if "DEVELOPMENT_TEAM =" in block:
            block = re.sub(
                r'DEVELOPMENT_TEAM\s*=\s*"?[^";]+"?;',
                f"DEVELOPMENT_TEAM = {team_id};",
                block,
            )
        else:
            block = block.replace(
                "PRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;",
                f"DEVELOPMENT_TEAM = {team_id};\n\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;",
            )

        if "CODE_SIGN_IDENTITY =" in block:
            block = re.sub(
                r'CODE_SIGN_IDENTITY\s*=\s*"[^"]*";',
                'CODE_SIGN_IDENTITY = "Apple Development";',
                block,
            )
        else:
            block = block.replace(
                "CODE_SIGN_STYLE = Automatic;",
                'CODE_SIGN_IDENTITY = "Apple Development";\n\t\t\t\tCODE_SIGN_STYLE = Automatic;',
            )

        if "PROVISIONING_PROFILE_SPECIFIER =" in block:
            block = re.sub(
                r'PROVISIONING_PROFILE_SPECIFIER\s*=\s*"[^"]*";',
                'PROVISIONING_PROFILE_SPECIFIER = "";',
                block,
            )
        else:
            block = block.replace(
                "PRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;",
                'PRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;\n\t\t\t\tPROVISIONING_PROFILE_SPECIFIER = "";',
            )

        if "INFOPLIST_KEY_LSApplicationCategoryType =" not in block:
            block = block.replace(
                "INFOPLIST_FILE = Runner/Info.plist;",
                'INFOPLIST_FILE = Runner/Info.plist;\n\t\t\t\tINFOPLIST_KEY_LSApplicationCategoryType = "public.app-category.sports";',
            )

        return block

    content = re.sub(
        r"isa = XCBuildConfiguration;.*?buildSettings = \{.*?\};\s*name = (?:Debug|Release|Profile);",
        patch_runner_config_block,
        content,
        flags=re.DOTALL,
    )

    if content != orig:
        pbxproj_path.write_text(content, encoding="utf-8")
        print(f"✅ Xcode-Projekt konfiguriert (Team {team_id}, Automatic Signing, Sync-Hook, iOS {DEPLOYMENT_TARGET}).")
    else:
        print("✅ Xcode-Projekt ist bereits optimal konfiguriert.")


def main() -> int:
    project_root = Path(__file__).resolve().parent.parent
    team_id, ios_info = load_team_and_info_from_pyproject(project_root)
    configure_native_bridges(project_root)
    configure_info_plist(project_root, ios_info)
    clean_unassigned_app_icons(project_root)
    configure_podfile(project_root)
    configure_swiftpm_deployment_target(project_root)
    configure_xcscheme(project_root)
    configure_pbxproj(project_root, team_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
