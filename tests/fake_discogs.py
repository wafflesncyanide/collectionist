"""Made-up Discogs replies, so tests never use the network. The layout is from memory
and third-party guides, because Discogs' own docs couldn't be read automatically."""

SEARCH = {"results": [
    {"id": 101, "title": "Coin Return - Neon Laundromat", "year": "1983", "country": "US", "label": ["Static Tape", "Static Tape"],
     "catno": "ST-12", "format": ["Vinyl", "LP", "Album"], "thumb": "https://i.discogs.com/a.jpg"},
    {"id": 102, "title": "Coin Return - <b>Neon</b>", "thumb": "https://evil.example/x.jpg"},
    {"title": "No ID"}]}
RELEASE = {"id": 101, "title": "Neon Laundromat", "year": 1983, "country": "US",
           "artists": [{"name": "Coin Return (4)", "anv": "", "join": "&"}, {"name": "Lola", "anv": "", "join": ""}],
           "labels": [{"name": "Static Tape (2)", "catno": "ST-12"}],
           "formats": [{"name": "Vinyl", "descriptions": ["LP", "Album", "33 ⅓ RPM"]}],
           "genres": ["Electronic", "Pop"], "styles": ["Synth-pop"],
           "identifiers": [{"type": "Matrix / Runout", "value": "X"}, {"type": "Barcode", "value": "0 12345 67890 5"}],
           "images": [{"type": "primary", "uri150": "https://i.discogs.com/a150.jpg"}]}


WANTS = {"pagination": {"page": 1, "pages": 2, "items": 51}, "wants": [
    {"id": 101, "basic_information": {"id": 101, "title": "Neon Laundromat", "year": 1983, "thumb": "https://i.discogs.com/a.jpg",
     "artists": RELEASE["artists"], "labels": RELEASE["labels"], "formats": [{"name": "Vinyl", "descriptions": ["LP"]}]}},
    {"id": 103, "basic_information": {"title": "<i>Odd</i>", "thumb": "https://evil.example/x.jpg", "year": 0}}, {}]}


def fetch(url, token=""):
    if "/oauth/identity" in url:
        return {"id": 1, "username": "crate digger"}
    if "/wants" in url:
        return WANTS
    return SEARCH if "/database/search" in url else RELEASE
