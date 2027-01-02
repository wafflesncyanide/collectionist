"""Makes the app for the system it's run on, in dist/. Needs requirements-build.txt installed.

    python desktop/build.py --fetch    on Linux, the first time: also gets the two tools listed below
    python desktop/build.py

On Linux it's one file, which only runs on systems at least as new as the one it's made on. So the public one is made on the
oldest system it's meant for, with uv's own Python, as a distribution's Python needs that distribution's libraries.
On Windows it's an installer, made with Inno Setup 6 (https://jrsoftware.org/isinfo.php).
On a Mac it's a disk image, which holds the app and a link to the Applications folder to drag it onto. GitHub makes all three: see apps.yml.
"""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

WORK, OUT = ROOT / "build", ROOT / "dist"
# Both come from the AppImage project. The long number is each file's fingerprint: a file that doesn't match is never used.
TOOLS = {
    "appimagetool": ("https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage",
                     "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"),
    "runtime": ("https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64",
                "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d"),
}


def tool(name, fetch):
    address, fingerprint = TOOLS[name]
    file = WORK / "tools" / name
    if not file.exists():
        if not fetch:
            sys.exit(f"{name} is missing. Run this again with --fetch to get it from {address}")
        file.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(address, timeout=60) as reply:
            content = reply.read()
        if hashlib.sha256(content).hexdigest() != fingerprint:
            sys.exit(f"{address} isn't the file it should be. It wasn't kept.")
        file.write_bytes(content)
    if hashlib.sha256(file.read_bytes()).hexdigest() != fingerprint:
        sys.exit(f"{file} isn't the file it should be. Delete it and run this again with --fetch.")
    file.chmod(0o755)
    return file


def lay_out(program, folder):
    """An AppImage is a folder with the program, a menu entry and an icon, squeezed into one file."""
    from desktop.linux import ENTRY
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(program, folder / "app", symlinks=True)
    (folder / "AppRun").symlink_to("app/collectionist")
    entry = ENTRY.format(file="collectionist", icon="collectionist").replace("TryExec=collectionist\n", "").replace('"collectionist"', "collectionist")
    (folder / "collectionist.desktop").write_text(entry, "utf-8")
    shutil.copy(ROOT / "app/static/icon.svg", folder / "collectionist.svg")
    (folder / ".DirIcon").symlink_to("collectionist.svg")


def package():
    """A folder with the program and everything it needs."""
    subprocess.run([sys.executable, "-m", "PyInstaller", "-y", "--log-level", "ERROR", "--distpath", WORK / "program", "--workpath", WORK / "pyinstaller",
                    ROOT / "desktop" / "collectionist.spec"], check=True)
    return WORK / "program" / "collectionist"


def for_windows(version):
    maker = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Inno Setup 6", "ISCC.exe")
    if not maker.exists():
        sys.exit("Install Inno Setup 6 first, from https://jrsoftware.org/isdl.php")
    package()
    subprocess.run([maker, "/Qp", f"/DVERSION={version}", ROOT / "desktop" / "windows.iss"], check=True)
    return OUT / f"Collectionist-{version}-Setup.exe"


def for_linux(version, fetch):
    maker, runtime = tool("appimagetool", fetch), tool("runtime", fetch)
    lay_out(package(), WORK / "AppDir")
    file = OUT / f"Collectionist-{version}-x86_64.AppImage"
    subprocess.run([maker, "--appimage-extract-and-run", "--no-appstream", "--runtime-file", runtime, WORK / "AppDir", WORK / file.name],
                   check=True, env={**os.environ, "ARCH": "x86_64"})
    os.replace(WORK / file.name, file)   # swapped in whole, so a copy that's open isn't disturbed
    return file


def sign(app):
    """A Mac refuses an app whose signature is broken. This one only shows that the app is whole, not who made it.
    Each part is signed before what's around it, which records its signature, and checked straight away, so if one is wrong the log says which."""
    parts = [x for x in app.rglob("*") if x.suffix in (".app", ".framework") and x.is_dir() and not x.is_symlink()]
    for part in [*sorted(parts, key=lambda x: len(x.parts), reverse=True), app]:
        for command in (["--force", "--sign", "-"], ["--verify", "--deep", "--strict"]):
            done = subprocess.run(["codesign", *command, part], capture_output=True, text=True)
            if done.returncode:
                inside = [str(x) for x in sorted(app.rglob("QtWebEngineCore.framework/Versions/*/*"))]
                sys.exit("\n".join([f"The signature of {part} is broken.", done.stderr, "The web engine has:", *inside]))


def for_mac(version):
    from desktop import mac
    mac.tidy()
    package()
    sign(WORK / "program" / "Collectionist.app")
    disk = WORK / "disk"
    shutil.rmtree(disk, ignore_errors=True)
    disk.mkdir()
    shutil.move(WORK / "program" / "Collectionist.app", disk)
    (disk / "Applications").symlink_to("/Applications")
    file = OUT / f"Collectionist-{version}-Mac.dmg"
    command = ["hdiutil", "create", "-volname", "Collectionist", "-srcfolder", disk, "-format", "ULMO", "-ov", file]
    for _ in range(4):   # it sometimes says something is busy, such as when the system is still looking through the new files
        if subprocess.run(command).returncode == 0:
            return file
        time.sleep(5)
    subprocess.run(command, check=True)
    return file


def main():
    options = argparse.ArgumentParser(description="Makes the app for the system this is run on.")
    options.add_argument("--fetch", action="store_true", help="on Linux, get the two tools it needs, if they're missing")
    fetch = options.parse_args().fetch
    if (sys.platform, platform.machine()) not in (("linux", "x86_64"), ("win32", "AMD64"), ("darwin", "arm64")):
        sys.exit("This only makes the app for 64-bit PCs running Linux or Windows, and Macs with an Apple chip, and has to be run on one.")
    from app.config import VERSION
    OUT.mkdir(exist_ok=True)
    file = for_windows(VERSION) if sys.platform == "win32" else for_mac(VERSION) if sys.platform == "darwin" else for_linux(VERSION, fetch)
    print(f"{file}: {file.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
