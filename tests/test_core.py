import gi
gi.require_version("Gdk", "4.0")
import asyncio
import json
import os
import socket
import stat
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

DATA = tempfile.mkdtemp(prefix="cvtest-")
os.environ["XDG_DATA_HOME"] = DATA
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
FIXTURES = tempfile.mkdtemp(prefix="cvfix-")
from PIL import Image
Image.new("RGB", (4, 4), (200, 30, 30)).save(os.path.join(FIXTURES, "dot.png"))
Image.new("RGB", (4, 4), (30, 30, 200)).save(os.path.join(FIXTURES, "dot.jpg"))

from gi.repository import GLib
import websockets
from websockets.asyncio.client import connect

from clipvault import database, network, clipboard
from clipvault.sync_server import SyncServer, load_token

fails = 0


def check(ok, what):
    global fails
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


database.init_db()

fake = {"eth0": "192.168.1.20", "docker0": "172.17.0.1", "wg0": "10.8.0.2", "wlan0": "10.0.0.5", "lo": "127.0.0.1", "eno1": "169.254.3.3"}
ips = network.lan_addresses(interfaces=list(fake), routes=["wg0", "wlan0"], lookup=fake.get)
check(ips == ["10.0.0.5", "192.168.1.20"], f"LAN IPs skip VPN/docker/loopback/link-local, default route first: {ips}")
check(network.lan_addresses(interfaces=["lo"], routes=[], lookup=fake.get) == ["127.0.0.1"], "no LAN interface falls back to 127.0.0.1")
real = network.lan_addresses()
check(all(network.is_lan_address(ip) for ip in real) or real == ["127.0.0.1"], f"this machine: {real}")
route = tempfile.NamedTemporaryFile("w", delete=False)
route.write("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
            "wlan0\t00000000\t0100A8C0\t0003\t0\t0\t600\t00000000\n"
            "eth0\t00000000\t0101A8C0\t0003\t0\t0\t100\t00000000\n"
            "eth0\t0000A8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\n"
            "tun0\t00000000\t00000000\t0000\t0\t0\t50\t00000000\n")
route.close()
check(network.default_route_interfaces(route.name) == ["eth0", "wlan0"], "default routes ordered by metric, down routes ignored")

long_text = "x" * 100 + "needle"
database.add_clip("text", content=long_text, preview=long_text[:80])
check(any(c[2] == long_text for c in database.get_clips("needle")), "search finds text past the 80-char preview")
database.add_clip("text", content="100% sure_thing", preview="100% sure_thing")
database.add_clip("text", content="1000 surexthing", preview="1000 surexthing")
hits = [c[2] for c in database.get_clips("0% sure_")]
check(hits == ["100% sure_thing"], f"% and _ in a search are literal: {hits}")
png = open(os.path.join(FIXTURES, "dot.png"), "rb").read()
p1 = clipboard.save_image(png)
p2 = clipboard.save_image(png)
check(p1 == p2 and os.path.exists(p1), "same image saved once (content hash)")
database.add_clip("image", image_path=p1, preview="Image")
img_id = database.get_clips(limit=1)[0][0]
database.delete_clip(img_id)
check(not os.path.exists(p1), "deleting an image clip removes its file")
p3 = clipboard.save_image(png)
database.add_clip("image", image_path=p3, preview="Image")
database.toggle_pin(database.get_clips(limit=1)[0][0])
database.add_clip("text", content="temp", preview="temp")
database.clear_all()
check(os.path.exists(p3) and len(database.get_clips()) == 1, "clear keeps pinned clips and their images")
outside = os.path.join(DATA, "keep.png")
open(outside, "wb").write(png)
database.add_clip("image", image_path=outside, preview="Image")
database.delete_clip(database.get_clips(limit=1, search="")[0][0] if False else [c for c in database.get_clips() if c[3] == outside][0][0])
check(os.path.exists(outside), "never deletes files outside the images folder")

