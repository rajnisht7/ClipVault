import asyncio
import hmac
import json
import os
import re
import secrets
import threading
from http import HTTPStatus
from urllib.parse import parse_qs, urlsplit

from gi.repository import GLib
from websockets.asyncio.server import serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Response

from clipvault.clipboard import save_image
from clipvault.database import IMAGE_DIR, add_clip, get_clips, get_storage_dir
from clipvault.network import lan_addresses
from clipvault.phone_ui import PHONE_HTML

PORTS = range(8765, 8781)
MAX_MESSAGE = 32 << 20
IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.png")


def load_token():
    path = os.path.join(get_storage_dir(), "sync_token")
    try:
        with open(path) as f:
            token = f.read().strip()
        if len(token) >= 32:
            return token
    except FileNotFoundError:
        pass
    os.makedirs(get_storage_dir(), exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)
    return token


class SyncServer:
    def __init__(self, on_new_clip):
        self.on_new_clip = on_new_clip
        self.token = load_token()
        self.port = None
        self.error = None
        self.clients = set()
        self.loop = None
        self._ready = threading.Event()
        self._listeners = []
        self._monitor = None

    def set_clipboard_monitor(self, monitor):
        self._monitor = monitor

    def add_listener(self, callback):
        self._listeners.append(callback)

    def remove_listener(self, callback):
        if callback in self._listeners:
            self._listeners.remove(callback)

    def get_connected_count(self):
        return len(self.clients)

    def phone_urls(self):
        if self.port is None:
            return []
        return [f"http://{ip}:{self.port}/?t={self.token}" for ip in lan_addresses()]

    def start(self):
        if self.loop is None:
            threading.Thread(target=self._run, daemon=True).start()
            self._ready.wait(5)
        return self.port

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve())

    async def _serve(self):
        for port in PORTS:
            try:
                server = await serve(
                    self._handler, "0.0.0.0", port,
                    process_request=self._process_request,
                    max_size=MAX_MESSAGE,
                )
            except OSError as e:
                self.error = e
                continue
            self.port = port
            self.error = None
            self._ready.set()
            await server.serve_forever()
            return
        self._ready.set()

    def _authorized(self, path):
        given = parse_qs(urlsplit(path).query).get("t", [""])[0]
        return hmac.compare_digest(given.encode(), self.token.encode())

    def _process_request(self, connection, request):
        route = urlsplit(request.path).path
        if not self._authorized(request.path):
            return connection.respond(HTTPStatus.FORBIDDEN, "Scan the QR code in ClipVault to connect.\n")
        if route == "/ws":
            return None
        if route.startswith("/img/"):
            return self._image_response(connection, route[len("/img/"):])
        if route == "/":
            body = PHONE_HTML.encode()
            headers = Headers([
                ("Content-Type", "text/html; charset=utf-8"),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-store"),
                ("Referrer-Policy", "no-referrer"),
                ("X-Content-Type-Options", "nosniff"),
            ])
            return Response(HTTPStatus.OK, "OK", headers, body)
        return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")

    @staticmethod
    def _image_response(connection, name):
        path = os.path.join(IMAGE_DIR, name)
        if not IMAGE_NAME.fullmatch(name) or not os.path.isfile(path):
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        with open(path, "rb") as f:
            body = f.read()
        headers = Headers([
            ("Content-Type", "image/png"),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "private, max-age=86400"),
            ("X-Content-Type-Options", "nosniff"),
        ])
        return Response(HTTPStatus.OK, "OK", headers, body)

    async def _handler(self, websocket):
        self.clients.add(websocket)
        self._notify()
        try:
            await websocket.send(json.dumps({"action": "history", "clips": self._history()}))
            async for message in websocket:
                if isinstance(message, bytes):
                    path = await asyncio.to_thread(save_image, message)
                    if path:
                        GLib.idle_add(self._accept_image, path)
                        await self._broadcast(self._image_message(path))
                    continue
                content = self._parse(message)
                if content is None:
                    continue
                GLib.idle_add(self._accept, content)
                await self._broadcast(self._clip_message(content), exclude=websocket)
        except ConnectionClosed:
            pass
        finally:
            self.clients.discard(websocket)
            self._notify()

    @staticmethod
    def _parse(message):
        try:
            data = json.loads(message)
        except (TypeError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("action") != "clip":
            return None
        content = data.get("content")
        if not isinstance(content, str) or not content.strip():
            return None
        return content

    @staticmethod
    def _history():
        items = []
        for c in get_clips(limit=30):
            if c[1] == "text" and c[2]:
                items.append({"type": "text", "content": c[2], "preview": c[4], "timestamp": c[5]})
            elif c[1] == "image" and c[3] and os.path.isfile(c[3]):
                items.append({"type": "image", "image": os.path.basename(c[3]), "timestamp": c[5]})
        return items

    @staticmethod
    def _clip_message(content):
        return json.dumps({"action": "clip", "type": "text", "content": content, "preview": content[:80]})

    @staticmethod
    def _image_message(path):
        return json.dumps({"action": "clip", "type": "image", "image": os.path.basename(path)})

    def _accept(self, content):
        add_clip("text", content=content, preview=content[:80])
        if self._monitor:
            self._monitor.set_text(content)
        self.on_new_clip()
        return False

    def _accept_image(self, path):
        add_clip("image", image_path=path, preview="Image")
        if self._monitor:
            self._monitor.set_image(path)
        self.on_new_clip()
        return False

    def _notify(self):
        count = len(self.clients)
        for callback in list(self._listeners):
            GLib.idle_add(callback, count)

    async def _broadcast(self, message, exclude=None):
        for client in list(self.clients):
            if client is exclude:
                continue
            try:
                await client.send(message)
            except Exception:
                self.clients.discard(client)

    def broadcast_from_pc(self, kind, value):
        if self.loop and self.clients:
            message = self._clip_message(value) if kind == "text" else self._image_message(value)
            asyncio.run_coroutine_threadsafe(self._broadcast(message), self.loop)
