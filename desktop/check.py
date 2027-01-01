"""Opens the finished app off screen, as GitHub does after making it, and checks that its first page comes up.

    python desktop/check.py dist/Collectionist-1.0.0-x86_64.AppImage
    python desktop/check.py dist/Collectionist-1.0.0-Setup.exe         installs it, opens it, then uninstalls it

It uses a data folder of its own, so it never touches anyone's collections.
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
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QTWEBENGINE_REMOTE_DEBUGGING": str(PORT), "COLLECTIONIST_DATA": str(folder / "data"), "XDG_DATA_HOME": str(folder / "share")}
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
        else:
            title = opens(file, folder)
        if "New collection" not in title or not (folder / "data" / "collections.db").exists():
            sys.exit(f"That isn't the page a new person sees: {title}")


if __name__ == "__main__":
    main()
