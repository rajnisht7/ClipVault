import ctypes
import hashlib
import os
import shutil
import signal
import subprocess
import tempfile
import threading

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GdkPixbuf, GLib

from clipvault.database import IMAGE_DIR, add_clip

SECRET_HINT = "x-kde-passwordManagerHint"
TEXT_MIMES = ("text/plain;charset=utf-8", "UTF8_STRING", "text/plain", "TEXT", "STRING")


PR_SET_PDEATHSIG = 1
THUMB_SIZE = 96

try:
    _prctl = ctypes.CDLL(None, use_errno=True).prctl
except (OSError, AttributeError):
    _prctl = None


def stop_with_parent():
    if _prctl:
        _prctl(PR_SET_PDEATHSIG, signal.SIGTERM)


def thumbnail_path(path):
    return os.path.join(os.path.dirname(path), "thumbs", os.path.basename(path))


def decode_image(data):
    if not data:
        return None
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
    except GLib.Error:
        return None
    return loader.get_pixbuf()


def image_key(pixbuf):
    if not pixbuf.get_has_alpha():
        pixbuf = pixbuf.add_alpha(False, 0, 0, 0)
    width, height, stride = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride()
    pixels = pixbuf.get_pixels()
    digest = hashlib.sha256(f"{width}x{height}".encode())
    for row in range(height):
        digest.update(pixels[row * stride:row * stride + width * 4])
    return digest.hexdigest()[:32]


def _write_atomic(path, write):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".part")
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def save_image(data):
    pixbuf = decode_image(data)
    if pixbuf is None:
        return None
    path = os.path.join(IMAGE_DIR, image_key(pixbuf) + ".png")
    thumb = thumbnail_path(path)
    os.makedirs(os.path.dirname(thumb), exist_ok=True)
    if not os.path.exists(path):
        if data.startswith(b"\x89PNG"):
            def write(tmp):
                with open(tmp, "wb") as f:
                    f.write(data)
        else:
            def write(tmp):
                pixbuf.savev(tmp, "png", [], [])
        _write_atomic(path, write)
    if not os.path.exists(thumb):
        scale = THUMB_SIZE / max(pixbuf.get_width(), pixbuf.get_height())
        small = pixbuf if scale >= 1 else pixbuf.scale_simple(
            max(1, round(pixbuf.get_width() * scale)), max(1, round(pixbuf.get_height() * scale)),
            GdkPixbuf.InterpType.BILINEAR)
        _write_atomic(thumb, lambda tmp: small.savev(tmp, "png", [], []))
    return path


def pick_kind(mimes):
    if SECRET_HINT in mimes:
        return None
    text = next((m for m in TEXT_MIMES if m in mimes), None)
    if text:
        return "text", text
    if "image/png" in mimes:
        return "image", "image/png"
    image = next((m for m in mimes if m.startswith("image/")), None)
    if image:
        return "image", image
    return None


class ClipboardMonitor:
    def __init__(self, on_new_clip):
        self.on_new_clip = on_new_clip
        self.last = None
        self.clipboard = None
        self.background = False
        self.on_mode_change = None
        self._watcher = None
        self._wl_paste = None
        self._wl_copy = None

    def start(self, display):
        self.clipboard = display.get_clipboard()
        self.clipboard.connect("changed", self._on_changed)
        wayland = display.__gtype__.name == "GdkWaylandDisplay"
        self.background = not wayland or self._start_watcher()

    def stop(self):
        watcher, self._watcher = self._watcher, None
        if watcher and watcher.poll() is None:
            watcher.terminate()
            try:
                watcher.wait(2)
            except subprocess.TimeoutExpired:
                watcher.kill()

    def remember(self, kind, value):
        self.last = (kind, value)

    def _wl_copy_from(self, args, **kwargs):
        if not (self._watcher and self._wl_copy):
            return False
        try:
            return subprocess.run([self._wl_copy, *args], timeout=5, **kwargs).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def set_text(self, text):
        self.remember("text", text)
        if not self._wl_copy_from([], input=text.encode()):
            self.clipboard.set(text)

    def set_image(self, path):
        try:
            texture = Gdk.Texture.new_from_filename(path)
        except GLib.Error:
            return False
        self.remember("image", path)
        with open(path, "rb") as f:
            copied = self._wl_copy_from(["--type", "image/png"], stdin=f)
        if not copied:
            self.clipboard.set(texture)
        return True

    def _record(self, kind, value):
        if kind == "text" and not value.strip():
            return False
        if (kind, value) == self.last:
            return False
        self.last = (kind, value)
        if kind == "text":
            add_clip("text", content=value, preview=value[:80])
        else:
            add_clip("image", image_path=value, preview="Image")
        self.on_new_clip(kind, value)
        return False

    def _on_changed(self, clipboard):
        if self._watcher or clipboard.is_local():
            return
        formats = clipboard.get_formats()
        picked = pick_kind(list(formats.get_mime_types() or []))
        if picked is None and formats.contain_gtype(Gdk.Texture):
            picked = ("image", None)
        if picked is None:
            return
        if picked[0] == "text":
            clipboard.read_text_async(None, self._on_text)
        else:
            clipboard.read_texture_async(None, self._on_texture)

    def _on_text(self, clipboard, result):
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if text:
            self._record("text", text)

    def _on_texture(self, clipboard, result):
        try:
            texture = clipboard.read_texture_finish(result)
        except GLib.Error:
            return
        if texture:
            png = texture.save_to_png_bytes().get_data()
            threading.Thread(target=self._save_and_record, args=(png,), daemon=True).start()

    def _save_and_record(self, data):
        path = save_image(data)
        if path:
            GLib.idle_add(self._record, "image", path)

    def _start_watcher(self):
        self._wl_paste = shutil.which("wl-paste")
        self._wl_copy = shutil.which("wl-copy")
        if not self._wl_paste:
            return False
        try:
            self._watcher = subprocess.Popen(
                [self._wl_paste, "--watch", "echo", "changed"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                preexec_fn=stop_with_parent,
            )
        except OSError:
            self._watcher = None
            return False
        threading.Thread(target=self._watch, args=(self._watcher,), daemon=True).start()
        return True

    def _watch(self, proc):
        for _ in proc.stdout:
            self._read_with_wl_paste()
        proc.wait()
        GLib.idle_add(self._watcher_failed, proc)

    def _watcher_failed(self, proc):
        if self._watcher is not proc:
            return False
        self._watcher = None
        self.background = False
        if self.on_mode_change:
            self.on_mode_change()
        return False

    def _wl(self, *args, binary=False):
        try:
            done = subprocess.run([self._wl_paste, *args], capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0:
            return None
        return done.stdout if binary else done.stdout.decode("utf-8", "replace")

    def _read_with_wl_paste(self):
        mimes = (self._wl("--list-types") or "").split("\n")
        picked = pick_kind([m.strip() for m in mimes if m.strip()])
        if picked is None:
            return
        kind, mime = picked
        if kind == "text":
            text = self._wl("--no-newline", "--type", mime)
            if text:
                GLib.idle_add(self._record, "text", text)
        else:
            self._save_and_record(self._wl("--type", mime, binary=True))
