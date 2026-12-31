"""Procedural, cached note textures. The palette gives the pad, lit face and rim colors."""

from functools import lru_cache
from math import cos, exp, hypot, pi, sin

from PIL import Image, ImageColor, ImageFilter


# Ordered by the lanes in the two reference recordings.
PALETTE = {
    "HiHat":       ("#1eb6b3", "#33d8d6", "#a5ffff"),
    "China15":     ("#1bdc48", "#40f669", "#bdffd1"),
    "Gong":        ("#af5b44", "#efbaa6", "#ffebe1"),
    "Crash13":     ("#d0aa04", "#f7df0a", "#fff796"),
    "Crash15":     ("#ab00a3", "#f126dc", "#ff98ef"),
    "Crash17":     ("#ec7c3b", "#ffab61", "#ffdbad"),
    "Cowbell":     ("#7c2107", "#db6a1b", "#ffc66c"),
    "Ride17":      ("#e7ed07", "#fbff2a", "#ffff98"),
    "Ride20":      ("#ed8300", "#ffae04", "#ffe377"),
    "Triangle":    ("#68ad7a", "#c6ead0", "#f3fff4"),
    "Tambourine1": ("#a32540", "#ea7898", "#ffcce0"),
    "Tambourine2": ("#a8584e", "#ecb6ae", "#ffeae4"),
    "Snare":       ("#a30011", "#eb002b", "#ff587b"),
    "SnareRT2":    ("#d9d381", "#f6f5d4", "#fffff4"),
    "Tom1":        ("#086b6e", "#64babc", "#c6f3f8"),
    "Tom2":        ("#033600", "#078200", "#62db32"),
    "FloorTom":    ("#300179", "#8d48d4", "#eabaff"),
    "BongoH":      ("#321bb1", "#898bff", "#e1e4ff"),
    "BongoL":      ("#794e29", "#dca266", "#ffebc1"),
    "Timpani1":    ("#5e2699", "#b478e4", "#ffdaff"),
    "Timpani2":    ("#7543af", "#c698f2", "#ffe7ff"),
    "Timpani3":    ("#c77ece", "#f9c7ff", "#fff0ff"),
    "GiantBass":   ("#e28311", "#ffba21", "#fff4b3"),
}


@lru_cache(maxsize=64)
def style(drum_class):
    part = drum_class.removeprefix("BP_").removesuffix("_C")
    cymbal = part.startswith(("HiHat", "China", "Crash", "Ride", "Splash", "Cymbal"))
    colors = PALETTE.get(part, ("#70849a", "#accaff", "#e3f6ff"))
    return cymbal, colors


@lru_cache(maxsize=64)
def strike_pad(drum_class):
    """The stationary indicators have a dim bevel and a softly lit interior."""
    cymbal, (pad, _, _) = style(drum_class)
    rgb = ImageColor.getrgb(pad)
    size = (96, 72) if cymbal else (180, 52)
    pixels = []
    for j in range(size[1]):
        y = 2 * (j + .5) / size[1] - 1
        for i in range(size[0]):
            x = 2 * (i + .5) / size[0] - 1
            if cymbal:
                r = hypot(x, y)
                light = .97 + .06 * exp(-((r - .52) / .2) ** 2) - .46 * r ** 5
                if r > 1:
                    pixels.append((0, 0, 0, 0))
                    continue
            else:
                light = .97 - .22 * x ** 4 - .31 * y ** 4
            pixels.append(tuple(min(255, round(c * light)) for c in rgb) + (255,))
    image = Image.new("RGBA", size)
    image.putdata(pixels)
    return image


