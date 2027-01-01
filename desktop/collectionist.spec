# What goes in the packaged app. PyInstaller reads this; build.py runs it.
import re
import sys
from pathlib import Path

from PyInstaller.depend import bindepend

ROOT = Path(SPECPATH).parent
data = [(str(ROOT / "app" / name), f"app/{name}") for name in ("templates", "static", "migrations", "starters")]
data += [(str(ROOT / name), ".") for name in ("LICENSE", "CREDITS.md")]

found = Analysis([str(ROOT / "desktop" / "start.py")], pathex=[str(ROOT)], datas=data, excludes=["tkinter", "readline", "curses", "pytest", "PIL.ImageQt", "PIL.ImageTk"])

# Parts of Qt that come along but aren't used. The window only needs a toolbar, file dialogs and the web engine.
# Its files are in PySide6/Qt on Linux and Macs, and in PySide6 itself on Windows.
LEAVE_OUT = re.compile(r"PySide6/(Qt/)?(qml/|translations/(?!qtwebengine_locales/en-US)|resources/.*(debug|devtools)"
                       r"|plugins/(?!platforms/|platformthemes/libqxdg|permissions/|platforminputcontexts/(?!libqtvirtual)|wayland|xcbglintegrations|egldeviceintegrations|imageformats|iconengines|styles|tls))")
found.binaries = [x for x in found.binaries if not LEAVE_OUT.search(x[0].replace("\\", "/"))]
found.datas = [x for x in found.datas if not LEAVE_OUT.search(x[0].replace("\\", "/"))]

# Every Linux desktop has these, and its own work best: they have to match its graphics drivers, fonts, sound and so on.
FROM_THE_SYSTEM = re.compile(r"lib(stdc\+\+|gcc_s|gbm|drm|X11|X11-xcb|Xau|Xcomposite|Xdamage|Xdmcp|Xext|Xfixes|Xrandr|Xrender|Xtst|xkbfile|xcb|xcb-(glx|randr|render|shape|shm|sync|xfixes|xkb)"
                             r"|asound|dbus-1|expat|fontconfig|freetype|glib-2\.0|gthread-2\.0|pcre2-8|png16|brotli\w+|systemd|udev|z|mvec|nspr4|nss3|nssutil3|plc4|plds4|smime3)\.so")


def is_library(entry):   # and not one of Python's own modules, which nothing seems to load
    name, _, kind = entry
    if sys.platform == "win32":
        return Path(name).name.startswith("Qt6")
    return "/Qt/lib/" in name or kind == "BINARY" and "/" not in name and not name.startswith("libpython")


# Of the libraries, keep only those that something left still loads. On a Mac each one is a folder that's signed as a whole, so they all stay.
if sys.platform == "linux":
    found.binaries = [x for x in found.binaries if "/" in x[0] or not FROM_THE_SYSTEM.match(x[0])]
if sys.platform != "darwin":
    by_name = {Path(x[0]).name.lower(): x for x in found.binaries if is_library(x)}
    todo, wanted = [x[1] for x in found.binaries if not is_library(x)], set()
    while todo:
        for name, _ in bindepend.get_imports(todo.pop()):
            name = Path(name).name.lower()
            if name in by_name and name not in wanted:
                wanted.add(name)
                todo.append(by_name[name][1])
    found.binaries = [x for x in found.binaries if not is_library(x) or Path(x[0]).name.lower() in wanted]
    found.datas = [x for x in found.datas if x[2] != "SYMLINK" or Path(x[0]).name.lower() in wanted or "/Qt/lib/" not in x[0] and ".so" not in x[0]]

program = EXE(PYZ(found.pure), found.scripts, exclude_binaries=True, name="collectionist", console=False, icon=str(ROOT / "desktop" / "icon.ico"))
folder = COLLECT(program, found.binaries, found.datas, name="collectionist")

if sys.platform == "darwin":
    # Qt needs a system at least this new. The two sentences are shown when the Mac asks if the app may do these things, and it can't without them.
    version = re.search(r'^VERSION = "(.+?)"', (ROOT / "app" / "config.py").read_text("utf-8"), re.M)[1]
    BUNDLE(folder, name="Collectionist.app", icon=str(ROOT / "desktop" / "icon.icns"), version=version, bundle_identifier="io.github.wafflesncyanide.collectionist", info_plist={
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": "14.4",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSCameraUsageDescription": "Collectionist uses the camera to scan barcodes.",
        "NSLocalNetworkUsageDescription": "Collectionist uses your network to sync with your own server, if you connect it to one.",
    })
