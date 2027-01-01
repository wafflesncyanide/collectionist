# Collectionist

Keep track of what you collect: books, records, fountain pens, inks, trading cards, or anything else. Use it as an app on your own computer, or run it on a server for your whole family.

![A shelf of books](docs/books.png)

| | |
|---|---|
| ![A crate of records to flip through](docs/records.png) | ![Bottles of ink, filled to how much is left](docs/inks.png) |
| ![A binder of trading cards](docs/cards.png) | ![Adding a stack of cards by number](docs/stack.png) |

*The items in these pictures are made up.*

## What it does

- **Adds things quickly.** Scan or type a barcode, and it fills in books from Open Library and records from Discogs. Look up inks by name. Add a stack of trading cards by typing their numbers.
- **Fits what you collect.** Every collection has its own fields, which you can add to, rename and hide. Start from a template or a blank one.
- **Looks like the real thing.** Bookshelf, record crate, pen tray, ink shelf, card binder, or a plain list.
- **Picks for you.** Can't choose what to read or play? It picks one, and leans away from recent choices.
- **Keeps wishlists**, where family can mark what they're getting without you finding out.
- **Shares safely.** Choose who can see or change each collection. Children get accounts that only share within the family.
- **Shows which cards you're missing** from a set. An admin can load checklists for Magic, Pokémon, Cyberpunk and recent basketball.
- **Works offline.** The desktop app keeps everything on your computer, and can sync with your server if you have one.
- **Lets you leave.** Collections go in and out as CSV files, and it backs itself up every day.

It has no ads or tracking. It only contacts other sites to look things up, and lists them on its **About** page.

## Two ways to use it

