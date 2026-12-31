"""Custom fields: loading them, checking what was typed, and showing values."""
import json
import math
import re
from datetime import date

TYPES = {"text": "Text", "number": "Number", "date": "Date", "dropdown": "Dropdown",
         "rating": "Rating", "checkbox": "Checkbox", "color": "Color", "link": "Link"}
# Which kinds of field can play each part.
ROLE_TYPES = {"subtitle": ("text", "dropdown"), "status": ("dropdown",), "color": ("color",), "amount": ("number",)}


def as_field(row):
    return {**dict(row), "options": json.loads(row["options"])}


def load(db, collection_id, hidden=False):
    """The collection's fields in order. `hidden` picks the hidden ones instead."""
    rows = db.execute("SELECT * FROM fields WHERE collection_id = ? AND hidden = ? ORDER BY position, id",
                      (collection_id, hidden))
    return [as_field(row) for row in rows]


def with_role(field_list, role):
    return next((f for f in field_list if f["role"] == role), None)


def parse_number(text):
    number = float(text.replace(",", ""))
    if not math.isfinite(number) or abs(number) > 1e15:
        raise ValueError
    return int(number) if number.is_integer() else number


def parse(field, text, old=None):
    """Turns form text into the value to store, or None if blank. Raises ValueError with a message."""
    text, kind = (text or "").strip(), field["type"]
    if kind == "checkbox":
        return bool(text)
    if not text:
        if field["required"]:
            raise ValueError("This one is required.")
        return None
    if len(text) > 2000:
        raise ValueError("Use 2,000 characters or fewer.")
    try:
        if kind == "number":
            return parse_number(text)
        if kind == "date":
            return date.fromisoformat(text).isoformat()
        if kind == "rating":
            if text not in "12345" or len(text) != 1:
                raise ValueError
            return int(text)
    except ValueError:
        raise ValueError({"number": "Enter a number.", "date": "Enter a date.", "rating": "Choose 1 to 5."}[kind])
    if kind == "dropdown" and text not in field["options"] and text != old:
        raise ValueError("Choose one from the list.")
    if kind == "color" and not re.fullmatch(r"#[0-9a-fA-F]{6}", text):
        raise ValueError("Choose a color.")
    if kind == "link" and not re.match(r"https?://\S+$", text):
        raise ValueError("Start the link with http:// or https://.")
    return text


def show(field, value):
    """A value as people read it."""
    if field["type"] == "checkbox":
        return "Yes" if value else "No"
    if value is None:
        return ""
    if field["type"] == "rating":
        return f"{value} of 5"
    if field["type"] == "date":
        day = date.fromisoformat(value)
        return f"{day.day} {day:%b %Y}"
    return str(value)
