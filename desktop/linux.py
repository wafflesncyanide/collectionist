"""What the packaged app needs on Linux, where every distribution is a little different."""
import os
import ssl
import sys
from pathlib import Path

ENTRY = """[Desktop Entry]
Type=Application
Name=Collectionist
Comment=Keep track of what you collect
Exec="{file}"
TryExec={file}
Icon={icon}
Terminal=false
Categories=Office;Database;
StartupWMClass=collectionist
"""
# Where distributions keep the list of trusted certificates.
CERTIFICATES = ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem", "/etc/ssl/ca-bundle.pem", "/etc/ssl/cert.pem")


def get_ready():
    if getattr(sys, "frozen", False):
        _use_own_libraries_only_here()
        _find_certificates()
    if not can_sandbox():
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    if file := os.environ.get("APPIMAGE"):
        try:
            add_to_menu(Path(file))
        except OSError:
            pass   # it still works without


def _use_own_libraries_only_here():
    """The package points programs at its own libraries. Ones it opens, such as the browser, need the system's."""
    before = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if before:
        os.environ["LD_LIBRARY_PATH"] = before
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def _find_certificates():
    """The package's own idea of where they are comes from the system it was made on."""
    usual = ssl.get_default_verify_paths()
    if not (usual.cafile or "SSL_CERT_FILE" in os.environ):
        if found := next((file for file in CERTIFICATES if os.path.exists(file)), None):
            os.environ["SSL_CERT_FILE"] = found


def can_sandbox():
    """Qt's web engine shuts its pages away from the rest of the computer, but Ubuntu 24 and later don't let unpackaged apps do that,
    and then it won't start at all. Going without is reasonable here, because the window only ever shows the app's own pages."""
    def setting(name):
        try:
            return Path("/proc/sys", name).read_text("utf-8").strip()
        except OSError:
            return None
    return setting("kernel/apparmor_restrict_unprivileged_userns") != "1" and setting("kernel/unprivileged_userns_clone") != "0" and setting("user/max_user_namespaces") != "0"


def add_to_menu(file):
    """Puts the app in the menu, and keeps that right if the file is moved. `TryExec` hides it again once the file is deleted."""
    if any(c in str(file) for c in '"\\`$%\n'):   # these mean something else in a menu entry
        return
    shared = os.environ.get("XDG_DATA_HOME", "")
    shared = Path(shared) if os.path.isabs(shared) else Path.home() / ".local" / "share"
    drawing = (Path(__file__).resolve().parent.parent / "app" / "static" / "icon.svg").read_text("utf-8")
    icon = shared / "icons/hicolor/scalable/apps/collectionist.svg"
    # The entry has the icon's whole path, because a menu that's already running may not look in a folder that's just been made.
    for target, content in ((icon, drawing), (shared / "applications/collectionist.desktop", ENTRY.format(file=file, icon=icon))):
        if not target.exists() or target.read_text("utf-8") != content:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, "utf-8")
