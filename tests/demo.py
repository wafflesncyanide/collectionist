"""Fills an empty data folder with invented items, for trying the app out.

    DATA_DIR=data/demo .venv/bin/python -m tests.demo

Sign in with the name and password below. Never use this account on a real server.
"""
import json
import sys

from app import db
from app.routes.collections import STARTERS
from app.routes.users import create

USERNAME, PASSWORD = "demo", "demo-shelf-only"

BOOKS = [("Title", "Author", "Genre", "Format", "Read status", "Rating", "Series"),
    ("The Salt Orbit", "Imra Vell", "Sci-fi", "Hardcover", "Unread", None, "Tidewake 1"),
    ("Low Tide Station", "Imra Vell", "Sci-fi", "Hardcover", "Unread", None, "Tidewake 2"),
    ("A Quiet Machine", "Tobin Arkwell", "Sci-fi", "Paperback", "Unread", None, None),
    ("Moth Cathedral", "Sunniva Oake", "Fantasy", "Hardcover", "Finished", 5, None),
    ("The Ninth Orchard", "Perrin Dace", "Fantasy", "Paperback", "Reading", None, "Orchard 1"),
    ("Kettle & Crow", "Mabry Finch", "Mystery", "Mass market", "Finished", 4, None),
    ("Eleven Bridges", "Oslen Tarrow", "Travel", "Paperback", "Finished", 4, None),
    ("Slow Bread", "Nell Harrow", "Food", "Hardcover", "Finished", 5, None),
    ("Glass Weather", "Ito Marrin", "Sci-fi", "E-book", "Finished", 3, None),
    ("Field Notes on Fog", "Wren Calloway", "Nature", "Paperback", "Unread", None, None),
    ("Night Freight", "Dov Lisker", "Mystery", "Mass market", "Finished", 4, None),
    ("The Copper Winter", "Sunniva Oake", "Fantasy", "Hardcover", "Unread", None, None)]
RECORDS = [("Title", "Artist", "Genre", "Pressing year", "Speed", "Media condition", "Rating"),
    ("Harbor Lights Out", "The Velvet Ferries", "Jazz", 1961, "33 rpm", "Very good", 5),
    ("Neon Laundromat", "Coin Return", "Electronic", 1983, "33 rpm", "Near mint", 4),
    ("Sugar Static", "Lola & the Transistors", "Soul", 1968, "45 rpm", "Good", 5),
    ("Pine Barrens", "Hollis Wray", "Folk", 1970, "33 rpm", "Good", 4),
    ("Loud Neighbors", "Garage Saints", "Rock", 1980, "45 rpm", "Fair", 4),
    ("Tide Tables", "Ferro Nord", "Electronic", 2022, "33 rpm", "Mint", None),
    ("Blue Hour Trio", "Osei Lindqvist", "Jazz", 2018, "33 rpm", "Near mint", 4),
    ("Weathervane", "June Pallister", "Folk", 2021, "33 rpm", "Mint", None)]
INKS = [("Title", "Brand", "Color", "Bottle or sample", "Percent left", "Shimmer", "Sheen", "Rating"),
    ("Harbor at Dusk", "Quillmere", "#1f4e79", "Bottle", 80, False, True, 5),
    ("Kingfisher", "Ardenne", "#0c8a9e", "Bottle", 90, True, False, 5),
    ("Fern Shade", "Tamarack", "#3f7d3a", "Bottle", 74, False, False, 4),
    ("Saddle Room", "Sable & Sons", "#7b4a2b", "Bottle", 57, False, False, 5),
    ("Marmalade Cat", "Quillmere", "#e8842a", "Bottle", 81, False, False, 5),
    ("Library Red", "Sable & Sons", "#b3202e", "Bottle", 48, False, True, 5),
    ("Rose Window", "Nocturne", "#d9487d", "Sample", 30, True, False, 3),
    ("Plum Verdict", "Nocturne", "#5e2a6b", "Bottle", 85, False, True, 5),
    ("Plain Black", "Ardenne", "#1d1d1f", "Bottle", 25, False, False, 4)]

