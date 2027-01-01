"""Opens the finished app, as GitHub does after making it, and checks that its first page comes up.

    python desktop/check.py dist/Collectionist-1.1.0-x86_64.AppImage
    python desktop/check.py dist/Collectionist-1.1.0-Setup.exe         installs it, opens it, then uninstalls it
    python desktop/check.py dist/Collectionist-1.1.0-Mac.dmg           copies the app out, checks its signature and opens it

It's off screen, except on a Mac. It uses a data folder of its own, so it never touches anyone's collections.
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

SECONDS = 90   # the first time can be slow
PORT = 9347
SILENT = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]


def opens(program, folder):
    """Returns the name of the first page, which the app only shows to its own window."""
    env = {**os.environ, **({} if sys.platform == "darwin" else {"QT_QPA_PLATFORM": "offscreen"}), "QTWEBENGINE_REMOTE_DEBUGGING": str(PORT), "COLLECTIONIST_DATA": str(folder / "data"), "XDG_DATA_HOME": str(folder / "share")}
    running = subprocess.Popen([program], env=env, **({} if os.name == "nt" else {"start_new_session": True}))
    started = time.monotonic()
    try:
        while time.monotonic() - started < SECONDS and running.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2) as reply:
                    for page in json.load(reply):
                        if page["type"] == "page" and "Collectionist" in page["title"]:
                            print(f"Opened in {time.monotonic() - started:.1f} seconds: {page['title']}")
                            return page["title"]
            except OSError:
                pass
            time.sleep(.2)
        log = folder / "data" / "collectionist.log"
        sys.exit(f"It didn't open. It {'is still running' if running.poll() is None else f'stopped with {running.returncode}'}.\n{log.read_text('utf-8') if log.exists() else 'There is no log.'}")
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(running.pid)], capture_output=True)
        else:
            os.killpg(running.pid, signal.SIGTERM)
        running.wait(20)


def from_disk_image(file, folder):
    """Does what someone does by dragging the app to their Applications folder."""
    disk, app = folder / "disk", folder / "Collectionist.app"
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", disk, file], check=True, stdout=subprocess.DEVNULL)
    try:
        subprocess.run(["ditto", disk / app.name, app], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", "-force", disk], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
    print(f"{sum(f.stat().st_size for f in app.rglob('*') if f.is_file() and not f.is_symlink()) / 1e6:.0f} MB once it's copied")
    return app / "Contents" / "MacOS" / "collectionist"


def main():
    file = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        folder = Path(folder)
        if file.name.endswith("-Setup.exe"):
            home = Path(os.environ["LOCALAPPDATA"], "Programs", "Collectionist")
            if home.exists():
                sys.exit("Collectionist is already installed here. This would uninstall it.")
            subprocess.run([file, *SILENT], check=True)
            title = opens(home / "collectionist.exe", folder)
            time.sleep(2)   # until Windows lets go of its files
            subprocess.run([home / "unins000.exe", *SILENT], check=True)
            for _ in range(100):   # it carries on by itself for a moment
                if not (home / "collectionist.exe").exists():
                    break
                time.sleep(.2)
            else:
                sys.exit("It didn't uninstall.")
        elif file.suffix == ".dmg":
            title = opens(from_disk_image(file, folder), folder)
        else:
            title = opens(file, folder)
        if "New collection" not in title or not (folder / "data" / "collections.db").exists():
            sys.exit(f"That isn't the page a new person sees: {title}")


if __name__ == "__main__":
    main()
