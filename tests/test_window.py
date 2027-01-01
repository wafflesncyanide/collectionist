"""Drives the desktop app's real window, off screen except on a Mac. Skipped unless requirements-desktop.txt is installed."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWebEngineWidgets", exc_type=ImportError)

DRIVE = r"""
import json, os, subprocess, sys
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWidgets import QFileDialog
from desktop import window

saved = os.environ["COLLECTIONIST_DATA"] + "/saved.csv"
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (saved, ""))
found = {"outside": [], "woken": 0}
window.open_outside = lambda url: found["outside"].append(url.toString())


SHOW_CAMERA = "setInterval(() => document.title = cameras.options.length + ' ' + stream?.getVideoTracks()[0].label, 50)"


class Driven(window.Window):
    def __init__(self, running):
        super().__init__(running)
        self.loaded = False
        self.view.loadStarted.connect(lambda: setattr(self, "loaded", False))
        self.view.loadFinished.connect(lambda ok: setattr(self, "loaded", True))
        js = lambda code: self.page.runJavaScript(code + "; 1")
        note = lambda name, value: found.__setitem__(name, value)
        path = lambda: self.view.url().path()
        open_second = lambda: setattr(self, "second", subprocess.Popen([sys.executable, "-m", "desktop.window"]))
        # Each waits until its check is true, then does the next thing.
        self.steps = [
            (lambda: path() == "/collections/new" and "New collection" in self.view.title(), lambda: js("document.querySelector('input[name=starter]').click(); [...document.forms].find(f => new URL(f.action).pathname == '/collections').requestSubmit()")),
            # Three made-up cameras. The one picked has to be used again next time.
            (lambda: path() == "/collections/1", lambda: self.view.load(QUrl(running.address + "/collections/1/scan"))),
            (lambda: path().endswith("/scan"), lambda: js(SHOW_CAMERA)),
            (lambda: self.view.title() == "3 fake_device_0", lambda: js("cameras.selectedIndex = 2; cameras.dispatchEvent(new Event('change'))")),
            (lambda: self.view.title() == "3 fake_device_2", lambda: self.view.load(QUrl(running.address + "/collections/1/scan?wanted=1"))),
            (lambda: self.view.url().hasQuery(), lambda: js(SHOW_CAMERA)),
            (lambda: self.view.title() == "3 fake_device_2", lambda: js("location.href = '/collections/1/export'")),
            (lambda: os.path.exists(saved), lambda: self.view.load(QUrl(running.address + "/about"))),
            (lambda: "About" in self.view.title(), lambda: js("document.querySelector('a[target=_blank]').click()")),
            (lambda: len(found["outside"]) == 1, lambda: js("location.href = 'https://example.com/leaving'")),
            (lambda: len(found["outside"]) == 2, lambda: (note("stayed", path()), self.view.back())),
            (lambda: path() == "/collections/1/scan", open_second),
            (lambda: self.second.poll() is not None and found["woken"], lambda: (note("second", self.second.returncode), self.close())),
        ]
        self.timer = QTimer(self, interval=100, timeout=self.next)
        self.timer.start()
        QTimer.singleShot(25_000, lambda: (note("stuck", [len(self.steps), path(), self.view.title()]), self.close()))

    def next(self):
        if self.steps and self.loaded and self.steps[0][0]():
            self.steps.pop(0)[1]()

    def show_again(self):
        found["woken"] += 1


window.Window = Driven
found["exit"] = window.main()
print("FOUND " + json.dumps(found))
"""


def test_the_window(tmp_path):
    env = {**os.environ, **({} if sys.platform == "darwin" else {"QT_QPA_PLATFORM": "offscreen"}), "QTWEBENGINE_CHROMIUM_FLAGS": "--use-fake-device-for-media-stream=device-count=3", "COLLECTIONIST_DATA": str(tmp_path / "data"), "XDG_CONFIG_HOME": str(tmp_path / "config"), "XDG_DATA_HOME": str(tmp_path / "share")}
    done = subprocess.run([sys.executable, "-c", DRIVE], cwd=Path(__file__).parent.parent, env=env, capture_output=True, text=True, timeout=50)
    line = next((x for x in done.stdout.splitlines() if x.startswith("FOUND ")), None)
    assert line, done.stderr[-3000:]
    found = json.loads(line[6:])
    assert "stuck" not in found, (found, done.stderr[-2000:])
    assert found["exit"] == found["second"] == 0 and found["stayed"] == "/about"
    assert found["outside"] == ["https://www.gnu.org/licenses/agpl-3.0.html", "https://example.com/leaving"]
    assert "Title" in (tmp_path / "data" / "saved.csv").read_text("utf-8")
    assert "Expect troubles" not in done.stderr
