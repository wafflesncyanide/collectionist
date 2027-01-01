"""Draws the spines on a bookshelf, in colors taken from each cover. The same book always gets the same spine."""
import colorsys
import random
import textwrap
from functools import lru_cache

from PIL import Image

from app import covers, images

PLAIN = ("#8a8f98", "#1c1f22")   # for a photo whose file is lost
TALL = {"Hardcover": 264, "Paperback": 244, "Mass market": 220}   # in pixels


def _light(color):
    """How bright a color looks, from 0 to 1, as the accessibility guidelines work it out."""
    parts = [c / 255 / 12.92 if c / 255 <= .04045 else ((c / 255 + .055) / 1.055) ** 2.4 for c in color]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def contrast(one, other):
    light, dark = sorted((_light(one), _light(other)), reverse=True)
    return (light + .05) / (dark + .05)


def _hex(color):
    return "#%02x%02x%02x" % tuple(color)


def choose(shares):
    """The spine's color and its words' color, from [(how much of the cover, color)]. Strong colors beat grays and near-whites."""
    def weight(found):
        share, color = found
        _, light, strong = colorsys.rgb_to_hls(*(c / 255 for c in color))
        return share * (.25 + strong * (1 - abs(2 * light - 1)))
    back = max(shares, key=weight)[1]
    words = max((color for share, color in shares if share > .02), key=lambda color: contrast(back, color))
    if contrast(back, words) < 4.5:   # hard to read, so white or black instead. One of the two always passes
        words = max(((255, 255, 255), (0, 0, 0)), key=lambda color: contrast(back, color))
    return _hex(back), _hex(words)


@lru_cache(maxsize=5000)   # a photo never changes once it's saved
def _from_photo(name):
    try:
        with Image.open(images.path(name, small=True)) as picture:
            picture.draft("RGB", (60, 90))   # reads it at a fraction of its size, which is much quicker
            small = picture.convert("RGB").resize((40, 60)).quantize(8)
    except OSError:
        return None
    palette = small.getpalette()
    return choose([(count / 2400, tuple(palette[i * 3:i * 3 + 3])) for count, i in small.getcolors()])


def _lines(title):
    """The title in one line, or two about as long as each other."""
    title = textwrap.shorten(title, 44, placeholder="…") if len(title) > 44 else title
    spaces = [n for n, letter in enumerate(title) if letter == " "]
    if len(title) <= 17 or not spaces:
        return [title]
    middle = min(spaces, key=lambda n: abs(n - len(title) / 2))
    return [title[:middle], title[middle + 1:]]


def spine(title, maker="", photo=None, format=""):
    """What the page needs to draw one: words, colors, height, width and decoration."""
    back, words = (_from_photo(photo) or PLAIN) if photo else covers.colors(title)
    rnd = random.Random(title)
    lines, tall = _lines(title), TALL.get(format, 240) + rnd.randrange(-8, 9)
    room = tall - 48 - max(map(len, lines)) * 8.3   # what the title leaves, going by how wide letters usually are
    name = str(maker or "").strip()
    name = next((n for n in (name, *name.split()[-1:]) if len(n) * 6.5 <= room), "")   # all of it, the last name, or nothing
    return {"lines": lines, "by": name, "back": back, "words": words, "tall": tall, "thick": rnd.randrange(50, 59) if len(lines) > 1 else rnd.randrange(36, 47),
            "bands": rnd.choice(["bare", "rules", "caps", "ends"])}
