"""Finds records on Discogs. Only this file talks to it.

Its API terms (read 2026-12-27) call titles, labels, barcodes and similar facts CC0, meaning no
rights reserved. Those go into the form for someone to check and save as their own record.
Pictures are "Restricted Data", and nothing from the API may be shown once it's six hours old.
So pictures are only shown while choosing a pressing, straight from Discogs, and never saved.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from app import config
from app.facts import LookupFailed

NAME = "Discogs"
ID = re.compile(r"[0-9]{1,12}")
API = "https://api.discogs.com"
PER_MINUTE = 50              # Discogs is said to allow about 60 with a token
CACHE_SECONDS, CACHE_SIZE = 3600, 200   # must stay well under six hours
PERSONAL_SECONDS = 300       # want lists change more often

# What a field can be filled in from.
FACTS = {"artist": "Artist", "label": "Label", "catno": "Catalog number", "year": "Year", "genre": "Genre",
         "style": "Style", "speed": "Speed", "country": "Country", "barcode": "Barcode"}

_lock = threading.Lock()
_calls: list[float] = []
_cache: dict[tuple[str, str], tuple[float, dict]] = {}   # by token too, so one person's list never reaches another


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):   # so the token can never be sent to another site
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def ready():
    return bool(config.DISCOGS_TOKEN)


def _fetch(url, token):
    request = urllib.request.Request(url, headers={
        "User-Agent": config.USER_AGENT, "Authorization": f"Discogs token={token}"})
    with _opener.open(request, timeout=10) as reply:
        return json.loads(reply.read(5_000_000))


def _get(path, own_token="", **params):
    """Uses the server's token, or someone's own for things only they may see."""
    if not own_token and not ready():
        raise LookupFailed("Discogs isn't set up yet. An admin can add a token in Settings." if not config.WINDOW_KEY else "Discogs isn't set up yet. Add your token in Settings.")
    token = own_token or config.DISCOGS_TOKEN
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    key, now = (token, url), time.monotonic()
    with _lock:
        if key in _cache and now - _cache[key][0] < (PERSONAL_SECONDS if own_token else CACHE_SECONDS):
            return _cache[key][1]
        _calls[:] = [t for t in _calls if now - t < 60]
        if len(_calls) >= PER_MINUTE:
            raise LookupFailed("That's a lot of searches at once. Try again in a minute.")
        _calls.append(now)
    try:
        answer = _fetch(url, token)
        if not isinstance(answer, dict):
            raise ValueError
    except urllib.error.HTTPError as error:
        raise LookupFailed({401: "Discogs didn't accept your token. Generate a new one there and save that instead." if own_token
                                 else "Discogs didn't accept the token. " + ("Check it in Settings." if config.WINDOW_KEY else "An admin can check it in Settings."),
                            404: "Discogs couldn't find that list." if own_token else "Discogs doesn't have that release.",
                            429: "Discogs is limiting searches. Try again in a minute."}
                           .get(error.code, f"Discogs had a problem (error {error.code}). Try again later.")) from None
    except (OSError, ValueError):
        raise LookupFailed("Couldn't reach Discogs. Try again later.") from None
    with _lock:
        while len(_cache) >= CACHE_SIZE:
            del _cache[next(iter(_cache))]   # the oldest
        _cache[key] = (now, answer)
    return answer


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _name(value):
    """Discogs tells apart artists who share a name with a number: "Harvest (4)"."""
    return re.sub(r" \(\d+\)$", "", _text(value)).rstrip("*")


def _picture(url):
    """Only ever show pictures from Discogs' own image server."""
    return url if _text(url).startswith("https://i.discogs.com/") else ""


def search(words, by="", everything=False):
    digits = re.sub(r"[\s-]", "", words)
    if not by and re.fullmatch(r"\d{8,14}", digits):
        by = "barcode"
    params = {"barcode": digits} if by == "barcode" else {"catno": words} if by == "catno" else {"q": words}
    if not everything:   # vinyl only
        params["format"] = "Vinyl"
    found = _get("/database/search", type="release", per_page=30, **params).get("results") or []
    return [{"id": r["id"], "title": _text(r.get("title")), "year": _text(r.get("year")), "country": _text(r.get("country")),
             "label": ", ".join(dict.fromkeys(r.get("label") or [])), "catno": _text(r.get("catno")),
             "format": ", ".join(r.get("format") or []), "picture": _picture(r.get("thumb"))}
            for r in found if isinstance(r.get("id"), int)]


def _artists(credits):
    """Each artist comes with the word that joins them to the next one, such as "&" or ","."""
    parts = []
    for a in credits or []:
        joiner = _text(a.get("join"))
        parts += [_name(a.get("anv") or a.get("name")), ", " if joiner in ("", ",") else f" {joiner} "]
    return "".join(parts[:-1])


def whose(token):
    """The Discogs username a token belongs to."""
    name = _text(_get("/oauth/identity", own_token=token).get("username"))
    if not name:
        raise LookupFailed("Discogs didn't say whose token that is. Try again later.")
    return name


def wants(username, token, page=1):
    """One page of someone's want list. It's shown and then forgotten, never saved: unlike facts about
    records, Discogs' terms count a person's list as "Restricted Data"."""
    reply = _get(f"/users/{urllib.parse.quote(username, safe='')}/wants", own_token=token, page=page, per_page=50)
    records = []
    for want in reply.get("wants") or []:
        r = want.get("basic_information") or {}
        label = (r.get("labels") or [{}])[0]
        if isinstance(want.get("id"), int):
            records.append({
                "id": want["id"], "title": _text(r.get("title")), "artist": _artists(r.get("artists")),
                "year": str(r.get("year") or ""), "label": _name(label.get("name")), "catno": _text(label.get("catno")),
                "format": ", ".join(d for f in r.get("formats") or [] for d in [_text(f.get("name")), *(f.get("descriptions") or [])] if d),
                "picture": _picture(r.get("thumb"))})
    paging = reply.get("pagination") or {}
    return {"records": records, "pages": paging.get("pages") or 1, "total": paging.get("items") or len(records)}


def details(release_id):
    """One pressing, as {"title": ..., "picture": ..., "facts": {...}}."""
    r = _get(f"/releases/{int(release_id)}")
    label = (r.get("labels") or [{}])[0]
    details = [d for f in r.get("formats") or [] for d in f.get("descriptions") or []]
    speed = next((m[1] for d in details if (m := re.match(r"(33|45|78)\b.*RPM", d))), "")
    barcode = next((_text(i.get("value")) for i in r.get("identifiers") or [] if i.get("type") == "Barcode"), "")
    images = r.get("images") or []
    return {
        "title": _text(r.get("title")),
        "picture": _picture(images[0].get("uri150")) if images else "",
        "facts": {"artist": _artists(r.get("artists")), "label": _name(label.get("name")),
                  "catno": "" if _text(label.get("catno")).lower() == "none" else _text(label.get("catno")),
                  "year": str(r.get("year") or ""), "genre": ", ".join(r.get("genres") or []),
                  "style": ", ".join(r.get("styles") or []), "speed": f"{speed} rpm" if speed else "",
                  "country": _text(r.get("country")), "barcode": barcode}}
