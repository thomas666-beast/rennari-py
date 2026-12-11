"""End-to-end tests over real local WebSockets."""

import asyncio
import contextlib
import json

import pytest
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import InvalidStatus

from rennari import APP_TOKEN_HEADER, Client, Server, decode, encode

TOKEN = "test-only-application-token-1234567890"
OTHER_TOKEN = "another-application-token-1234567890ab"
ORIGINS = ["https://ok.example"]


def make_server(**kwargs):
    kwargs.setdefault("app_token", TOKEN)
    kwargs.setdefault("allowed_origins", ORIGINS)
    return Server(**kwargs)


def make_client(url, **kwargs):
    kwargs.setdefault("app_token", TOKEN)
    kwargs.setdefault("ack_timeout", 2.0)
    kwargs.setdefault("retries", 0)
    return Client(url, **kwargs)


@contextlib.asynccontextmanager
async def running(server):
    async with server.serve("127.0.0.1", 0) as ws_server:
        port = ws_server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}"


async def wait_for(condition, timeout=3.0):
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


def token_headers(token=TOKEN):
    return {APP_TOKEN_HEADER: token}


# -- events, replies, acknowledgements --------------------------------------


@pytest.mark.parametrize("serializer", [None, "json"])
async def test_reply_and_ack(serializer):
    server = make_server(serializer=serializer)
    server.on("ping", lambda ctx, payload: {"pong": payload})

    async with running(server) as url:
        client = make_client(url, serializer=serializer)
        replies = []
        client.on("reply", replies.append)
        await client.connect()

        ack = await client.emit_with_ack("ping", {"n": 1})
        assert ack == {"id": 1}
        assert await wait_for(lambda: replies == [{"pong": {"n": 1}}])
        await client.disconnect()


async def test_async_handler_and_hooks():
    events = []
    server = make_server()

    async def lookup(ctx, payload):
        await asyncio.sleep(0)
        return {"found": payload}

    server.on("lookup", lookup)
    server.on_connect(lambda ctx, identity: events.append("connect"))
    server.on_disconnect(lambda ctx, identity: events.append("disconnect"))

    async with running(server) as url:
        client = make_client(url)
        replies = []
        client.on("reply", replies.append)
        await client.connect()
        await client.emit_with_ack("lookup", 5)
        assert replies == [{"found": 5}]
        await client.disconnect()
        assert await wait_for(lambda: events == ["connect", "disconnect"])


async def test_ack_timeout():
    server = make_server()

    async def slow(ctx, payload):
        await asyncio.sleep(2)

    server.on("slow", slow)

    async with running(server) as url:
        client = make_client(url, ack_timeout=0.1, retries=1)
        await client.connect()
        with pytest.raises(TimeoutError):
            await client.emit_with_ack("slow", None)
        await client.disconnect()


async def test_ack_fails_when_the_connection_closes():
    server = make_server()

    async def bye(ctx, payload):
        ctx.close(1000)
        await asyncio.sleep(0.5)   # the ack would only be sent after the close

    server.on("bye", bye)

    async with running(server) as url:
        client = make_client(url)
        await client.connect()
        with pytest.raises(ConnectionError):
            await client.emit_with_ack("bye", None)
        await client.disconnect()


# -- authentication ---------------------------------------------------------


async def test_wrong_app_token_closes_4001():
    async with running(make_server()) as url:
        client = make_client(url, app_token=OTHER_TOKEN)
        await client.connect()
        assert await asyncio.wait_for(client.wait_closed(), 3) == 4001


async def test_missing_token_times_out_with_4001():
    async with running(make_server(auth_timeout=0.2)) as url:
        client = make_client(url, app_token=None)
        await client.connect()
        assert await asyncio.wait_for(client.wait_closed(), 3) == 4001


async def test_first_frame_login_for_browsers():
    server = make_server(
        serializer="json",
        auth_cb=lambda info: {"id": info.token, "extra": info.auth.get("extra")},
    )
    server.on("who", lambda ctx, payload: ctx.identity())

    async with running(server) as url:
        async with ws_connect(url, origin="https://ok.example") as ws:
            await ws.send(json.dumps(
                {"e": "auth", "d": {"app_token": TOKEN, "token": "u1", "extra": 3}}
            ))
            await ws.send(json.dumps({"e": "who", "d": None}))
            raw = await asyncio.wait_for(ws.recv(), 3)
            if isinstance(raw, str):
                raw = raw.encode()
            frame = json.loads(raw)
            assert frame["e"] == "reply"
            assert frame["d"] == {"id": "u1", "extra": 3}


