"""Starts the app and puts the pieces together."""
import mimetypes
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app import autosync, config, db, pages, settings, vault
from app.auth import NotSignedIn, on_a_server
from app.backups import schedule as nightly_backups
from app.computers import SYNC
from app.routes import backups, bookcovers, checklists, collections, computers, family, inkfinder, inking, items, library, login, lookup, people, pick, server, settings as settings_page, sharing, shelves, stacks, transfer, users, wishlist


@asynccontextmanager
async def lifespan(app):
    db.migrate()
    vault.prepare()
    connection = db.connect()
    settings.load(connection)
    connection.close()
    with nightly_backups(), autosync.running():
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
for ending, kind in ((".js", "text/javascript"), (".css", "text/css"), (".svg", "image/svg+xml")):   # Windows may have others set, and browsers then refuse them
    mimetypes.add_type(kind, ending)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
for part in (collections, lookup, items, pick, shelves, transfer, bookcovers, inkfinder, inking, wishlist, checklists, library, stacks, backups, settings_page, server):
    app.include_router(part.router)
for part in (login, users, sharing, people, family, computers):
    app.include_router(part.router, dependencies=[Depends(on_a_server)])


@app.middleware("http")
async def protect(request: Request, call_next):
    """Refuses changes sent from other websites, and adds safety headers to every reply. In the desktop app, only its own window gets in at all."""
    if config.WINDOW_KEY and not secrets.compare_digest(request.headers.get("x-window-key", "").encode(), config.WINDOW_KEY.encode()):
        return PlainTextResponse("This only opens in the Collectionist app.", status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin", "")
        if urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("This request didn't come from this site. If you run this site behind a proxy, make sure it passes on the Host header.", status_code=403)
    if config.WINDOW_KEY and request.method == "GET" and request.headers.get("sec-fetch-dest", "document") == "document":   # not a picture or a script
        autosync.opened(request.url.path)
    response = await call_next(request)
    if config.WINDOW_KEY and request.method == "POST" and response.status_code == 422:
        autosync.refused()
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: https://i.discogs.com "
        "https://covers.openlibrary.org https://archive.org https://*.archive.org; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if not request.url.path.startswith(("/static", "/images")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(NotSignedIn)
def ask_to_sign_in(request: Request, error):
    if request.method == "GET" and request.url.path != "/":
        address = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return pages.go("/login?next=" + quote(address))
    return pages.go("/login")


@app.exception_handler(HTTPException)
def show_error(request: Request, error):
    if request.url.path.startswith("/sync/"):   # the desktop app is asking, not a person
        return JSONResponse({"app": "collectionist", "sync": SYNC, "problem": error.detail}, status_code=error.status_code)
    message = {403: "You can't do that", 404: "Nothing here", 410: "This link doesn't work any more"}.get(error.status_code, "That didn't work")
    detail = "It may have been deleted, or it isn't shared with you." if error.status_code == 404 else error.detail
    return pages.render(request, "error.html", status=error.status_code, message=message, detail=detail)


@app.exception_handler(OverflowError)
def no_such_number(request: Request, error):
    """An address with a number too big for the database."""
    return show_error(request, HTTPException(404))


@app.get("/healthz")
def healthz():
    connection = db.connect()
    connection.execute("SELECT count(*) FROM users")
    connection.close()
    return {"ok": True}
