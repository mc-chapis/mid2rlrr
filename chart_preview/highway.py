"""Perspective highway renderer. Frames are RGB Pillow images, independent of Tk and audio."""

from math import ceil, floor

from PIL import Image, ImageColor, ImageDraw

from .notes import sprite, style


BACKGROUND = "#14072c"
LOOKAHEAD = 1.25
STRIKE = .862


class Highway:
    def __init__(self, timeline, width, height):
        self.timeline = timeline
        # Keep the camera level and the lane pitch constant as kit size changes.
        self.count = max(1, len(timeline.lanes))
        height = min(height * .94, width * .98 / (.155 * (self.count + 1.4)))
        self.height = max(1, round(height))
        self.unit = self.height * .155
        self.size = (ceil(self.unit * (self.count + 1.4)), self.height)
        self.center = self.size[0] / 2
        self.strike = self.height * STRIKE
        self.slope = (self.unit - self.project(LOOKAHEAD)[1]) / self.strike
        self.base, self.targets = self._road()

    def project(self, remaining):
        # Perspective foreshortening affects both lane spacing and scrolling speed.
        scale = 1 / (1 + .29 * remaining)
        y = self.strike * (1 - remaining * scale * (1 / LOOKAHEAD + .29))
        return y, self.unit * scale

    def _road(self):
        w, h = self.size
        aa = 3 if h < 600 else 2
        road = Image.new("RGB", (w * aa, h * aa), BACKGROUND)
        draw = ImageDraw.Draw(road)
        cx, unit = self.center * aa, self.unit * aa
        far = unit / (1 + .29 * LOOKAHEAD)
        near = far + self.slope * h * aa
        for y in range(h * aa):
            t = y / (h * aa)
            value = round(40 - t * 24)
            half = (far + (near - far) * t) * self.count / 2
            draw.line((cx - half, y, cx + half, y), fill=(value,) * 3)
        for lane in range(self.count + 1):
            offset = lane - self.count / 2
            x0, x1 = cx + offset * far, cx + offset * near
            # Fade the separators into the far edge.
            for step in range(11):
                a = step / 50
                b = (step + 1) / 50 if step < 10 else 1
                color = (40 + step * 5,) * 3
                draw.line((x0 + (x1 - x0) * a, h * aa * a, x0 + (x1 - x0) * b, h * aa * b),
                          fill=color, width=max(1, round(.023 * unit)))
        y = self.strike * aa
        half = unit * self.count / 2
        depth = unit * .17
        for extra, color in ((.65, "#303a87"), (.46, "#211c31"), (0, "#08080c")):
            end = half + extra * unit
            draw.polygon([(cx - end + .04 * unit, y - depth), (cx + end - .04 * unit, y - depth),
                          (cx + end + .04 * unit, y + depth), (cx - end - .04 * unit, y + depth)],
                         fill=color)
        for lane, drum in enumerate(self.timeline.lanes):
            offset = lane + .5 - self.count / 2
            x = cx + offset * unit
            cymbal, (pad, _, _) = style(drum)
            radius = unit * (.18 if cymbal else .128)
            rgb = ImageColor.getrgb(pad)
            for row in range(ceil(y - radius), floor(y + radius) + 1):
                v = (row - y) / radius
                edge = unit * (.25 * (1 - v * v) ** .5 if cymbal else .47)
                mid = x + offset * self.slope * (row - y)
                color = tuple(round(channel * (1 - .38 * v ** 4)) for channel in rgb)
                draw.line((mid - edge, row, mid + edge, row), color)
        road = road.resize(self.size, Image.Resampling.LANCZOS)
        # Keep the fixed strike pads in front of the scrolling grid.
        top, bottom = round(self.strike - .19 * self.unit), ceil(self.strike + .19 * self.unit)
        return road, (road.crop((0, top, w, bottom)), top)

    def _bar(self, draw, y, unit, thickness, color):
        half = self.count * unit / 2
        for row in range(floor(y - thickness / 2), ceil(y + thickness / 2)):
            coverage = min(row + 1, y + thickness / 2) - max(row, y - thickness / 2)
            draw.line((self.center - half, row, self.center + half, row),
                      (*color, round(255 * coverage)))

    def frame(self, now):
        image = self.base.copy()
        draw = ImageDraw.Draw(image, "RGBA")
        end = now + LOOKAHEAD
        for instant, quarter in self.timeline.grid(now - .14, end):
            y, unit = self.project(instant - now)
            thickness = unit * unit / self.unit
            if quarter:
                self._bar(draw, y, unit, max(1, thickness * .041), (117, 117, 117))
            else:
                self._bar(draw, y, unit, max(.6, thickness * .022), (84, 84, 84))
        strip, top = self.targets
        image.paste(strip, (0, top))
        hits = self.timeline.visible(now, end)
        for hit in reversed(hits):
            if hit.lane is None:
                y, unit = self.project(hit.time - now)
                depth = unit * unit / self.unit
                self._bar(draw, y, unit, .235 * depth, (17, 23, 42))
                self._bar(draw, y, unit, .16 * depth, (62, 83, 139))
        for hit in reversed(hits):
            if hit.lane is None:
                continue
            y, unit = self.project(hit.time - now)
            offset = hit.lane + .5 - self.count / 2
            x = self.center + offset * unit
            drum = self.timeline.lanes[hit.lane]
            cymbal, _ = style(drum)
            width = round(unit * (.91 if cymbal else 1.04))
            height = round(unit * unit / self.unit * (.68 if cymbal else .46))
            shear = round(offset * self.slope * height)
            note = sprite(drum, hit.strength, max(1, width), max(1, height), shear)
            image.paste(note, (round(x - width / 2), round(y - height / 2)), note)
        return image
