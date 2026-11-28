#!/usr/bin/env python3
"""ViraDesk branding for a RustDesk-based fork.

Run from the repo root:  python3 viradesk/apply_viradesk.py
- App name everywhere the user sees it: ViraDesk (Persian UI: ویرادسک)
- Theme: modern blue / orange / gray
Idempotent: running it again changes nothing.
Note: .github/workflows/* is edited separately (GITHUB_TOKEN cannot push workflow files).
"""
import re
from pathlib import Path

NAME = "ViraDesk"
NAME_FA = "ویرادسک"

BLUE = "1A5FD6"       # primary
BLUE_DARK = "1447A6"
ORANGE = "F57C00"     # accent
GRAY_BG = "F1F3F6"    # light gray background
GRAY_BORDER = "D5D9E0"
GRAY_HOVER = "8A94A6"
DARK_BG = "1B1F24"    # dark mode background
DARK_CARD = "2A2F36"
DARK_MENU = "15181C"

ROOT = Path.cwd()
changed = []


def edit(path, fn):
    p = ROOT / path
    if not p.is_file():
        print(f"!! skip (not found): {path}")
        return
    old = p.read_text(encoding="utf-8")
    new = fn(old)
    if new != old:
        p.write_text(new, encoding="utf-8")
        changed.append(path)


def sub(pattern, repl, count=0):
    return lambda s: re.sub(pattern, repl, s, count=count)


def rep(old, new):
    return lambda s: s.replace(old, new)


def chain(*fns):
    def run(s):
        for f in fns:
            s = f(s)
        return s
    return run


# ================================================================ 1. app name (runtime)
# hbb_common is a git submodule, so APP_NAME is set at startup instead.
# load_custom_client() runs first in every entry point (desktop, service, mobile ffi).
# On Linux the package, binary and systemd unit stay "rustdesk" internally (the
# Linux code derives service/process names from APP_NAME), so there only the
# displayed name is changed, via main_get_app_name() below.
MARK = "// viradesk-app-name"


def inject_app_name(s):
    line = (f"    if !cfg!(target_os = \"linux\") {{ *hbb_common::config::APP_NAME.write().unwrap() = "
            f"\"{NAME}\".to_owned(); }} {MARK}\n")
    if line in s:
        return s
    # drop any older ViraDesk injection, then insert the current one
    s = "".join(l for l in s.splitlines(keepends=True) if "viradesk-cfg" not in l and MARK not in l)
    return s.replace("pub fn load_custom_client() {\n", "pub fn load_custom_client() {\n" + line, 1)


edit("src/common.rs", inject_app_name)


# Server + key: hbb_common hard-codes the public server, so they are injected at
# startup from build-time env vars (repo secrets RENDEZVOUS_SERVER / RS_PUB_KEY,
# exported by the build workflow). Empty/missing -> public server stays.
SRV_MARK = "// viradesk-server"


def inject_server(s):
    if SRV_MARK in s:
        return s
    line = ("    if let Some(s) = option_env!(\"RENDEZVOUS_SERVER\").filter(|x| !x.is_empty()) { "
            "*hbb_common::config::PROD_RENDEZVOUS_SERVER.write().unwrap() = s.to_owned(); "
            "hbb_common::config::DEFAULT_SETTINGS.write().unwrap().insert(\"custom-rendezvous-server\".to_owned(), s.to_owned()); } "
            "if let Some(k) = option_env!(\"RS_PUB_KEY\").filter(|x| !x.is_empty()) { "
            "hbb_common::config::DEFAULT_SETTINGS.write().unwrap().insert(\"key\".to_owned(), k.to_owned()); } "
            + SRV_MARK + "\n")
    i = s.index(MARK)
    j = s.index("\n", i) + 1
    return s[:j] + line + s[j:]


edit("src/common.rs", inject_server)


def display_name_ffi(s):
    if "// viradesk-display" in s:
        return s
    s = s.replace(
        "pub fn main_get_app_name() -> String {\n    get_app_name()\n}",
        "pub fn main_get_app_name() -> String {\n"
        f"    if cfg!(target_os = \"linux\") {{ // viradesk-display\n        return \"{NAME}\".to_owned();\n    }}\n"
        "    get_app_name()\n}", 1)
    s = s.replace(
        "pub fn main_get_app_name_sync() -> SyncReturn<String> {\n    SyncReturn(get_app_name())\n}",
        "pub fn main_get_app_name_sync() -> SyncReturn<String> {\n"
        f"    if cfg!(target_os = \"linux\") {{\n        return SyncReturn(\"{NAME}\".to_owned());\n    }}\n"
        "    SyncReturn(get_app_name())\n}", 1)
    return s


edit("src/flutter_ffi.rs", display_name_ffi)

