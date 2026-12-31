"""Shared highway layout, draw order and software rendering fallback."""

from math import ceil, floor, hypot

from PIL import Image, ImageDraw

from .notes import SHADOW_COLOR, shadow_sprite, sprite, strike_pad, style


BACKGROUND = "#14072c"
LOOKAHEAD = 1.25
STRIKE = .862
LANE_WIDTH = .155
STRIKE_DEPTH = .17
EXTENSION = .65
PERSPECTIVE = .29
FAR_SCALE = 1 / (1 + PERSPECTIVE * LOOKAHEAD)


class Highway:
    def __init__(self, timeline, width, height):
        self.timeline = timeline
        # Keep the camera level and the lane pitch constant as kit size changes.
        self.count = max(1, len(timeline.lanes))
        self.slope = LANE_WIDTH * (1 - FAR_SCALE) / STRIKE
        self.edge_slope = self.slope * self.count / 2
        # Fit the widest edge of the strike strip, including both end caps.
        span = (self.count + 2 * EXTENSION) * (1 + STRIKE_DEPTH * self.slope) + .1
        height = min(height * .94, width * .98 / (LANE_WIDTH * span))
        self.height = max(1, round(height))
        self.unit = self.height * LANE_WIDTH
        self.size = (ceil(self.unit * span), self.height)
        self.center = self.size[0] / 2
        self.strike = self.height * STRIKE
        self.base, self.targets = self._road()

    def project(self, remaining):
        # Perspective foreshortening affects both lane spacing and scrolling speed.
        scale = 1 / (1 + PERSPECTIVE * remaining)
        y = self.strike * (1 - remaining * scale * (1 / LOOKAHEAD + PERSPECTIVE))
        return y, self.unit * scale

    def _road(self):
        w, h = self.size
        aa = 3 if h < 600 else 2
        road = Image.new("RGB", (w * aa, h * aa), BACKGROUND)
        draw = ImageDraw.Draw(road)
        cx, unit = self.center * aa, self.unit * aa
        far = unit * FAR_SCALE
        near = far + self.slope * h * aa
        for y in range(h * aa):
            t = y / (h * aa)
            value = round(40 - t * 24)
            half = (far + (near - far) * t) * self.count / 2
            draw.line((cx - half, y, cx + half, y), fill=(value,) * 3)
        line_width = max(1, round(.023 * unit))
        # The lane boundaries run through the centers of the strokes. Measure
        # the inner half of the slanted outer stroke along a horizontal row.
        self.kick_inset = line_width * hypot(1, self.edge_slope) / (2 * aa)
        for lane in range(self.count + 1):
            offset = lane - self.count / 2
            x0, x1 = cx + offset * far, cx + offset * near
            # Fade the separators into the far edge.
            for step in range(11):
                a = step / 50
                b = (step + 1) / 50 if step < 10 else 1
                color = (40 + step * 5,) * 3
                draw.line((x0 + (x1 - x0) * a, h * aa * a, x0 + (x1 - x0) * b, h * aa * b),
                          fill=color, width=line_width)
        y = self.strike * aa
        depth = unit * STRIKE_DEPTH
        for extra, color in ((EXTENSION, "#2e3696"), (.46, "#211d26")):
            offset = self.count / 2 + extra
            top = offset * (unit - self.slope * depth)
            bottom = offset * (unit + self.slope * depth)
            draw.polygon([(cx - top, y - depth), (cx + top, y - depth),
                          (cx + bottom, y + depth), (cx - bottom, y + depth)], fill=color)
        for lane, drum in enumerate(self.timeline.lanes):
            offset = lane + .5 - self.count / 2
            x = cx + offset * unit
            cymbal, _ = style(drum)
            width = max(1, round(unit * (.5 if cymbal else .94)))
            height = max(1, round(unit * (.36 if cymbal else .27)))
            shear = offset * self.slope
            margin = ceil(abs(shear) * height / 2)
            pad = strike_pad(drum).resize((width, height), Image.Resampling.BILINEAR)
            pad = pad.transform(
                (width + 2 * margin, height), Image.Transform.AFFINE,
                (1, -shear, shear * height / 2 - margin, 0, 1, 0), Image.Resampling.BILINEAR
            )
            road.paste(pad, (round(x - pad.width / 2), round(y - height / 2)), pad)
        road = road.resize(self.size, Image.Resampling.LANCZOS)
        # Keep the fixed strike pads in front of the scrolling grid.
        top, bottom = round(self.strike - .19 * self.unit), ceil(self.strike + .19 * self.unit)
        return road, (road.crop((0, top, w, bottom)), top)

    def frame(self, now):
        painter = _PillowFrame(self)
        self.paint(now, painter)
        return painter.image

    def paint(self, now, painter, *, spawn_duration=0):
        """Project in floating point so the GPU can move notes by subpixel amounts."""
        end = now + LOOKAHEAD
        for instant, quarter in self.timeline.grid(now - .14, end):
            y, unit = self.project(instant - now)
            thickness = unit * unit / self.unit
            if quarter:
                painter.bar(y, unit * self.count, max(1, thickness * .041), (117, 117, 117))
            else:
                painter.bar(y, unit * self.count, max(.6, thickness * .022), (84, 84, 84))
        painter.strike_strip()
        # Draw kicks first. Both painters draw shadows as they receive notes
        # and defer the faces so no shadow ever covers another note.
        hits = reversed(self.timeline.visible(now, end))
        for hit in sorted(hits, key=lambda hit: hit.lane is not None):
            y, unit = self.project(hit.time - now)
            depth = unit * unit / self.unit
            scale = min(1, (end - hit.time) / spawn_duration) if spawn_duration else 1
            if hit.lane is None:
                half_width = unit * self.count / 2 - self.kick_inset
                if half_width > 0:
                    painter.kick(y, half_width * scale, .18 * depth * scale, self.edge_slope * scale)
                continue
            offset = hit.lane + .5 - self.count / 2
            x = self.center + offset * unit
            drum = self.timeline.lanes[hit.lane]
            cymbal, _ = style(drum)
            width = unit * scale * (.91 if cymbal else 1.04)
            height = depth * scale * (.68 if cymbal else .46)
            painter.note(x, y, width, height, offset * self.slope, drum, hit.strength)
        painter.finish_notes()


