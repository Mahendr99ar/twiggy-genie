"""Draws one top-view plate for every dish type in the dataset, as small SVG files.

  python scripts/draw_food.py

Each dish is a plate or bowl plus a few simple shapes. The random numbers are seeded
with the dish name, so running it again gives exactly the same pictures.
"""
import json
import math
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "food"

CELADON, SLATE, CHALK, STEEL = ("#c3d2c5", "#aebfb1"), ("#40566a", "#34485a"), ("#f4f3ee", "#dcdcd3"), ("#d3d9db", "#b9c2c5")
GREEN, DEEP_GREEN = "#5f8f3e", "#3f6b2c"


class Plate:
    def __init__(self, name: str):
        self.random, self.shapes = random.Random(name), []

    def add(self, shape: str) -> None:
        self.shapes.append(shape)

    # --- Building blocks ---
    def circle(self, x, y, r, fill, extra=""):
        self.add(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="{fill}" {extra}/>')

    def oval(self, x, y, rx, ry, fill, turn=0, extra=""):
        self.add(f'<ellipse cx="{x:.1f}" cy="{y:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{fill}" '
                 f'transform="rotate({turn:.0f} {x:.1f} {y:.1f})" {extra}/>')

    def path(self, d, fill="none", stroke="none", width=0, extra=""):
        self.add(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" stroke-linecap="round" '
                 f'stroke-linejoin="round" {extra}/>')

    def spot(self, radius, x=100, y=100):
        """A random point inside a circle, spread evenly."""
        angle, distance = self.random.uniform(0, math.tau), radius * math.sqrt(self.random.random())
        return x + distance * math.cos(angle), y + distance * math.sin(angle)

    def blob(self, x, y, r, fill, wobble=0.14, points=9):
        """A soft, uneven round shape."""
        turn = self.random.uniform(0, math.tau)
        p = [(x + r * self.random.uniform(1 - wobble, 1 + wobble) * math.cos(turn + i * math.tau / points),
              y + r * self.random.uniform(1 - wobble, 1 + wobble) * math.sin(turn + i * math.tau / points))
             for i in range(points)]
        mid = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(p, p[1:] + p[:1])]
        d = f"M{mid[-1][0]:.1f} {mid[-1][1]:.1f}" + "".join(
            f"Q{a[0]:.1f} {a[1]:.1f} {m[0]:.1f} {m[1]:.1f}" for a, m in zip(p, mid))
        self.path(d + "Z", fill)

    # --- Dishes to serve on ---
    def dish(self, colours, r=92):
        rim, well = colours
        self.circle(100, 100, r, rim)
        self.circle(100, 100, r * .8, well, 'opacity=".55"')

    def bowl(self, colours, filling, r=84):
        rim, inner = colours
        self.circle(100, 100, r, rim)
        self.circle(100, 100, r * .87, inner)
        self.circle(100, 102, r * .81, filling)

    def small_bowl(self, x, y, r, filling, colours=STEEL):
        self.circle(x, y, r, colours[0])
        self.circle(x, y, r * .82, colours[1])
        self.circle(x, y + .5, r * .72, filling)

    # --- Food ---
    def grains(self, count, colours, radius=60, x=100, y=100, size=(5, 1.7)):
        for _ in range(count):
            self.oval(*self.spot(radius, x, y), *size, self.random.choice(colours), self.random.uniform(0, 180))

    def leaves(self, count=6, radius=48, x=100, y=100, size=5):
        """Coriander: three small round lobes."""
        for _ in range(count):
            cx, cy = self.spot(radius, x, y)
            turn, colour = self.random.uniform(0, math.tau), self.random.choice([GREEN, DEEP_GREEN])
            for i in range(3):
                angle = turn + i * 1.5
                self.oval(cx + size * .7 * math.cos(angle), cy + size * .7 * math.sin(angle), size * .75, size * .5,
                          colour, math.degrees(angle))

    def pieces(self, count, colour, light, r=13, ring=33, cubes=False):
        """Paneer cubes or meat pieces, spaced around the centre."""
        start = self.random.uniform(0, math.tau)
        spots = [(100 + ring * math.cos(start + i * math.tau / (count - 1)),
                  101 + ring * math.sin(start + i * math.tau / (count - 1))) for i in range(count - 1)] + [(100, 101)]
        for x, y in spots:
            if cubes:
                turn = self.random.uniform(0, 90)
                self.add(f'<rect x="{x - r:.1f}" y="{y - r:.1f}" width="{2 * r}" height="{2 * r}" rx="4" fill="{colour}" '
                         f'transform="rotate({turn:.0f} {x:.1f} {y:.1f})"/>')
                self.add(f'<rect x="{x - r * .6:.1f}" y="{y - r * .6:.1f}" width="{r * 1.2:.1f}" height="{r * 1.2:.1f}" '
                         f'rx="3" fill="{light}" transform="rotate({turn:.0f} {x:.1f} {y:.1f})"/>')
            else:
                self.blob(x, y, r * self.random.uniform(.9, 1.15), colour, .2, 7)
                self.blob(x - 2, y - 3, r * .5, light, .2, 7)

    def cream(self, colour="#fff3df"):
        self.path("M70 92c8-22 44-26 56-6s-8 42-30 38-20-28 0-28 18 14 8 16", "none", colour, 3.4, 'opacity=".9"')

    def onion(self, count=3, radius=42):
        for _ in range(count):
            x, y = self.spot(radius)
            self.circle(x, y, 8, "none", 'stroke="#b76a93" stroke-width="2.4"')
            self.circle(x, y, 4.4, "none", 'stroke="#d9a5c0" stroke-width="1.6"')

    def lemon(self, x, y, r=11):
        self.circle(x, y, r, "#e6b93a")
        self.circle(x, y, r * .8, "#f7e08c")
        for i in range(4):
            a = i * math.pi / 4
            self.path(f"M{x - r * .7 * math.cos(a):.1f} {y - r * .7 * math.sin(a):.1f}L{x + r * .7 * math.cos(a):.1f} "
                      f"{y + r * .7 * math.sin(a):.1f}", stroke="#e6b93a", width=1.2)

    def save(self, name: str) -> None:
        slug = name.lower().replace(" ", "-")
        (OUT / f"{slug}.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">' + "".join(self.shapes) + "</svg>\n",
            encoding="utf-8")