# ================================================================ 2. visible strings
# --- Android
edit("flutter/android/app/src/main/AndroidManifest.xml", chain(
    rep('android:label="RustDesk"', f'android:label="{NAME}"'),
    rep('android:label="RustDesk Input"', f'android:label="{NAME} Input"'),
))
edit("flutter/android/app/src/main/res/values/strings.xml", rep("RustDesk", NAME))
KT = "flutter/android/app/src/main/kotlin/com/carriez/flutter_hbb/"
edit(KT + "BootReceiver.kt", rep('"RustDesk is Open"', f'"{NAME} is Open"'))
edit(KT + "MainService.kt", chain(
    rep('DEFAULT_NOTIFY_TITLE = "RustDesk"', f'DEFAULT_NOTIFY_TITLE = "{NAME}"'),
    rep('channelName = "RustDesk Service"', f'channelName = "{NAME} Service"'),
    rep('description = "RustDesk Service Channel"', f'description = "{NAME} Service Channel"'),
))

# --- iOS
edit("flutter/ios/Runner/Info.plist", rep("<string>RustDesk</string>", f"<string>{NAME}</string>"))

# --- macOS: bundle becomes ViraDesk.app; the Swift module name follows PRODUCT_NAME
edit("flutter/macos/Runner/Configs/AppInfo.xcconfig", rep("PRODUCT_NAME = RustDesk", f"PRODUCT_NAME = {NAME}"))
edit("flutter/macos/Runner/Base.lproj/MainMenu.xib", rep('customModule="RustDesk"', f'customModule="{NAME}"'))
edit("flutter/macos/Runner.xcodeproj/project.pbxproj", rep("RustDesk.app", f"{NAME}.app"))
edit("flutter/macos/Runner.xcodeproj/xcshareddata/xcschemes/Runner.xcscheme", rep("RustDesk.app", f"{NAME}.app"))
edit("res/osx-dist.sh", rep("RustDesk.app", f"{NAME}.app"))
edit("build.py", chain(
    rep("./build/macos/Build/Products/Release/RustDesk.app", f"./build/macos/Build/Products/Release/{NAME}.app"),
    rep('--volname \\"RustDesk Installer\\"', f'--volname \\"{NAME} Installer\\"'),
    rep("--icon RustDesk.app 200 190 --hide-extension RustDesk.app",
        f"--icon {NAME}.app 200 190 --hide-extension {NAME}.app"),
))

# --- Windows
edit("flutter/windows/runner/Runner.rc", chain(
    rep('"FileDescription", "RustDesk Remote Desktop"', f'"FileDescription", "{NAME} Remote Desktop"'),
    rep('"ProductName", "RustDesk"', f'"ProductName", "{NAME}"'),
))
edit("flutter/windows/runner/main.cpp", rep('std::wstring app_name = L"RustDesk";', f'std::wstring app_name = L"{NAME}";'))
edit("flutter/windows/runner/service_control.h", rep('L"RustDesk service control failed', f'L"{NAME} service control failed'))
edit("libs/portable/Cargo.toml", chain(
    rep('description = "RustDesk Remote Desktop"', f'description = "{NAME} Remote Desktop"'),
    rep('ProductName = "RustDesk"', f'ProductName = "{NAME}"'),
    rep('FileDescription = "RustDesk Remote Desktop"', f'FileDescription = "{NAME} Remote Desktop"'),
))
edit("src/platform/windows.rs", chain(
    rep('"RustDesk service control failed: {}"', f'"{NAME} service control failed: {{}}"'),
    rep('let caption = "RustDesk Output"', f'let caption = "{NAME} Output"'),
))

# --- Linux desktop entries / service description (file names stay)
edit("res/rustdesk.desktop", rep("Name=RustDesk", f"Name={NAME}"))
edit("res/rustdesk-link.desktop", rep("Name=RustDesk", f"Name={NAME}"))
edit("res/rustdesk.service", rep("Description=RustDesk", f"Description={NAME}"))

# --- shared UI / Rust strings
edit("flutter/lib/desktop/widgets/tabbar_widget.dart",
     sub(r'(const Text\(\s*)"RustDesk"', rf'\1"{NAME}"'))
for w in ("linux", "windows", "macos"):
    edit(f"src/whiteboard/{w}.rs", rep('"RustDesk whiteboard"', f'"{NAME} whiteboard"'))
edit("src/auth_2fa.rs", rep('const ISSUER: &str = "RustDesk";', f'const ISSUER: &str = "{NAME}";'))

# --- repository README
README = """# ViraDesk | ویرادسک

نرم‌افزار ریموت دسکتاپ ViraDesk برای ویندوز، اندروید، لینوکس، مک و آیفون.

- اتصال با شناسه و رمز از هر شبکه‌ای (سرور اختصاصی)
- کنترل ماوس و کیبورد، انتقال فایل، کلیپ‌بورد، صدا و چت
- رمزنگاری سرتاسری
- رابط کاربری فارسی و انگلیسی

## دانلود
نسخه‌های آماده در بخش **Releases** همین مخزن قرار می‌گیرند.

## مجوز
AGPL-3.0 — فایل `LICENCE` را ببینید.
"""