class _PillowFrame:
    def __init__(self, road):
        self.road = road
        self.image = road.base.copy()
        self.draw = ImageDraw.Draw(self.image, "RGBA")
        self.faces = []

    def bar(self, y, width, thickness, color):
        center = self.road.center
        for row in range(floor(y - thickness / 2), ceil(y + thickness / 2)):
            coverage = min(row + 1, y + thickness / 2) - max(row, y - thickness / 2)
            self.draw.line((center - width / 2, row, center + width / 2, row),
                           (*color, round(255 * coverage)))

    def strike_strip(self):
        strip, top = self.road.targets
        self.image.paste(strip, (0, top))

    def kick(self, y, half_width, height, slope):
        center = self.road.center
        top, bottom = y - height / 2, y + height / 2
        for row in range(floor(top), ceil(bottom)):
            half = half_width + (row + .5 - y) * slope
            left, right = floor(center - half), ceil(center + half)
            width = right - left
            face = sprite("BP_Kick_C", 0, width, 1, 0)
            coverage = min(row + 1, bottom) - max(row, top)
            mask = Image.new("L", face.size, round(255 * coverage))
            # Both ends cover the same fraction of their pixel by symmetry.
            edge = round(255 * coverage * min(center + half - (right - 1), 2 * half))
            mask.putpixel((0, 0), edge)
            mask.putpixel((width - 1, 0), edge)
            self.image.paste(face, (left, row), mask)

    def note(self, x, y, width, height, slope, drum, strength):
        width, height = max(1, round(width)), max(1, round(height))
        shear = round(slope * height)
        left, top = round(x - width / 2), round(y - height / 2)
        mask = shadow_sprite(style(drum)[0], strength, width, height, shear)
        self.image.paste(SHADOW_COLOR, (left, top, left + width, top + height), mask)
        self.faces.append((sprite(drum, strength, width, height, shear), (left, top)))

    def finish_notes(self):
        for face, pos in self.faces:
            self.image.paste(face, pos, face)