# --- One function per family ------------------------------------------------

def curry(p, sauce, piece, light, cubes=False, cream=False, plate=SLATE, count=6, r=13):
    p.bowl(plate, sauce)
    for _ in range(9):
        p.oval(*p.spot(55), 9, 3, light, p.random.uniform(0, 180), 'opacity=".25"')
    if count:
        p.pieces(count, piece, light, r, cubes=cubes)
    if cream:
        p.cream()
    p.leaves(7)


def biryani(p, kind):
    p.bowl(STEEL, "#e8b85c")
    p.grains(190, ["#f6e6bd", "#eec871", "#e29f3c", "#fbf3dc"], 64)
    if kind == "egg":
        for x, y, turn in ((78, 88, 20), (122, 92, -30), (99, 126, 80)):
            p.oval(x, y, 17, 13, "#fffaf0", turn)
            p.circle(x, y, 7.5, "#eda52c")
    else:
        colour, light, cubes = {"chicken": ("#a5522a", "#cb7d45", False), "mutton": ("#6f3524", "#985139", False),
                                "paneer": ("#eec98c", "#fbe9c8", True), "veg": ("#d9772f", "#7da04e", True)}[kind]
        p.pieces(5, colour, light, 13 if not cubes else 10, 35, cubes)
    p.onion(3)
    p.leaves(9, 55)


def rice(p, colours, plate, bits=()):
    p.dish(plate)
    p.blob(100, 100, 60, colours[0], .05, 14)
    p.grains(170, colours, 55)
    for _ in range(22 if bits else 0):
        x, y = p.spot(50)
        p.oval(x, y, 3.8, 3, p.random.choice(bits), p.random.uniform(0, 180))
    p.leaves(7)


def dosa(p, filling):
    p.dish(CELADON)
    p.path("M34 118 Q92 44 168 66 Q178 78 170 90 Q108 86 50 140 Q34 134 34 118Z", "#d58c3a")
    p.path("M36 118 Q94 50 168 70 Q120 74 44 130Z", "#eab564")
    for i in range(9):
        x = 56 + i * 12
        p.path(f"M{x} {112 - i * 4.6:.0f}q7 -7 14 -9", stroke="#b56a24", width=1.6, extra='opacity=".6"')
    p.blob(45, 126, 9, filling)
    p.small_bowl(104, 144, 19, "#c6602b")
    p.small_bowl(144, 126, 17, "#f3f0dd")
    p.leaves(2, 8, 104, 144, 4)
    p.leaves(2, 7, 144, 126, 3.5)


