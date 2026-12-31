"""OpenGL 3.3 highway embedded in Tk. All GL work stays on the Tk thread."""

from array import array
from ctypes import c_void_p
from functools import lru_cache
from math import atan2, cos, exp, hypot, sin, tau

from OpenGL import GL
from OpenGL.GL.shaders import compileProgram, compileShader
from OpenGL.Tk import GLFrame
from PIL import Image, ImageColor

from .highway import BACKGROUND
from .notes import SHADOW_COLOR, note_texture, pad_stretch, shadow_mask, style


SPAWN_DURATION = .1  # seconds of chart time, including after a seek
SHINE_PERIOD = 1.25  # seconds per turn


@lru_cache(maxsize=4)
def _shine_map(width, height):
    """Bake a broken crescent once. The shader rotates it over the fixed note faces."""
    pixels = bytearray()
    for j in range(height):
        y = (j + .5) / height * 3 - 1.5
        for i in range(width):
            x = (i + .5) / width * 3 - 1.5
            r, angle = hypot(x, y), atan2(y, x)
            arc = .5 + .5 * sin(angle + 3 * (r - .8))
            ripple = .07 * sin(3 * angle + 10 * r) + .035 * cos(7 * angle + 17 * r)
            band = exp(-((r - .80 + ripple) / .25) ** 2)
            curl = exp(-((r - .49 + ripple) / .085) ** 2)
            streak = .5 + .5 * sin(30 * (r + ripple) + 4 * angle)
            light = (.10 + arc ** 3) * band + .55 * arc * curl
            light *= .72 + .48 * streak
            pixels.extend((min(255, round(255 * light)), 0, 0, 255))
    return bytes(pixels)


# Each instance is a centered rectangle and four material parameters.
# Layer -2 is a solid bar, -1 samples the road, 0 holds the shared shine map.
# For notes, y is lane shear, z is texture height (negative for unlit shadows)
# and w is zero for cymbals,
# negative vertical stretch for pads or the positive edge slope for kicks.
_VERTEX = """
#version 330 core
layout(location = 0) in vec4 rect;
layout(location = 1) in vec4 material;
uniform vec2 size;
uniform vec2 rotation;
out vec2 uv;
out vec2 shineUV;
flat out vec4 params;
flat out vec2 dimensions;

void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    vec2 extent = rect.zw;
    bool kick = material.x >= 0.0 && material.w > 0.0;
    if (material.x == -2.0 || kick)
        extent.y += 2.0;  // room for fractional coverage at both edges
    vec2 offset = (corner - 0.5) * extent;
    if (kick)
        offset.x += (2.0 * corner.x - 1.0) * (offset.y * material.w + 1.0);
    else if (material.x >= 0.0)
        offset.x += offset.y * material.y;
    vec2 pixel = rect.xy + offset;
    gl_Position = vec4((pixel / size * 2.0 - 1.0) * vec2(1, -1), 0, 1);
    uv = (kick || material.x == -2.0) ? offset : corner;
    if (material.x == -1.0)
        uv = pixel / size;
    // Rotate only the lighting. Flatten the arc across the front of a pad.
    vec2 face = (corner - 0.5) * vec2(2.57, 2.67);
    if (material.w < 0.0) {
        // Match the pad texture's compression about its back edge.
        float y = (corner.y * 62.0 - 12.0) * -material.w - 19.0;
        face.y = y * (1.90 / 62.0);
    }
    face.y += 0.14;
    shineUV = 0.5 + mat2(rotation, -rotation.y, rotation.x) * face / 3.0;
    params = material;
    dimensions = rect.zw;
}
"""

