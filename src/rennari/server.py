"""Rennari server: events, namespaces, rooms, acknowledgements and recovery."""

import asyncio
import inspect
import logging
import secrets
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Union

from websockets.exceptions import ConnectionClosed

from .auth import APP_TOKEN_HEADER, parse_bearer, tokens_match, valid_token_format
from .protocol import (
    DEFAULT_MAX_BYTES,
    ProtocolError,
    decode,
    encode,
    to_int,
)

DEFAULT_RECOVERY_WINDOW = 120.0
DEFAULT_RECOVERY_BUFFER_LIMIT = 1000
DEFAULT_AUTH_TIMEOUT = 5.0
DEFAULT_OUTBOX_SIZE = 256

# Close codes.
CLOSE_GOING_AWAY = 1001
CLOSE_SLOW_CONSUMER = 1013
CLOSE_AUTH_FAILED = 4001
CLOSE_BAD_FRAME = 4002
CLOSE_UNKNOWN_EVENT = 4003
CLOSE_HANDLER_ERROR = 4004
CLOSE_UNKNOWN_NAMESPACE = 4005
CLOSE_RECOVERY_DISABLED = 4006

Handler = Callable[["Context", Any], Any]

log = logging.getLogger("rennari")


@dataclass
class AuthInfo:
    """Passed to the optional user-level auth callback.

    The callback runs after the app token was accepted.
    """

    #: The handshake request (path and headers).
    request: Any
    #: The WebSocket connection.
    connection: Any
    #: The user's bearer token: "Authorization: Bearer <token>", or the
    #: "token" field of the first auth frame.
    token: Optional[str] = None
    #: The other fields of the first auth frame (empty for header logins).
    #: app_token is removed.
    auth: Dict[str, Any] = field(default_factory=dict)


AuthCb = Callable[[AuthInfo], Union[Any, Awaitable[Any]]]


@dataclass
class _Connection:
    id: int
    ws: Any
    identity: Any
    session_id: str
    queue: "asyncio.Queue[bytes]"
    namespaces: Set[str] = field(default_factory=lambda: {"/"})
    offset: int = 0
    offline: bool = False


@dataclass
class _Session:
    identity: Any
    conn_id: int
    offset: int = 0
    buffered: List[tuple] = field(default_factory=list)
    offline: bool = False
    gen: int = 0
    timer: Optional["asyncio.Task[None]"] = None


class Context:
    """The connection and namespace that triggered an event."""

    def __init__(self, server: "Server", conn_id: int, namespace: str):
        self._server = server
        self.conn_id = conn_id
        self.namespace = namespace

    def identity(self) -> Any:
        conn = self._server._connections.get(self.conn_id)
        return conn.identity if conn is not None else None

    def close(self, code: int = 1000) -> None:
        conn = self._server._connections.get(self.conn_id)
        if conn is not None:
            self._server._spawn(self._server._close_with(conn, code, "closed"))

    def join(self, room: str) -> "Context":
        self._server._namespace(self.namespace)._join(self.conn_id, room)
        return self

    def leave(self, room: str) -> "Context":
        self._server._namespace(self.namespace)._leave(self.conn_id, room)
        return self

    def members_of(self, room: str) -> List[int]:
        return self._server._namespace(self.namespace)._members_of(room)

    def rooms(self) -> List[str]:
        return self._server._namespace(self.namespace)._rooms_of(self.conn_id)

    def send_to_self(self, event: str, payload: Any) -> bool:
        return self._server._send_to_connection(
            self.conn_id, event, payload, self.namespace
        )

    def send_to(self, to_id: int, event: str, payload: Any) -> bool:
        return self._server._send_to_connection(
            to_id, event, payload, self.namespace
        )

    def broadcast(self, event: str, payload: Any) -> int:
        n = 0
        for cid in self._server._namespace(self.namespace)._all_connections():
            if self._server._send_to_connection(cid, event, payload, self.namespace):
                n += 1
        return n

    def broadcast_to_room(self, room: str, event: str, payload: Any) -> int:
        n = 0
        for cid in self._server._namespace(self.namespace)._members_of(room):
            if self._server._send_to_connection(cid, event, payload, self.namespace):
                n += 1
        return n


