"""What only a Mac needs."""
from importlib.util import find_spec
from pathlib import Path


def tidy(qt=None):
    """Each time Qt's web engine starts, it leaves an empty folder inside itself, among its versions. A Mac takes that for a broken version,
    which spoils the app's signature, and PyInstaller takes it for the newest one. So it's removed before packaging, and when the app
    opens and closes. Only an empty folder can be removed this way."""
    qt = qt or Path(find_spec("PySide6").submodule_search_locations[0])
    try:
        (qt / "Qt" / "lib" / "QtWebEngineCore.framework" / "Versions" / "Resources").rmdir()
    except OSError:
        pass   # it isn't there, or the app is somewhere that can't be changed
