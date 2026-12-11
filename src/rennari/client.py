"""Rennari client: events, namespaces, acknowledgements and session resume."""

import asyncio
import inspect
import logging
from typing import Any, Awaitable, Callable, Dict, Optional, Set

from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from .auth import APP_TOKEN_HEADER
from .protocol import (
    DEFAULT_MAX_BYTES,
    ProtocolError,
    decode,
    encode,
    to_int,
)

DEFAULT_ACK_TIMEOUT = 5.0
DEFAULT_RETRIES = 3

Handler = Callable[[Any], Any]
log = logging.getLogger("rennari")


class Namespace:
    def __init__(self, client: "Client", name: str):
        self._client = client
        self.name = name

    def on(self, event: str, handler: Handler) -> "Namespace":
        self._client._handlers.setdefault(self.name, {})[event] = handler
        return self

    def emit(self, event: str, payload: Any = None) -> Awaitable[None]:
        return self._client._emit(self.name, event, payload, None)

    async def emit_with_ack(
        self,
        event: str,
        payload: Any = None,
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
    ) -> Any:
        return await self._client._emit_with_ack(
            self.name, event, payload, timeout, retries
        )


class Client:
    """A Rennari client.

    Native clients send the app token in the X-Rennari-App-Token header.
    A failed login closes the socket with code 4001 after the handshake:
    read it with ``await client.wait_closed()``.
    """

    def __init__(
        self,
        url: str,
        *,
        app_token: Optional[str] = None,
        token: Optional[str] = None,
        serializer: Optional[str] = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        ack_timeout: float = DEFAULT_ACK_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        extra_headers: Optional[Dict[str, str]] = None,
    ):
        self.url = url
        self.serializer = serializer
        self.max_bytes = max_bytes
        self.ack_timeout = ack_timeout
        self.retries = retries

        self.extra_headers: Dict[str, str] = dict(extra_headers or {})
        if app_token:
            self.extra_headers[APP_TOKEN_HEADER] = app_token
        if token:
            self.extra_headers["Authorization"] = f"Bearer {token}"

        self._ws: Any = None
        self._reader_task: Optional["asyncio.Task[None]"] = None
        self._tasks: Set["asyncio.Task[Any]"] = set()
        self._handlers: Dict[str, Dict[str, Handler]] = {"/": {}}
        self._namespaces: Dict[str, Namespace] = {"/": Namespace(self, "/")}
        self._pending: Dict[int, "asyncio.Future[Any]"] = {}
        self._next_id = 0

        self.session_id: Optional[str] = None
        self.last_offset: int = -1
        #: The WebSocket close code of the last connection, once it has ended.
        self.close_code: Optional[int] = None

    # -- registration ------------------------------------------------------

    def of(self, name: str) -> Namespace:
        """Get a namespace handle. After connect(), it also joins the namespace."""
        ns = self._namespaces.get(name)
        if ns is None:
            ns = Namespace(self, name)
            self._namespaces[name] = ns
            self._handlers.setdefault(name, {})
            if self._ws is not None and name != "/":
                self._spawn(self._emit("", "rennari_nsp", {"name": name}, None))
        return ns

    def on(self, event: str, handler: Handler) -> "Client":
        self.of("/").on(event, handler)
        return self

    def _spawn(self, coro: Awaitable[Any]) -> None:
        task = asyncio.get_running_loop().create_task(coro)  # type: ignore[arg-type]
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- connection --------------------------------------------------------

    @property
    def connected(self) -> bool:
        return self._ws is not None

    async def connect(self) -> None:
        """Connect and log in. Resumes the previous session when there is one."""
        if self._ws is not None:
            raise RuntimeError("already connected")

        try:
            ws = await ws_connect(
                self.url,
                additional_headers=self.extra_headers,
                max_size=self.max_bytes,
            )
        except InvalidStatus as e:
            raise ConnectionError(
                f"server refused the connection (HTTP {e.response.status_code})"
            ) from e

        self._ws = ws
        self.close_code = None
        self._reader_task = asyncio.get_running_loop().create_task(self._read_loop(ws))

        if self.session_id:
            await self._emit(
                "", "rennari_resume",
                {"session_id": self.session_id, "offset": self.last_offset}, None,
            )
        for name in list(self._namespaces):
            if name != "/":
                await self._emit("", "rennari_nsp", {"name": name}, None)

    async def disconnect(self) -> None:
        ws = self._ws
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        reader = self._reader_task
        if reader is not None:
            try:
                await reader
            except (asyncio.CancelledError, Exception):
                pass

    async def wait_closed(self) -> Optional[int]:
        """Wait until the connection ends and return its close code.

        The code is 4001 when the server rejected the login.
        """
        reader = self._reader_task
        if reader is not None:
            try:
                await asyncio.shield(reader)
            except Exception:
                pass
        return self.close_code

    async def _read_loop(self, ws: Any) -> None:
        try:
            async for raw in ws:
                if isinstance(raw, str):
                    raw = raw.encode("utf-8")
                self._on_message(raw)
        except ConnectionClosed:
            pass
        finally:
            self.close_code = getattr(ws, "close_code", None)
            if self._ws is ws:
                self._ws = None
            # Waiting acknowledgements fail when the connection disappears.
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(ConnectionError("connection closed before ack"))

    def _on_message(self, raw: bytes) -> None:
        try:
            frame = decode(raw, serializer=self.serializer, max_bytes=self.max_bytes)
        except ProtocolError:
            return

        if frame.offset is not None and frame.offset > self.last_offset:
            self.last_offset = frame.offset

        event = frame.event
        data = frame.data
        if event == "rennari_session":
            if isinstance(data, dict) and isinstance(data.get("id"), str):
                self.session_id = data["id"]
            return
        if event == "rennari_nsp_ok":
            return
        if event == "rennari_resumed":
            if isinstance(data, dict) and isinstance(data.get("session_id"), str):
                self.session_id = data["session_id"]
            return
        if event == "rennari_resume_failed":
            self.session_id = None
            self.last_offset = -1
            return
        if event == "rennari_ack":
            if isinstance(data, dict):
                ack_id = to_int(data.get("id"))
                if ack_id is not None:
                    fut = self._pending.get(ack_id)
                    if fut is not None and not fut.done():
                        fut.set_result(data)
            return

        handler = self._handlers.get(frame.namespace or "/", {}).get(event)
        if handler is None:
            return
        try:
            result = handler(data)
            if inspect.isawaitable(result):
                self._spawn(self._await_handler(event, result))
        except Exception:
            # A failing application callback must not stop the reader.
            log.exception("handler %r failed", event)

    async def _await_handler(self, event: str, awaitable: Awaitable[Any]) -> None:
        try:
            await awaitable
        except Exception:
            log.exception("handler %r failed", event)

    # -- sending -----------------------------------------------------------

    async def emit(self, event: str, payload: Any = None) -> None:
        await self._emit("/", event, payload, None)

    async def emit_with_ack(
        self,
        event: str,
        payload: Any = None,
        *,
        timeout: Optional[float] = None,
        retries: Optional[int] = None,
    ) -> Any:
        return await self._emit_with_ack("/", event, payload, timeout, retries)

    async def _emit(
        self, namespace: str, event: str, payload: Any, id: Optional[int]
    ) -> None:
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected")
        data = encode(
            event, payload, serializer=self.serializer, id=id, namespace=namespace
        )
        await ws.send(data)

    async def _emit_with_ack(
        self,
        namespace: str,
        event: str,
        payload: Any,
        timeout: Optional[float],
        retries: Optional[int],
    ) -> Any:
        """Send and wait for the acknowledgement.

        Every retry reuses the same protocol id.
        """
        timeout = self.ack_timeout if timeout is None else timeout
        retries = self.retries if retries is None else retries

        self._next_id += 1
        ack_id = self._next_id
        fut: "asyncio.Future[Any]" = asyncio.get_running_loop().create_future()
        self._pending[ack_id] = fut
        try:
            attempt = 0
            while True:
                await self._emit(namespace, event, payload, ack_id)
                try:
                    return await asyncio.wait_for(asyncio.shield(fut), timeout)
                except asyncio.TimeoutError:
                    if attempt >= retries:
                        raise TimeoutError(f"ack timeout for {event!r}") from None
                    attempt += 1
        finally:
            self._pending.pop(ack_id, None)