class _Namespace:
    def __init__(self, name: str):
        self.name = name
        self.handlers: Dict[str, Handler] = {}
        self.rooms: Dict[str, Set[int]] = {}
        self.connections: Set[int] = set()

    def on(self, event: str, handler: Handler) -> "_Namespace":
        self.handlers[event] = handler
        return self

    def _handler_for(self, event: str) -> Optional[Handler]:
        return self.handlers.get(event)

    def _attach(self, conn_id: int) -> None:
        self.connections.add(conn_id)

    def _detach(self, conn_id: int) -> None:
        self.connections.discard(conn_id)
        for room in list(self.rooms.keys()):
            members = self.rooms[room]
            members.discard(conn_id)
            if not members:
                del self.rooms[room]

    def _rebind(self, old_id: int, new_id: int) -> None:
        """Move a resumed session's membership and rooms to a new connection id."""
        if old_id in self.connections:
            self.connections.discard(old_id)
            self.connections.add(new_id)
        for members in self.rooms.values():
            if old_id in members:
                members.discard(old_id)
                members.add(new_id)

    def _join(self, conn_id: int, room: str) -> None:
        if conn_id not in self.connections:
            return
        self.rooms.setdefault(room, set()).add(conn_id)

    def _leave(self, conn_id: int, room: str) -> None:
        members = self.rooms.get(room)
        if members is None:
            return
        members.discard(conn_id)
        if not members:
            del self.rooms[room]

    def _members_of(self, room: str) -> List[int]:
        return sorted(self.rooms.get(room, set()))

    def _rooms_of(self, conn_id: int) -> List[str]:
        return sorted(r for r, m in self.rooms.items() if conn_id in m)

    def _all_connections(self) -> List[int]:
        return list(self.connections)


