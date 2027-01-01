"""Draws a cover for items that have no photo, the pens in the pen tray, and bottles of ink. The same title always gets the same picture."""
import random
import textwrap

from markupsafe import Markup, escape

SIZES = {"portrait": (200, 300), "square": (200, 200), "wide": (200, 150), "card": (200, 280)}
# background, main, accent, words
PALETTES = [
    ("#14213d", "#e8623c", "#f7c873", "#fff4dc"), ("#0f4c5c", "#2f8f9d", "#f2d16b", "#f4fbf7"),
    ("#3c1642", "#8d5a97", "#f0b67f", "#fdeee0"), ("#24483a", "#7fb069", "#f1c453", "#f7f3dd"),
    ("#f0a202", "#202c39", "#d95d39", "#202c39"), ("#d7e4ea", "#3a6b8c", "#e58a4e", "#173247"),
    ("#f3dfb8", "#c8763a", "#7a3e1d", "#4b2411"), ("#7a1f2b", "#d8a035", "#f4e2b8", "#fdf3d9"),
    ("#e6ecf0", "#3b5b75", "#b23a48", "#1e3244"), ("#2b0a3d", "#ff4d8d", "#38d6e0", "#fdf0ff"),
    ("#8c3b1b", "#f2a65a", "#3d1c0f", "#ffeeda"), ("#0b132b", "#1c7293", "#9ef0d0", "#eafff7"),
]


def _planet(w, h, a, b, rnd):
    x, y = w / 2, h * .5
    return (f'<circle cx="{x}" cy="{y}" r="{w * .26}" fill="{a}"/><ellipse cx="{x}" cy="{y}" rx="{w * .43}" ry="{w * .09}" '
            f'fill="none" stroke="{b}" stroke-width="5" transform="rotate(-18 {x} {y})"/>')


def _sun(w, h, a, b, rnd):
    rings = "".join(f'<circle cx="{w / 2}" cy="{h * .8}" r="{w * .085 * i}" fill="{a if i % 2 else b}"/>' for i in range(6, 0, -1))
    return rings + f'<rect y="{h * .8}" width="{w}" height="{h}" fill="{a}"/>'


def _waves(w, h, a, b, rnd):
    return "".join(f'<path d="M{-50 * rnd.random():.0f} {h * (.22 + i * .13):.0f}' + "q25 -24 50 0" + "t50 0" * 5 +
                   f'" fill="none" stroke="{b if i % 3 == 1 else a}" stroke-width="10"/>' for i in range(6))


def _stripes(w, h, a, b, rnd):
    return "".join(f'<rect x="-60" y="{h * (.12 + i * .12):.0f}" width="{w * (.6 + rnd.random() * .7):.0f}" height="{h * .06:.0f}" '
                   f'fill="{b if i % 3 == 1 else a}" transform="rotate(-14 {w / 2} {h / 2})"/>' for i in range(7))


