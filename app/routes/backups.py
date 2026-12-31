"""The page that shows admins how backups are doing. The files themselves are only on the server,
because they hold everyone's collections."""
from fastapi import APIRouter, HTTPException, Request

from app import backups, config
from app.auth import Admin
from app.db import DB
from app.pages import Form, go, render

router = APIRouter(prefix="/backups")


def page(request, db, user, **values):
    files = [{"name": f.name, "at": backups.made_at(f), "size": f.stat().st_size} for f in backups.finished()]
    return render(request, "backups.html", db, user, files=files, hour=config.BACKUP_HOUR, keep=config.BACKUP_KEEP, **values)


@router.get("")
def show(request: Request, db: DB, user: Admin, made: bool = False):
    return page(request, db, user, saved="Backed up and checked." if made else None)


@router.post("")
def back_up_now(request: Request, db: DB, user: Admin):
    try:
        backups.make()
    except backups.BackupFailed as error:
        return page(request, db, user, status=500, error=str(error))
    backups.last_failure = ""
    return go("/backups?made=1")


@router.post("/check")
def check(request: Request, db: DB, user: Admin, form: Form):
    """Reads one backup from start to finish and says what's in it. Changes nothing."""
    file = next((f for f in backups.finished() if f.name == form.get("name")), None)
    if not file:
        raise HTTPException(404)
    try:
        return page(request, db, user, checked={"at": backups.made_at(file), **backups.check(file)})
    except backups.BackupFailed as error:
        return page(request, db, user, status=500, error=str(error))
