"""The bookshelf that shows spines."""
import io
import random
import re

from PIL import Image

from conftest import add, new_collection, rows
from app import config, covers, spines


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def photo(client, item, *colors):
    """A cover in stripes of these colors."""
    picture = Image.new("RGB", (100, 100 * len(colors)))
    for n, color in enumerate(colors):
        picture.paste(color, (0, 100 * n, 100, 100 * n + 100))
    file = io.BytesIO()
    picture.save(file, "PNG")
    assert client.post(f"/items/{item}/photos", files={"photos": ("a.png", file.getvalue())}, data={"kind": "front"}).status_code == 303


def look(client, collection, more=""):
    page = client.get(f"/collections/{collection}?view=spines{more}").text
    return page, dict(re.findall(r'href="/items/(\d+)"[^>]*--back:(#\w{6});', page))


def test_spines_take_their_color_from_the_cover(ann):
    collection, fields = new_collection(ann, "1-books")
    red, drawn = (add(ann, collection, title=title, **{fields["Author"]: "Imra <b>Vell"}) for title in ("Tide & Time", "Ember"))
    photo(ann, red, "white", "white", "#c01820")
    page, backs = look(ann, collection)
    r, g, b = rgb(backs[str(red)])
    assert r > 150 and g < 60 and b < 60                     # not the white, though there's more of it
    assert backs[str(drawn)] == covers.colors("Ember")[0]
    assert "Tide &amp; Time" in page and "Imra &lt;b&gt;Vell" in page and "<b>Vell" not in page
    for file in config.IMAGE_DIR.iterdir():
        file.unlink()
    spines._from_photo.cache_clear()
    assert look(ann, collection)[1][str(red)] == spines.PLAIN[0]   # its file is lost


def test_words_can_always_be_read():
    rng = random.Random(1)
    for _ in range(3000):
        shares = [(rng.random(), tuple(rng.randrange(256) for _ in range(3))) for _ in range(rng.randrange(1, 9))]
        whole = sum(share for share, _ in shares)
        shares = [(share / whole, color) for share, color in shares]   # as on a real cover
        back, words = map(rgb, spines.choose(shares))
        assert spines.contrast(back, words) >= 4.5, shares
    for palette in covers.PALETTES:
        assert spines.contrast(rgb(palette[0]), rgb(palette[3])) >= 4.5, palette


def test_what_fits():
    assert spines._lines("Ember") == ["Ember"]
    assert spines._lines("The Long Way Around") == ["The Long", "Way Around"]
    assert max(map(len, spines._lines("word " * 60))) < 30
    assert len(spines._lines("x" * 300)[0]) <= 44 and spines._lines("") == [""]
    assert spines.spine("Ember", "Imra Vell")["by"] == "Imra Vell"
    assert spines.spine("The Winter Ledger", "Maximiliana Octavia Featherstonehaugh Vell")["by"] == "Vell"
    assert spines.spine("Ember") == spines.spine("Ember")
    assert spines.spine("Ember", format="Hardcover")["tall"] > spines.spine("Ember", format="Mass market")["tall"]


def test_where_spines_are_offered(ann):
    books, records = new_collection(ann, "1-books")[0], new_collection(ann, "2-records")[0]
    assert "view=spines" in ann.get(f"/collections/{books}").text and "view=spines" not in ann.get(f"/collections/{records}").text
    add(ann, records, title="Loud")
    assert 'class="spines"' not in ann.get(f"/collections/{records}?view=spines").text
    add(ann, books, title="Ember")
    assert 'class="spines"' not in ann.get(f"/collections/{books}").text
    ann.post(f"/collections/{books}/settings", data={"name": "Books", "title_label": "Title", "cover_shape": "portrait", "look": "spines", "pick_event": "started"})
    assert rows("SELECT look FROM collections WHERE id = ?", books)[0]["look"] == "spines"
    page = ann.get(f"/collections/{books}").text
    assert 'class="spines"' in page and page.count(">Spines</a>") == 1
