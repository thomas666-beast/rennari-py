import asyncio

import pytest
from websockets.asyncio.server import serve as ws_serve

from rennari.client import Client
from rennari.server import Server


async def start_server(setup=None, *, mock=True, recovery=False):
    srv = Server(mock=mock, recovery=recovery)
    if setup:
        setup(srv)

    async def handler(ws):
        await srv.handle(ws)

    server = await ws_serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return srv, server, port


@pytest.mark.asyncio
async def test_echo():
    def setup(srv):
        srv.on("echo", lambda ctx, p: (ctx.send_to_self("echo_back", p), None)[1])

    srv, server, port = await start_server(setup)
    c = Client(f"ws://127.0.0.1:{port}/")
    got = asyncio.get_event_loop().create_future()
    c.on("echo_back", lambda p: got.done() or got.set_result(p))
    await c.connect()
    try:
        await c.emit("echo", {"text": "hi"})
        payload = await asyncio.wait_for(got, timeout=1.0)
        assert payload == {"text": "hi"}
    finally:
        await c.disconnect()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_ack():
    def setup(srv):
        srv.on("ping", lambda ctx, p: None)

    srv, server, port = await start_server(setup)
    c = Client(f"ws://127.0.0.1:{port}/", ack_timeout=1.0, retries=1)
    await c.connect()
    try:
        ack = await c.emit_with_ack("ping", {"n": 1})
        assert ack is not None
        assert ack["id"] == 1
    finally:
        await c.disconnect()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_namespace():
    def setup(srv):
        srv.namespace("/chat").on(
            "hello",
            lambda ctx, p: (
                ctx.send_to_self(
                    "hello_back", {"from": ctx.namespace, "got": p}
                ),
                None,
            )[1],
        )

    srv, server, port = await start_server(setup)
    c = Client(f"ws://127.0.0.1:{port}/")
    chat = c.of("/chat")
    got = asyncio.get_event_loop().create_future()
    chat.on("hello_back", lambda p: got.done() or got.set_result(p))
    await c.connect()
    try:
        await asyncio.sleep(0.1)
        await chat.emit("hello", {"n": 1})
        payload = await asyncio.wait_for(got, timeout=1.0)
        assert payload["from"] == "/chat"
    finally:
        await c.disconnect()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_session_id():
    srv, server, port = await start_server(recovery=True)
    c = Client(f"ws://127.0.0.1:{port}/")
    await c.connect()
    try:
        await asyncio.sleep(0.1)
        assert c.session_id is not None
        assert len(c.session_id) == 32
    finally:
        await c.disconnect()
        server.close()
        await server.wait_closed()
