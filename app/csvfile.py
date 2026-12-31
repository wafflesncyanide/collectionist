"""Reading and writing CSV files, and tidying the ways spreadsheets write things."""
import csv
import io
import re
from datetime import date, datetime

MAX_BYTES, MAX_ROWS, MAX_COLUMNS = 5 * 1024 * 1024, 10_000, 100
FORMULA = r"[=+\-@\t\r]"   # a spreadsheet may run a cell that starts with one of these
SHORT_DATE = re.compile(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})")


class BadFile(Exception):
    """The message is shown to the person who chose the file."""


def guard(text):
    """Puts ' in front of text a spreadsheet would treat as a formula. `read` takes it off again."""
    return "'" + text if re.match(f"'*{FORMULA}", text) else text


def _clean(cell):
    cell = cell.strip()
    if match := re.fullmatch(r'="(.*)"', cell, re.DOTALL):   # how some exports stop ISBNs turning into numbers
        return match[1].strip()
    return cell[1:] if re.match(f"'+{FORMULA}", cell) else cell


def write(names, rows):
    file = io.StringIO(newline="")
    csv.writer(file).writerows([names, *rows])
    return file.getvalue().encode("utf-8-sig")   # the mark at the start makes Excel read accents correctly


def decode(data):
    if len(data) > MAX_BYTES:
        raise BadFile("That file is too big. The limit is 5 MB.")
    if data.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
        raise BadFile("That's a spreadsheet, not a CSV file. Open it, choose Save as or Download, and pick CSV.")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")   # older versions of Excel


def read(text):
    """Returns the column names and the rows as (row number in a spreadsheet, cells)."""
    if "\0" in text:
        raise BadFile("That isn't a CSV file.")
    try:
        # The first line shows what separates the columns: whichever splits it into the most.
        mark = max(",;\t", key=lambda m: len(next(csv.reader(io.StringIO(text, newline=""), delimiter=m), [])))
        rows = [[_clean(cell) for cell in row] for row in csv.reader(io.StringIO(text, newline=""), delimiter=mark)]
    except csv.Error:
        raise BadFile("That file couldn't be read as CSV.")
    names = rows[0] if rows else []
    if not any(names):
        raise BadFile("The first row has to hold the column names.")
    if len(names) > MAX_COLUMNS:
        raise BadFile(f"That file has more than {MAX_COLUMNS} columns.")
    width = len(names)
    found = [(n, (row + [""] * width)[:width]) for n, row in enumerate(rows[1:], start=2) if any(row)]
    if not found:
        raise BadFile("That file has column names but nothing under them.")
    if len(found) > MAX_ROWS:
        raise BadFile(f"That file has more than {MAX_ROWS:,} rows. Split it into smaller files.")
    return [name[:60] or f"Column {n}" for n, name in enumerate(names, start=1)], found


# ---------- Tidying one value, ready for the same checks as the item form ----------

def _date(text, day_first):
    text = re.sub(r"[T ]\d{1,2}:\d{2}.*$", "", text)   # drops a time of day
    if match := SHORT_DATE.fullmatch(text):
        first, second, year = map(int, match.groups())
        if len(match[3]) == 2:
            year += 2000 if year <= date.today().year % 100 else 1900
        day, month = (first, second) if day_first else (second, first)
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return text
    for style in ("%Y-%m-%d", "%Y/%m/%d", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(text, style).date().isoformat()
        except ValueError:
            pass
    return text


def _number(text):
    if re.fullmatch(r"[^,]*,\d{1,2}", text):   # 12,50 or 1.012,50
        return text.replace(".", "").replace(",", ".")
    return text


def tidy(kind, text, day_first=False):
    """Anything it doesn't understand is returned as it was, for the checks to refuse."""
    if kind in ("date", "number", "price", "quantity", "rating", "checkbox", "color") and len(text) > 100:
        return text   # none of these are that long, and some patterns below are slow on long text
    low = text.casefold()
    if not text:
        return ""
    if kind == "date":
        return _date(text, day_first)
    if kind == "number":
        return _number(text.rstrip("% "))
    if kind == "price":
        return _number(re.sub(r"^[^\d.\-]+|[^\d]+$", "", text) or text)
    if kind == "quantity":
        return re.sub(r"\.0+$", "", text)
    if kind == "rating":
        if set(text) <= {"★", "☆"}:
            return str(text.count("★") or "")
        text = re.sub(r"(\.0+)?\s*(of|/|out of)\s*5(\.0+)?$|\.0+$", "", low).strip()
        return "" if text == "0" else text   # 0 is how some sites write "not rated"
    if kind == "checkbox":
        return "" if low in ("no", "n", "false", "0") else "1" if low in ("yes", "y", "true", "1", "x", "✓") else text
    if kind == "color" and re.fullmatch(r"[0-9a-f]{6}", low):
        return "#" + low
    if kind == "tags":
        return text.replace(";", ",")
    return text
