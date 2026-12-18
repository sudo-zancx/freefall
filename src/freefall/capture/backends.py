"""Screen grab backends. Each returns a PIL image already at the target size.

- ScreenCaptureKit (macOS 14+): SCScreenshotManager with an SCContentFilter
  that can exclude apps by bundle id. The GPU scales to the target size, so a
  5K display costs about the same as a 1280 px one.
- ScreenCaptureKit stream (macOS 14+): one SCStream that delivers frames as
  the screen changes, the same source a screen recorder uses. `grab` returns
  the newest delivered frame, so nothing is captured per call. Used when the
  screen goes to the model as video.
- mss: portable fallback (CGWindowListCreateImage on macOS). Scales on CPU.
"""
from __future__ import annotations

import sys
import threading
import time

from PIL import Image

from ..types import DisplayGeometry
from .gate import downscale, fit_size


class CaptureError(RuntimeError):
    pass


def _cgimage_to_pil(cgimage) -> Image.Image:
    import Quartz as Q

    w = Q.CGImageGetWidth(cgimage)
    h = Q.CGImageGetHeight(cgimage)
    bpr = Q.CGImageGetBytesPerRow(cgimage)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(cgimage))
    img = Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1)
    return img.convert("RGB")


def _wait(fn, timeout: float = 5.0):
    """Call an ObjC API that takes a completion handler; block for its result."""
    done = threading.Event()
    box: dict = {}

    def handler(*args):
        box["args"] = args
        done.set()

    fn(handler)
    if not done.wait(timeout):
        raise CaptureError("ScreenCaptureKit timed out")
    return box["args"]


class SCKBackend:
    name = "screencapturekit"

    def __init__(self, exclude_bundle_ids: list[str] | None = None, shows_cursor: bool = True):
        import ScreenCaptureKit  # noqa: F401  (import check)

        self.exclude = set(exclude_bundle_ids or [])
        self.shows_cursor = shows_cursor
        self._filter = None
        self._filter_display: int | None = None
        self._filter_at = 0.0

    def _content(self):
        import ScreenCaptureKit as SCK

        # It answers in about 0.03 s or never. Never happens while a second process with the same
        # identity captures too (two Pythons, so two Freefalls): macOS then cuts them off in turn.
        for left in (2, 1, 0):
            try:
                content, error = _wait(
                    lambda h: SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                        False, True, h
                    ), timeout=0.7 if left else 3.0
                )
                break
            except CaptureError:
                if not left:
                    raise
        if content is None:
            raise CaptureError(f"no shareable content (Screen Recording permission?): {error}")
        return content

    def _get_filter(self, display: DisplayGeometry):
        import ScreenCaptureKit as SCK

        now = time.monotonic()
        if self._filter is not None and self._filter_display == display.display_id and now - self._filter_at < 5.0:
            return self._filter
        content = self._content()
        sc_display = next((d for d in content.displays() if int(d.displayID()) == display.display_id), None)
        if sc_display is None:
            raise CaptureError(f"display {display.display_id} not shareable")
        apps = [a for a in content.applications() if a.bundleIdentifier() in self.exclude]
        self._filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
            sc_display, apps, []
        )
        self._filter_display = display.display_id
        self._filter_at = now
        return self._filter

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        import ScreenCaptureKit as SCK

        filt = self._get_filter(display)
        w, h = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(self.shows_cursor)
        cfg.setScalesToFit_(True)
        image, error = _wait(
            lambda hnd: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, hnd)
        )
        if image is None:
            raise CaptureError(f"capture failed: {error}")
        return _cgimage_to_pil(image)


SILENT_S = 1.0  # a running stream says something about 20 times a second


