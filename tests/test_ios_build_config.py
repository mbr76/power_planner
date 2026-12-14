import importlib.util
import plistlib
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_configure_module():
    script_path = PROJECT_ROOT / "scripts" / "configure_ios_xcode.py"
    spec = importlib.util.spec_from_file_location("configure_ios_xcode", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pyproject_declares_required_ios_settings():
    mod = _load_configure_module()
    team_id, ios_info = mod.load_team_and_info_from_pyproject(PROJECT_ROOT)

    assert team_id == "484VUK42DD"
    assert ios_info.get("UIRequiresFullScreen") is True
    assert ios_info.get("LSApplicationCategoryType") == "public.app-category.sports"
    assert "NSCameraUsageDescription" in ios_info
    assert "NSLocalNetworkUsageDescription" in ios_info
    assert ios_info.get("NSAppTransportSecurity") == {"NSAllowsArbitraryLoads": True}


def test_versioned_native_webview_bridges_exist():
    ios_bridge = PROJECT_ROOT / "scripts" / "native" / "ios" / "AppDelegate.swift"
    android_bridge = PROJECT_ROOT / "scripts" / "native" / "android" / "MainActivity.kt"

    assert ios_bridge.is_file()
    assert android_bridge.is_file()

    ios_code = ios_bridge.read_text(encoding="utf-8")
    assert "hh_webview_trigger.json" in ios_code
    assert "/accounts/callback" in ios_code
    assert "HammerheadAuthBridge.shared.startMonitoring()" in ios_code

    android_code = android_bridge.read_text(encoding="utf-8")
    assert "hh_webview_trigger.json" in android_code
    assert "/accounts/callback" in android_code


def test_configure_ios_xcode_patches_fresh_template_idempotently(tmp_path):
    mod = _load_configure_module()

    # Create mock repo layout simulating a fresh `flet build --clear-cache`
    (tmp_path / "pyproject.toml").write_text(
        (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    ios_src = tmp_path / "scripts" / "native" / "ios"
    ios_src.mkdir(parents=True)
    (ios_src / "AppDelegate.swift").write_text("// custom swift bridge\n", encoding="utf-8")

    runner_dir = tmp_path / "build" / "flutter" / "ios" / "Runner"
    pbx_dir = tmp_path / "build" / "flutter" / "ios" / "Runner.xcodeproj"
    runner_dir.mkdir(parents=True)
    pbx_dir.mkdir(parents=True)

    (runner_dir / "AppDelegate.swift").write_text("// stock template\n", encoding="utf-8")
    with open(runner_dir / "Info.plist", "wb") as f:
        plistlib.dump({"CFBundleName": "power_planner"}, f)

    (tmp_path / "build" / "flutter" / "ios" / "Podfile").write_text(
        "platform :ios, '13.0'\nconfig.build_settings['IPHONEOS_DEPLOYMENT_TARGET'] = '13.0'\n",
        encoding="utf-8",
    )

    sample_pbx = (
        '9740EEB6 /* Run Script */ = {\n'
        '\tshellScript = "/bin/sh \\"$FLUTTER_ROOT/packages/flutter_tools/bin/xcode_backend.sh\\" build";\n'
        '};\n'
        '97C14703 /* Debug */ = {\n'
        '\tisa = XCBuildConfiguration;\n'
        '\tbuildSettings = {\n'
        '\t\tENABLE_USER_SCRIPT_SANDBOXING = YES;\n'
        '\t\tIPHONEOS_DEPLOYMENT_TARGET = 13.0;\n'
        '\t};\n'
        '\tname = Debug;\n'
        '};\n'
        '97C14706 /* Debug */ = {\n'
        '\tisa = XCBuildConfiguration;\n'
        '\tbuildSettings = {\n'
        '\t\tCODE_SIGN_STYLE = Manual;\n'
        '\t\tINFOPLIST_FILE = Runner/Info.plist;\n'
        '\t\tIPHONEOS_DEPLOYMENT_TARGET = 13.0;\n'
        '\t\tPRODUCT_BUNDLE_IDENTIFIER = com.pacing.powerplanner;\n'
        '\t};\n'
        '\tname = Debug;\n'
        '};\n'
    )
    (pbx_dir / "project.pbxproj").write_text(sample_pbx, encoding="utf-8")

    schemes_dir = pbx_dir / "xcshareddata" / "xcschemes"
    schemes_dir.mkdir(parents=True)
    stock_scheme = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Scheme\n'
        '   LastUpgradeVersion = "1430"\n'
        '   version = "1.3">\n'
        '   <BuildAction\n'
        '      parallelizeBuildables = "YES"\n'
        '      buildImplicitDependencies = "YES">\n'
        '      <BuildActionEntries>\n'
        '         <BuildActionEntry\n'
        '            buildForTesting = "YES"\n'
        '            buildForRunning = "YES"\n'
        '            buildForProfiling = "YES"\n'
        '            buildForArchiving = "YES"\n'
        '            buildForAnalyzing = "YES">\n'
        '            <BuildableReference\n'
        '               BuildableIdentifier = "primary"\n'
        '               BlueprintIdentifier = "97C146ED1CF9000F007C117D"\n'
        '               BuildableName = "power-planner.app"\n'
        '               BlueprintName = "Runner"\n'
        '               ReferencedContainer = "container:Runner.xcodeproj">\n'
        '            </BuildableReference>\n'
        '         </BuildActionEntry>\n'
        '      </BuildActionEntries>\n'
        '   </BuildAction>\n'
        '   <TestAction\n'
        '      buildConfiguration = "Debug">\n'
        '   </TestAction>\n'
        '   <LaunchAction\n'
        '      buildConfiguration = "Debug"\n'
        '      selectedDebuggerIdentifier = "Xcode.DebuggerFoundation.Debugger.LLDB">\n'
        '   </LaunchAction>\n'
        '</Scheme>\n'
    )
    (schemes_dir / "Runner.xcscheme").write_text(stock_scheme, encoding="utf-8")

    spm_dir = (
        tmp_path
        / "build"
        / "flutter"
        / "ios"
        / "Flutter"
        / "ephemeral"
        / "Packages"
        / "FlutterGeneratedPluginSwiftPackage"
    )
    spm_dir.mkdir(parents=True)
    (spm_dir / "Package.swift").write_text(
        'let package = Package(name: "FlutterGeneratedPluginSwiftPackage", platforms: [.iOS("15.0")])\n',
        encoding="utf-8",
    )

    team_id, ios_info = mod.load_team_and_info_from_pyproject(tmp_path)
    mod.configure_native_bridges(tmp_path)
    mod.configure_info_plist(tmp_path, ios_info)
    mod.configure_podfile(tmp_path)
    mod.configure_swiftpm_deployment_target(tmp_path)
    mod.configure_xcscheme(tmp_path)
    mod.configure_pbxproj(tmp_path, team_id)

    patched_pbx = (pbx_dir / "project.pbxproj").read_text(encoding="utf-8")
    assert "sync_ios_app.sh" in patched_pbx
    assert "CODE_SIGN_STYLE = Automatic;" in patched_pbx
    assert "CODE_SIGN_STYLE = Manual;" not in patched_pbx
    assert "DEVELOPMENT_TEAM = 484VUK42DD;" in patched_pbx
    assert "ENABLE_USER_SCRIPT_SANDBOXING = NO;" in patched_pbx
    assert f"IPHONEOS_DEPLOYMENT_TARGET = {mod.DEPLOYMENT_TARGET};" in patched_pbx
    assert (runner_dir / "AppDelegate.swift").read_text(encoding="utf-8") == "// custom swift bridge\n"

    with open(runner_dir / "Info.plist", "rb") as f:
        patched_plist = plistlib.load(f)
    assert patched_plist["UIRequiresFullScreen"] is True
    assert patched_plist["NSAppTransportSecurity"] == {"NSAllowsArbitraryLoads": True}

    # Verify SwiftPM scheme pre-action & Package.swift deployment target
    patched_scheme = (schemes_dir / "Runner.xcscheme").read_text(encoding="utf-8")
    assert "<PreActions>" in patched_scheme
    assert "Run Prepare Flutter Framework Script" in patched_scheme
    assert "xcode_backend.sh&quot; prepare" in patched_scheme
    assert 'LastUpgradeVersion = "1510"' in patched_scheme
    assert '<LaunchAction\n      buildConfiguration = "Release"' in patched_scheme
    assert '<TestAction\n      buildConfiguration = "Debug"' in patched_scheme
    assert f'.iOS("{mod.DEPLOYMENT_TARGET}")' in (spm_dir / "Package.swift").read_text(encoding="utf-8")

    # Verify idempotency on second run
    mod.configure_xcscheme(tmp_path)
    mod.configure_swiftpm_deployment_target(tmp_path)
    mod.configure_pbxproj(tmp_path, team_id)
    assert (schemes_dir / "Runner.xcscheme").read_text(encoding="utf-8") == patched_scheme
    assert (pbx_dir / "project.pbxproj").read_text(encoding="utf-8") == patched_pbx