_FRAGMENT = """
#version 330 core
uniform sampler2D road;
uniform sampler2DArray notes;
in vec2 uv;
in vec2 shineUV;
flat in vec4 params;
flat in vec2 dimensions;
out vec4 color;

float coverage(float distanceFromCenter, float width) {
    return clamp(0.5 * width + 0.5 - abs(distanceFromCenter), 0.0, min(1.0, width));
}

void main() {
    if (params.x == -2.0) {
        float alpha = coverage(uv.y, dimensions.y);
        color = vec4(params.yzw / 255.0, 1.0) * alpha;
    } else if (params.x == -1.0) {
        color = texture(road, uv);
    } else if (params.w > 0.0) {
        // Measure width at this scanline so both sides follow the outer lanes.
        float width = dimensions.x + 2.0 * uv.y * params.w;
        float alpha = coverage(uv.x, width) * coverage(uv.y, dimensions.y);
        vec3 coord = vec3(0.5 + uv.x / width, 0.5 * params.z, params.x);
        // The gradient occupies one row. Mipmaps would mix in transparent padding.
        color = textureLod(notes, coord, 0.0) * alpha;
    } else if (params.z < 0.0) {
        color = texture(notes, vec3(uv.x, uv.y * -params.z, params.x));
    } else {
        color = texture(notes, vec3(uv.x, uv.y * params.z, params.x));
        float light = texture(notes, vec3(shineUV, 0.0)).r;
        // Keep the darkest parts of the bevel matte.
        float peak = max(color.r, max(color.g, color.b));
        light *= clamp(6.0 * (peak - 0.15 * color.a), 0.0, 1.0);
        // Keep highlights inside the premultiplied silhouette, including hollow ghosts.
        float shine = params.w < 0.0 ? 0.33 : 0.43;
        color.rgb += (color.a - 0.48 * color.rgb) * (shine * light);
        color.rgb = min(color.rgb, vec3(color.a));
    }
}
"""


