"""Finds inks on Fountain Pen Companion. Only this file talks to it.

It's one person's free project, so it's only asked when someone presses Search, and answers are kept for a while.
Each person uses their own token. Its code (read 2027-01-01) allows 15 requests per token every 30 seconds,
and gives at most 15 inks for a search, one for each name.
"""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from app import config, fields
from app.facts import LookupFailed

NAME = "Fountain Pen Companion"
SITE = "https://www.fountainpencompanion.com"
TOKEN = re.compile(r"[0-9]{1,12}\.[A-Za-z0-9]{20,100}")
PER_MINUTE = 15              # for everyone here together
CACHE_SECONDS, CACHE_SIZE = 3600, 200

_lock = threading.Lock()
_calls: list[float] = []
_cache: dict[str, tuple[float, list]] = {}   # the same for everyone, because these aren't anyone's own inks


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):   # so the token can never be sent to another site
        return None


_opener = urllib.request.build_opener(_NoRedirects)


def _fetch(url, token):
    request = urllib.request.Request(url, headers={
        "User-Agent": config.USER_AGENT, "Accept": "application/json", "Authorization": f"Bearer {token}"})
    with _opener.open(request, timeout=15) as reply:
        return json.loads(reply.read(2_000_000))


def _get(path, token, fresh=False, **params):
    url = f"{SITE}/api/v1/{path}?{urllib.parse.urlencode(params)}"
    now = time.monotonic()
    with _lock:
        if not fresh and url in _cache and now - _cache[url][0] < CACHE_SECONDS:
            return _cache[url][1]
        _calls[:] = [t for t in _calls if now - t < 60]
        if len(_calls) >= PER_MINUTE:
            raise LookupFailed("That's a lot of searches at once. Try again in a minute.")
        _calls.append(now)
    try:
        answer = _fetch(url, token)["data"]
        if not isinstance(answer, list):
            raise ValueError
    except urllib.error.HTTPError as error:
        raise LookupFailed({401: f"{NAME} didn't accept your token. Make a new one there and save that instead.",
                            429: f"{NAME} is limiting searches. Try again in a minute."}
                           .get(error.code, f"{NAME} had a problem (error {error.code}). Try again later.")) from None
    except (OSError, ValueError, KeyError, TypeError):
        raise LookupFailed(f"Couldn't reach {NAME}. Try again later.") from None
    with _lock:
        while len(_cache) >= CACHE_SIZE:
            del _cache[next(iter(_cache))]   # the oldest
        _cache[url] = (now, answer)
    return answer


def check(token):
    """Raises LookupFailed if the token doesn't work."""
    _get("brands", token, fresh=True, term="Pilot")


def _text(value):
    return value.strip()[:300] if isinstance(value, str) else ""


def color(value):
    """A color such as #1f4e79, or "" if it's anything else."""
    return value.lower() if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else ""


def search(name, brand, token):
    """Inks as {"name", "brand", "color"}, best match first. The name includes the line, such as Iroshizuku."""
    params = {"filter[ink_name]": name, "page[size]": 15, "fields[macro_cluster]": "brand_name,line_name,ink_name,color"}
    if brand:
        params["filter[brand_name]"] = brand
    inks = []
    for found in _get("inks", token, **params):
        ink = found.get("attributes") if isinstance(found, dict) else None
        if isinstance(ink, dict) and _text(ink.get("ink_name")):
            inks.append({"name": " ".join(filter(None, [_text(ink.get("line_name")), _text(ink["ink_name"])]))[:300],
                         "short": _text(ink["ink_name"]), "brand": _text(ink.get("brand_name")), "color": color(ink.get("color"))})
    return inks


def fill(field_list, brand, shade):
    """Puts the brand and color in the fields with those special uses, as {input name: text}."""
    typed, maker, swatch = {}, fields.with_role(field_list, "subtitle"), fields.with_role(field_list, "color")
    if maker and maker["type"] == "dropdown":
        brand = next((o for o in maker["options"] if o.casefold() == brand.casefold()), "")
    if maker and brand:
        typed[f"f{maker['id']}"] = brand
    if swatch and color(shade):
        typed[f"f{swatch['id']}"] = color(shade)
    return typed