def idli(p):
    p.dish(CELADON)
    for x, y in ((76, 74), (118, 70), (82, 116)):
        p.circle(x, y + 2, 23, "#d8d5c6")
        p.circle(x, y, 23, "#fbfaf4")
        p.circle(x, y, 15, "#f1efe4")
    p.small_bowl(133, 122, 26, "#cc7230")
    p.leaves(3, 13, 133, 122, 4)


def vada(p):
    p.dish(CHALK)
    for x, y in ((74, 78), (122, 80), (92, 124)):
        p.blob(x, y, 25, "#b06a28", .05, 14)
        p.blob(x, y - 1, 21, "#cd8a3e", .06, 14)
        p.circle(x, y, 7.5, "#dcdcd3")
    p.small_bowl(143, 130, 20, "#f0eed9", SLATE)
    p.leaves(3, 9, 143, 130, 3.5)


def bread(p, chole=False):
    p.dish(STEEL)
    if chole:
        for x, y in ((74, 76), (92, 126)):
            p.blob(x, y, 36, "#d79a48", .04, 14)
            p.blob(x - 3, y - 4, 29, "#ecbd72", .05, 14)
        p.small_bowl(139, 92, 32, "#7a3b1e")
        for _ in range(17):
            p.circle(*p.spot(19, 139, 92), 4.4, p.random.choice(["#c98b4b", "#dba566"]))
        p.leaves(3, 14, 139, 92, 4)
        p.onion(1, 5)
    else:
        p.blob(90, 96, 56, "#cf9a53", .03, 16)
        p.blob(89, 94, 51, "#e8c184", .03, 16)
        for _ in range(16):
            p.oval(*p.spot(42, 90, 95), p.random.uniform(3, 7), p.random.uniform(2, 4), "#a8662b",
                   p.random.uniform(0, 180), 'opacity=".6"')
        p.add('<rect x="82" y="87" width="15" height="13" rx="3" fill="#fbeaa6"/>')
        p.small_bowl(149, 133, 20, "#f7f5ec", SLATE)


def noodles(p):
    p.bowl(SLATE, "#c98638")
    for i in range(34):
        x, y = p.spot(40)
        bend = p.random.uniform(-38, 38)
        p.path(f"M{x - 24:.0f} {y:.0f}q12 {bend:.0f} 24 0t24 {bend / 3:.0f}", stroke=p.random.choice(
            ["#e9bd6d", "#d99f49", "#f2d08c"]), width=3.6)
    for _ in range(16):
        x, y = p.spot(50)
        p.path(f"M{x:.0f} {y:.0f}l{p.random.uniform(-10, 10):.0f} {p.random.uniform(-10, 10):.0f}",
               stroke=p.random.choice(["#d2562b", GREEN, "#f4efe0"]), width=3)


def roll(p):
    p.dish(CHALK)
    for y in (76, 118):
        p.add(f'<g transform="rotate(-24 100 {y})"><rect x="42" y="{y - 17}" width="112" height="34" rx="15" fill="#d9a256"/>'
              f'<rect x="46" y="{y - 14}" width="104" height="14" rx="7" fill="#edc587"/>'
              f'<rect x="36" y="{y - 17}" width="58" height="34" rx="8" fill="#eef0ec"/>'
              f'<ellipse cx="150" cy="{y}" rx="8" ry="15" fill="#8d3f22"/>'
              f'<circle cx="150" cy="{y - 6}" r="4" fill="{GREEN}"/><circle cx="151" cy="{y + 5}" r="4" fill="#d9a5c0"/></g>')
    p.lemon(142, 146)


def chaat(p, colours, bits):
    p.bowl(CELADON, colours[0])
    p.grains(80, colours, 58, size=(6.5, 4.6))
    p.grains(34, bits, 54, size=(4, 3.4))
    p.path("M66 82q14 -16 28 0t28 0t18 6M64 116q16 14 30 0t30 2", stroke="#6e2b16", width=3, extra='opacity=".75"')
    p.leaves(9, 52)