class GLHighway(GLFrame):
    def __init__(self, parent, on_failure):
        super().__init__(parent, version=(3, 3), swapInterval=1)
        self.on_failure = on_failure
        self.road = self.uploaded = None
        self.position = 0
        self.layers = {}
        self.bind("<Map>", self._check_context, add="+")

    def _check_context(self, _event):
        # GLFrame creates its native context asynchronously on the first Map.
        if self.contextError:
            self._fail(self.contextError)

    def _fail(self, error):
        if self.on_failure:
            callback, self.on_failure = self.on_failure, None
            self.after_idle(callback, str(error))

    def render(self):
        if self.on_failure is None:
            return False
        try:
            return super().render()
        except Exception as error:
            # Covers shader compilation, texture limits and driver failures on swap.
            self._fail(error)
            return False

    def _setup_gl(self):
        # The two sampler types must be assigned distinct units before validation.
        program = compileProgram(compileShader(_VERTEX, GL.GL_VERTEX_SHADER),
                                 compileShader(_FRAGMENT, GL.GL_FRAGMENT_SHADER),
                                 validate=False)
        GL.glUseProgram(program)
        self.size_uniform = GL.glGetUniformLocation(program, "size")
        self.rotation_uniform = GL.glGetUniformLocation(program, "rotation")
        GL.glUniform1i(GL.glGetUniformLocation(program, "road"), 0)
        GL.glUniform1i(GL.glGetUniformLocation(program, "notes"), 1)
        GL.glBindVertexArray(GL.glGenVertexArrays(1))
        GL.glBindBuffer(GL.GL_ARRAY_BUFFER, GL.glGenBuffers(1))
        for index in (0, 1):
            GL.glEnableVertexAttribArray(index)
            GL.glVertexAttribPointer(index, 4, GL.GL_FLOAT, False, 32, c_void_p(index * 16))
            GL.glVertexAttribDivisor(index, 1)

        GL.glPixelStorei(GL.GL_UNPACK_ALIGNMENT, 1)
        for unit, target in enumerate((GL.GL_TEXTURE_2D, GL.GL_TEXTURE_2D_ARRAY)):
            GL.glActiveTexture(GL.GL_TEXTURE0 + unit)
            GL.glBindTexture(target, GL.glGenTextures(1))
            GL.glTexParameteri(target, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
            GL.glTexParameteri(target, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)
            GL.glTexParameteri(target, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
            filtering = GL.GL_LINEAR_MIPMAP_LINEAR if unit else GL.GL_NEAREST
            GL.glTexParameteri(target, GL.GL_TEXTURE_MIN_FILTER, filtering)
        GL.glEnable(GL.GL_BLEND)
        GL.glBlendFunc(GL.GL_ONE, GL.GL_ONE_MINUS_SRC_ALPHA)
        GL.glClearColor(*(v / 255 for v in ImageColor.getrgb(BACKGROUND)), 1)

    def _upload(self):
        road = self.road
        if self.uploaded is None:
            self._setup_gl()
        GL.glUniform2f(self.size_uniform, *road.size)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glTexImage2D(GL.GL_TEXTURE_2D, 0, GL.GL_RGB8, *road.size, 0,
                        GL.GL_RGB, GL.GL_UNSIGNED_BYTE, road.base.tobytes())

        if self.uploaded is None or self.uploaded.timeline.lanes != road.timeline.lanes:
            # Duplicate lanes share a layer. Pad the shorter drum textures to
            # the cymbal height and premultiply alpha before mipmap filtering.
            textures = {(drum, strength): note_texture(drum, strength)
                        for drum in dict.fromkeys(road.timeline.lanes) for strength in (-1, 0, 1)}
            textures["BP_Kick_C", 0] = note_texture("BP_Kick_C", 0)
            width = max(t.width for t in textures.values())
            height = max(t.height for t in textures.values())
            images = list(textures.values())
            shadows = {}
            self.layers.clear()
            for i, (key, image) in enumerate(textures.items(), start=1):
                drum, strength = key
                cymbal, _ = style(drum)
                shape = 0 if cymbal else -pad_stretch(strength)
                shadow = None
                if drum != "BP_Kick_C":
                    if (cymbal, strength) not in shadows:
                        shade = Image.new("RGBA", image.size, SHADOW_COLOR)
                        shade.putalpha(shadow_mask(cymbal, strength))
                        images.append(shade)
                        shadows[cymbal, strength] = len(images)
                    shadow = shadows[cymbal, strength]
                self.layers[key] = (i, image.height / height, shape, shadow)

            layers = 1 + len(images)
            pixels = bytearray(width * height * 4 * layers)
            pixels[:width * height * 4] = _shine_map(width, height)
            for i, image in enumerate(images, start=1):
                offset = i * width * height * 4
                data = image.convert("RGBa").tobytes()
                pixels[offset:offset + len(data)] = data
            GL.glActiveTexture(GL.GL_TEXTURE1)
            GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_RGBA8, width, height,
                            layers, 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, bytes(pixels))
            GL.glGenerateMipmap(GL.GL_TEXTURE_2D_ARRAY)
        self.uploaded = road

    def redraw(self):
        if self.road is None:
            return
        if self.uploaded is not self.road:
            self._upload()
        w, h = self.road.size
        GL.glViewport((self.winfo_width() - w) // 2, (self.winfo_height() - h) // 2, w, h)
        GL.glClear(GL.GL_COLOR_BUFFER_BIT)
        angle = tau * self.position / SHINE_PERIOD
        GL.glUniform2f(self.rotation_uniform, cos(angle), sin(angle))
        self.quads = array("f", (w / 2, h / 2, w, h, -1, 0, 0, 0))
        self.faces = array("f")
        self.road.paint(self.position, self, spawn_duration=SPAWN_DURATION)
        # Only send instance data during playback. No frame readback through Tk.
        data = self.quads.tobytes()
        GL.glBufferData(GL.GL_ARRAY_BUFFER, len(data), data, GL.GL_STREAM_DRAW)
        GL.glDrawArraysInstanced(GL.GL_TRIANGLE_STRIP, 0, 4, len(self.quads) // 8)

    def bar(self, y, width, thickness, color):
        self.quads.extend((self.road.center, y, width, thickness, -2, *color))

    def strike_strip(self):
        strip, top = self.road.targets
        self.quads.extend((self.road.center, top + strip.height / 2, *strip.size, -1, 0, 0, 0))

    def kick(self, y, half_width, height, slope):
        layer, scale, _, _ = self.layers["BP_Kick_C", 0]
        self.quads.extend((self.road.center, y, 2 * half_width, height, layer, 0, scale, slope))

    def note(self, x, y, width, height, slope, drum, strength):
        layer, scale, shape, shadow = self.layers[drum, strength]
        self.quads.extend((x, y, width, height, shadow, slope, -scale, 0))
        self.faces.extend((x, y, width, height, layer, slope, scale, shape))

    def finish_notes(self):
        self.quads.extend(self.faces)