check(clipboard.pick_kind(["text/plain;charset=utf-8", "image/png"]) == ("text", "text/plain;charset=utf-8"), "text preferred when both offered")
check(clipboard.pick_kind(["image/png", "text/html"]) == ("image", "image/png"), "image when no plain text")
check(clipboard.pick_kind(["image/jpeg"]) == ("image", "image/jpeg"), "other image types picked")
check(clipboard.pick_kind(["text/plain", "x-kde-passwordManagerHint"]) is None, "password-manager secrets are skipped")
check(clipboard.pick_kind(["application/x-foo"]) is None, "unknown types skipped")
jpeg_path = os.path.join(FIXTURES, "dot.jpg")
jp = clipboard.save_image(open(jpeg_path, "rb").read())
check(jp is not None and open(jp, "rb").read(8) == b"\x89PNG\r\n\x1a\n", "JPEG stored as PNG")
check(clipboard.save_image(b"") is None and clipboard.save_image(b"garbage") is None and clipboard.save_image(None) is None, "bad image data rejected")
from gi.repository import GdkPixbuf
pb = clipboard.decode_image(png)
ok, rgba_png = pb.add_alpha(False, 0, 0, 0).save_to_bufferv("png", ["compression"], ["9"])
check(bytes(rgba_png) != png and clipboard.save_image(bytes(rgba_png)) == clipboard.save_image(png), "same pixels, different PNG encoding: one image")

t1 = load_token()
t2 = load_token()
mode = stat.S_IMODE(os.stat(os.path.join(DATA, "clipvault", "sync_token")).st_mode)
check(t1 == t2 and len(t1) >= 32, "token is persistent and long")
check(mode == 0o600, f"token file is private ({oct(mode)})")

blocker = socket.socket(); blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
try:
    blocker.bind(("0.0.0.0", 8765)); blocker.listen()
except OSError:
    pass


def first_free(start):
    for p in range(start, 8781):
        with socket.socket() as t:
            t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                t.bind(("0.0.0.0", p)); return p
            except OSError:
                continue


expected_port = first_free(8766)

events = {"new": 0, "counts": [], "remembered": []}


class Monitor:
    def set_text(self, text):
        events["remembered"].append(("text", text))

    def set_image(self, path):
        events["remembered"].append(("image", path))


loop = GLib.MainLoop()
threading.Thread(target=loop.run, daemon=True).start()

server = SyncServer(on_new_clip=lambda: events.__setitem__("new", events["new"] + 1))
server.set_clipboard_monitor(Monitor())
server.add_listener(lambda n: events["counts"].append(n) or False)
check(server.phone_urls() == [], "no URLs before the server starts")
port = server.start()
check(port == expected_port, f"busy port 8765 skipped, using {port} (expected {expected_port})")
check(server.start() == port, "starting twice reuses the same server")
base = f"http://127.0.0.1:{port}"


def get(path):
    try:
        with urllib.request.urlopen(base + path, timeout=5) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)


check(get("/")[0] == 403, "page without token: 403")
check(get("/?t=wrong")[0] == 403, "page with wrong token: 403")
status, body, headers = get(f"/?t={server.token}")
check(status == 200 and "<html" in body and "/ws?t=" in body, "page with token: 200 + phone UI")
check(headers.get("Cache-Control") == "no-store" and headers.get("Referrer-Policy") == "no-referrer", "page is not cached and leaks no referrer")
check(get(f"/nope?t={server.token}")[0] == 404, "unknown path: 404")
check(all(u.startswith("http://") and f":{port}/?t={server.token}" in u for u in server.phone_urls()), f"phone URLs carry the token: {server.phone_urls()[0].split('?')[0]}")