class Server:
    """A Rennari server.

    Use ``async with server.serve(host, port): ...`` or pass ``server.handle``
    to ``websockets.asyncio.server.serve`` yourself.
    """

    def __init__(
        self,
        *,
        app_token: Optional[str] = None,
        allowed_origins: Optional[List[str]] = None,
        auth_timeout: float = DEFAULT_AUTH_TIMEOUT,
        auth_cb: Optional[AuthCb] = None,
        serializer: Optional[str] = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        recovery: bool = False,
        recovery_window: float = DEFAULT_RECOVERY_WINDOW,
        recovery_buffer_limit: int = DEFAULT_RECOVERY_BUFFER_LIMIT,
        mock: bool = False,
    ):
        if not mock and not valid_token_format(app_token):
            raise ValueError(
                "app_token is required: 32-256 characters from A-Za-z0-9._~- "
                "(or set mock=True for development)"
            )
        if serializer not in (None, "msgpack", "json"):
            raise ValueError(f"unsupported serializer {serializer!r}")

        self.app_token = app_token
        self.allowed_origins = list(allowed_origins or [])
        self.auth_timeout = auth_timeout
        self.auth_cb = auth_cb
        self.serializer = serializer
        self.max_bytes = max_bytes
        self.recovery = recovery
        self.recovery_window = recovery_window
        self.recovery_buffer_limit = recovery_buffer_limit
        self.mock = mock

        if not self.allowed_origins and not mock:
            log.warning(
                "allowed_origins is not set: the browser Origin header is not checked"
            )

        self._namespaces: Dict[str, _Namespace] = {"/": _Namespace("/")}
        self._connections: Dict[int, _Connection] = {}
        self._sessions: Dict[str, _Session] = {}
        self._next_id = 0
        self._tasks: Set["asyncio.Task[Any]"] = set()

        self._on_connect: Optional[Callable[[Context, Any], Any]] = None
        self._on_disconnect: Optional[Callable[[Context, Any], Any]] = None
        self._on_error: Optional[Callable[[Context, str, str], Any]] = None

    # -- registration ------------------------------------------------------

    def on(self, event: str, handler: Handler) -> "Server":
        self._namespace("/").on(event, handler)
        return self

    def namespace(self, name: str) -> _Namespace:
        return self._namespace(name)

    def on_connect(self, cb: Callable[[Context, Any], Any]) -> "Server":
        self._on_connect = cb
        return self

    def on_disconnect(self, cb: Callable[[Context, Any], Any]) -> "Server":
        self._on_disconnect = cb
        return self

    def on_error(self, cb: Callable[[Context, str, str], Any]) -> "Server":
        self._on_error = cb
        return self

    def _namespace(self, name: str) -> _Namespace:
        ns = self._namespaces.get(name)
        if ns is None:
            ns = _Namespace(name)
            self._namespaces[name] = ns
        return ns

    # -- serving -----------------------------------------------------------

    def process_request(self, connection: Any, request: Any) -> Any:
        """Refuse a disallowed browser Origin with HTTP 403 before the upgrade."""
        origin = request.headers.get("Origin")
        if self.allowed_origins and origin is not None and origin not in self.allowed_origins:
            return connection.respond(HTTPStatus.FORBIDDEN, "origin not allowed\n")
        return None

    def serve(self, host: Optional[str] = None, port: Optional[int] = None, **kwargs: Any) -> Any:
        """Return a websockets server for ``async with``.

        It applies max_bytes as the message size limit and the Origin check.
        """
        from websockets.asyncio.server import serve as ws_serve

        kwargs.setdefault("max_size", self.max_bytes)
        kwargs.setdefault("process_request", self.process_request)
        return ws_serve(self.handle, host, port, **kwargs)

    async def close(self) -> None:
        """Close every connection with code 1001 and discard all sessions."""
        for sess in self._sessions.values():
            if sess.timer is not None:
                sess.timer.cancel()
        conns = list(self._connections.values())
        self._connections.clear()
        self._sessions.clear()
        for conn in conns:
            try:
                await conn.ws.close(CLOSE_GOING_AWAY, "going away")
            except Exception:
                pass

    # -- helpers -----------------------------------------------------------

    def _spawn(self, coro: Awaitable[Any]) -> None:
        task = asyncio.get_running_loop().create_task(coro)  # type: ignore[arg-type]
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _fire(self, kind: str, *args: Any) -> None:
        cb = getattr(self, f"_on_{kind}", None)
        if cb is None:
            return
        try:
            result = cb(*args)
            if inspect.isawaitable(result):
                self._spawn(self._await_hook(kind, result))
        except Exception:
            log.exception("%s hook failed", kind)

    async def _await_hook(self, kind: str, awaitable: Awaitable[Any]) -> None:
        try:
            await awaitable
        except Exception:
            log.exception("%s hook failed", kind)

    def _new_session_id(self) -> str:
        return secrets.token_hex(16)

    def _encode(
        self, event: str, payload: Any, offset: Optional[int], namespace: str
    ) -> Optional[bytes]:
        try:
            return encode(
                event,
                payload,
                serializer=self.serializer,
                offset=offset,
                namespace=namespace,
            )
        except ProtocolError as e:
            log.warning("encode failed: %s", e)
            return None

    def _enqueue(self, conn: _Connection, data: bytes) -> bool:
        """Queue bytes without blocking. A full queue means a slow consumer."""
        try:
            conn.queue.put_nowait(data)
        except asyncio.QueueFull:
            self._spawn(self._close_with(conn, CLOSE_SLOW_CONSUMER, "slow consumer"))
            return False
        return True

    def _enqueue_raw(self, conn: _Connection, event: str, payload: Any) -> bool:
        data = self._encode(event, payload, None, "")
        return data is not None and self._enqueue(conn, data)

    def _buffer(self, conn: _Connection, event: str, payload: Any, namespace: str) -> bool:
        if not self.recovery:
            return False
        sess = self._sessions.get(conn.session_id)
        if sess is None:
            return False
        if len(sess.buffered) >= self.recovery_buffer_limit:
            self._drop_session(conn.session_id)
            return False
        sess.offset += 1
        data = self._encode(event, payload, sess.offset, namespace)
        if data is None:
            return False
        sess.buffered.append((sess.offset, data))
        return True

    def _send_to_connection(
        self, conn_id: int, event: str, payload: Any, namespace: str = "/"
    ) -> bool:
        conn = self._connections.get(conn_id)
        if conn is None:
            return False
        if conn.offline:
            return self._buffer(conn, event, payload, namespace)

        offset = None
        if self.recovery:
            conn.offset += 1
            offset = conn.offset
            sess = self._sessions.get(conn.session_id)
            if sess is not None:
                sess.offset = offset
        data = self._encode(event, payload, offset, namespace)
        if data is None:
            return False
        return self._enqueue(conn, data)

    def _remove_connection(self, conn: _Connection) -> None:
        for name in conn.namespaces:
            ns = self._namespaces.get(name)
            if ns is not None:
                ns._detach(conn.id)
        self._connections.pop(conn.id, None)

    def _drop_session(self, sid: str) -> None:
        sess = self._sessions.pop(sid, None)
        if sess is None:
            return
        if sess.timer is not None and sess.timer is not asyncio.current_task():
            sess.timer.cancel()
        conn = self._connections.get(sess.conn_id)
        if conn is not None:
            self._remove_connection(conn)

    async def _expire(self, sid: str, gen: int) -> None:
        await asyncio.sleep(self.recovery_window)
        sess = self._sessions.get(sid)
        if sess is not None and sess.offline and sess.gen == gen:
            self._drop_session(sid)

    async def _writer(self, conn: _Connection) -> None:
        while True:
            data = await conn.queue.get()
            try:
                await conn.ws.send(data)
            except ConnectionClosed:
                return

    async def _close_with(self, conn: _Connection, code: int, reason: str) -> None:
        try:
            await conn.ws.close(code, reason)
        except Exception:
            pass

    # -- connection lifecycle ---------------------------------------------

    async def _authenticate(self, ws: Any) -> Optional[Any]:
        """Run both login layers. Returns the identity, or None to reject."""
        if self.mock:
            return {"id": "mock", "mock": True}

        request = getattr(ws, "request", None)
        headers = request.headers if request is not None else {}
        info = AuthInfo(request=request, connection=ws)

        given = headers.get(APP_TOKEN_HEADER)
        if given is not None:
            if not tokens_match(given, self.app_token):
                return None
            info.token = parse_bearer(headers.get("Authorization"))
        else:
            # Browsers cannot set headers: the first message must be an auth frame.
            try:
                raw = await asyncio.wait_for(ws.recv(), self.auth_timeout)
            except (asyncio.TimeoutError, ConnectionClosed):
                return None
            if isinstance(raw, str):
                raw = raw.encode("utf-8")
            try:
                frame = decode(raw, serializer=self.serializer, max_bytes=self.max_bytes)
            except ProtocolError:
                return None
            if frame.event != "auth" or not isinstance(frame.data, dict):
                return None
            fields = dict(frame.data)
            given = fields.pop("app_token", None)
            if not tokens_match(given, self.app_token):
                return None
            token = fields.get("token")
            info.token = token if isinstance(token, str) else None
            info.auth = fields

        if self.auth_cb is None:
            return {}
        try:
            identity = self.auth_cb(info)
            if inspect.isawaitable(identity):
                identity = await identity
        except Exception:
            log.exception("auth callback failed")
            return None
        return identity

    async def handle(self, ws: Any) -> None:
        """The websockets connection handler."""
        request = getattr(ws, "request", None)
        origin = request.headers.get("Origin") if request is not None else None
        if self.allowed_origins and origin is not None and origin not in self.allowed_origins:
            await ws.close(1008, "origin not allowed")
            return

        identity = await self._authenticate(ws)
        if identity is None:
            await ws.close(CLOSE_AUTH_FAILED, "unauthorized")
            return

        self._next_id += 1
        conn_id = self._next_id
        session_id = self._new_session_id()
        size = DEFAULT_OUTBOX_SIZE + (self.recovery_buffer_limit if self.recovery else 0)

        conn = _Connection(
            id=conn_id,
            ws=ws,
            identity=identity,
            session_id=session_id,
            queue=asyncio.Queue(maxsize=size),
        )
        self._connections[conn_id] = conn
        self._namespace("/")._attach(conn_id)

        if self.recovery:
            self._sessions[session_id] = _Session(identity=identity, conn_id=conn_id)

        writer_task = asyncio.get_running_loop().create_task(self._writer(conn))

        if self.recovery:
            self._send_to_connection(conn_id, "rennari_session", {"id": session_id}, "/")

        log.info("connection %d opened", conn_id)
        self._fire("connect", Context(self, conn_id, "/"), identity)

        try:
            async for raw in ws:
                if not await self._on_message(conn, raw):
                    break
        except ConnectionClosed:
            pass
        finally:
            writer_task.cancel()
            self._on_close(conn)
            self._fire("disconnect", Context(self, conn_id, "/"), identity)

    async def _on_message(self, conn: _Connection, raw: Any) -> bool:
        """Handle one message. Returns False when the connection was closed."""
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        try:
            frame = decode(raw, serializer=self.serializer, max_bytes=self.max_bytes)
        except ProtocolError as e:
            return await self._fail(conn, CLOSE_BAD_FRAME, "bad_frame", str(e))

        if frame.event == "rennari_resume":
            return await self._handle_resume(conn, frame.data)
        if frame.event == "rennari_nsp":
            return await self._handle_namespace_join(conn, frame.data)

        nsp_name = frame.namespace or "/"
        if nsp_name not in conn.namespaces:
            return await self._fail(
                conn, CLOSE_UNKNOWN_NAMESPACE, "unknown_namespace", nsp_name,
                namespace=nsp_name,
            )

        handler = self._namespace(nsp_name)._handler_for(frame.event)
        if handler is None:
            if self.mock:
                return True
            return await self._fail(
                conn, CLOSE_UNKNOWN_EVENT, "unknown_event", frame.event,
                namespace=nsp_name,
            )

        ctx = Context(self, conn.id, nsp_name)
        try:
            reply = handler(ctx, frame.data)
            if inspect.isawaitable(reply):
                reply = await reply
        except Exception as e:
            log.exception("handler %r failed", frame.event)
            return await self._fail(
                conn, CLOSE_HANDLER_ERROR, "handler_error", frame.event or str(e),
                namespace=nsp_name,
            )

        if reply is not None:
            self._send_to_connection(conn.id, "reply", reply, nsp_name)
        if frame.id is not None:
            self._send_to_connection(conn.id, "rennari_ack", {"id": frame.id}, "")
        return True

    async def _fail(
        self, conn: _Connection, code: int, kind: str, detail: str, namespace: str = "/"
    ) -> bool:
        self._fire("error", Context(self, conn.id, namespace), kind, detail)
        await self._close_with(conn, code, kind)
        return False

    async def _handle_namespace_join(self, conn: _Connection, data: Any) -> bool:
        name = "/"
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            name = data["name"]
        if name not in self._namespaces:
            return await self._fail(
                conn, CLOSE_UNKNOWN_NAMESPACE, "unknown_namespace", name, namespace=name
            )
        conn.namespaces.add(name)
        self._namespace(name)._attach(conn.id)
        self._send_to_connection(conn.id, "rennari_nsp_ok", {"name": name}, "")
        return True

    async def _handle_resume(self, conn: _Connection, data: Any) -> bool:
        if not self.recovery:
            return await self._fail(
                conn, CLOSE_RECOVERY_DISABLED, "recovery_disabled", ""
            )

        sid = ""
        offset = -1
        if isinstance(data, dict):
            if isinstance(data.get("session_id"), str):
                sid = data["session_id"]
            parsed = to_int(data.get("offset"))
            if parsed is not None:
                offset = parsed

        sess = self._sessions.get(sid)
        old = None
        if sess is not None and sess.offline and sess.identity == conn.identity:
            old = self._connections.get(sess.conn_id)
        if old is None or old is conn or sess is None:
            self._enqueue_raw(conn, "rennari_resume_failed", {"reason": "unknown_session"})
            return True

        # This connection's own fresh session is replaced by the resumed one.
        if conn.session_id != sid:
            self._sessions.pop(conn.session_id, None)
        for name in old.namespaces:
            ns = self._namespaces.get(name)
            if ns is not None:
                ns._rebind(old.id, conn.id)
            conn.namespaces.add(name)
        self._connections.pop(old.id, None)

        if sess.timer is not None:
            sess.timer.cancel()
            sess.timer = None
        conn.session_id = sid
        conn.offset = sess.offset
        buffered = sess.buffered
        sess.buffered = []
        sess.conn_id = conn.id
        sess.offline = False
        sess.gen += 1

        for off, payload in buffered:
            if off > offset:
                self._enqueue(conn, payload)
        self._enqueue_raw(
            conn, "rennari_resumed", {"offset": sess.offset, "session_id": sid}
        )
        return True

    def _on_close(self, conn: _Connection) -> None:
        log.info("connection %d closed", conn.id)
        if self._connections.get(conn.id) is not conn:
            return

        sess = self._sessions.get(conn.session_id) if self.recovery else None
        if sess is not None and sess.conn_id == conn.id:
            # Keep memberships while offline so broadcasts can be buffered.
            conn.offline = True
            sess.offline = True
            sess.gen += 1
            sess.timer = asyncio.get_running_loop().create_task(
                self._expire(conn.session_id, sess.gen)
            )
            return

        self._remove_connection(conn)
