#!/usr/bin/env python3
"""ViraDesk branding for a RustDesk fork.

Run from the repo root:  python3 viradesk/apply_viradesk.py
- App name: ViraDesk (Persian UI: ویرادسک)
- Theme: modern blue / orange / gray
Idempotent: running twice changes nothing the second time.
"""
import re
import sys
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


def chain(*fns):
    def run(s):
        for f in fns:
            s = f(s)
        return s
    return run


# ---------------------------------------------------------------- 1. name
# hbb_common is a git submodule, so APP_NAME is set at startup instead.
# load_custom_client() runs first in every entry point (desktop, service, mobile ffi).
MARK = "// viradesk-app-name"
def inject_app_name(s):
    if MARK in s:
        return s
    return s.replace(
        "pub fn load_custom_client() {\n",
        "pub fn load_custom_client() {\n"
        f"    *hbb_common::config::APP_NAME.write().unwrap() = \"{NAME}\".to_owned(); {MARK}\n",
        1,
    )
edit("src/common.rs", inject_app_name)

edit("flutter/android/app/src/main/AndroidManifest.xml", chain(
    sub(r'android:label="RustDesk"', f'android:label="{NAME}"'),
    sub(r'android:label="RustDesk Input"', f'android:label="{NAME} Input"'),
))
edit("flutter/ios/Runner/Info.plist", sub(r"<string>RustDesk</string>", f"<string>{NAME}</string>"))
edit("flutter/macos/Runner/Configs/AppInfo.xcconfig", sub(r"PRODUCT_NAME = RustDesk", f"PRODUCT_NAME = {NAME}"))
edit("flutter/windows/runner/Runner.rc", chain(
    sub(r'"FileDescription", "RustDesk Remote Desktop"', f'"FileDescription", "{NAME} Remote Desktop"'),
    sub(r'"ProductName", "RustDesk"', f'"ProductName", "{NAME}"'),
))
edit("flutter/windows/runner/main.cpp", sub(r'std::wstring app_name = L"RustDesk";', f'std::wstring app_name = L"{NAME}";'))

# Translations: change only the VALUE of ("key", "value") — keys must stay as-is.
ENTRY = re.compile(r'^(\s*\("(?:[^"\\]|\\.)*",\s*")((?:[^"\\]|\\.)*)("\),?\s*)$', re.M)
KEEP = ("RustDesk Server Pro", "RustDesk OSS")  # server product names stay


def brand_value(value, name):
    for i, k in enumerate(KEEP):
        value = value.replace(k, f"\x00{i}\x00")
    # Android accessibility service label is always Latin
    value = value.replace("RustDesk Input", f"{NAME} Input")
    value = value.replace("RustDesk", name)
    for i, k in enumerate(KEEP):
        value = value.replace(f"\x00{i}\x00", k)
    return value


def brand_lang(name):
    return lambda s: ENTRY.sub(lambda m: m.group(1) + brand_value(m.group(2), name) + m.group(3), s)


for f in sorted((ROOT / "src/lang").glob("*.rs")):
    if f.name in ("template.rs",):
        continue
    edit(f"src/lang/{f.name}", brand_lang(NAME_FA if f.name == "fa.rs" else NAME))

# English: keys like "Show RustDesk" are shown as-is when en.rs has no entry -> add one.
def add_missing_en(s):
    keys = set()
    for f in (ROOT / "src/lang").glob("*.rs"):
        for m in ENTRY.finditer(f.read_text(encoding="utf-8")):
            key = re.match(r'\s*\("((?:[^"\\]|\\.)*)"', m.group(1)).group(1)
            if "RustDesk" in key:
                keys.add(key)
    have = {re.match(r'\s*\("((?:[^"\\]|\\.)*)"', m.group(1)).group(1) for m in ENTRY.finditer(s)}
    missing = sorted(k for k in keys - have if not any(x in k for x in KEEP))
    if not missing:
        return s
    lines = "".join(f'        ("{k}", "{brand_value(k, NAME)}"),\n' for k in missing)
    return s.replace("    ].iter().cloned().collect();", lines + "    ].iter().cloned().collect();", 1)
edit("src/lang/en.rs", add_missing_en)

# ---------------------------------------------------------------- 2. theme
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
    # extra palette entries
    lambda s: s if "static const Color orange" in s else s.replace(
        "  static const Color hoverBorder",
        f"  static const Color orange = Color(0xFF{ORANGE});\n"
        f"  static const Color blueDark = Color(0xFF{BLUE_DARK});\n"
        "  static const Color hoverBorder", 1),
    # color schemes: blue primary, orange secondary
    sub(r"primary: Colors\.blue, secondary: accent, background: grayBg\)",
        f"primary: accent, secondary: Color(0xFF{ORANGE}), background: grayBg)"),
    sub(r"primary: Colors\.blue,\n(\s*)secondary: accent,",
        f"primary: accent,\n\\1secondary: Color(0xFF{ORANGE}),"),
    # dark mode grays
    sub(r"Color\(0xFF18191E\)", f"Color(0xFF{DARK_BG})"),
    sub(r"Color\(0xFF24252B\)", f"Color(0xFF{DARK_CARD})"),
    sub(r"MaterialStatePropertyAll\(Color\(0xFF121212\)\)", f"MaterialStatePropertyAll(Color(0xFF{DARK_MENU}))"),
    # light hover in gray-blue
    sub(r"hoverColor: Color\.fromARGB\(255, 224, 224, 224\)", "hoverColor: Color(0xFFE6EBF3)"),
    # default avatar color
    sub(r"return Color\(0xFF2C8CFF\);", f"return Color(0xFF{BLUE});"),
    # rounder, more modern inputs & buttons
    sub(r"(OutlineInputBorder\(\n\s*borderRadius: BorderRadius\.circular\()8(\))", r"\g<1>10\2"),
    sub(r"(ElevatedButton\.styleFrom\(\n\s*backgroundColor: MyTheme\.accent,\n\s*shape: RoundedRectangleBorder\(\n\s*borderRadius: BorderRadius\.circular\()8\.0(\))",
        r"\g<1>10.0\2"),
)
edit("flutter/lib/common.dart", theme)

print("changed files:")
for c in changed:
    print("  -", c)
if not changed:
    print("  (nothing — already applied)")