@lru_cache(maxsize=6)
def _surface(cymbal, strength):
    """Shade a unit note once per shape/dynamic, then tint it for each instrument."""
    size = (144, 96 if cymbal else 62)
    shades, mask = [], []
    for j in range(size[1]):
        y = (j + 0.5 - size[1] / 2) / (36 if cymbal else 19)
        for i in range(size[0]):
            x = (i + 0.5 - size[0] / 2) / 56
            if cymbal:
                r = hypot(x, y)
                if strength == -1:
                    # A narrow, hollow ring with a darker inner wall.
                    alpha = 255 if .80 <= r <= 1 else 0
                    level = 30 + 60 * (r - .8) - 6 * y + 14 * y ** 6
                else:
                    # The recessed center sits slightly behind the broad front bevel.
                    alpha = 255 if r <= 1 else 0
                    bevel = max(0, hypot(x, y + .14) + .032 * sin(11 * x + 5 * y))
                    level = 31 + 88 * min(1, bevel ** 2.6) + 10 * y
                    level += 36 * exp(-((bevel - .72) / .10) ** 2)
                    level += strength * (26 + 48 * r * r)
            else:
                inside = max(abs(x), abs(y)) <= 1
                if strength == -1:
                    # A faint back edge closes the frame without filling its center.
                    alpha = 65 if inside and y < -.86 else 0
                    if inside and (abs(x) > .89 or y > .56):
                        alpha = 255
                    level = 60 + 28 * y + 44 * y ** 4 + 18 * (1 - x * x)
                else:
                    # Curved lip, with transparent corners where consecutive notes overlap.
                    alpha = round(255 * (1 - x ** 8) * (1 - y ** 16)) if inside else 0
                    level = 128 + 38 * strength - 92 * x ** 4 - 10 * y ** 4
                    level += 48 * exp(-((y - .64 + 1.12 * x * x) / .28) ** 2)
                    level = max(80, level)
            shades.append(max(0, min(255, round(level))))
            mask.append(alpha)
    return Image.frombytes("L", size, bytes(shades)), Image.frombytes("L", size, bytes(mask))


def _kick_face():
    """A horizontal blue gradient, constant through the depth of the kick."""
    face = Image.new("RGBA", (144, 1))
    for i in range(face.width):
        x = 2 * (i + .5) / face.width - 1
        light = cos(x * pi / 2)
        face.putpixel((i, 0), (35 + round(33 * light), 50 + round(43 * light),
                              104 + round(56 * light), 255))
    return face


@lru_cache(maxsize=128)
def note_texture(drum_class, strength):
    if drum_class == "BP_Kick_C":
        return _kick_face()
    cymbal, palette = style(drum_class)
    light, alpha = _surface(cymbal, strength)
    pad, face, rim = map(ImageColor.getrgb, palette)
    stops = [(8, 7, 13), pad, face, rim, tuple((v + 510) // 3 for v in rim)]
    # Piecewise color ramp, with the saturated pad color around the sides.
    lut = []
    for value in range(256):
        index, fraction = divmod(value, 64)
        lut.extend(round(a + (b - a) * fraction / 64)
                   for a, b in zip(stops[index], stops[index + 1]))
    colored = light.copy()
    colored.putpalette(lut)
    body = colored.convert("RGBA")
    body.putalpha(alpha)
    glow = Image.new("RGBA", light.size, pad)
    opacity = (.20 if strength else .12) if strength >= 0 else .04
    glow.putalpha(alpha.filter(ImageFilter.GaussianBlur(5)).point(lambda p: p * opacity))
    return Image.alpha_composite(glow, body)


@lru_cache(maxsize=512)
def sprite(drum_class, strength, width, height, shear):
    texture = note_texture(drum_class, strength)
    if abs(shear) >= 1:
        # Follow the perspective of each lane while keeping the strike line horizontal.
        shift = shear * texture.width / width
        texture = texture.transform(
            texture.size, Image.Transform.AFFINE,
            (1, -shift / texture.height, shift / 2, 0, 1, 0),
            Image.Resampling.BILINEAR
        )
    filtering = Image.Resampling.BILINEAR if drum_class == "BP_Kick_C" else Image.Resampling.LANCZOS
    return texture.resize((width, height), filtering)
