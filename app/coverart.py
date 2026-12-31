"""Finds record covers in Cover Art Archive. Only this file talks to it and to MusicBrainz.

MusicBrainz knows which of its releases match a Discogs page or a barcode, and Cover Art Archive
holds their pictures. If that pressing has none, another edition of the same album may. The pictures belong to the artists and labels, and the archive's host allows
"scholarship and research" use, so each cover is kept for the owner's private use only.
"""
import json
import logging
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from app import config

SECONDS_APART = 1.1          # MusicBrainz allows one request a second
TRIES = 6                    # it's often too busy to answer, and asks for another try a second later
REMEMBER_SECONDS = 3600      # so trying again carries on from the answers it already has
MBID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

_turn = threading.Lock()
_last = 0.0
_answers: dict[str, tuple[float, dict]] = {}
_log = logging.getLogger("uvicorn.error")


class NoCover(Exception):
    """Carries a message to show. A drawn cover or your own photo always still works."""


class _ArchiveOnly(urllib.request.HTTPRedirectHandler):
    """The archive passes each picture on to another of its servers. Follow it there and nowhere else."""
    def redirect_request(self, request, fp, code, message, headers, url):
        url = re.sub(r"^http://", "https://", url)
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not re.fullmatch(r"(.+\.)?(archive|coverartarchive|openlibrary)\.org", parts.hostname or ""):
            raise urllib.error.URLError("sent somewhere unexpected")
        return super().redirect_request(request, fp, code, message, headers, url)


_opener = urllib.request.build_opener(_ArchiveOnly)


def ready():
    return bool(config.MUSICBRAINZ_CONTACT)


def _open(url, user_agent, limit):
    """Returns the reply's bytes, or None if there's nothing there."""
    request = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "*/*"})
    try:
        with _opener.open(request, timeout=15) as reply:
            return reply.read(limit)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def _musicbrainz(path, **params):
    global _last
    url = f"https://musicbrainz.org/ws/2/{path}?{urllib.parse.urlencode({**params, 'fmt': 'json'})}"
    if url in _answers and time.monotonic() - _answers[url][0] < REMEMBER_SECONDS:
        return _answers[url][1]
    for tries_left in reversed(range(TRIES)):
        with _turn:   # one at a time, a second apart
            time.sleep(max(0, _last + SECONDS_APART - time.monotonic()))
            _last = time.monotonic()
        try:
            # MusicBrainz requires a way to contact whoever runs the app.
            reply = _open(url, f"Collectionist/{config.VERSION} ( {config.MUSICBRAINZ_CONTACT} )", 5_000_000)
            break
        except urllib.error.HTTPError as error:
            if error.code != 503 or not tries_left:
                raise
            wait = str(error.headers.get("Retry-After") or "")   # in seconds
            time.sleep(min(int(wait), 5) if wait.isdecimal() else 1)
    answer = json.loads(reply) if reply else {}
    while len(_answers) >= 200:
        _answers.pop(next(iter(_answers)), None)   # the oldest
    _answers[url] = (time.monotonic(), answer)
    return answer


def _matches(discogs_id, barcode):
    """MusicBrainz releases for this pressing, surest first."""
    link = _musicbrainz("url", resource=f"https://www.discogs.com/release/{int(discogs_id)}", inc="release-rels")
    for relation in link.get("relations") or []:
        yield (relation.get("release") or {}).get("id")
    digits = re.sub(r"\D", "", barcode)
    if len(digits) >= 8:
        short = digits.lstrip("0")   # the same barcode is written with and without leading zeros
        words = " OR ".join(dict.fromkeys([digits, short, short.zfill(12), short.zfill(13)]))
        for release in _musicbrainz("release", query=f"barcode:({words})", limit=3).get("releases") or []:
            yield release.get("id")


def _plain(text):
    """Spelling differences that don't matter: capitals, accents, punctuation, "&" or "and", and a leading "The"."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    words = [w for w in re.findall(r"\w+", text) if w != "and"]
    if words[1:] and words[0] == "the":
        words = words[1:]
    return " ".join(words) or text.strip()


def _same_album(artist, title):
    """The album in general, whatever the pressing. MusicBrainz calls this a release group."""
    if artist.casefold() == "various":
        artist = "Various Artists"
    if not artist or not title:
        return
    quoted = lambda text: '"' + re.sub(r'(["\\])', r"\\\1", text) + '"'
    found = _musicbrainz("release-group", query=f"releasegroup:{quoted(title)} AND artist:{quoted(artist)}", limit=10).get("release-groups") or []
    found.sort(key=lambda group: group.get("primary-type") != "Album")   # a single can share the album's name
    for group in found:
        credit = "".join(f"{a.get('name') or ''}{a.get('joinphrase') or ''}" for a in group.get("artist-credit") or [])
        if _plain(group.get("title") or "") == _plain(title) and _plain(credit) == _plain(artist):
            yield group.get("id")


def picture(place, size):
    """The front cover as the bytes of an image file, or None. Sizes: 250, 500 or 1200."""
    return _open(f"https://coverartarchive.org/{place}/front-{size}", config.USER_AGENT, config.MAX_UPLOAD_MB * 1024 * 1024 + 1)


def _explained(work):
    """Runs `work`, turning network trouble into a message."""
    if not ready():
        raise NoCover("Cover lookups aren't set up. The server needs a MUSICBRAINZ_CONTACT.")
    try:
        return work()
    except urllib.error.HTTPError as error:
        site = urllib.parse.urlsplit(error.url or "").hostname
        _log.warning("Cover lookup: %s answered with error %s", site, error.code)
        name = "MusicBrainz, which matches covers to records," if site == "musicbrainz.org" else "The cover archive"
        raise NoCover(f"{name} is busy. Try again in a minute." if error.code in (429, 503)
                      else f"{name} had a problem (error {error.code}).") from None
    except (OSError, ValueError, AttributeError):
        raise NoCover("Couldn't reach the cover archive.") from None


def _first_with_cover(kind, mbids, most):
    tried = set()
    for mbid in mbids:
        if isinstance(mbid, str) and MBID.fullmatch(mbid) and mbid not in tried:
            tried.add(mbid)
            if small := picture(f"{kind}/{mbid}", 250):
                return f"{kind}/{mbid}", small
            if len(tried) == most:
                return None


def find(discogs_id, record):
    """Looks for this pressing's cover, then for one from another edition of the same album.

    `record` is what discogs.details gives. Returns (place, small picture). The place is the cover's
    address in the archive. Check `other_edition(place)`: those need a person's OK before saving.
    """
    def work():
        return (_first_with_cover("release", _matches(discogs_id, record["facts"]["barcode"]), 4)
                or _first_with_cover("release-group", _same_album(record["facts"]["artist"], record["title"]), 2))
    if found := _explained(work):
        return found
    raise NoCover("No cover found for this record.")


def other_edition(place):
    return place.startswith("release-group/")


def full(place):
    kind, _, mbid = place.partition("/")
    if kind in ("release", "release-group") and MBID.fullmatch(mbid):
        if data := _explained(lambda: picture(place, 1200)):
            return data
    raise NoCover("No cover found for this record.")
