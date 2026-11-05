import asyncio

import pytest
from websockets.asyncio.client import connect as ws_connect
from websockets.asyncio.server import serve as ws_serve

from rennari.protocol import decode, encode
from rennari.server import Server


async def start_server(setup=None, *, mock=True, recovery=False):
    srv = Server(mock=mock, recovery=recovery)
    if setup:
        setup(srv)

    started = asyncio.get_event_loop().create_future()

    async def handler(ws):
        await srv.handle(ws)

    server = await ws_serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return srv, server, port


async def read_until(ws, pred, timeout=1.0):
    end = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < end:
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=0.1)
        except asyncio.TimeoutError:
            continue
        frame = decode(raw if isinstance(raw, bytes) else raw.encode())
        if pred(frame):
            return frame
    return None


@pytest.mark.asyncio
async def test_echo():
    def setup(srv):
        srv.on("echo", lambda ctx, p: (ctx.send_to_self("echo_back", p), None)[1])

    srv, server, port = await start_server(setup)
    async with ws_connect(f"ws://127.0.0.1:{port}/") as ws:
        await ws.send(encode("echo", {"text": "hi"}))
        f = await read_until(ws, lambda f: f.event == "echo_back")
        assert f is not None
        assert f.data == {"text": "hi"}
    server.close()
    await server.wait_closed()


@pytest.mark.asyncio
async def test_namespace():
    def setup(srv):
        srv.namespace("/chat").on(
            "hello",
            lambda ctx, p: (ctx.send_to_self("hello_back", {"from": ctx.namespace, "got": p}), None)[1],
        )

    srv, server, port = await start_server(setup)
    async with ws_connect(f"ws://127.0.0.1:{port}/") as ws:
        await ws.send(encode("rennari_nsp", {"name": "/chat"}))
        f = await read_until(ws, lambda f: f.event == "rennari_nsp_ok")
        assert f is not None
        await ws.send(encode("hello", {"n": 1}, namespace="/chat"))
        f = await read_until(ws, lambda f: f.event == "hello_back")
        assert f is not None
        assert f.data == {"from": "/chat", "got": {"n": 1}}
        assert f.namespace == "/chat"
    server.close()
    await server.wait_closed()


@pytest.mark.asyncio
async def test_ack():
    def setup(srv):
        srv.on("ping", lambda ctx, p: None)

    srv, server, port = await start_server(setup)
    async with ws_connect(f"ws://127.0.0.1:{port}/") as ws:
        await ws.send(encode("ping", None, id=7))
        f = await read_until(ws, lambda f: f.event == "rennari_ack")
        assert f is not None
        assert f.data == {"id": 7}
    server.close()
    await server.wait_closed()


@pytest.mark.asyncio
async def test_recovery():
    srv, server, port = await start_server(recovery=True)
    ws = await ws_connect(f"ws://127.0.0.1:{port}/")
    sess = await read_until(ws, lambda f: f.event == "rennari_session")
    assert sess is not None
    sid = sess.data["id"]
    off = sess.offset
    await ws.close()
    await asyncio.sleep(0.05)

    async with ws_connect(f"ws://127.0.0.1:{port}/") as ws2:
        await ws2.send(
            encode("rennari_resume", {"session_id": sid, "offset": off})
        )
        f = await read_until(ws2, lambda f: f.event == "rennari_resumed")
        assert f is not None
        assert f.data["session_id"] == sid

    server.close()
    await server.wait_closed()