def _pixels_to_pil(pixels) -> "Image.Image | None":
    """A BGRA CVPixelBuffer as an RGB PIL image, copied out while the buffer is locked.
    CoreImage was used here before and kept every frame's buffers (gigabytes a minute)."""
    import Quartz as Q

    if Q.CVPixelBufferLockBaseAddress(pixels, 1) != 0:  # 1: kCVPixelBufferLock_ReadOnly
        return None
    try:
        w, h = Q.CVPixelBufferGetWidth(pixels), Q.CVPixelBufferGetHeight(pixels)
        row = Q.CVPixelBufferGetBytesPerRow(pixels)
        base = Q.CVPixelBufferGetBaseAddress(pixels)
        if not base or not w or not h:
            return None
        data = bytes(base.as_buffer(row * h))
    finally:
        Q.CVPixelBufferUnlockBaseAddress(pixels, 1)
    return Image.frombuffer("RGBX", (w, h), data, "raw", "BGRX", row, 1).convert("RGB")


class SCKStreamBackend(SCKBackend):
    """A running ScreenCaptureKit stream. The system pushes a frame whenever
    the screen content changes (at most `fps` a second); `grab` hands out the
    newest one. An unchanged screen delivers nothing new, which is what a
    video of a still screen is."""

    name = "screencapturekit-stream"

    def __init__(self, exclude_bundle_ids: list[str] | None = None, shows_cursor: bool = False, fps: float = 20.0):
        super().__init__(exclude_bundle_ids, shows_cursor)
        self.fps = fps
        self._lock = threading.Lock()
        self._stream = None
        self._output = None
        self._key: tuple | None = None
        self._latest: Image.Image | None = None
        self._arrived = threading.Event()
        self.frames_delivered = 0  # complete frames the stream has pushed
        self.last_frame_at: float | None = None
        self.alive_at: float | None = None  # the stream said anything at all, also that nothing has changed

    def _on_sample(self, sample_buffer) -> None:
        # ScreenCaptureKit calls this on its own dispatch thread, which has no autorelease pool:
        # without one, every frame's CoreImage buffers stayed alive (46 GB in two minutes at 20 fps).
        import objc

        with objc.autorelease_pool():
            self._take_sample(sample_buffer)
        self._samples = getattr(self, "_samples", 0) + 1
        if getattr(self, "_ci", None) is not None and self._samples % 200 == 0:
            self._ci.clearCaches()

    def _take_sample(self, sample_buffer) -> None:
        import CoreMedia as CM
        import Quartz as Q
        import ScreenCaptureKit as SCK

        self.alive_at = time.monotonic()
        info = CM.CMSampleBufferGetSampleAttachmentsArray(sample_buffer, False)
        status = info[0].get(SCK.SCStreamFrameInfoStatus) if info else None
        if status is not None and int(status) != SCK.SCFrameStatusComplete:
            return  # idle, blank or suspended: no new pixels
        pixels = CM.CMSampleBufferGetImageBuffer(sample_buffer)
        if pixels is None:
            return
        img = _pixels_to_pil(pixels)  # straight from the frame's own memory: no CoreImage, nothing kept
        if img is None:
            return
        with self._lock:
            self._latest = img
            self.frames_delivered += 1
            self.last_frame_at = time.monotonic()
        self._arrived.set()

    def _start(self, display: DisplayGeometry, max_edge: int) -> None:
        import CoreMedia as CM
        import ScreenCaptureKit as SCK

        self.close()
        filt = self._get_filter(display)
        w, h = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(self.shows_cursor)
        cfg.setScalesToFit_(True)
        cfg.setQueueDepth_(3)
        cfg.setPixelFormat_(0x42475241)  # kCVPixelFormatType_32BGRA
        cfg.setMinimumFrameInterval_(CM.CMTimeMake(1, max(1, int(round(self.fps)))))
        self._ci = self.alive_at = None
        self._arrived.clear()
        self._latest = None
        output = _stream_output_class().alloc().init()
        output.backend = self
        stream = SCK.SCStream.alloc().initWithFilter_configuration_delegate_(filt, cfg, None)
        ok, error = stream.addStreamOutput_type_sampleHandlerQueue_error_(output, SCK.SCStreamOutputTypeScreen, None, None)
        if not ok:
            raise CaptureError(f"could not attach to the screen stream: {error}")
        self._stream, self._output, self._key = stream, output, (display.display_id, max_edge)
        told: list = []
        stream.startCaptureWithCompletionHandler_(lambda error: told.append(error))  # it takes no built-in function
        # Its answer can get lost the same way. A first picture is as good; with neither, start afresh.
        end = time.monotonic() + 1.5
        while not told and not self._arrived.wait(0.01) and time.monotonic() < end:
            pass
        if told and told[0] is not None or not told and not self._arrived.is_set():
            self.close()
            raise CaptureError(f"screen stream did not start (Screen Recording permission?): {told[0] if told else 'no answer'}")

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        silent = self.alive_at is not None and time.monotonic() - self.alive_at > SILENT_S
        if self._stream is None or self._key != (display.display_id, max_edge) or silent:
            self._start(display, max_edge)  # a stream that died keeps its last picture: never pass that off as now
        if self._latest is None and not self._arrived.wait(3.0):
            raise CaptureError("the screen stream delivered no frame")
        with self._lock:
            return self._latest

    def close(self) -> None:
        stream, self._stream, self._output, self._key = self._stream, None, None, None
        if stream is not None:
            try:
                _wait(lambda hnd: stream.stopCaptureWithCompletionHandler_(hnd), timeout=2.0)
            except CaptureError:
                pass


