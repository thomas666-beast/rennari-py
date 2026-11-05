import asyncio
import logging
import secrets
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from websockets.exceptions import ConnectionClosed
from websockets.asyncio.server import ServerConnection
from websockets.exceptions import ConnectionClosed

from .protocol import (
    DEFAULT_MAX_BYTES,
    Frame,
    ProtocolError,
    decode,
    encode,
)

DEFAULT_RECOVERY_WINDOW = 120.0

Handler = Callable[["Context", Any], Any]
AuthCb = Callable[[ServerConnection], Awaitable[Optional[Any]]]

log = logging.getLogger("rennari")


@dataclass
class _Connection:
    id: int
    ws: ServerConnection
    identity: Any
    session_id: str
    namespaces: Set[str] = field(default_factory=lambda: {"/"})
    offset: int = 0
    offline: bool = False
    send_queue: asyncio.Queue = field(default_factory=asyncio.Queue)


@dataclass
class _Session:
    identity: Any
    namespaces: Set[str]
    rooms: Dict[str, List[str]]
    offset: int = 0
    buffered: List[tuple] = field(default_factory=list)
    conn_id: int = 0
    offline: bool = False
    gen: int = 0
    timer: Optional[asyncio.Task] = None


class Context:
    def __init__(self, server: "Server", conn_id: int, namespace: str):
        self._server = server
        self.conn_id = conn_id
        self.namespace = namespace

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
    def __init__(
        self,
        *,
        auth_cb: Optional[AuthCb] = None,
        serializer: Optional[str] = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        recovery: bool = False,
        recovery_window: float = DEFAULT_RECOVERY_WINDOW,
        mock: bool = False,
    ):
        self.auth_cb = auth_cb
        self.serializer = serializer
        self.max_bytes = max_bytes
        self.recovery = recovery
        self.recovery_window = recovery_window
        self.mock = mock

        self._namespaces: Dict[str, _Namespace] = {"/": _Namespace("/")}
        self._connections: Dict[int, _Connection] = {}
        self._sessions: Dict[str, _Session] = {}
        self._next_id = 0

        self._on_connect: Optional[Callable[[Context, Any], None]] = None
        self._on_disconnect: Optional[Callable[[Context, Any], None]] = None
        self._on_error: Optional[Callable[[Context, str, str], None]] = None

    def on(self, event: str, handler: Handler) -> "Server":
        self._namespace("/").on(event, handler)
        return self

    def namespace(self, name: str) -> _Namespace:
        return self._namespace(name)

    def on_connect(self, cb: Callable[[Context, Any], None]) -> "Server":
        self._on_connect = cb
        return self

    def on_disconnect(self, cb: Callable[[Context, Any], None]) -> "Server":
        self._on_disconnect = cb
        return self

    def on_error(self, cb: Callable[[Context, str, str], None]) -> "Server":
        self._on_error = cb
        return self

    def _namespace(self, name: str) -> _Namespace:
        ns = self._namespaces.get(name)
        if ns is None:
            ns = _Namespace(name)
            self._namespaces[name] = ns
        return ns

    def _fire(self, kind: str, *args) -> None:
        cb = getattr(self, f"_on_{kind}", None)
        if cb is None:
            return
        try:
            cb(*args)
        except Exception as e:
            log.exception("%s hook failed", kind, exc_info=e)

    def _new_session_id(self) -> str:
        return secrets.token_hex(16)

    def _send_to_connection(
        self, conn_id: int, event: str, payload: Any, namespace: str = "/"
    ) -> bool:
        conn = self._connections.get(conn_id)
        if conn is not None and not conn.offline:
            offset = None
            if self.recovery:
                conn.offset += 1
                offset = conn.offset
                sess = self._sessions.get(conn.session_id)
                if sess is not None:
                    sess.offset = offset
            try:
                data = encode(
                    event,
                    payload,
                    serializer=self.serializer,
                    offset=offset,
                    namespace=namespace,
                )
            except ProtocolError as e:
                log.warning("encode failed: %s", e)
                return False
            conn.send_queue.put_nowait(data)
            return True

        if not self.recovery:
            return False
        sess = self._sessions.get(conn.session_id if conn else "")
        if sess is None:
            return False
        sess.offset += 1
        try:
            data = encode(
                event,
                payload,
                serializer=self.serializer,
                offset=sess.offset,
                namespace=namespace,
            )
        except ProtocolError as e:
            log.warning("encode failed: %s", e)
            return False
        sess.buffered.append((sess.offset, data))
        return True

    async def _writer(self, conn: _Connection) -> None:
        while True:
            data = await conn.send_queue.get()
            try:
                await conn.ws.send(data)
            except ConnectionClosed:
                return

    async def handle(self, ws: ServerConnection) -> None:
        if self.mock:
            identity: Any = {"id": "mock", "mock": True}
        else:
            if self.auth_cb is None:
                await ws.close(1011, "server misconfigured")
                return
            try:
                identity = await self.auth_cb(ws)
            except Exception:
                log.exception("auth callback failed")
                await ws.close(1011, "auth error")
                return
            if identity is None:
                await ws.close(1008, "unauthorized")
                return

        self._next_id += 1
        conn_id = self._next_id
        session_id = self._new_session_id()

        conn = _Connection(
            id=conn_id,
            ws=ws,
            identity=identity,
            session_id=session_id,
        )
        self._connections[conn_id] = conn
        self._namespace("/")._attach(conn_id)

        if self.recovery:
            self._sessions[session_id] = _Session(
                identity=identity,
                namespaces={"/"},
                rooms={},
                conn_id=conn_id,
            )

        writer_task = asyncio.create_task(self._writer(conn))

        if self.recovery:
            self._send_to_connection(
                conn_id, "rennari_session", {"id": session_id}, "/"
            )

        log.info("connection opened (%s)", identity)
        ctx = Context(self, conn_id, "/")
        self._fire("connect", ctx, identity)

        try:
            async for raw in ws:
                await self._on_message(conn, raw)
        except ConnectionClosed:
            pass
        finally:
            writer_task.cancel()
            await self._on_close(conn)

    async def _on_message(self, conn: _Connection, raw: Any) -> None:
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
        try:
            frame = decode(
                raw, serializer=self.serializer, max_bytes=self.max_bytes
            )
        except ProtocolError:
            self._fire("error", Context(self, conn.id, "/"), "bad_frame", "")
            await self._close_with(conn, 4002, "bad frame")
            return

        if frame.event == "rennari_resume":
            self._handle_resume(conn, frame.data)
            return
        if frame.event == "rennari_nsp":
            self._handle_namespace_join(conn, frame.data)
            return

        nsp_name = frame.namespace or "/"
        if nsp_name not in conn.namespaces:
            self._fire("error", Context(self, conn.id, nsp_name), "unknown_namespace", nsp_name)
            await self._close_with(conn, 4005, "unknown namespace")
            return

        nsp = self._namespace(nsp_name)
        handler = nsp._handler_for(frame.event)
        if handler is None:
            self._fire("error", Context(self, conn.id, nsp_name), "unknown_event", frame.event)
            if self.mock:
                return
            await self._close_with(conn, 4003, "unknown event")
            return

        ctx = Context(self, conn.id, nsp_name)
        try:
            reply = handler(ctx, frame.data)
        except Exception:
            log.exception("handler %r failed", frame.event)
            self._fire("error", ctx, "handler_error", frame.event)
            await self._close_with(conn, 4004, "handler error")
            return

        if reply is not None:
            self._send_to_connection(conn.id, "reply", reply, nsp_name)
        if frame.id is not None:
            self._send_to_connection(conn.id, "rennari_ack", {"id": frame.id}, "")

    def _handle_namespace_join(self, conn: _Connection, data: Any) -> None:
        name = "/"
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            name = data["name"]
        if name not in self._namespaces:
            self._fire("error", Context(self, conn.id, name), "unknown_namespace", name)
            asyncio.create_task(self._close_with(conn, 4005, "unknown namespace"))
            return
        conn.namespaces.add(name)
        self._namespace(name)._attach(conn.id)
        self._send_to_connection(conn.id, "rennari_nsp_ok", {"name": name}, "")

    def _handle_resume(self, conn: _Connection, data: Any) -> None:
        if not self.recovery:
            asyncio.create_task(self._close_with(conn, 4006, "recovery disabled"))
            return

        sid = ""
        offset = -1
        if isinstance(data, dict):
            if isinstance(data.get("session_id"), str):
                sid = data["session_id"]
            if isinstance(data.get("offset"), int):
                offset = data["offset"]

        sess = self._sessions.get(sid)
        if sess is None or not sess.offline:
            self._send_to_connection(
                conn.id, "rennari_resume_failed", {"reason": "unknown_session"}, ""
            )
            return

        old_sid = conn.session_id
        if old_sid != sid:
            self._sessions.pop(old_sid, None)
        if sess.conn_id and sess.conn_id != conn.id:
            old_conn = self._connections.pop(sess.conn_id, None)
            if old_conn is not None:
                old_conn.offline = True

        conn.session_id = sid
        conn.offset = sess.offset
        conn.namespaces.update(sess.namespaces)
        for name in sess.namespaces:
            self._namespace(name)._attach(conn.id)
        for name, rooms in sess.rooms.items():
            nsp = self._namespaces.get(name)
            if nsp is None:
                continue
            for room in rooms:
                nsp._join(conn.id, room)

        buffered = sess.buffered
        sess.buffered = []
        sess.conn_id = conn.id
        sess.offline = False
        sess.gen += 1
        if sess.timer is not None:
            sess.timer.cancel()
            sess.timer = None

        for off, data_bytes in buffered:
            if off > offset:
                conn.send_queue.put_nowait(data_bytes)

        self._send_to_connection(
            conn.id,
            "rennari_resumed",
            {"offset": sess.offset, "session_id": sid},
            "",
        )

    async def _on_close(self, conn: _Connection) -> None:
        log.info("connection closed (%s)", conn.identity)

        rooms_by_nsp: Dict[str, List[str]] = {}
        for name in conn.namespaces:
            nsp = self._namespaces.get(name)
            if nsp is None:
                continue
            r = nsp._rooms_of(conn.id)
            if r:
                rooms_by_nsp[name] = r
        for name in conn.namespaces:
            nsp = self._namespaces.get(name)
            if nsp is not None:
                nsp._detach(conn.id)

        sess = self._sessions.get(conn.session_id) if self.recovery else None
        if sess is not None:
            sess.namespaces = set(conn.namespaces)
            sess.rooms = rooms_by_nsp
            sess.conn_id = conn.id
            sess.offline = True
            sess.gen += 1
            gen = sess.gen

            async def expire():
                await asyncio.sleep(self.recovery_window)
                cur = self._sessions.get(conn.session_id)
                if cur is None or not cur.offline or cur.gen != gen:
                    return
                self._connections.pop(cur.conn_id, None)
                self._sessions.pop(conn.session_id, None)

            sess.timer = asyncio.create_task(expire())
        else:
            self._connections.pop(conn.id, None)

        self._fire("disconnect", Context(self, conn.id, "/"), conn.identity)

    async def _close_with(self, conn: _Connection, code: int, reason: str) -> None:
        try:
            await conn.ws.close(code, reason)
        except Exception:
            pass