def _tiles(w, h, a, b, rnd):
    size, shapes = min(w / 5, h / 4.6), []
    for i in range(16):
        x, y = (w - 4 * size) / 2 + size * (i % 4), (h - 4 * size) / 2 + size * (i // 4)
        fill = a if rnd.random() > .35 else b
        shapes.append(rnd.choice([
            f'<rect x="{x}" y="{y}" width="{size}" height="{size}" fill="{fill}"/>',
            f'<circle cx="{x + size / 2}" cy="{y + size / 2}" r="{size / 2}" fill="{fill}"/>',
            f'<path d="M{x} {y}h{size}L{x} {y + size}z" fill="{fill}"/>']))
    return "".join(shapes)


def _hills(w, h, a, b, rnd):
    return (f'<circle cx="{w * .7}" cy="{h * .34}" r="{w * .13}" fill="{b}"/>'
            f'<path d="M0 {h * .7}Q{w * .3} {h * .38} {w * .6} {h * .7}T{w} {h * .6}V{h}H0z" fill="{a}"/>')


PICTURES = [_planet, _sun, _waves, _stripes, _tiles, _hills]


def colors(title):
    """The background and words of the cover drawn for this title, so its spine matches."""
    palette = random.Random(title).choice(PALETTES)
    return palette[0], palette[3]


def cover(title, subtitle="", shape="portrait", color=None):
    w, h = SIZES[shape]
    rnd = random.Random(title)
    back, main, accent, words = rnd.choice(PALETTES)
    tall = shape in ("portrait", "card")
    lines = textwrap.wrap(title, 13 if tall else 18, max_lines=4, placeholder="…") or [""]
    size = 23 if tall else 19
    top = h - 34 - len(lines) * size
    if color:   # a swatch, for inks and anything else with a color
        back, words = "#ffffff", "#1c1f22"
        picture = f'<rect x="14" y="14" width="{w - 28}" height="{top - 18}" rx="3" fill="{escape(color)}"/>'
    else:
        picture = rnd.choice(PICTURES)(w, top, main, accent, rnd)
    text = "".join(f'<text x="14" y="{top + (i + 1) * size}" font-size="{size}" font-weight="700">{escape(line)}</text>'
                   for i, line in enumerate(lines))
    return Markup(f'<svg class="art" viewBox="0 0 {w} {h}" aria-hidden="true"><rect width="{w}" height="{h}" fill="{back}"/>'
                  f'<svg width="{w}" height="{top}">{picture}</svg><g fill="{words}">{text}'
                  f'<text x="14" y="{h - 13}" font-size="13">{escape(textwrap.shorten(str(subtitle or ""), 26, placeholder="…"))}</text></g></svg>')


# ---------- The pen tray ----------

PEN_COLORS = ["#1f3f66", "#b3202e", "#2f6b52", "#26282b", "#d98a2b", "#5e2a6b", "#d9d3c4", "#6a4427"]   # for pens with no color filled in
# The shading and outline every pen shares. It goes on the page once.
PEN_PARTS = Markup("""<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<linearGradient id="pen-shine" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".12"/><stop offset=".22" stop-color="#fff" stop-opacity=".5"/>
<stop offset=".38" stop-color="#fff" stop-opacity=".04"/><stop offset="1" stop-opacity=".42"/></linearGradient>
<clipPath id="pen-body"><path d="M8 22Q8 8 34 7H194V37H34Q8 36 8 22z"/><path d="M200 9H392Q432 12 432 22T392 35H200z"/></clipPath></defs></svg>""")


def pen(title, color=None, ink=None):
    """A capped pen lying on its side. `ink` is the color showing in its window."""
    rnd = random.Random(title)
    body, trim = rnd.choice(PEN_COLORS), rnd.choice(["#c9a24b", "#c8ccd0"])
    window = (f'<rect x="206" y="9" width="26" height="26" fill="{escape(ink)}"/>'
              '<rect x="206" y="12" width="26" height="4" fill="#fff" opacity=".35"/>') if ink else ""
    return Markup(f'<svg class="pen" viewBox="0 0 440 44" aria-hidden="true"><g>'
                  f'<g clip-path="url(#pen-body)"><rect width="440" height="44" fill="{escape(color or body)}"/>{window}'
                  f'<rect width="440" height="44" fill="url(#pen-shine)"/></g>'
                  f'<path d="M180 6h6v32h-6zM189 6h11v32h-11zM384 10.5h4v24h-4zM26 15H128Q136 15 136 19T128 23H26z" fill="{trim}"/>'
                  f'<path d="M28 17H126" stroke="#fff" stroke-opacity=".6" stroke-width="1.5"/></g></svg>')


# ---------- The ink shelf ----------

# Each kind of bottle: its outline, the space inside for ink, the top and bottom of that space, and its neck and cap.
_CAP = '<path d="M50 36h36v20H50z" fill="#fff" fill-opacity=".3" stroke="#7d8b94" stroke-opacity=".8"/><rect x="42" y="12" width="52" height="28" rx="4" fill="#3d434a" stroke="#8a959d" stroke-width="1.5"/><rect x="47" y="12" width="7" height="28" fill="#fff" opacity=".22"/>'
BOTTLES = {
    "square": ("M28 52H108Q118 52 118 62V138Q118 148 108 148H28Q18 148 18 138V62Q18 52 28 52z",
               "M31 58H105Q112 58 112 65V133Q112 140 105 140H31Q24 140 24 133V65Q24 58 31 58z", 58, 140, _CAP),
    "round": ("M50 54C20 58 10 84 10 106C10 134 26 148 44 148H92C110 148 126 134 126 106C126 84 116 58 86 54z",
              "M52 61C26 65 17 86 17 106C17 130 31 140 46 140H90C105 140 119 130 119 106C119 86 110 65 84 61z", 61, 140, _CAP),
    "faceted": ("M40 53H96L116 80V138Q116 148 106 148H30Q20 148 20 138V80z",
                "M43 60H93L110 83V134Q110 140 104 140H32Q26 140 26 134V83z", 60, 140, _CAP),
    "sample": ("M54 46H82V134Q82 148 68 148T54 134z", "M58 50H78V133Q78 144 68 144T58 133z", 50, 144,
               '<rect x="50" y="26" width="36" height="22" rx="3" fill="#e9ecee" stroke="#7d8b94"/><path d="M57 27v20M64 27v20M71 27v20M78 27v20" stroke="#aeb8be" stroke-width="2"/>')}
# What the bottles share. It goes on the page once.
BOTTLE_PARTS = Markup('<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs><linearGradient id="glass"><stop offset="0" stop-opacity=".3"/>'
    '<stop offset=".16" stop-color="#fff" stop-opacity=".34"/><stop offset=".3" stop-color="#fff" stop-opacity=".03"/><stop offset=".8" stop-opacity="0"/><stop offset="1" stop-opacity=".34"/></linearGradient>'
    + "".join(f'<clipPath id="in-{kind}"><path d="{inside}"/></clipPath>' for kind, (_, inside, *_) in BOTTLES.items()) + "</defs></svg>")


def bottle(brand="", color=None, left=None, sample=False):
    """A bottle of ink, filled to `left` percent, or nearly full if that isn't known. Each brand keeps to one shape."""
    kind = "sample" if sample else random.Random(str(brand or "")).choice(["square", "round", "faceted"])
    outline, _, top, bottom, cap = BOTTLES[kind]
    level = 92 if left is None else max(0, min(100, left))
    surface = round(bottom - (bottom - top) * level / 100, 1)
    ink = (f'<rect y="{surface}" width="136" height="150" fill="{escape(color or "#9aa3a8")}"/>'
           f'<rect y="{surface}" width="136" height="3" fill="#fff" opacity=".4"/>') if level else ""
    return Markup(f'<svg class="art" viewBox="0 0 136 150" aria-hidden="true">{cap}<path d="{outline}" fill="#eaf1f4" fill-opacity=".5" stroke="#7d8b94" stroke-width="1.5"/>'
                  f'<g clip-path="url(#in-{kind})">{ink}</g><path d="{outline}" fill="url(#glass)"/></svg>')