| | [Desktop app](#the-desktop-app) | [Server](#on-a-server) |
|---|---|---|
| Runs on | Windows, Mac or Linux | Anything with Docker |
| Use it from | That computer | Any browser, including phones |
| Accounts and sharing | No | Yes |
| Works offline | Yes, apart from looking things up | On your own network, apart from looking things up |

You can use both: the desktop app can sync with your account on a server.

## The desktop app

Get it from the [Releases page](https://github.com/wafflesncyanide/collectionist/releases/latest).

**Windows 10 or 11, 64-bit:** run the file ending in `Setup.exe`. It doesn't need an administrator. It isn't signed, so Windows may say the publisher is unknown. If you got it from the page above, choose **More info**, then **Run anyway**.

**Mac with an Apple chip (M1 or later), macOS 14.4 or later:** open the file ending in `.dmg` and drag Collectionist onto **Applications**. Apple hasn't checked the app, so the Mac won't open it the first time:

1. Open Collectionist from Applications, and close the message.
2. Go to **System Settings → Privacy & Security**, scroll down, and choose **Open Anyway** next to Collectionist. This is only there for about an hour after step 1.
3. Enter your password, and open it.

The Mac asks before the app can use the camera, which is for scanning barcodes, or your local network, which is for syncing with your own server. Each new version may ask all this again. Intel Macs can use a server from their browser instead.

**Linux, 64-bit, Ubuntu 22.04 or about as new:** put the file ending in `.AppImage` somewhere it can stay, such as a folder named `Applications`. In its properties, allow it to run as a program, then open it. It adds itself to your menu.

To check that a download is complete and unchanged, compare its SHA-256 with the one in `SHA256SUMS.txt`, on the same page.

### Update or remove it

To update, close the app and get the new file. On Windows, run it. On a Mac, drag it onto **Applications** again and choose **Replace**. On Linux, put it where the old one was and open it. The app doesn't look for updates itself. If a new version changes how your collections are stored, it makes a backup first.

To remove it, uninstall it in Windows' settings, drag it from Applications to the Trash on a Mac, or delete the file on Linux. Your collections stay until you delete their folder:

| | |
|---|---|
| Windows | `%LOCALAPPDATA%\Collectionist` |
| Mac | `~/Library/Application Support/Collectionist` (in Finder, choose **Go → Go to Folder** and paste this) |
| Linux | `~/.local/share/collectionist` |

### Backups

It makes one each day you use it. The **Backups** page shows them and can restore one. They're on the same computer, so copy the newest one somewhere else now and then.

### Sync with a server

This is optional. Choose **Connect to a server** in the menu, enter your server's address, and approve the computer there. Press **Sync now** the first time. After that it syncs by itself while it's open, unless you turn that off. If the same thing was changed in both places, you choose which to keep. The server has to be on version 1.1.0 or later.

## On a server

You need [Docker](https://docs.docker.com/get-docker/) with Compose, on a PC or a 64-bit Raspberry Pi. Make a folder for the app, and in it run:

```bash
curl -O https://raw.githubusercontent.com/wafflesncyanide/collectionist/main/compose.yaml
```

```bash
docker compose up -d
```

Then open http://localhost:6450 on the same computer and make the first account. **Do this right away.** It's the admin account, and until it exists, anyone who can reach the page could make it.

To use it from other devices, see HTTPS below.

### HTTPS

Browsers only stay signed in over `https://`, or on the same computer at `http://localhost:6450`. For other devices, put the app behind a proxy that has a certificate, such as Nginx Proxy Manager or Caddy.

- The proxy must pass on the original `Host` header. Nginx Proxy Manager and Caddy do.
- It must allow uploads of at least 25 MB per photo, for example `client_max_body_size 100m;` in Nginx.

On a home network you trust, you can put `COOKIE_SECURE=0` in a file named `.env` beside `compose.yaml` instead, and use plain `http://`. Passwords then cross your network unprotected, and scanning barcodes with the live camera won't work.

It's safest on a home network or a VPN. If you put it on the internet, use HTTPS and keep it up to date.

### Update

Make a backup first, on the **Backups** page. Then, in the same folder:

```bash
docker compose pull
```

```bash
docker compose up -d
```

The database updates itself. An older version can't open an updated database, so going back means restoring that backup too. [CHANGELOG.md](CHANGELOG.md) says what's new.

### Lost password

An admin can set a new password for anyone, on the **Accounts** page. If every admin is locked out, make another one from the server:

```bash
docker compose exec collections python -m app.manage create-admin
```

### Settings

All of these are optional. Ones set here win over the **Settings** page, which then shows them as set on the server.

| Setting | Default | Purpose |
|---|---|---|
| `DATA_DIR` | `data` (`/data` in Docker) | Database, photos and backups |
| `DISCOGS_TOKEN` | none | Turns on record lookups. Free from discogs.com, under Settings, Developers. Can be added on the **Settings** page instead |
| `TOKEN_KEY` | made by the app | 32 or more random characters that encrypt saved Discogs and Fountain Pen Companion tokens. If it's empty, the app makes one in `token.key`, beside the database. It's not in backups: after restoring onto another machine, copy it over or enter the tokens again |
| `MUSICBRAINZ_CONTACT` | this app's page | An email or web address sent with each record cover lookup, because MusicBrainz requires one. Set your own if you change the app |
| `BACKUP_HOUR` | 1, for a new install | Backs up every night at this hour, 0 to 23. Can be changed or turned off on the **Settings** page |
| `BACKUP_KEEP` | `14` | How many backups to keep |
| `COOKIE_SECURE` | `1` | Set to `0` to allow plain `http://`. See HTTPS above |
| `TZ` | UTC | The local time zone, such as `America/Chicago`. `compose.yaml` sets it |

### Back up and restore

A backup is one `.tar` file with the database and photos. The app makes one every night at `BACKUP_HOUR`, checks it, and keeps the newest 14 in `/data/backups`. If the server was off, it catches up when it's back. Admins can see them under **Backups** in the menu, make one with a button, and get a warning on every page if they stop working.

To make one from the server:

```bash
docker compose exec collections python -m app.manage backup
```

That folder is on the same disk as the data, so make sure something copies it to another machine.

To check a backup again, press **Check** beside it on the **Backups** page, or read the newest one from the server. Neither changes anything:

```bash
docker compose exec collections python -m app.manage check
```

To restore, stop the app first:

```bash
docker compose stop
docker compose run --rm collections python -m app.manage restore /data/backups/FILE.tar
docker compose start
```

The data you had before is moved to `/data/before-restore-…`, not deleted.

### If you run this for other people

- **You can get at everything.** The app doesn't show admins other people's collections. But an admin can reset anyone's password and sign in as them, and whoever runs the server can read the database and photos.
- **Children.** A child's account needs only a name, a username and a password, and the app asks for nothing else. It doesn't ask for an age. Many places have laws about children's information online, so check yours before inviting children who aren't your own family. This isn't legal advice.
- **Lookups.** Discogs' terms don't allow charging people for an app that uses its API. Use your own token, and read [their terms](https://support.discogs.com/hc/en-us/articles/360009334593).

## Working on it

FastAPI builds each page on the server. Data is in SQLite, photos are files, and there's no frontend build step. You need [uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/wafflesncyanide/collectionist && cd collectionist
uv venv .venv && uv pip install -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload
```

Then open http://localhost:8000. For the desktop app, install `requirements-desktop.txt` too and run `python -m desktop.window`. `desktop/build.py` packages it. Data goes in `data/`, which git ignores. To look around with invented items instead:

```bash
DATA_DIR=data/demo .venv/bin/python -m tests.demo
DATA_DIR=data/demo .venv/bin/uvicorn app.main:app --port 8010
```

### Where things are

| Path | What it does |
|---|---|
| `app/permissions.py` | The only place access is decided |
| `app/backups.py` | Making and checking backups, and the nightly schedule |
| `app/search.py` | Search, sort and filter |
| `app/syncing.py`, `app/merge.py` | Syncing the desktop app with a server |
| `desktop/` | The desktop app's window, and packaging it |
| `app/routes/` | One file per area of the site |
| `app/starters/` | Starter templates, as JSON |
| `app/migrations/` | Database changes, run once each in order. Add files, don't edit old ones |

### Tests

```bash
.venv/bin/python -m pytest
```

## License

Copyright (C) 2026-2027 the Collectionist contributors. Free software under the [GNU Affero General Public License, version 3](LICENSE), with no warranty. If you change it and let other people use your version, you have to offer them your code. [CREDITS.md](CREDITS.md) lists the other projects it uses.

Names of games, teams, players and brands belong to their owners. This app isn't connected with or endorsed by any of them.
