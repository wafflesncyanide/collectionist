"""The checklist library. Admins only: they choose which games to load for everyone."""
from fastapi import APIRouter, HTTPException, Request

from app import library
from app.auth import Admin
from app.db import DB
from app.pages import go, render

router = APIRouter(prefix="/library")


def page(request, db, user, **values):
    return render(request, "library.html", db, user, GAMES=library.GAMES, loaded=library.loaded(db), job=dict(library.status), **values)


@router.get("")
def show(request: Request, db: DB, user: Admin):
    return page(request, db, user)


def known(game):
    if game not in library.GAMES:
        raise HTTPException(404)


@router.post("/{game}")
def load(request: Request, db: DB, user: Admin, game: str):
    known(game)
    if not library.start(game):
        return page(request, db, user, status=409, error="Another game is still loading. Wait for it to finish first.")
    return go("/library")


@router.post("/{game}/remove")
def remove(request: Request, db: DB, user: Admin, game: str):
    known(game)
    if library.status["game"] == game:
        return page(request, db, user, status=409, error="This is still loading. Wait for it to finish first.")
    library.remove(db, game)
    return go("/library")