def pani_puri(p):
    p.dish(STEEL)
    for i in range(6):
        x, y = 100 + 53 * math.cos(i * math.pi / 3), 100 + 53 * math.sin(i * math.pi / 3)
        p.circle(x, y, 19, "#c4853a")
        p.circle(x - 1, y - 2, 16, "#e5b264")
        p.blob(x, y, 8.5, "#7b4a20")
        p.circle(x, y, 4, "#7f9c43")
    p.small_bowl(100, 100, 27, "#6f8f38", CHALK)
    p.leaves(4, 14, 100, 100, 4)


def pav(p, kind):
    p.dish(CELADON if kind != "bhaji" else STEEL)
    buns = {"bhaji": [(62, 74), (62, 122)], "vada": [(74, 84), (124, 112)], "dabeli": [(74, 84), (124, 112)]}[kind]
    for x, y in buns:
        if kind != "bhaji":
            p.blob(x + 2, y + 7, 31, "#d99f3b" if kind == "vada" else "#97391f", .07, 14)
        p.add(f'<rect x="{x - 27}" y="{y - 25}" width="54" height="48" rx="17" fill="#c27a34"/>'
              f'<rect x="{x - 23}" y="{y - 22}" width="44" height="36" rx="14" fill="#dc9d53"/>')
        if kind == "dabeli":
            for _ in range(7):
                p.circle(*p.spot(17, x, y - 3), 2.6, p.random.choice(["#a3262a", "#e8c26a"]))
    if kind == "bhaji":
        p.small_bowl(130, 98, 43, "#c24d22")
        p.add('<rect x="122" y="88" width="16" height="14" rx="3" fill="#fbe08a"/>')
        p.leaves(6, 24, 130, 100, 4.5)
    else:
        p.path("M128 60q22 -10 26 8q-12 10 -26 -8z", DEEP_GREEN)
        p.small_bowl(62, 141, 15, "#7a2d18")


def salad(p, kind):
    p.bowl(CHALK, "#dfe8c6")
    for _ in range(26):
        x, y = p.spot(53)
        p.blob(x, y, 12, p.random.choice(["#86ad52", "#6c9640", "#a9c777", "#4f7a33"]), .26, 8)
    if kind == "quinoa":
        p.grains(110, ["#f2e4bf", "#dfc88f", "#a9563a"], 40, size=(2.3, 2.3))
    elif kind == "chicken":
        for i in range(5):
            p.oval(72 + i * 14, 100 - i * 3, 8, 26, "#b8763a", 14)
            p.oval(70 + i * 14, 98 - i * 3, 5, 22, "#e6bd85", 14)
    else:
        p.pieces(6, "#d9803a", "#f6d9ae", 9, 34, True)
    for _ in range(4):
        x, y = p.spot(50)
        p.circle(x, y, 7.5, "#c9402f")
        p.circle(x, y, 4.6, "#e8806b")
    p.lemon(142, 74, 10)


def sweets(p, kind):
    if kind == "jamun":
        p.bowl(CHALK, "#d99a45", 80)
        for x, y in ((78, 82), (120, 80), (100, 118)):
            p.circle(x, y, 21, "#6a2f17")
            p.circle(x - 3, y - 4, 16, "#8a4323")
            p.oval(x - 7, y - 9, 6, 3, "#c98a5c", -30)
    elif kind == "rasmalai":
        p.bowl(SLATE, "#f6dfa0", 80)
        for x, y in ((78, 84), (121, 88), (96, 122)):
            p.circle(x, y, 20, "#e9c469")
            p.circle(x, y - 1, 18, "#fbedc2")
        for _ in range(16):
            p.oval(*p.spot(48), 4, 1.8, p.random.choice(["#7d9c3f", "#5f8f3e", "#c4501f"]), p.random.uniform(0, 180))
    else:
        p.bowl(CELADON, "#f8e3a1", 80)
        for _ in range(20):
            p.blob(*p.spot(48), 8, p.random.choice(["#d4483a", "#f0a63a", "#8fb24f", "#7c4a7a", "#fff6df"]), .15, 7)


