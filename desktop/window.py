"""The desktop app: a window that shows the app's own pages. Run it with: python -m desktop.window"""
import hashlib
import os
import sys
from pathlib import Path

import shiboken6
from PySide6.QtCore import QCameraPermission, QLockFile, QSettings, QStandardPaths, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEnginePermission, QWebEngineProfile, QWebEngineUrlRequestInterceptor
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox, QStyle, QToolBar

from desktop import service

ICON = Path(__file__).resolve().parent.parent / "app" / "static" / "icon.svg"


def origin(url):
    return (url.scheme(), url.host(), url.port())


class Keys(QWebEngineUrlRequestInterceptor):
    """Adds the private key to requests to the app itself, and to no others."""
    def __init__(self, home, key, parent):
        super().__init__(parent)
        self.home, self.key = origin(home), key.encode()

    def interceptRequest(self, info):
        if origin(info.requestUrl()) == self.home:
            info.setHttpHeader(b"X-Window-Key", self.key)


class Outside(QWebEnginePage):
    """Stands in for a new tab. Whatever it's asked to open goes to the usual browser."""
    def acceptNavigationRequest(self, url, kind, is_main):
        open_outside(url)
        self.deleteLater()
        return False


def open_outside(url):
    if url.scheme() in ("http", "https", "mailto"):
        QDesktopServices.openUrl(url)


class Page(QWebEnginePage):
    def __init__(self, profile, home, parent):
        super().__init__(profile, parent)
        self.home = origin(home)
        self.permissionRequested.connect(self.allow_camera)

    def acceptNavigationRequest(self, url, kind, is_main):
        if not is_main or origin(url) == self.home or url.scheme() in ("about", "data", "blob"):
            return True
        open_outside(url)
        return False

    def createWindow(self, kind):
        return Outside(self.profile(), self)

    def allow_camera(self, permission):
        """Only the app's own scanning page asks, and only for the camera."""
        if origin(permission.origin()) == self.home and permission.permissionType() == QWebEnginePermission.PermissionType.MediaVideoCapture:
            self.ask_the_system(QWebEnginePermission(permission))   # a copy, because this one is gone once we return
        else:
            permission.deny()

    def ask_the_system(self, permission):
        """A Mac asks the person the first time. If they say no, the page finds no camera, and offers a photo instead. Elsewhere nothing is asked."""
        application, camera = QApplication.instance(), QCameraPermission()
        if application.checkPermission(camera) == Qt.PermissionStatus.Undetermined:
            application.requestPermission(camera, self, lambda _: permission.grant())
        else:
            permission.grant()


class Window(QMainWindow):
    def __init__(self, running):
        super().__init__()
        self.setWindowTitle("Collectionist")
        home = QUrl(running.address)
        # A profile keeps things like dark mode. Pages are never kept, so nothing old is shown.
        self.profile = QWebEngineProfile("collectionist", self)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        self.keys = Keys(home, running.key, self)   # has to be kept here, or Python throws it away
        self.profile.setUrlRequestInterceptor(self.keys)
        self.profile.downloadRequested.connect(self.save_file)
        self.view = QWebEngineView(self)
        self.page = Page(self.profile, home, self)
        self.view.setPage(self.page)
        self.view.titleChanged.connect(lambda title: self.setWindowTitle(title.replace(" · ", " - ") or "Collectionist"))
        self.page.renderProcessTerminated.connect(lambda *_: self.view.reload())
        self.setCentralWidget(self.view)
        self.add_buttons(home)
        self.saved = QSettings("Collectionist", "window")
        if not self.restoreGeometry(self.saved.value("geometry") or b""):
            self.resize(1180, 820)
        self.view.load(home)

    def add_buttons(self, home):
        bar = QToolBar("Navigation", self)
        bar.setMovable(False)
        bar.toggleViewAction().setVisible(False)
        self.addToolBar(bar)
        action, icon = QWebEnginePage.WebAction, QStyle.StandardPixmap
        for name, which, picture, keys in (("Back", action.Back, icon.SP_ArrowBack, QKeySequence.StandardKey.Back), ("Forward", action.Forward, icon.SP_ArrowForward, QKeySequence.StandardKey.Forward),
                                           ("Reload", action.Reload, icon.SP_BrowserReload, QKeySequence.StandardKey.Refresh)):
            button = self.view.pageAction(which)
            button.setIcon(self.style().standardIcon(picture))
            button.setText(name)
            button.setShortcuts(keys)
            bar.addAction(button)
        for keys, change in ((["Ctrl++", "Ctrl+="], .1), (["Ctrl+-"], -.1), (["Ctrl+0"], 0)):
            zoom = self.addAction("Zoom")
            zoom.setShortcuts(keys)
            zoom.triggered.connect(lambda _=False, by=change: self.view.setZoomFactor(min(3, max(.5, self.view.zoomFactor() + by)) if by else 1))
        leave = self.addAction("Quit")
        leave.setShortcuts(["Ctrl+Q"])
        leave.triggered.connect(self.close)

    def save_file(self, download):
        """Exports and the like. Asks where to put them."""
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        chosen, _ = QFileDialog.getSaveFileName(self, "Save", os.path.join(folder, download.downloadFileName()))
        if chosen:
            download.setDownloadDirectory(os.path.dirname(chosen))
            download.setDownloadFileName(os.path.basename(chosen))
            download.accept()
        else:
            download.cancel()

    def show_again(self):
        self.setWindowState(self.windowState() & ~self.windowState().WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event):
        self.saved.setValue("geometry", self.saveGeometry())
        event.accept()

    def finish(self):
        """Qt wants the page gone before the profile it uses."""
        self.view.setPage(None)
        shiboken6.delete(self.page)


def wake(name):
    """Asks a copy that's already open to come forward."""
    other = QLocalSocket()
    other.connectToServer(name)
    return other.waitForConnected(1000)


def main():
    application = QApplication(sys.argv)
    application.setApplicationName("Collectionist")
    application.setDesktopFileName("collectionist")
    if sys.platform != "darwin":   # a Mac uses the one the app was packaged with
        application.setWindowIcon(QIcon(str(ICON)))
    folder = service.data_folder()
    try:
        service.prepare(folder)
    except OSError as error:
        QMessageBox.critical(None, "Collectionist", f"Collectionist can't use its folder, {folder}. {error}")
        return 1

    # Two copies must never use the same data at once.
    name = "collectionist-" + hashlib.sha256(str(folder).encode()).hexdigest()[:16]
    lock = QLockFile(str(folder / "open.lock"))
    lock.setStaleLockTime(0)   # it's only stale if the program that made it has gone
    if not lock.tryLock(100):
        if not wake(name):
            QMessageBox.information(None, "Collectionist", "Collectionist is already open.")
        return 0
    try:
        running = service.Service(folder)
    except service.CannotStart as problem:
        QMessageBox.critical(None, "Collectionist", str(problem))
        return 1

    window = Window(running)
    QLocalServer.removeServer(name)   # left behind if it was cut off last time
    door = QLocalServer()
    door.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    door.newConnection.connect(lambda: (door.nextPendingConnection().deleteLater(), window.show_again()))
    door.listen(name)
    window.show()
    result = application.exec()
    window.finish()
    running.stop()
    lock.unlock()
    return result


if __name__ == "__main__":
    sys.exit(main())