async def ws_tests():
    ws_base = f"ws://127.0.0.1:{port}/ws"
    for bad in ("", "?t=wrong"):
        try:
            async with connect(ws_base + bad):
                check(False, f"websocket {bad or 'without token'} rejected")
        except websockets.exceptions.InvalidStatus as e:
            check(e.response.status_code == 403, f"websocket {bad or 'without token'} rejected with 403")
    database.add_clip("text", content="from pc earlier", preview="from pc earlier")
    async with connect(f"{ws_base}?t={server.token}") as a, connect(f"{ws_base}?t={server.token}") as b:
        ha = json.loads(await a.recv()); json.loads(await b.recv())
        check(ha["action"] == "history" and any(c.get("content") == "from pc earlier" for c in ha["clips"]), "phone gets recent history on connect")
        check(any(c["type"] == "image" and "image" in c for c in ha["clips"]), "history includes images")
        await asyncio.sleep(.3)
        check(events["counts"][-1] == 2, f"listeners told about 2 phones ({events['counts']})")
        for junk in ("not json", json.dumps([1]), json.dumps({"action": "clip", "content": 5}), json.dumps({"action": "clip", "content": "   "})):
            await a.send(junk)
        await a.send(json.dumps({"action": "clip", "content": "hello from phone"}))
        got = json.loads(await asyncio.wait_for(b.recv(), 5))
        check(got == {"action": "clip", "type": "text", "content": "hello from phone", "preview": "hello from phone"}, "other phone gets the clip; junk messages ignored")
        try:
            await asyncio.wait_for(a.recv(), .5)
            check(False, "sender does not get its own clip back")
        except asyncio.TimeoutError:
            check(True, "sender does not get its own clip back")
        await asyncio.sleep(.3)
        check([c[2] for c in database.get_clips(search="hello from phone")] == ["hello from phone"], "phone clip saved to history")
        check(events["new"] == 1 and events["remembered"] == [("text", "hello from phone")], "window refreshed once; monitor told to skip it")
        server.broadcast_from_pc("text", "copied on pc")
        ra = json.loads(await asyncio.wait_for(a.recv(), 5)); rb = json.loads(await asyncio.wait_for(b.recv(), 5))
        check(ra["content"] == rb["content"] == "copied on pc", "PC copies reach every phone")
        await a.send(png)
        ia = json.loads(await asyncio.wait_for(a.recv(), 5)); ib = json.loads(await asyncio.wait_for(b.recv(), 5))
        check(ia["type"] == ib["type"] == "image" and ia["image"] == ib["image"], "image from a phone reaches every phone, sender included")
        await asyncio.sleep(.3)
        name = ia["image"]
        check(("image", os.path.join(database.IMAGE_DIR, name)) in events["remembered"], "and is put on the PC clipboard")
        check(any(c[1] == "image" and c[3].endswith(name) for c in database.get_clips()), "and saved in history")
        check(get(f"/img/{name}?t={server.token}")[0] == 200, "image served with the token")
        st, body, hd = get(f"/img/{name}?t={server.token}")
        check(hd.get("Content-Type") == "image/png", "as image/png")
        check(get(f"/img/{name}")[0] == 403 and get(f"/img/{name}?t=wrong")[0] == 403, "image without the token: 403")
        for bad in ("../history.db", "..%2Fhistory.db", "x.png", name.upper(), name + ".png", "%2e%2e%2fsync_token"):
            check(get(f"/img/{bad}?t={server.token}")[0] == 404, f"bad image name {bad!r}: 404")
        await a.send(b"not an image")
        try:
            await asyncio.wait_for(b.recv(), .8)
            check(False, "junk bytes are ignored")
        except asyncio.TimeoutError:
            check(True, "junk bytes are ignored")
        server.broadcast_from_pc("image", os.path.join(database.IMAGE_DIR, name))
        pa = json.loads(await asyncio.wait_for(a.recv(), 5))
        check(pa == {"action": "clip", "type": "image", "image": name}, "PC image copies reach the phone")
        try:
            await a.send(json.dumps({"action": "clip", "content": "y" * (33 << 20)}))
            await asyncio.wait_for(a.recv(), 3)
            check(False, "oversized message closes the connection")
        except websockets.exceptions.ConnectionClosed:
            check(True, "oversized message closes the connection")
    await asyncio.sleep(.3)
    check(events["counts"][-1] == 0, "listeners told when phones leave")

asyncio.run(ws_tests())
blocker.close()
print("ALL PASS" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