def squares(p, colours, nuts):
    p.dish(CHALK if nuts != "chikki" else SLATE)
    for x, y, turn in ((74, 84, -12), (124, 88, 14), (98, 130, 4)):
        p.add(f'<g transform="rotate({turn} {x} {y})"><rect x="{x - 23}" y="{y - 20}" width="46" height="42" rx="5" '
              f'fill="{colours[0]}"/><rect x="{x - 23}" y="{y - 23}" width="46" height="40" rx="5" fill="{colours[1]}"/></g>')
        for _ in range(12 if nuts == "chikki" else 5):
            p.oval(*p.spot(16, x, y - 3), 4, 2.8, colours[2], p.random.uniform(0, 180))


def thali(p):
    p.circle(100, 100, 94, STEEL[0])
    p.circle(100, 100, 85, "#c6ced1")
    for i, filling in enumerate(["#c4642c", "#e7b53c", "#6d8b3c", "#f7f4e8", "#7a3b1e"]):
        angle = math.radians(-168 + i * 39)
        p.small_bowl(100 + 58 * math.cos(angle), 94 + 58 * math.sin(angle), 18.5, filling, CHALK)
    p.blob(82, 126, 25, "#fbfaf2", .06, 12)
    p.grains(46, ["#ffffff", "#e9e7da"], 21, 82, 126, (4, 1.5))
    p.blob(130, 128, 24, "#d9a256", .04, 14)
    p.blob(129, 126, 20, "#edc587", .05, 14)
    p.leaves(3, 12, 82, 126, 3.5)


def fish(p):
    p.dish(SLATE)
    for x, y, turn in ((82, 82, -28), (112, 116, -28)):
        p.add(f'<g transform="rotate({turn} {x} {y})"><path d="M{x - 48} {y}q30 -30 72 -6l20 -14v40l-20 -14q-42 24 -72 -6z" '
              f'fill="#b5672a"/><path d="M{x - 40} {y - 1}q28 -20 62 -3q-30 10 -62 3z" fill="#dc9747"/></g>')
    p.onion(3, 60)
    p.lemon(150, 90)
    p.leaves(5, 60)


def seafood(p, kind):
    curry(p, "#cf5a26" if kind == "prawn" else "#a83c1c", "", "#f0a05c", count=0, plate=CELADON)
    if kind == "prawn":
        for i in range(5):
            a = i * math.tau / 5
            x, y = 100 + 32 * math.cos(a), 100 + 32 * math.sin(a)
            p.add(f'<g transform="rotate({i * 72} {x:.1f} {y:.1f})"><path d="M{x - 13:.1f} {y + 7:.1f}a15 15 0 1 1 25 4" '
                  f'fill="none" stroke="#f3a27c" stroke-width="11" stroke-linecap="round"/>'
                  f'<path d="M{x - 13:.1f} {y + 7:.1f}a15 15 0 1 1 25 4" fill="none" stroke="#fbd3bb" stroke-width="3" '
                  'stroke-dasharray="2 6"/></g>')
    else:
        for side in (-1, 1):
            for i in range(3):
                p.path(f"M{100 + side * 24} {96 + i * 9}q{side * 20} {-10 + i * 8} {side * 28} {4 + i * 9}", stroke="#d9512c",
                       width=6)
            p.path(f"M{100 + side * 20} 84q{side * 22} -10 {side * 18} -30", stroke="#d9512c", width=9)
            p.blob(100 + side * 36, 55, 11, "#e56a3f", .12)
        p.oval(100, 102, 32, 25, "#d9512c")
        p.oval(100, 97, 24, 15, "#ee8357")


def porridge(p, colour, light, bits):
    p.bowl(CHALK, colour)
    p.grains(130, [light, colour, "#fff6dc"], 60, size=(3.6, 2.6))
    for _ in range(18):
        p.circle(*p.spot(50), 3.2, p.random.choice(bits))
    p.leaves(8, 50)