_STREAM_OUTPUT = None


def _stream_output_class():
    """The SCStreamOutput receiver, defined on first use so importing this
    module never needs pyobjc."""
    global _STREAM_OUTPUT
    if _STREAM_OUTPUT is None:
        import objc
        from Foundation import NSObject

        class FreefallStreamOutput(NSObject, protocols=[objc.protocolNamed("SCStreamOutput")]):
            backend = None

            def stream_didOutputSampleBuffer_ofType_(self, stream, sample_buffer, kind):
                backend = self.backend
                if backend is not None and kind == 0:  # SCStreamOutputTypeScreen
                    try:
                        backend._on_sample(sample_buffer)
                    except Exception:
                        pass  # one bad frame must not end the stream

        _STREAM_OUTPUT = FreefallStreamOutput
    return _STREAM_OUTPUT


class MSSBackend:
    name = "mss"

    def __init__(self) -> None:
        import mss

        # mss objects are thread-affine on Windows (capture runs on the
        # Capturer thread), so create one per grab instead of sharing it.
        self._mss = mss.MSS

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        region = {
            "left": int(display.x),
            "top": int(display.y),
            "width": int(display.width_pt),
            "height": int(display.height_pt),
        }
        with self._mss() as sct:
            shot = sct.grab(region)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return downscale(img, max_edge)


def make_backend(prefer: str = "auto", exclude_bundle_ids: list[str] | None = None):
    errors = []
    if sys.platform == "win32":
        if exclude_bundle_ids:
            raise CaptureError("--exclude-app requires macOS. Windows captures the entire selected display.")
        if prefer in ("sck", "screencapturekit"):
            raise CaptureError("sck is macOS-only; use --capture-backend mss on Windows")
        if prefer in ("auto", "sck-stream", "stream"):
            prefer = "mss"
    if prefer in ("sck-stream", "stream"):
        try:
            return SCKStreamBackend(exclude_bundle_ids)
        except Exception as exc:  # pyobjc missing or macOS < 14: fall back to grabs
            errors.append(f"sck-stream: {exc}")
            prefer = "auto"
    if prefer in ("auto", "sck", "screencapturekit"):
        try:
            return SCKBackend(exclude_bundle_ids)
        except Exception as exc:  # pyobjc missing or macOS < 14
            errors.append(f"sck: {exc}")
    if prefer in ("auto", "mss"):
        try:
            return MSSBackend()
        except Exception as exc:
            errors.append(f"mss: {exc}")
    raise CaptureError("; ".join(errors) or f"unknown capture backend {prefer}")