async def test_first_frame_with_wrong_token_closes_4001():
    async with running(make_server(serializer="json")) as url:
        async with ws_connect(url) as ws:
            await ws.send(json.dumps({"e": "auth", "d": {"app_token": OTHER_TOKEN}}))
            await asyncio.wait_for(ws.wait_closed(), 3)
            assert ws.close_code == 4001


async def test_first_frame_must_be_auth():
    async with running(make_server(serializer="json")) as url:
        async with ws_connect(url) as ws:
            await ws.send(json.dumps({"e": "ping", "d": None}))
            await asyncio.wait_for(ws.wait_closed(), 3)
            assert ws.close_code == 4001


@pytest.mark.parametrize("is_async", [False, True])
async def test_auth_callback_can_reject(is_async):
    if is_async:
        async def reject(info):
            return None
    else:
        def reject(info):
            return None

    async with running(make_server(auth_cb=reject)) as url:
        client = make_client(url)
        await client.connect()
        assert await asyncio.wait_for(client.wait_closed(), 3) == 4001


async def test_auth_callback_that_raises_rejects():
    def broken(info):
        raise RuntimeError("boom")

    async with running(make_server(auth_cb=broken)) as url:
        client = make_client(url)
        await client.connect()
        assert await asyncio.wait_for(client.wait_closed(), 3) == 4001


async def test_bearer_token_reaches_the_callback():
    seen = []

    def auth(info):
        seen.append(info.token)
        return {"id": info.token}

    async with running(make_server(auth_cb=auth)) as url:
        client = make_client(url, token="alice")
        await client.connect()
        assert await wait_for(lambda: seen == ["alice"])
        await client.disconnect()


async def test_disallowed_origin_gets_http_403():
    async with running(make_server()) as url:
        with pytest.raises(InvalidStatus) as caught:
            async with ws_connect(url, origin="https://evil.example"):
                pass
        assert caught.value.response.status_code == 403

        client = make_client(url, extra_headers={"Origin": "https://evil.example"})
        with pytest.raises(ConnectionError, match="403"):
            await client.connect()


async def test_mock_mode_skips_login_and_ignores_unknown_events():
    server = Server(mock=True)
    server.on("ping", lambda ctx, payload: {"pong": 1})

    async with running(server) as url:
        client = Client(url, app_token=None, ack_timeout=2, retries=0)
        await client.connect()
        await client.emit("unknown", None)
        assert await client.emit_with_ack("ping", None) == {"id": 1}
        await client.disconnect()


def test_server_requires_a_valid_token():
    with pytest.raises(ValueError):
        Server()
    with pytest.raises(ValueError):
        Server(app_token="short")
    with pytest.raises(ValueError):
        Server(app_token=TOKEN, serializer="xml")


# -- protocol errors --------------------------------------------------------


@pytest.mark.parametrize(
    "payload, code",
    [
        (b"\xff\xff\xff", 4002),
        (encode("nope", 1), 4003),
        (encode("boom", 1), 4004),
        (encode("x", 1, namespace="/zzz"), 4005),
        (encode("rennari_resume", {"session_id": "x"}), 4006),
    ],
)
async def test_error_close_codes(payload, code):
    server = make_server()
    server.on("boom", lambda ctx, p: 1 / 0)

    async with running(server) as url:
        async with ws_connect(url, additional_headers=token_headers()) as ws:
            await ws.send(payload)
            await asyncio.wait_for(ws.wait_closed(), 3)
            assert ws.close_code == code


async def test_oversized_message_closes_the_connection():
    server = make_server(max_bytes=200)
    server.on("big", lambda ctx, p: None)

    async with running(server) as url:
        client = make_client(url)
        await client.connect()
        await client.emit("big", "x" * 2000)
        assert await asyncio.wait_for(client.wait_closed(), 3) == 1009