RECIPES = {
    "Aloo Paratha": lambda p: bread(p), "Chole Bhature": lambda p: bread(p, True),
    "Bhel Puri": lambda p: chaat(p, ["#e8c98a", "#f3e2b4", "#d9ab58"], ["#c9402f", "#f2d15a", "#b76a93"]),
    "Sprouts Chaat": lambda p: chaat(p, ["#a9bf6a", "#c9d794", "#8aa64b"], ["#c9402f", "#f6f1df", "#b76a93"]),
    "Butter Chicken": lambda p: curry(p, "#d9692a", "#b34f22", "#ee9a5a", cream=True),
    "Chettinad Chicken": lambda p: curry(p, "#7d2f17", "#5a2212", "#b0603a", plate=CELADON),
    "Rogan Josh": lambda p: curry(p, "#97291a", "#5f1e14", "#b95c42", plate=STEEL),
    "Kung Pao Chicken": lambda p: curry(p, "#8a3a18", "#c0702f", "#eab26b", plate=CHALK, count=8, r=10),
    "Paneer Butter Masala": lambda p: curry(p, "#dd6f2c", "#f0cf9b", "#fdf0d8", cubes=True, cream=True, r=11),
    "Kadai Paneer": lambda p: curry(p, "#a8431c", "#efc98f", "#fbeacb", cubes=True, plate=STEEL, r=11),
    "Chilli Paneer": lambda p: curry(p, "#8e2f16", "#d98d45", "#f6d6a3", cubes=True, plate=CHALK, count=8, r=9),
    "Veg Manchurian": lambda p: curry(p, "#6f3216", "#8c4a20", "#c07c43", plate=CELADON, count=7, r=14),
    "Dal Makhani": lambda p: curry(p, "#5c2c1a", "", "#a56a45", count=0, cream=True, plate=STEEL),
    "Chicken Kathi Roll": roll, "Chocolate Brownie": lambda p: squares(p, ["#2f1a12", "#54301f", "#8a5a38"], "walnut"),
    "Peanut Chikki": lambda p: squares(p, ["#a5682a", "#cf9243", "#f0d3a0"], "chikki"),
    "Crab Masala": lambda p: seafood(p, "crab"), "Prawn Curry": lambda p: seafood(p, "prawn"), "Fish Fry": fish,
    "Dabeli": lambda p: pav(p, "dabeli"), "Vada Pav": lambda p: pav(p, "vada"), "Pav Bhaji": lambda p: pav(p, "bhaji"),
    "Egg Biryani": lambda p: biryani(p, "egg"), "Hyderabadi Chicken Biryani": lambda p: biryani(p, "chicken"),
    "Mutton Biryani": lambda p: biryani(p, "mutton"), "Paneer Biryani": lambda p: biryani(p, "paneer"),
    "Veg Dum Biryani": lambda p: biryani(p, "veg"),
    "Egg Fried Rice": lambda p: rice(p, ["#f0d9a2", "#e3bf77", "#fbf1d6"], SLATE, ["#f2b632", GREEN, "#d9602b"]),
    "Schezwan Fried Rice": lambda p: rice(p, ["#d9743a", "#e8985c", "#c4511f"], CELADON, ["#a3262a", GREEN]),
    "Jeera Rice": lambda p: rice(p, ["#fbf8ec", "#efe9d4", "#ffffff"], SLATE, ["#8a6235"]),
    "Lemon Rice": lambda p: rice(p, ["#f3d154", "#f9e38c", "#e8bb33"], CELADON, ["#b06a28", "#3f6b2c"]),
    "Fruit Custard": lambda p: sweets(p, "custard"), "Gulab Jamun": lambda p: sweets(p, "jamun"),
    "Rasmalai": lambda p: sweets(p, "rasmalai"),
    "Grilled Chicken Bowl": lambda p: salad(p, "chicken"), "Quinoa Salad": lambda p: salad(p, "quinoa"),
    "Paneer Tikka Salad": lambda p: salad(p, "paneer"),
    "Idli Sambar": idli, "Medu Vada": vada, "Masala Dosa": lambda p: dosa(p, "#e7b53c"),
    "Mysore Masala Dosa": lambda p: dosa(p, "#b93a20"), "Pani Puri": pani_puri, "Veg Hakka Noodles": noodles,
    "Veg Thali": thali,
    "Millet Khichdi": lambda p: porridge(p, "#e6bd58", "#f3d98c", ["#d9602b", GREEN]),
    "Rava Upma": lambda p: porridge(p, "#efe0b6", "#f8efd4", ["#b06a28", "#d9602b", GREEN]),
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    dishes = json.loads((ROOT / "data" / "dishes.json").read_text(encoding="utf-8"))
    names = {d["name"].split(" (")[0] for d in dishes}
    assert names == set(RECIPES), f"dishes without a drawing: {names ^ set(RECIPES)}"
    for name in sorted(names):
        plate = Plate(name)
        RECIPES[name](plate)
        plate.save(name)
    print(f"Drew {len(names)} plates in {OUT}")


if __name__ == "__main__":
    main()
