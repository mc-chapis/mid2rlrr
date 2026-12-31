import json
import math
import shutil
import struct
import tempfile
import tkinter as tk
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageStat

from chart_preview import notes
from chart_preview.audio import FRAMES, RATE, Playback, _decoder
from chart_preview.highway import Highway, LOOKAHEAD
from chart_preview.notes import note_texture, style
from chart_preview.tab import ChartPreviewTab
from chart_preview.timeline import Timeline
from rlrr_import import load_chart, load_instruments


KIT = [
    {"name": "BP_China15_C_1", "class": "BP_China15_C"},
    {"name": "BP_Kick_C_0", "class": "BP_Kick_C"},
    {"name": "BP_Snare_C_0", "class": "BP_Snare_C"},
    {"name": "BP_China15_C_0", "class": "BP_China15_C"},
]


def chart():
    return {
        "recordingMetadata": {"title": "Text, ] and quoted \"words\""},
        "instruments": KIT,
        "highwaySettings": {"ghostNoteThreshold": 30, "accentNoteThreshold": 110},
        "events": [
            {"name": piece["name"], "time": time, "vel": velocity}
            for time, velocity in ((1, 20), (1.5, 100), (2, 127))
            for piece in KIT
        ],
    }


def wide_kick_road(width=1100, height=540):
    kit = [{"name": str(i), "class": "BP_Snare_C"} for i in range(12)]
    events = [{"name": piece["name"], "time": 0} for piece in kit]
    events.append({"name": KIT[1]["name"], "time": .37})
    return Highway(Timeline({"instruments": kit + [KIT[1]], "events": events}), width, height)


def check_shadow_order(test, render):
    # The near snare's shadow reaches the far hit, but its face stops short.
    def sample(*times):
        events = [{"time": .39, "name": KIT[1]["name"]}]
        events.extend({"time": t, "name": KIT[2]["name"]} for t in (0, *times))
        road = Highway(Timeline({"instruments": KIT, "events": events}), 640, 360)
        return render(road).getpixel((int(road.center), int(road.project(.39)[0])))

    test.assertLess(sample(.36)[2], sample()[2])  # Shadow darkens the kick.
    test.assertEqual(sample(.36, .39), sample(.39))  # It cannot darken the far snare.


class TimelineTests(unittest.TestCase):
    def test_duplicate_pieces_ghost_regular_accent_and_kick(self):
        data = chart()
        line = Timeline(data)
        self.assertEqual(line.lanes, ["BP_China15_C", "BP_Snare_C", "BP_China15_C"])
        for i in range(3):
            hits = line.hits[i * 4:i * 4 + 4]
            self.assertEqual([hit.lane for hit in hits], [0, None, 1, 2])
            self.assertEqual([hit.strength for hit in hits], [i - 1, 0, i - 1, i - 1])
        data["highwaySettings"].update(ghostNotes=False, accentNotes=False)
        self.assertTrue(all(hit.strength == 0 for hit in Timeline(data).hits))

    def test_lanes_follow_kit_order_for_charted_instrument_ids(self):
        data = chart()
        ride = {"name": "BP_Ride20_C_0", "class": "BP_Ride20_C"}
        data["instruments"] = [*KIT, ride]
        data["events"] = [
            {"name": KIT[3]["name"], "time": 1},
            {"name": KIT[2]["name"], "time": 2, "vel": 20},
            {"name": KIT[1]["name"], "time": 2, "vel": 100},
            {"name": KIT[0]["name"], "time": 0, "bpm": 120},
            {"name": ride["name"], "time": 2, "vel": 0},
        ]
        line = Timeline(data)
        self.assertEqual(line.lanes, ["BP_Snare_C", "BP_China15_C"])
        self.assertEqual([hit.lane for hit in line.hits], [1, 0, None])

    def test_grid_follows_tempo_changes_and_keeps_beat_phase(self):
        data = chart()
        data["bpmEvents"] = [{"time": .375, "bpm": 60}, {"time": 1.125, "bpm": 120}]
        self.assertEqual(list(Timeline(data).grid(0, 1.5)), [
            (0, True), (.25, False), (.625, True), (1.125, False), (1.375, True)
        ])
        data["events"] += data.pop("bpmEvents")
        self.assertEqual(list(Timeline(data).grid(.9, 1.3)), [(1.125, False)])

    def test_trailing_comma_in_chart_preserves_quoted_text(self):
        data = chart()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "song.rlrr"
            path.write_text(json.dumps(data).replace("}]}", "},]}"), encoding="utf-8")
            loaded = load_chart(path)
            self.assertEqual(loaded["events"], data["events"])
            self.assertEqual(loaded["recordingMetadata"], data["recordingMetadata"])
            self.assertEqual(len(load_instruments(path)), 4)

    def test_import_converts_quoted_hit_and_tempo_times(self):
        data = chart()
        data["events"][0]["time"] = "0.125"
        data["bpmEvents"] = [{"time": "0.375", "bpm": 60}, {"time": 1.125, "bpm": 120}]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "quoted-times.rlrr"
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded = load_chart(path)

        self.assertEqual(loaded["events"][0]["time"], .125)
        self.assertEqual(loaded["events"][1:], data["events"][1:])
        timeline = Timeline(loaded)
        self.assertEqual(timeline.times[0], .125)
        self.assertEqual(timeline.starts, [0, .375, 1.125])


