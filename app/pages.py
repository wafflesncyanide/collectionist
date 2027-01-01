"""Turns a template into a page."""
import json
import base64
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.datastructures import FormData

from app import backups, checklists, config, covers, fields, permissions

templates = Jinja2Templates(Path(__file__).parent / "templates")


def nice_date(text):
    if not text:
        return ""
    if len(text) > 10:   # a moment, which SQLite stores in UTC: show the local day (set by TZ)
        day = datetime.fromisoformat(text).replace(tzinfo=UTC).astimezone().date()
    else:
        day = date.fromisoformat(text)
    return f"{day.day} {day:%b %Y}"


templates.env.globals.update(cover=covers.cover, pen=covers.pen, PEN_PARTS=covers.PEN_PARTS,
                             bottle=covers.bottle, BOTTLE_PARTS=covers.BOTTLE_PARTS, show=fields.show, COOKIE_SECURE=lambda: config.COOKIE_SECURE, DESKTOP=lambda: config.DESKTOP, ALONE=lambda: bool(config.WINDOW_KEY), FIELD_TYPES=fields.TYPES)
templates.env.filters["nice_date"] = nice_date


def render(request, template, db=None, user=None, status=200, **values):
    """Shows a page. Signed-in pages also get the collections for the top bar."""
    if user:
        values["collections"] = permissions.collections(db, user, "wishlist")
        if user["role"] == "admin":
            values["backup_problem"] = backups.problem()
            values["lists_waiting"] = checklists.waiting(db)
            saved = db.execute("SELECT waiting FROM server").fetchone()   # only ever there in the desktop app
            values["sync_waiting"] = len(json.loads(saved["waiting"])) if saved else None

    def link(**changes):
        """This page's address with some of its options changed. None removes one."""
        kept = [(k, v) for k, v in request.query_params.multi_items() if k not in changes]
        return "?" + urlencode(kept + [(k, v) for k, v in changes.items() if v is not None])

    return templates.TemplateResponse(request, template, {"user": user, "link": link, **values}, status_code=status)


def as_data(jpeg):
    """A small picture written into the page itself, for showing one that isn't saved."""
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


def go(path):
    """Sends the browser to another page after a form has been handled."""
    return RedirectResponse(path, status_code=303)


SIGNED_OUT = ("/login", "/setup", "/join/")


async def _read_form(request: Request):
    """Stops reading once too much has been sent, so nobody can fill the disk. That matters most before anyone has signed in."""
    limit = config.MAX_SIGNED_OUT_KB * 1024 if request.url.path.startswith(SIGNED_OUT) else config.MAX_REQUEST_MB * 1024 * 1024
    seen = 0

    async def receive():
        nonlocal seen
        message = await request.receive()
        seen += len(message.get("body", b""))
        if seen > limit:
            raise HTTPException(413, "That's too much to send at once. Try fewer or smaller photos.")
        return message
    return await Request(request.scope, receive).form(max_fields=20_000)


Form = Annotated[FormData, Depends(_read_form)]
