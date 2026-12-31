"""Procedural, cached note textures. The palette gives the pad, lit face and rim colors."""

from functools import lru_cache
from math import cos, exp, hypot, pi

from PIL import Image, ImageColor, ImageFilter


# Front wall height relative to a 34-texel top face. Larger values trade
# some of the top face for more wall without changing the sprite size.
PAD_WALL = 11
SHADOW_COLOR = (33, 29, 38)


def pad_stretch(strength):
    if strength == -1:
        return 1  # Ghosts have their own profile, independent of PAD_WALL.
    # Fit the profile between y=-19 and y=22, leaving room for the shadow.
    return max(1, (34 + PAD_WALL) / 41)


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


def _cymbal(x, y, strength):
    x, y = x / 56, y / 36
    r = hypot(x, y)
    if r > 1:
        return 0, 0
    # Soften the silhouette over one texel, including the inside of a ring.
    coverage = min(1, 40 * (1 - r))
    if strength == -1:
        # The lower opening is closer to the viewer, revealing the far inner wall.
        inner = hypot(x, y - .065) - .79
        if inner < 0:
            return 0, 0
        level = 30 + 17 * y + 27 * inner / (1 - r + inner)
        level += 42 * exp(-((r - .96) / .04) ** 2) * max(0, -y)
        return level, round(255 * min(coverage, 40 * inner))

    # Project the apex toward the back. Reflect light in fans down the cone,
    # falling off at the bell and meeting a narrow glint around the outer rim.
    slope_y = y + .24 * (1 - r)
    radius = hypot(x, slope_y)
    facing = (-.82 * x - .57 * slope_y) / max(.10, radius)
    level = 42 + 70 * radius ** 2 + 11 * slope_y + 12 * facing + 23 * facing ** 6
    level += 33 * exp(-(radius / .12) ** 2)
    level += 32 * exp(-((radius - .75) / .12) ** 2)
    level += 46 * exp(-((r - .97) / .045) ** 2)
    return level + strength * (26 + 49 * radius ** 2), round(255 * coverage)


def _ghost_pad(x, y, *, width=52, depth=13, wall=5):
    """Width and depth are half-extents of the top face, as in _pad."""
    back, front = -2 - depth, -2 + depth
    if abs(x) > width or y < back or y >= front + wall:
        return 0, 0
    if y > front:
        return 85 - 50 * (y - front) / wall, 255
    # Keep the rails straight and move their bevels with the edges.
    if abs(x) < width - 6 and y < front - 6:
        return (65, 65) if y < back + 3 else (0, 0)
    level = 60 + 50 * exp(-((y - (back + 3)) / 4) ** 2)
    level += 68 * exp(-((y - (front - 3)) / 4) ** 2)
    return level, 255


def _pad(x, y, strength):
    if strength == -1:
        return _ghost_pad(x, y)
    # Distance into the rounded top face and its downward extrusion.
    width, depth = 58, 19
    x = abs(x) / (1 + .0015 * min(y, 15))
    radius = 15
    corner = max(0, x - (width - radius))
    dy = abs(y + 2) - (depth - radius)
    edge = radius - hypot(corner, max(0, dy))
    silhouette = edge if y < 0 else radius - hypot(corner, max(0, dy - PAD_WALL))
    if silhouette <= 0:
        return 0, 0
    alpha = round(255 * min(1, silhouette / 2))
    side = (x / width) ** 4
    if edge < 0:
        # Shade by fraction of the wall so even a tall wall stays visible.
        return max(24, 85 + 50 * edge / PAD_WALL - 40 * side), alpha

    level = 132 + 38 * strength - 107 * side
    level += 43 * exp(-((y - 9 + 18 * (x / width) ** 2) / 5) ** 2)
    # A narrow reflection rolls around the bevel before it turns down the side.
    level += 36 * exp(-((edge - 2.5) / 1.4) ** 2) - 32 * max(0, 1 - edge / 2)
    return max(42, level), alpha


@lru_cache(maxsize=6)
def _surface(cymbal, strength):
    """Shade a unit note once per shape/dynamic, then tint it for each instrument."""
    size = (144, 96 if cymbal else 62)
    shade = _cymbal if cymbal else _pad
    stretch = 1 if cymbal else pad_stretch(strength)
    shades, mask = [], []
    for j in range(size[1]):
        y = j + .5 - size[1] / 2
        if not cymbal:
            y = (y + 19) * stretch - 19
        for i in range(size[0]):
            level, alpha = shade(i + .5 - size[0] / 2, y, strength)
            shades.append(max(0, min(255, round(level))))
            mask.append(alpha)
    alpha = Image.frombytes("L", size, bytes(mask))
    # Keep the shadow separate so it can be drawn behind every note face.
    intensity = 10
    blur = 5
    max_opacity = 224
    footprint = Image.new("L", size)
    footprint.paste(alpha, (0, 4))
    footprint = footprint.filter(ImageFilter.GaussianBlur(blur))
    shadow = footprint.point(lambda p: min(max_opacity, max(0, p - 5) * intensity))
    # Fill the silhouette across ghost openings. Leave a little shadow under
    # the translucent bevel and its filter footprint so the kick can't peek through.
    silhouette = Image.new("L", size)
    for row in range(alpha.height):
        bounds = alpha.crop((0, row, alpha.width, row + 1)).getbbox()
        if bounds:
            silhouette.paste(255, (bounds[0], row, bounds[2], row + 1))
    inset = 3  # texture pixels, before perspective scaling
    shadow.paste(0, mask=silhouette.filter(ImageFilter.MinFilter(2 * inset + 1)))
    return Image.frombytes("L", size, bytes(shades)), alpha, shadow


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
    light, alpha, _ = _surface(cymbal, strength)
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
    return body


def shadow_mask(cymbal, strength):
    return _surface(cymbal, strength)[2]


@lru_cache(maxsize=512)
def shadow_sprite(cymbal, strength, width, height, shear):
    # The mask is already blurred. Scale and shear it in one bilinear sample.
    mask = shadow_mask(cymbal, strength)
    sx, sy = mask.width / width, mask.height / height
    return mask.transform(
        (width, height), Image.Transform.AFFINE,
        (sx, -sx * shear / height, sx * shear / 2, 0, sy, 0), Image.Resampling.BILINEAR
    )


@lru_cache(maxsize=128)
def _premultiplied(drum_class, strength):
    # Both filters work in premultiplied alpha. Convert only once per texture.
    return note_texture(drum_class, strength).convert("RGBa")


@lru_cache(maxsize=512)
def sprite(drum_class, strength, width, height, shear):
    if drum_class == "BP_Kick_C":
        return note_texture(drum_class, strength).resize((width, height), Image.Resampling.BILINEAR)
    texture = _premultiplied(drum_class, strength)
    if abs(shear) >= 1:
        # Follow the perspective of each lane while keeping the strike line horizontal.
        shift = shear * texture.width / width
        texture = texture.transform(
            texture.size, Image.Transform.AFFINE,
            (1, -shift / texture.height, shift / 2, 0, 1, 0),
            Image.Resampling.BILINEAR
        )
    return texture.resize((width, height), Image.Resampling.LANCZOS).convert("RGBA")
