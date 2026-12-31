"""OpenGL 3.3 highway embedded in Tk. All GL work stays on the Tk thread."""

from array import array
from ctypes import c_void_p

from OpenGL import GL
from OpenGL.GL.shaders import compileProgram, compileShader
from OpenGL.Tk import GLFrame
from PIL import ImageColor

from .highway import BACKGROUND
from .notes import note_texture


SPAWN_DURATION = .1  # seconds of chart time, including after a seek

# Each instance is a centered rectangle and four material parameters.
# Layer -2 is a solid bar, -1 samples the road, 0 and up select note textures.
# For textures, y is lane shear, z is texture height and w is the kick edge slope.
_VERTEX = """
#version 330 core
layout(location = 0) in vec4 rect;
layout(location = 1) in vec4 material;
uniform vec2 size;
out vec2 uv;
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
    params = material;
    dimensions = rect.zw;
}
"""

_FRAGMENT = """
#version 330 core
uniform sampler2D road;
uniform sampler2DArray notes;
in vec2 uv;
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
    } else {
        color = texture(notes, vec3(uv.x, uv.y * params.z, params.x));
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
            pixels = bytearray(width * height * 4 * len(textures))
            self.layers.clear()
            for i, (key, image) in enumerate(textures.items()):
                offset = i * width * height * 4
                data = image.convert("RGBa").tobytes()
                pixels[offset:offset + len(data)] = data
                self.layers[key] = (i, image.height / height)
            GL.glActiveTexture(GL.GL_TEXTURE1)
            GL.glTexImage3D(GL.GL_TEXTURE_2D_ARRAY, 0, GL.GL_RGBA8, width, height,
                            len(textures), 0, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, bytes(pixels))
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
        self.quads = array("f", (w / 2, h / 2, w, h, -1, 0, 0, 0))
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
        layer, scale = self.layers["BP_Kick_C", 0]
        self.quads.extend((self.road.center, y, 2 * half_width, height, layer, 0, scale, slope))

    def note(self, x, y, width, height, slope, drum, strength):
        layer, scale = self.layers[drum, strength]
        self.quads.extend((x, y, width, height, layer, slope, scale, 0))