class RenderTests(unittest.TestCase):
    def test_software_shadow_order(self):
        check_shadow_order(self, lambda road: road.frame(0))

    def test_shadows_back_the_outer_bevel_but_leave_ghost_openings_clear(self):
        for drum in ("BP_HiHat_C", "BP_Snare_C"):
            for strength in (-1, 0, 1):
                with self.subTest(drum=drum, strength=strength):
                    alpha = note_texture(drum, strength).getchannel("A")
                    shadow = notes.shadow_mask(style(drum)[0], strength)
                    x, y = alpha.width // 2, alpha.height // 2
                    left, _, right, _ = alpha.crop((0, y, alpha.width, y + 1)).getbbox()
                    for edge in (left, right - 1):
                        self.assertGreater(shadow.getpixel((edge, y)), 0)
                    self.assertEqual(shadow.getpixel((x, y)), 0)
                    if strength == -1:
                        ring = alpha.point(lambda a: 255 if a else 0)
                        filled = ring.copy()
                        ImageDraw.floodfill(filled, (x, y), 255)
                        opening = ImageChops.subtract(filled, ring)
                        self.assertIsNone(ImageChops.multiply(opening, shadow).getbbox())

    def test_strike_pads_shade_toward_the_sides(self):
        road = Highway(Timeline(chart()), 800, 600)
        for offset, edge, channel in ((-1, .22, 1), (0, .42, 0)):
            def sample(dx):
                x = round(road.center + (offset + dx) * road.unit)
                return road.base.getpixel((x, round(road.strike)))[channel]

            self.assertGreater(sample(0), sample(-edge) + 15)
            self.assertGreater(sample(0), sample(edge) + 15)

    def test_overlapping_toms_show_through_the_bevel(self):
        for strength in (0, 1):
            note = note_texture("BP_Tom2_C", strength)
            # Put the front note's upper corners over the other note's bright lip.
            back = Image.new("RGBA", note.size)
            back.paste(note, (0, -30))
            pair = Image.alpha_composite(back, note)
            # Locate the translucent bevel even when the pad radius changes.
            x = 25
            y = next(row for row in range(note.height) if note.getpixel((x, row))[3])
            self.assertLess(note.getpixel((x, y))[3], 128)
            self.assertGreater(pair.getpixel((x, y))[1], 50)

    def test_ghost_openings_and_receding_inner_wall(self):
        for drum in ("BP_HiHat_C", "BP_Snare_C"):
            ghost = note_texture(drum, -1)
            center = (ghost.width // 2, ghost.height // 2)
            self.assertEqual(ghost.getpixel(center)[3], 0)
            for strength in (0, 1):
                self.assertEqual(note_texture(drum, strength).getpixel(center)[3], 255)

        ring = note_texture("BP_HiHat_C", -1)
        column = [ring.getpixel((ring.width // 2, y))[3] > 200 for y in range(ring.height)]
        far, near = sum(column[:ring.height // 2]), sum(column[ring.height // 2:])
        self.assertGreater(far, near)
        self.assertGreater(near, 0)

    def test_pad_has_rounded_corners_and_a_shaded_front_wall(self):
        for strength in (0, 1):
            pad = note_texture("BP_Snare_C", strength)
            x, y = pad.width // 2, pad.height // 2
            self.assertLess(pad.getpixel((x - 53, y - 17))[3], pad.getpixel((x, y - 17))[3])
            lip = pad.getpixel((x, y + 12))
            front = pad.getpixel((x, y + 17))
            self.assertEqual(front[3], 255)
            self.assertLess(front[0], lip[0])

    def test_ghost_pad_has_straight_sides_and_vertical_bevel(self):
        for width, depth in ((56, 17), (48, 13)):
            def sample(x, y):
                return notes._ghost_pad(x, y, width=width, depth=depth, wall=7)

            back, front = -2 - depth, -2 + depth
            for y in (back + 1, 0, front - 3):
                self.assertEqual(sample(width - 1, y)[1], 255)
                self.assertEqual(sample(width + 1, y)[1], 0)
            self.assertEqual(sample(0, back - 1)[1], 0)
            self.assertEqual(sample(0, front - 7)[1], 0)
            self.assertGreater(sample(0, front - 3)[0], sample(0, front + 3)[0])
            self.assertEqual(sample(0, front + 7)[1], 0)

    def test_taller_pad_walls_keep_their_shading_and_fit_the_sprite(self):
        self.addCleanup(notes._surface.cache_clear)
        self.addCleanup(note_texture.cache_clear)
        ghost = note_texture("BP_Snare_C", -1)
        heights = []
        for wall in (7, 20, 40):
            with patch.object(notes, "PAD_WALL", wall):
                notes._surface.cache_clear()
                note_texture.cache_clear()
                pad = note_texture("BP_Snare_C", 0)
                self.assertEqual(note_texture("BP_Snare_C", -1), ghost)
            self.assertEqual(pad.size, (144, 62))
            # The front wall is darker than the face but still visibly red.
            column = [pad.getpixel((pad.width // 2, y)) for y in range(pad.height)]
            heights.append(sum(80 < r < 200 and a > 200 for r, _, _, a in column))
            self.assertEqual(column[-1][3], 0)
        self.assertLess(heights[0], heights[1])
        self.assertLess(heights[1], heights[2])

    def test_shapes_and_projection(self):
        self.assertTrue(style("BP_HiHat_C")[0])
        self.assertTrue(style("BP_Crash13_C")[0])
        self.assertFalse(style("BP_Gong_C")[0])
        self.assertFalse(style("BP_GiantBass_C")[0])
        highway = Highway(Timeline(chart()), 640, 320)
        self.assertAlmostEqual(highway.project(LOOKAHEAD)[0], 0)
        self.assertAlmostEqual(highway.project(0)[0], highway.strike)
        self.assertLess(highway.project(.5)[1], highway.project(0)[1])
        self.assertLess(highway.project(1)[0], highway.project(.5)[0])

    def test_strike_extensions_follow_lane_perspective(self):
        for count in (2, 14):
            kit = [{"name": str(i), "class": "BP_HiHat_C"} for i in range(count)]
            events = [{"name": piece["name"], "time": 1} for piece in kit]
            road = Highway(Timeline({"instruments": kit, "events": events}), 2200, 840)
            strip = road.base
            center = round(road.center)
            strike = round(road.strike)
            wing = round(road.center - (count / 2 + .2) * road.unit)
            self.assertEqual(strip.getpixel((center, strike)), strip.getpixel((wing, strike)))

            # The outer edge projects like a lane boundary beyond the last pad.
            for row in (strike - 16, strike + 16):
                left = next(x for x in range(center) if strip.getpixel((x, row))[2] > 90)
                pitch = road.unit + (row - road.strike) * road.slope
                self.assertAlmostEqual(road.center - left, (count / 2 + .65) * pitch, delta=1)

    def test_notes_disappear_at_strike_and_seek_is_repeatable(self):
        data = chart()
        road = Highway(Timeline(data), 800, 400)
        data["events"] = [event for event in data["events"] if event["time"] == 1]
        empty = Highway(Timeline(data), 800, 400)
        frame = road.frame(1.9)
        self.assertNotEqual(frame.tobytes(), empty.frame(1.9).tobytes())
        self.assertEqual(road.frame(2).tobytes(), empty.frame(2).tobytes())
        self.assertEqual(road.frame(1.9).tobytes(), frame.tobytes())

    def test_kick_covers_all_lanes_and_ignores_velocity(self):
        data = chart()
        earlier_hits = [{"time": .25, "name": piece["name"]} for piece in (KIT[2], KIT[3])]
        frames = []
        for velocity in (20, 100, 127):
            data["events"] = [*earlier_hits, {"time": 1, "vel": velocity, "name": KIT[1]["name"]}]
            road = Highway(Timeline(data), 800, 400)
            self.assertEqual(road.count, 2)
            frame = road.frame(.5)
            y, unit = road.project(.5)
            center_blue = frame.getpixel((round(road.center), round(y)))[2]
            for x in (-.9, .9):
                r, g, b = frame.getpixel((round(road.center + unit * x), round(y)))
                self.assertGreater(b, g)
                self.assertGreater(b, r)
                self.assertGreater(center_blue, b)
            frames.append(frame.tobytes())
        self.assertEqual(frames[0], frames[1])
        self.assertEqual(frames[1], frames[2])

    def test_kick_tracks_lane_edges_and_has_no_dark_backing(self):
        road = wide_kick_road(1920, 1080)
        frame = road.frame(0)
        y, unit = road.project(.37)
        depth = unit * unit / road.unit
        for direction in (-1, 1):
            row = round(y + direction * .07 * depth)
            pitch = unit + (row + .5 - y) * road.slope
            for side in (-1, 1):
                edge = road.center + side * pitch * road.count / 2
                # The gray border stays intact, with blue immediately inside it.
                point = (math.floor(edge), row)
                self.assertEqual(frame.getpixel(point), road.base.getpixel(point))
                inside = math.floor(edge - side * (road.border_inset + 1))
                r, g, b = frame.getpixel((inside, row))
                self.assertGreater(b - r, 50)
            # Outside the face, the original lane should be untouched.
            outside = math.floor(y - .09 * depth) - 1 if direction < 0 else math.ceil(y + .09 * depth)
            point = (round(road.center + .5 * unit), outside)
            self.assertEqual(frame.getpixel(point), road.base.getpixel(point))

    def test_both_beatlines_follow_the_inside_of_each_border(self):
        road = wide_kick_road(1920, 1080)
        frame = road.frame(0)
        for time, gray, weight in ((.5, 117, .041), (.25, 84, .022)):
            y, unit = road.project(time)
            height = weight * unit * unit / road.unit
            top, bottom = y - height / 2, y + height / 2
            for row in range(math.floor(top), math.ceil(bottom)):
                pitch = unit + (row + .5 - y) * road.slope
                coverage = min(row + 1, bottom) - max(row, top)
                for side in (-1, 1):
                    edge = road.center + side * pitch * road.count / 2
                    border = (math.floor(edge), row)
                    self.assertEqual(frame.getpixel(border), road.base.getpixel(border))
                    # The last pixel of each scanline follows the slant, including
                    # fractional coverage where the beatline meets the border.
                    end = edge - side * road.border_inset
                    x = math.floor(end)
                    fraction = end - x if side > 0 else x + 1 - end
                    base = road.base.getpixel((x, row))[0]
                    expected = base + (gray - base) * fraction * coverage
                    self.assertAlmostEqual(frame.getpixel((x, row))[0], expected, delta=1)


class PreviewWidgetTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.geometry("640x360")

    def test_software_preview_without_opengl(self):
        with patch.dict("sys.modules", {"chart_preview.opengl": None}):
            tab = ChartPreviewTab(self.root, lambda: (chart(), []))
            tab.pack(expand=True, fill="both")
            with self.assertLogs("chart_preview.tab", level="WARNING"):
                self.root.update()
                self.root.after(100, self.root.quit)
                self.root.mainloop()
            self.assertIsNone(tab._gl)
            self.assertIsNotNone(tab._photo)
            self.assertIsNone(tab._fps_label)
            tab._seek(1.5)
            self.assertEqual(tab.position, 1.5)

    def test_restart_starts_playback_from_stopped_and_playing(self):
        tab = ChartPreviewTab(self.root, lambda: (chart(), []))
        tab._enter(None)
        tab.after_cancel(tab._resize_timer)
        tab._seek(tab.timeline.duration)
        self.assertIsNone(tab.player)
        tab.restart.invoke()
        self.assertEqual(tab.play.cget("text"), "Pause")
        self.assertEqual(tab.player.start, tab.minimum)

        tab._seek(1.5)
        previous = tab.player
        tab.restart.invoke()
        self.assertIsNot(tab.player, previous)
        self.assertEqual(tab.player.start, tab.minimum)
        tab._pause()

    def test_fps_counts_rendered_frames_and_resets_on_pause(self):
        tab = ChartPreviewTab(self.root, lambda: (chart(), []), show_fps=True)
        tab.pack(expand=True, fill="both")
        self.root.update()
        if tab._resize_timer:
            tab.after_cancel(tab._resize_timer)
            tab._layout()
        self.root.update()
        label = tab._fps_label
        self.assertTrue(label.winfo_ismapped())
        self.assertEqual(tab.canvas.winfo_children()[-1], label)
        self.assertEqual(label.cget("text"), "0 FPS")
        with patch("chart_preview.tab.perf_counter", return_value=10.0) as clock:
            tab._start()  # Draws the first frame.
            tab._draw()
            clock.return_value = 10.5
            tab._draw()
            self.assertEqual(label.cget("text"), "6 FPS")
            tab._pause()
            self.assertEqual(label.cget("text"), "0 FPS")

    def _gl_preview(self):
        try:
            from chart_preview.opengl import GLHighway, GL
        except (ImportError, OSError) as error:
            self.skipTest(str(error))
        errors = []
        view = GLHighway(self.root, errors.append)
        view.pack(expand=True, fill="both")
        self.root.update()
        if view.contextError:
            self.skipTest(str(view.contextError))
        self.assertTrue(view.makeCurrent())
        GL.glPixelStorei(GL.GL_PACK_ALIGNMENT, 1)

        def read_frame(position):
            # Read back the unswapped buffer only here, never during playback.
            view.position = position
            view.redraw()
            w, h = view.road.size
            x = (view.winfo_width() - w) // 2
            y = (view.winfo_height() - h) // 2
            pixels = GL.glReadPixels(x, y, w, h, GL.GL_RGB, GL.GL_UNSIGNED_BYTE)
            return Image.frombytes("RGB", (w, h), pixels).transpose(Image.Transpose.FLIP_TOP_BOTTOM)

        self.addCleanup(self.assertFalse, errors)
        return view, read_frame

    def test_gl_shadow_order(self):
        view, read_frame = self._gl_preview()

        def render(road):
            view.road = road
            return read_frame(0)

        check_shadow_order(self, render)

    def test_gl_notes_grow_from_center_only_during_spawn(self):
        view, read_frame = self._gl_preview()
        from chart_preview.opengl import SPAWN_DURATION

        for piece, channel in ((KIT[1], 2), (KIT[2], 0), (KIT[0], 1)):
            data = chart()
            data["events"] = [{"name": piece["name"], "time": LOOKAHEAD}]
            road = view.road = Highway(Timeline(data), 640, 360)

            def bounds(frame):
                top = frame.crop((0, 0, frame.width, frame.height // 4))
                return top.getchannel(channel).point(lambda p: 255 if p > 120 else 0).getbbox()

            self.assertIsNone(bounds(read_frame(0)))
            self.assertIsNotNone(bounds(road.frame(0)))
            for fraction in (.5, 1):
                time = SPAWN_DURATION * fraction
                left, top, right, bottom = bounds(read_frame(time))
                x0, y0, x1, y1 = bounds(road.frame(time))
                self.assertAlmostEqual((left + right) / 2, road.center, delta=1)
                self.assertAlmostEqual(right - left, (x1 - x0) * fraction, delta=2)
                self.assertAlmostEqual(bottom - top, (y1 - y0) * fraction, delta=2)

    def test_only_gl_lane_notes_animate_when_projection_is_held_fixed(self):
        view, read_frame = self._gl_preview()
        times = (.125, .375, .625)

        def frames(shift):
            # Shift the chart by whole beats to hold the grid and every note still.
            data = chart()
            data["events"] = [
                {"time": shift + dt, "name": piece["name"], "vel": velocity}
                for dt, velocity in zip(times, (20, 100, 127)) for piece in (KIT[0], KIT[2])
            ]
            data["events"].append({"time": shift + .875, "name": KIT[1]["name"]})
            view.road = Highway(Timeline(data), 640, 360)
            return read_frame(shift), view.road.frame(shift)

        first, static = frames(0)
        second, later = frames(.5)
        self.assertEqual(static, later)
        self.assertEqual(frames(0)[0], first)
        diff = ImageChops.difference(first, second)
        road = view.road
        for dt in times:
            y, unit = road.project(dt)
            for offset in (-.5, .5):
                x = road.center + offset * unit
                face = diff.crop((x - .4 * unit, y - 15, x + .4 * unit, y + 15))
                self.assertIsNotNone(face.getbbox())
        kick_y, _ = road.project(.875)
        self.assertIsNone(diff.crop((0, kick_y - 10, diff.width, kick_y + 10)).getbbox())

    def test_gl_matches_software_through_seek_resize_and_kit_change(self):
        view, read_frame = self._gl_preview()

        def compare(position):
            actual = read_frame(position)
            diff = ImageChops.difference(actual, view.road.frame(position))
            # Allow subpixel positioning and different hardware texture filters.
            self.assertLess(max(ImageStat.Stat(diff).mean), 2)
            return actual.tobytes()

        data = chart()
        view.road = Highway(Timeline(data), 640, 360)
        # All notes have finished their OpenGL-only spawn animation.
        original = compare(.95)
        compare(2)
        self.assertEqual(compare(.95), original)
        self.root.geometry("512x280")
        self.root.update()
        view.road = Highway(Timeline(data), 512, 280)
        compare(1.4)
        data["events"] = [data["events"][1]]
        view.road = Highway(Timeline(data), 512, 280)
        self.assertEqual(view.road.timeline.lanes, [])
        compare(.5)

    def test_gl_kick_and_beatlines_match_software_across_both_sloped_edges(self):
        self.root.geometry("1100x540")
        view, read_frame = self._gl_preview()
        road = view.road = wide_kick_road()
        diff = ImageChops.difference(read_frame(0), road.frame(0))
        for time in (.37, .5, .25):
            y, unit = road.project(time)
            for side in (-1, 1):
                x = round(road.center + side * unit * road.count / 2)
                edge = diff.crop((x - 5, round(y) - 10, x + 5, round(y) + 10))
                self.assertLess(max(ImageStat.Stat(edge).mean), 2)
                if time != .37:
                    self.assertLessEqual(max(high for _, high in edge.getextrema()), 1)


class PlaybackVolumeTests(unittest.TestCase):
    def test_live_volume_applies_to_queued_stereo_audio_and_keeps_time(self):
        player = Playback([], 0)
        block = struct.pack("<hh", 12000, -8000) * FRAMES
        output = bytearray(len(block))
        timing = SimpleNamespace(outputBufferDacTime=0, currentTime=0)
        for _ in range(3):
            player._blocks.put(block)
        for volume, expected in ((.25, (3000, -2000)), (0, (0, 0)), (1, (12000, -8000))):
            player.volume = volume
            player._output(output, FRAMES, timing, None)
            self.assertEqual(output, struct.pack("<hh", *expected) * FRAMES)
        self.assertEqual(player._frames, 3 * FRAMES)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
class PreviewAudioTests(unittest.TestCase):
    def test_seek_and_count_in_align_both_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "song.wav", Path(tmp) / "drums.wav"]
            for path, channels in zip(paths, ((1000, 0), (0, 2000))):
                with wave.open(str(path), "wb") as wav:
                    wav.setparams((2, 2, RATE, 0, "NONE", "NONE"))
                    wav.writeframes(bytes(RATE * 4) + struct.pack("<hh", *channels) * RATE)
            for start in (-.5, .25):
                with _decoder(paths, start) as decoder:
                    samples, _ = decoder.communicate(timeout=10)
                    self.assertEqual(decoder.returncode, 0)
                offset = int((1 - start) * RATE) * 4
                self.assertFalse(any(samples[:offset]))
                self.assertEqual(struct.unpack_from("<hh", samples, offset), (500, 1000))
