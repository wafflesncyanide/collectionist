# Credits

Collectionist is under the [GNU Affero General Public License, version 3](LICENSE). It relies on these projects, which keep their own licenses.

## Software

| Project | License |
|---|---|
| Python | PSF |
| FastAPI, Pydantic, AnyIO, h11, argon2-cffi | MIT |
| Starlette, Uvicorn, Jinja2, MarkupSafe, Click, idna | BSD |
| python-multipart, zxing-cpp, OpenTelemetry API | Apache 2.0 |
| cryptography | Apache 2.0 or BSD |
| Pillow | MIT-CMU |
| Qt and PySide6, in the desktop app only | LGPL 3, and the web engine includes Chromium, which is BSD and others |
| PyInstaller, which packages the desktop app | GPL 2 or later, with an exception for the apps it packages |
| Inno Setup, which makes the Windows installer | [Its own license](https://jrsoftware.org/files/is/license.txt) |
| pillow-heif | BSD, including libheif and libde265 (LGPL 3) and x265 (GPL 2 or later) |

The desktop app uses Qt unchanged, as separate files you can replace. Its code: [Qt](https://code.qt.io), [PySide6](https://code.qt.io/cgit/pyside/pyside-setup.git/).

pillow-heif reads iPhone photos. Because of x265, anyone sharing a ready-made image of this app has to follow the GPL for the whole image. The app's own license allows that. Their code: [pillow-heif](https://github.com/bigcat88/pillow_heif), [libheif](https://github.com/strukturag/libheif), [libde265](https://github.com/strukturag/libde265) and [x265](https://bitbucket.org/multicoreware/x265_git).

## Information

| For | Source | License or terms |
|---|---|---|
| Books and covers | [Open Library](https://openlibrary.org) | [Open Library's terms](https://openlibrary.org/developers/api) |
| Records | [Discogs](https://www.discogs.com) | [API terms](https://support.discogs.com/hc/en-us/articles/360009334593) |
| Record covers | [MusicBrainz](https://musicbrainz.org) and [Cover Art Archive](https://coverartarchive.org) | Covers belong to the artists and labels |
| Magic checklists | [MTGJSON](https://mtgjson.com) | [MIT](https://mtgjson.com/license/) |
| Pokémon and Cyberpunk checklists | [Trading Card Dex](https://github.com/tradingcarddex) | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Basketball checklists | [basketball.cards](https://basketball.cards/checklists/) | [CC0](https://creativecommons.org/publicdomain/zero/1.0/) |

None of this information comes with the app. It's fetched when someone looks something up or loads a game.
