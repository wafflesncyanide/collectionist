"""Server commands. Run them as: python -m app.manage <command>

  create-admin     make the first account (or another admin)
  backup           save the database and photos to one file in the backups folder
  check [FILE]     read a backup from start to finish, without changing anything
  restore FILE     put a backup back. Stop the app first.
"""
import argparse
import getpass
import shutil
import sys
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from app import backups, config, db, settings
from app.routes.users import create


def create_admin():
    db.migrate()
    connection = db.connect()
    username, name = input("Username: ").strip(), input("Name: ").strip()
    password = getpass.getpass("Password (10 or more characters): ")
    if password != getpass.getpass("Password again: "):
        sys.exit("The passwords don't match. Nothing was created.")
    if error := create(connection, username, name, password, "admin"):
        sys.exit(f"{error} Nothing was created.")
    connection.commit()
    print(f"Created {username}.")


def backup(keep=None):
    if config.DB_FILE.exists():
        connection = db.connect()
        settings.load(connection)   # how many to keep may be set in the app
        connection.close()
    file, missing = backups.make(keep)
    print(f"Saved {file}")
    describe(file)
    if missing:
        print(f"Warning: {missing} photo files were missing.", file=sys.stderr)
    return file


def describe(file):
    found = backups.check(file)
    print(f"Checked: {found['people']} people, {found['collections']} collections, {found['items']} items, "
          f"{found['photos']} of {found['photos_listed']} photos.")


def check(file=None):
    """A practice run: reads a backup from start to finish and changes nothing."""
    file = file or next(iter(backups.finished()), None)
    if not file:
        sys.exit("There are no backups yet.")
    print(f"Checking {file}")
    describe(file)


def restore(file):
    """Checks the backup first, then sets the current data aside instead of deleting it."""
    backups.check(file)
    with tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder:
        new = Path(folder)
        with tarfile.open(file) as tar:
            tar.extractall(new, filter="data")
        (new / "images").mkdir(exist_ok=True)
        aside = config.DATA_DIR / f"before-restore-{datetime.now():%Y%m%d-%H%M%S}"
        aside.mkdir()
        for name in ("collections.db", "collections.db-wal", "collections.db-shm", "images"):
            if (config.DATA_DIR / name).exists():
                shutil.move(config.DATA_DIR / name, aside / name)
        shutil.move(new / "collections.db", config.DB_FILE)
        shutil.move(new / "images", config.IMAGE_DIR)
    db.migrate()
    connection = db.connect()   # tells desktop apps to compare everything again, as the change numbers have gone back in time
    backups.forget_syncs(connection)
    connection.commit()
    connection.close()
    print(f"Restored {file}. The previous data is in {aside}. Delete it once you're happy.")


def main():
    parser = argparse.ArgumentParser(prog="python -m app.manage")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-admin", help="make an admin account")
    commands.add_parser("backup", help="save a backup").add_argument(
        "--keep", type=int, help="how many backups to keep, if not the usual number")
    commands.add_parser("check", help="read a backup without changing anything").add_argument("file", type=Path, nargs="?")
    commands.add_parser("restore", help="put a backup back; stop the app first").add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "create-admin":
            create_admin()
        elif args.command == "backup":
            backup(args.keep)
        elif args.command == "check":
            check(args.file)
        else:
            restore(args.file)
    except backups.BackupFailed as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