async def test_server_close_sends_1001():
    server = make_server()
    async with running(server) as url:
        client = make_client(url)
        await client.connect()
        await wait_for(lambda: len(server._connections) == 1)
        await server.close()
        assert await asyncio.wait_for(client.wait_closed(), 3) == 1001


# -- namespaces and rooms ---------------------------------------------------


async def test_namespaces_and_rooms():
    server = make_server()

    def join(ctx, payload):
        ctx.join(payload["room"])
        ctx.broadcast_to_room(payload["room"], "joined", {"who": ctx.conn_id})
        return {"rooms": ctx.rooms(), "members": ctx.members_of(payload["room"])}

    server.namespace("/chat").on("join", join)

    async with running(server) as url:
        a, b = make_client(url), make_client(url)
        joined_a, joined_b, replies = [], [], []
        a.of("/chat").on("joined", joined_a.append)
        a.of("/chat").on("reply", replies.append)
        b.of("/chat").on("joined", joined_b.append)

        await a.connect()
        await b.connect()
        await a.of("/chat").emit_with_ack("join", {"room": "lobby"})
        await b.of("/chat").emit_with_ack("join", {"room": "lobby"})

        assert await wait_for(lambda: len(joined_a) == 2 and len(joined_b) == 1)
        assert replies[0]["rooms"] == ["lobby"]
        await a.disconnect()
        await b.disconnect()


async def test_events_in_an_unjoined_namespace_close_4005():
    server = make_server()
    server.namespace("/chat").on("hello", lambda ctx, p: None)

    async with running(server) as url:
        async with ws_connect(url, additional_headers=token_headers()) as ws:
            await ws.send(encode("hello", 1, namespace="/chat"))
            await asyncio.wait_for(ws.wait_closed(), 3)
            assert ws.close_code == 4005


# -- recovery ---------------------------------------------------------------


async def test_recovery_replays_frames_missed_while_offline():
    server = make_server(recovery=True, recovery_window=30)
    server.on("shout", lambda ctx, payload: ctx.broadcast("shouted", payload))

    async with running(server) as url:
        a = make_client(url)
        got = []
        a.on("shouted", got.append)
        await a.connect()
        assert await wait_for(lambda: a.session_id is not None)
        sid = a.session_id
        assert a.last_offset == 1                      # the session frame has an offset

        await a.disconnect()
        assert await wait_for(lambda: sid in server._sessions and server._sessions[sid].offline)

        b = make_client(url)
        await b.connect()
        await b.emit("shout", {"n": 1})
        assert await wait_for(lambda: len(server._sessions[sid].buffered) == 1)

        await a.connect()                              # resumes automatically
        assert await wait_for(lambda: got == [{"n": 1}])
        assert await wait_for(lambda: a.session_id == sid)
        assert not server._sessions[sid].offline

        await a.disconnect()
        await b.disconnect()


async def test_resume_needs_the_same_identity():
    server = make_server(recovery=True, auth_cb=lambda info: {"id": info.token})

    async with running(server) as url:
        alice = make_client(url, token="alice")
        await alice.connect()
        assert await wait_for(lambda: alice.session_id is not None)
        sid = alice.session_id
        await alice.disconnect()
        assert await wait_for(lambda: sid in server._sessions and server._sessions[sid].offline)

        mallory = make_client(url, token="mallory")
        mallory.session_id = sid
        mallory.last_offset = 0
        await mallory.connect()
        assert await wait_for(lambda: mallory.session_id is None)   # resume_failed
        assert server._sessions[sid].offline                         # alice's session untouched
        await mallory.disconnect()


async def test_buffer_overflow_discards_the_session():
    server = make_server(recovery=True, recovery_buffer_limit=2)
    server.on("shout", lambda ctx, payload: ctx.broadcast("shouted", payload))

    async with running(server) as url:
        a = make_client(url)
        await a.connect()
        assert await wait_for(lambda: a.session_id is not None)
        sid = a.session_id
        await a.disconnect()
        assert await wait_for(lambda: sid in server._sessions and server._sessions[sid].offline)

        b = make_client(url)
        await b.connect()
        for i in range(3):
            await b.emit("shout", i)
        assert await wait_for(lambda: sid not in server._sessions)
        await b.disconnect()
