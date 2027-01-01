"""Finding something on Discogs or Open Library before adding it, and a cover to go with it."""
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request

from app import barcodes, config, coverart, discogs, images, openlibrary, permissions, vault
from app.auth import Adult, User
from app.db import DB
from app.facts import LookupFailed
from app.pages import Form, as_data, go, render

router = APIRouter()
SOURCES = {"discogs": discogs, "openlibrary": openlibrary}


def source_of(source_id):
    """Where a saved item came from. The two kinds of ID can't be confused."""
    return next((name for name, source in SOURCES.items() if source.ID.fullmatch(source_id or "")), None)


def owned_releases(db, collection_id):
    """What to say beside releases that are already here, by ID. Owning one comes before wanting one."""
    return {row["source_id"]: "On your wishlist" if row["wanted"] else "You have this one" for row in db.execute(
        "SELECT source_id, wanted FROM items WHERE collection_id = ? AND source_id IS NOT NULL ORDER BY wanted DESC", (collection_id,))}


@router.get("/collections/{collection_id}/lookup")
def lookup(request: Request, db: DB, user: User, collection_id: int, q: str = "", by: str = "", all: str = "", isbn: str = "", wanted: bool = False):
    """`isbn` is one that wasn't found. It's kept while you search by title instead. `wanted` is for adding to the wishlist."""
    collection = permissions.collection(db, user, collection_id, "edit")
    if not collection["lookup"]:
        raise HTTPException(404)
    source = SOURCES[collection["lookup"]]
    isbn = openlibrary.isbn13(isbn) if source is openlibrary else ""
    q, results, problem = q.strip()[:200], None, None
    if q:
        try:
            results = source.search(q, by, everything=bool(all))
        except LookupFailed as error:
            problem = str(error)
        if source is openlibrary and openlibrary.isbn13(q) and problem is None:
            isbn = "" if results else openlibrary.isbn13(q)
            if isbn:
                q, by, results = "", "", None   # ask for the title next
    elif not source.ready():
        problem = "Discogs isn't set up yet. " + ("Add your token in Settings." if config.WINDOW_KEY else "An admin can add a token in Settings.")
    return render(request, "lookup.html", db, user, collection=collection, source=source, q=q, by=by, isbn=isbn, all=all,
                  results=results, problem=problem, wanted=wanted, owned=owned_releases(db, collection_id))


@router.get("/collections/{collection_id}/scan")
def scan(request: Request, db: DB, user: User, collection_id: int, wanted: bool = False):
    collection = permissions.collection(db, user, collection_id, "edit")
    if not collection["lookup"]:
        raise HTTPException(404)
    return render(request, "scan.html", db, user, collection=collection, wanted=wanted)


@router.post("/collections/{collection_id}/scan")
def read_barcode(request: Request, db: DB, user: User, collection_id: int, form: Form):
    """Gets either one photo, or with `live`, picture after picture from the camera, which wants short answers."""
    collection = permissions.collection(db, user, collection_id, "edit")
    if not collection["lookup"]:
        raise HTTPException(404)
    wanted, live, photo, problem, address = form.get("wanted") == "1", form.get("live"), form.get("photo"), "", ""
    try:
        codes = barcodes.read(photo.file.read(config.MAX_UPLOAD_MB * 1024 * 1024 + 1)) if getattr(photo, "filename", "") else []
        found = barcodes.search_for(SOURCES[collection["lookup"]], codes) if codes else ""
        if isinstance(found, tuple):
            address = f"/collections/{collection_id}/lookup?" + urlencode({"q": found[0], "by": found[1], "wanted": int(wanted)})
        else:
            problem = found
    except images.BadImage as error:
        problem = str(error)
    if live:
        return {"go": address, "problem": problem}
    if address:
        return go(address)
    return render(request, "scan.html", db, user, collection=collection, wanted=wanted, status=422,
                  error=problem or "Couldn't find a barcode in that photo. Get the whole barcode in, flat and in good light.")


@router.get("/collections/{collection_id}/cover")
def find_cover(db: DB, user: User, collection_id: int, release: int = 0):
    """Called by the form in the background (static/form.js), so a slow archive never holds it up."""
    collection = permissions.collection(db, user, collection_id, "edit")
    if collection["lookup"] != "discogs" or release <= 0 or not coverart.ready():
        return {}
    try:
        place, small = coverart.find(release, discogs.details(release))
    except (coverart.NoCover, LookupFailed) as error:
        return {"message": str(error)}
    return {"place": place, "other_edition": coverart.other_edition(place), "picture": as_data(small)}


@router.get("/collections/{collection_id}/wants")
def want_list(request: Request, db: DB, user: Adult, collection_id: int, page: int = 1):
    """The want list of whoever is signed in, read with their own token."""
    collection = permissions.collection(db, user, collection_id)
    if collection["lookup"] != "discogs":
        raise HTTPException(404)
    page, wants, problem = min(max(page, 1), 10_000), None, None
    account = db.execute("SELECT * FROM discogs_accounts WHERE user_id = ?", (user["id"],)).fetchone()
    if not vault.ready():
        problem = "Want lists are off. The server's TOKEN_KEY needs 32 or more characters."
    elif account:
        if token := vault.unlock(account["token"]):
            try:
                wants = discogs.wants(account["username"], token, page)
            except LookupFailed as error:
                problem = str(error)
        else:
            problem = "Your saved Discogs token can't be read any more. Save it again in your account."
    return render(request, "wants.html", db, user, collection=collection, linked=account and account["username"],
                  wants=wants, page=page, problem=problem, owned=owned_releases(db, collection_id))
