import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading

MODE = sys.argv[1]
os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(prefix=f"cvgui-{MODE}-")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
FIXTURES = tempfile.mkdtemp(prefix="cvfix-")

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Adw
from websockets.asyncio.client import connect

from clipvault import database
from clipvault.main import ClipVaultApp

fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + f"[{MODE}] {what}", flush=True)
    if not ok:
        fails += 1


def copy_text(text):
    if MODE == "x11":
        subprocess.run(["xclip", "-selection", "clipboard"], input=text.encode(), check=True)
    else:
        subprocess.run(["wl-copy", text], check=True)


def copy_image(path):
    if MODE == "x11":
        subprocess.run(["xclip", "-selection", "clipboard", "-t", "image/png", "-i", path], check=True)
    else:
        with open(path, "rb") as f:
            subprocess.run(["wl-copy", "--type", "image/png"], stdin=f, check=True)


def clips():
    return database.get_clips()


def rows(win):
    out, child = [], win.list_box.get_first_child()
    while child:
        out.append(child.get_title() if isinstance(child, Adw.ActionRow) else None)
        child = child.get_next_sibling()
    return out


def unfocus():
    if MODE == "sway":
        subprocess.run(["swaymsg", "workspace", "2"], capture_output=True)


def scenario(app):
    win = app.win
    yield 1500
    if MODE == "weston":
        check(not win.monitor.background, "no data-control: falls back to focus-only capture")
        check(win.banner.get_revealed(), "and says so in a banner")
        win.banner.emit("button-clicked")
        yield 300
        check(not win.banner.get_revealed(), "banner can be dismissed")
    else:
        check(win.monitor.background, "background capture available")
        check(not win.banner.get_revealed(), "no banner")
    check(rows(win) == ["No clips found"], f"empty state shown: {rows(win)}")

    if MODE != "weston":
        unfocus()
        yield 400
        copy_text("copied in another app")
        yield 1500
        check([c[2] for c in clips()][:1] == ["copied in another app"], "copy in another app, window in background: saved")
        check(rows(win)[:1] == ["copied in another app"], f"and listed at the top: {rows(win)[:2]}")
        check("No clips found" not in rows(win), "empty state removed")
        copy_text("copied in another app")
        yield 1200
        check(len(clips()) == 1, "same text again: no duplicate")
        from PIL import Image
        Image.new("RGB", (4, 4), (200, 30, 30)).save(os.path.join(FIXTURES, "dot.png"))
        copy_image(os.path.join(FIXTURES, "dot.png"))
        yield 1800
        top = clips()[0]
        check(top[1] == "image" and top[3] and os.path.exists(top[3]), f"image copy saved as an image clip ({top[1]}, {top[3] and os.path.basename(top[3])})")
        n = len(clips())
        win._on_copy(None, "copied in another app", None, "text")
        yield 1500
        check(len(clips()) == n, "copying from ClipVault's own list adds nothing")
        win._on_copy(None, None, top[3], "image")
        yield 1800
        check(len(clips()) == n, "copying an image from the list adds nothing")
        copy_text("x" * 200 + "deep")
        yield 1500
        win.search_entry.set_text("deep")
        yield 600
        check(len(rows(win)) == 1, f"search finds text beyond the preview: {len(rows(win))} row(s)")
        win.search_entry.set_text("")
        yield 400

    win._on_phone_connect(None)
    yield 800
    server = win.sync_server
    check(server.port is not None, f"phone sync starts on demand (port {server.port})")
    dialog = win.get_visible_dialog()
    check(isinstance(dialog, Adw.Dialog), "QR dialog shown")
    url = server.phone_urls()[0].replace(server.phone_urls()[0].split("/")[2].split(":")[0], "127.0.0.1")
    received = []
    done = threading.Event()

    async def phone(seconds):
        async with connect(url.replace("http://", "ws://").replace("/?t=", "/ws?t=")) as ws:
            await ws.recv()
            end = asyncio.get_event_loop().time() + seconds
            while asyncio.get_event_loop().time() < end:
                try:
                    received.append(json.loads(await asyncio.wait_for(ws.recv(), .3)))
                except asyncio.TimeoutError:
                    pass

    def run_phone(seconds):
        done.clear()
        threading.Thread(target=lambda: (asyncio.run(phone(seconds)), done.set()), daemon=True).start()

    run_phone(3)
    yield 1200
    check("1 phone connected" in win.window_title.get_subtitle(), f"window shows the phone: {win.window_title.get_subtitle()!r}")
    check("1 phone(s) connected" in dialog.status_label.get_label(), "dialog shows the phone")
    dialog.close()
    yield 2500
    check(win.window_title.get_subtitle() == "Clipboard History", "after the dialog is closed, the window still tracks the phone leaving")
    run_phone(6)
    yield 1200
    check("1 phone connected" in win.window_title.get_subtitle(), "and a phone joining")
    if True:
        unfocus()
        yield 300
        async def send():
            async with connect(url.replace("http://", "ws://").replace("/?t=", "/ws?t=")) as ws:
                await ws.recv()
                await ws.send(json.dumps({"action": "clip", "content": "sent from phone"}))
                await asyncio.sleep(.5)
        threading.Thread(target=lambda: asyncio.run(send()), daemon=True).start()
        yield 2000
        cmd = ["xclip", "-selection", "clipboard", "-o"] if MODE == "x11" else ["wl-paste", "-n"]
        out = {}
        threading.Thread(target=lambda: out.setdefault("v", subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout), daemon=True).start()
        yield 1500
        got = out.get("v")
        if MODE != "weston":
            check(got == "sent from phone", f"phone text lands in the PC clipboard while ClipVault is in the background ({got!r})")
        check([c[2] for c in clips()].count("sent from phone") == 1, "and is saved once, not again by the monitor")
    if MODE != "weston":
        win.search_entry.set_text("zzz")
        unfocus()
        yield 300
        copy_text("pushed while searching")
        yield 1800
        check(any(m.get("content") == "pushed while searching" for m in received), "PC copy reaches the phone even while searching")
        win.search_entry.set_text("")
    yield 4000

    win._on_phone_connect(None)
    yield 800
    check(win.sync_server.port == server.port, "reopening the dialog keeps the same server")
    win.get_visible_dialog().close()
    yield 300

    first = clips()[0]
    win._on_pin(None, first[0])
    yield 300
    check(clips()[0][6] == 1, "pin works")
    database.clear_all()
    win._full_rebuild()
    yield 300
    check(len(clips()) == 1 and len(rows(win)) == 1, "clear keeps the pinned clip")

    before = len(app.get_windows())
    app.activate()
    yield 500
    check(len(app.get_windows()) == before, "launching again reuses the window")
    print(("ALL PASS" if not fails else f"{fails} FAILED") + f" [{MODE}]", flush=True)
    app.quit()


def drive(app):
    steps = scenario(app)

    def next_step():
        try:
            GLib.timeout_add(next(steps), next_step)
        except StopIteration:
            pass
        return False
    GLib.timeout_add(500, next_step)


app = ClipVaultApp()
app.connect("activate", lambda a: None)
app.connect("startup", lambda a: drive(a))
code = app.run([sys.argv[0]])
watcher = app.win.monitor._watcher if app.win else None
check(watcher is None or watcher.poll() is not None, "wl-paste watcher stopped on quit")
sys.exit(1 if fails else code)
