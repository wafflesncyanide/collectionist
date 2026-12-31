"""What the lookups share. discogs.py and openlibrary.py each find things and describe them as facts."""


class LookupFailed(Exception):
    """Carries a message to show. Typing the details in by hand always still works."""


def fill(field_list, facts):
    """Matches facts to a collection's own fields, as {input name: text}. Skips any that don't fit."""
    typed = {}
    for f in field_list:
        value = facts.get(f["lookup_key"] or "", "")
        if f["type"] == "dropdown":
            same = lambda option: option.casefold() == value.casefold()
            if f["lookup_key"] == "speed":   # "33 rpm" also matches a choice such as "33 1/3"
                same = lambda option: option[:2] == value[:2]
            value = next((o for o in f["options"] if value and same(o)), "")
        elif f["type"] == "number" and not value.isdecimal():
            value = ""
        elif f["type"] not in ("text", "number"):
            value = ""
        if value:
            typed[f"f{f['id']}"] = value
    return typed
