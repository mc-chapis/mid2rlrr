"""Decode the current mix off the Tk thread and sync the playhead to the audio device."""

import queue
import subprocess
import threading
from time import perf_counter


RATE = 48000
FRAMES = 960
BLOCK_BYTES = FRAMES * 4  # 16-bit stereo
SILENCE = bytes(BLOCK_BYTES)


def _decoder(paths, start):
    args = ["ffmpeg", "-nostdin", "-v", "error"]
    for path in paths:
        args.extend(["-ss", f"{max(0, start):.6f}", "-i", str(path)])
    inputs = "".join(f"[{i}:a:0]" for i in range(len(paths)))
    mix = (
        f"{inputs}amix=inputs={len(paths)}:duration=longest:dropout_transition=0,"
        f"aformat=sample_rates={RATE}:channel_layouts=stereo"
    )
    if start < 0:
        mix += f",adelay={round(-start * 1000)}:all=1"
    args.extend(["-filter_complex", mix, "-vn", "-f", "s16le", "pipe:1"])
    return subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )


class Playback:
    """One playback run. Pause and seek discard the decoder and its queued samples."""

    def __init__(self, paths, start, *, volume=1.0):
        self.start = start
        self.volume = volume
        self.error = None
        self._origin = None
        self._blocks = queue.Queue(maxsize=20)
        self._stopped = threading.Event()
        self._decoder = None
        self._frames = 0
        if paths:
            threading.Thread(target=self._run, args=(paths,), daemon=True).start()
        else:
            self._origin = perf_counter()

    @property
    def position(self):
        origin = self._origin
        return self.start if origin is None else self.start + max(0, perf_counter() - origin)

    def stop(self):
        self._stopped.set()
        process = self._decoder
        if process is not None and process.poll() is None:
            process.terminate()

    def _output(self, output, frames, timing, status):
        if self._stopped.is_set():
            output[:] = SILENCE
            return
        try:
            block = self._blocks.get_nowait()
        except queue.Empty:
            output[:] = SILENCE
            return
        # Apply gain after dequeueing so the slider also affects buffered audio.
        # Keep consuming blocks at zero volume to maintain the playback clock.
        volume = self.volume
        if volume == 0:
            output[:] = SILENCE
        else:
            output[:] = block
            if volume < 1:
                samples = memoryview(output).cast("h")
                for i, sample in enumerate(samples):
                    samples[i] = round(sample * volume)
        # Anchor the clock to when this block reaches the speakers, not when decoded.
        latency = timing.outputBufferDacTime - timing.currentTime
        self._origin = perf_counter() + latency - self._frames / RATE
        self._frames += frames

    def _run(self, paths):
        try:
            import sounddevice as sd

            stream = sd.RawOutputStream(
                samplerate=RATE, channels=2, dtype="int16", blocksize=FRAMES,
                latency="low", callback=self._output
            )
            try:
                self._pump(stream, paths)
            finally:
                stream.abort()
                stream.close()
        except Exception as error:
            # A missing decoder or unavailable output device should still allow scrubbing.
            if not self._stopped.is_set():
                self.error = str(error)
                if self._origin is None:
                    self._origin = perf_counter()

    def _pump(self, stream, paths):
        with _decoder(paths, self.start) as process:
            self._decoder = process
            try:
                started = False
                while not self._stopped.is_set():
                    block = process.stdout.read(BLOCK_BYTES)
                    if not block:
                        if process.wait() != 0:
                            raise RuntimeError("FFmpeg could not decode the selected audio.")
                        if not started:
                            self._origin = perf_counter()
                        else:
                            self._stopped.wait()
                        break
                    while not self._stopped.is_set():
                        try:
                            self._blocks.put(block.ljust(BLOCK_BYTES, b"\0"), timeout=.04)
                            break
                        except queue.Full:
                            continue
                    if not started and not self._stopped.is_set():
                        stream.start()
                        started = True
            finally:
                if process.poll() is None:
                    process.terminate()
                self._decoder = None