def write_readme(s):
    return s if s.startswith("# ViraDesk") else README


edit("README.md", write_readme)

# ================================================================ 3. translations
# Change only the VALUE of ("key", "value") - keys must stay as-is.
ENTRY = re.compile(r'^(\s*\("(?:[^"\\]|\\.)*",\s*")((?:[^"\\]|\\.)*)("\),?\s*)$', re.M)
KEY = re.compile(r'\s*\("((?:[^"\\]|\\.)*)"')


def brand_value(value, name):
    # Android accessibility service label is always Latin
    value = value.replace("RustDesk Input", f"{NAME} Input")
    return value.replace("RustDesk", name)


def brand_lang(name):
    return lambda s: ENTRY.sub(lambda m: m.group(1) + brand_value(m.group(2), name) + m.group(3), s)


for f in sorted((ROOT / "src/lang").glob("*.rs")):
    if f.name == "template.rs":
        continue
    edit(f"src/lang/{f.name}", brand_lang(NAME_FA if f.name == "fa.rs" else NAME))


# English: keys like "Show RustDesk" are displayed as-is when en.rs has no entry -> add one.
def add_missing_en(s):
    keys = set()
    for f in (ROOT / "src/lang").glob("*.rs"):
        for m in ENTRY.finditer(f.read_text(encoding="utf-8")):
            k = KEY.match(m.group(1)).group(1)
            if "RustDesk" in k:
                keys.add(k)
    have = {KEY.match(m.group(1)).group(1) for m in ENTRY.finditer(s)}
    missing = sorted(keys - have)
    if not missing:
        return s
    lines = "".join(f'        ("{k}", "{brand_value(k, NAME)}"),\n' for k in missing)
    return s.replace("    ].iter().cloned().collect();", lines + "    ].iter().cloned().collect();", 1)


edit("src/lang/en.rs", add_missing_en)

# ================================================================ 4. theme
theme = chain(
    sub(r"static const Color grayBg = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color grayBg = Color(0xFF{GRAY_BG});"),
    sub(r"static const Color accent = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color accent = Color(0xFF{BLUE});"),
    sub(r"static const Color accent50 = Color\(0x77[0-9A-Fa-f]{6}\);", f"static const Color accent50 = Color(0x77{BLUE});"),
    sub(r"static const Color accent80 = Color\(0xAA[0-9A-Fa-f]{6}\);", f"static const Color accent80 = Color(0xAA{BLUE});"),
    sub(r"static const Color canvasColor = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color canvasColor = Color(0xFF{DARK_BG});"),
    sub(r"static const Color border = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color border = Color(0xFF{GRAY_BORDER});"),
    sub(r"static const Color idColor = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color idColor = Color(0xFF{ORANGE});"),
    sub(r"static const Color cmIdColor = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color cmIdColor = Color(0xFF{ORANGE});"),
    sub(r"static const Color button = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color button = Color(0xFF{BLUE});"),
    sub(r"static const Color hoverBorder = Color\(0xFF[0-9A-Fa-f]{6}\);", f"static const Color hoverBorder = Color(0xFF{GRAY_HOVER});"),
    lambda s: s if "static const Color orange" in s else s.replace(
        "  static const Color hoverBorder",
        f"  static const Color orange = Color(0xFF{ORANGE});\n"
        f"  static const Color blueDark = Color(0xFF{BLUE_DARK});\n"
        "  static const Color hoverBorder", 1),
    sub(r"primary: Colors\.blue, secondary: accent, background: grayBg\)",
        f"primary: accent, secondary: Color(0xFF{ORANGE}), background: grayBg)"),
    sub(r"primary: Colors\.blue,\n(\s*)secondary: accent,",
        f"primary: accent,\n\\1secondary: Color(0xFF{ORANGE}),"),
    sub(r"Color\(0xFF18191E\)", f"Color(0xFF{DARK_BG})"),
    sub(r"Color\(0xFF24252B\)", f"Color(0xFF{DARK_CARD})"),
    sub(r"MaterialStatePropertyAll\(Color\(0xFF121212\)\)", f"MaterialStatePropertyAll(Color(0xFF{DARK_MENU}))"),
    sub(r"hoverColor: Color\.fromARGB\(255, 224, 224, 224\)", "hoverColor: Color(0xFFE6EBF3)"),
    sub(r"return Color\(0xFF2C8CFF\);", f"return Color(0xFF{BLUE});"),
    sub(r"(OutlineInputBorder\(\n\s*borderRadius: BorderRadius\.circular\()8(\))", r"\g<1>10\2"),
    sub(r"(ElevatedButton\.styleFrom\(\n\s*backgroundColor: MyTheme\.accent,\n\s*shape: RoundedRectangleBorder\(\n\s*borderRadius: BorderRadius\.circular\()8\.0(\))",
        r"\g<1>10.0\2"),
)
edit("flutter/lib/common.dart", theme)

print("changed files:")
for c in changed:
    print("  -", c)
if not changed:
    print("  (nothing - already applied)")
