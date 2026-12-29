"""Load client.py, engine.py and const.py without Home Assistant, and fake ElevenLabs."""

from __future__ import annotations

import base64
import importlib
import json
from pathlib import Path
import sys
import types

from aiohttp import WSMsgType, web
import pytest

PKG_DIR = Path(__file__).parent.parent / "custom_components" / "scribe_stt"
pkg = types.ModuleType("scribe_core")
pkg.__path__ = [str(PKG_DIR)]  # a package without the HA-only __init__.py
sys.modules["scribe_core"] = pkg
client = importlib.import_module("scribe_core.client")
engine = importlib.import_module("scribe_core.engine")
const = importlib.import_module("scribe_core.const")


class FakeScribe:
    """What the fake server does and what it saw."""

    def __init__(self) -> None:
        self.ws_behavior = "ok"  # ok, error, silent, reject, empty
        self.batch_status = 200
        self.batch_text = "turn on the office lamp"
        self.live_text = "turn on the office lamp"
        self.ws_queries: list[dict[str, list[str]]] = []
        self.ws_audio = bytearray()
        self.ws_messages: list[dict] = []
        self.batch_fields: list[dict[str, list[str]]] = []
        self.batch_audio = b""

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/v1/models", self.models)
        app.router.add_post("/v1/speech-to-text", self.batch)
        app.router.add_get("/ws", self.ws)
        return app

    async def models(self, request: web.Request) -> web.Response:
        if request.headers.get("xi-api-key") != "good":
            return web.json_response({"detail": "invalid"}, status=401)
        return web.json_response([])

    async def batch(self, request: web.Request) -> web.Response:
        fields: dict[str, list[str]] = {}
        reader = await request.multipart()
        async for part in reader:
            if part.name == "file":
                self.batch_audio = await part.read()
            else:
                fields.setdefault(part.name, []).append(await part.text())
        self.batch_fields.append(fields)
        if self.batch_status != 200:
            return web.json_response({"detail": "nope"}, status=self.batch_status)
        return web.json_response({"text": self.batch_text})

    async def ws(self, request: web.Request) -> web.WebSocketResponse:
        if self.ws_behavior == "reject":
            raise web.HTTPForbidden()
        self.ws_queries.append({k: request.query.getall(k) for k in request.query})
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_str(json.dumps({"message_type": "session_started"}))
        if self.ws_behavior == "error":
            await ws.send_str(json.dumps({"message_type": "quota_exceeded", "error": "out"}))
            await ws.close()
            return ws
        async for msg in ws:
            if msg.type is not WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            self.ws_messages.append(data)
            self.ws_audio.extend(base64.b64decode(data["audio_base_64"]))
            await ws.send_str(
                json.dumps({"message_type": "partial_transcript", "text": "turn on"})
            )
            if data.get("commit") and self.ws_behavior != "silent":
                text = "" if self.ws_behavior == "empty" else self.live_text
                await ws.send_str(
                    json.dumps({"message_type": "committed_transcript", "text": text})
                )
        return ws


@pytest.fixture
def fake() -> FakeScribe:
    return FakeScribe()


@pytest.fixture
async def server(aiohttp_server, fake):
    return await aiohttp_server(fake.app())


@pytest.fixture
async def scribe(server, aiohttp_client_session):
    base = str(server.make_url("")).rstrip("/")
    ws = str(server.make_url("/ws")).replace("http", "ws", 1)
    return client.ScribeClient(aiohttp_client_session, "good", api_base=base, ws_url=ws)


@pytest.fixture
async def aiohttp_client_session():
    import aiohttp

    async with aiohttp.ClientSession() as session:
        yield session
