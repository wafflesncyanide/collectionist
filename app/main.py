"""Starts the app and puts the pieces together."""
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from app import db, pages, settings, vault
from app.auth import NotSignedIn
from app.backups import schedule as nightly_backups
from app.routes import backups, bookcovers, checklists, collections, family, inking, items, library, login, lookup, people, pick, settings as settings_page, sharing, shelves, stacks, transfer, users, wishlist


@asynccontextmanager
async def lifespan(app):
    db.migrate()
    vault.prepare()
    connection = db.connect()
    settings.load(connection)
    connection.close()
    with nightly_backups():
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
for part in (login, users, collections, lookup, items, pick, shelves, transfer, bookcovers, inking, sharing, wishlist, people, family, checklists, library, stacks, backups, settings_page):
    app.include_router(part.router)


@app.middleware("http")
async def protect(request: Request, call_next):
    """Refuses changes sent from other websites, and adds safety headers to every reply."""
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin", "")
        if urlsplit(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("This request didn't come from this site. If you run this site behind a proxy, make sure it passes on the Host header.", status_code=403)
    response = await call_next(request)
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