PENS = [("Title", "Brand", "Nib size", "Nib material", "Filling system", "Color"),
    ("Heron 40", "Quillmere", "Fine", "Steel", "Piston", "#1f3f66"),
    ("Pocket Rook", "Ardenne", "Medium", "Steel", "Cartridge/converter", "#b3202e"),
    ("Estuary", "Tamarack", "Broad", "14k gold", "Vacuum", "#2f6b52"),
    ("Student No. 2", "Sable & Sons", "Extra fine", "Steel", "Cartridge/converter", None)]
CARDS = [("Title", "Team", "Year", "Brand and set", "Card number"), *((name, "Harbor City", 2024, made, str(n)) for n, (name, made) in enumerate([
    ("Dario Whitlock", "Hardwood"), ("Tre Okonkwo", "Hardwood"), ("Milo Castellan", "Courtside"), ("Jaylen Prewitt", "Hardwood"), ("Andre Fontaine", "Skyline"),
    ("Kofi Marsh", "Skyline"), ("Luka Berrand", "Courtside"), ("Theo Vance", "Hardwood"), ("Isaiah Rook", "Skyline"), ("Cam Delacroix", "Courtside"),
    ("Marcus Hale", "Hardwood"), ("Nico Straud", "Skyline"), ("Dez Abernathy", "Hardwood"), ("Owen Tallis", "Courtside"), ("Remy Falk", "Skyline"),
    ("Silas Boone", "Hardwood"), ("Ty Marrow", "Courtside"), ("Quinn Adair", "Skyline"), ("Leo Santangelo", "Hardwood"), ("Benji Crowe", "Skyline"),
    ("Hal Winslow", "Courtside")], start=1))]

WANTED = [("The Lantern Tax", "Imra Vell", "Any edition is fine, but a hardcover would match the others."), ("Small Hours, Big Weather", "Nell Harrow", ""),
    ("The Clockmaker's Ferry", "Dov Lisker", "Second-hand is great.")]


def fill():
    db.migrate()
    connection = db.connect()
    if connection.execute("SELECT 1 FROM users").fetchone():
        sys.exit("This data folder already has accounts, so nothing was added.")
    create(connection, USERNAME, "Demo", PASSWORD, "admin")
    for starter, (names, *items) in {"1-books": BOOKS, "2-records": RECORDS, "3-pens": PENS, "4-inks": INKS, "5-trading-cards": CARDS}.items():
        s = STARTERS[starter]
        collection = connection.execute(
            "INSERT INTO collections (owner_id, name, title_label, cover_shape, look, pick_event, holds) VALUES (1, ?, ?, ?, ?, ?, ?)",
            (s["name"], s["title_label"], s["cover_shape"], s["look"], s["pick_event"], s.get("holds"))).lastrowid
        ids = {}
        for n, f in enumerate(s["fields"]):
            ids[f["label"]] = connection.execute(
                "INSERT INTO fields (collection_id, label, type, options, position, role, pick_value, lookup_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (collection, f["label"], f["type"], json.dumps(f.get("options", [])), n, f.get("role"), f.get("pick_value"), f.get("lookup"))).lastrowid
        for title, *values in items:
            custom = {str(ids[name]): v for name, v in zip(names[1:], values, strict=True) if v is not None}
            connection.execute("INSERT INTO items (collection_id, title, custom) VALUES (?, ?, ?)", (collection, title, json.dumps(custom)))
        if starter == "1-books":
            connection.executemany("INSERT INTO items (collection_id, title, notes, custom, wanted) VALUES (?, ?, ?, ?, 1)",
                                   [(collection, title, notes, json.dumps({str(ids["Author"]): by})) for title, by, notes in WANTED])
    connection.commit()
    print("Ready. The sign-in is at the top of tests/demo.py.")


if __name__ == "__main__":
    fill()
