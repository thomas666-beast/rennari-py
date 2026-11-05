import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed

from .protocol import (
    DEFAULT_MAX_BYTES,
    Frame,
    ProtocolError,
    decode,
    encode,
)

DEFAULT_ACK_TIMEOUT = 5.0
DEFAULT_RETRIES = 3

Handler = Callable[[Any], None]
log = logging.getLogger("rennari")


class _PendingAck:
    def __init__(
        self,
        event: str,
        payload: Any,
        namespace: str,
        id: int,
        timeout: float,
        retries: int,
    ):
        self.event = event
        self.payload = payload
        self.namespace = namespace
        self.id = id
        self.timeout = timeout
        self.retries = retries
        self.attempts = 0
        self.future: asyncio.Future = asyncio.get_event_loop().create_future()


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
    def __init__(
        self,
        url: str,
        *,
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
        self.extra_headers = extra_headers or {}

        self._ws = None
        self._reader_task: Optional[asyncio.Task] = None
        self._handlers: Dict[str, Dict[str, Handler]] = {"/": {}}
        self._namespaces: Dict[str, Namespace] = {"/": Namespace(self, "/")}
        self._pending: Dict[int, _PendingAck] = {}
        self._next_id = 0

        self.session_id: Optional[str] = None
        self.last_offset: int = -1

    def of(self, name: str) -> Namespace:
        ns = self._namespaces.get(name)
        if ns is None:
            ns = Namespace(self, name)
            self._namespaces[name] = ns
            self._handlers.setdefault(name, {})
        return ns

    def on(self, event: str, handler: Handler) -> "Client":
        self.of("/").on(event, handler)
        return self

    async def connect(self) -> None:
        self._ws = await ws_connect(
            self.url, additional_headers=self.extra_headers
        )
        self._reader_task = asyncio.create_task(self._read_loop())

        for name in list(self._namespaces):
            if name == "/":
                continue
            await self._emit("", "rennari_nsp", {"name": name}, None)

    async def disconnect(self) -> None:
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
        if self._ws is not None:
            await self._ws.close()
            self._ws = None

    async def _read_loop(self) -> None:
        try:
            async for raw in self._ws:
                if isinstance(raw, str):
                    raw = raw.encode("utf-8")
                self._on_message(raw)
        except ConnectionClosed:
            pass

    def _on_message(self, raw: bytes) -> None:
        try:
            frame = decode(
                raw, serializer=self.serializer, max_bytes=self.max_bytes
            )
        except ProtocolError:
            return

        if frame.offset is not None and frame.offset > self.last_offset:
            self.last_offset = frame.offset

        if frame.event == "rennari_session":
            if isinstance(frame.data, dict):
                sid = frame.data.get("id")
                if isinstance(sid, str):
                    self.session_id = sid
            return
        if frame.event == "rennari_nsp_ok":
            return
        if frame.event == "rennari_resumed":
            if isinstance(frame.data, dict):
                sid = frame.data.get("session_id")
                if isinstance(sid, str):
                    self.session_id = sid
            return
        if frame.event == "rennari_resume_failed":
            self.session_id = None
            self.last_offset = -1
            return
        if frame.event == "rennari_ack":
            if isinstance(frame.data, dict):
                id_val = frame.data.get("id")
                if isinstance(id_val, int):
                    self._resolve_ack(id_val, frame.data)
            return

        nsp = frame.namespace or "/"
        handler = self._handlers.get(nsp, {}).get(frame.event)
        if handler is not None:
            try:
                handler(frame.data)
            except Exception:
                log.exception("handler %r failed", frame.event)

    def _resolve_ack(self, id: int, payload: Any) -> None:
        pending = self._pending.pop(id, None)
        if pending is not None and not pending.future.done():
            pending.future.set_result(payload)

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
        self,
        namespace: str,
        event: str,
        payload: Any,
        id: Optional[int],
    ) -> None:
        if self._ws is None:
            raise RuntimeError("not connected")
        data = encode(
            event,
            payload,
            serializer=self.serializer,
            id=id,
            namespace=namespace if namespace != "" else "",
        )
        await self._ws.send(data)

    async def _emit_with_ack(
        self,
        namespace: str,
        event: str,
        payload: Any,
        timeout: Optional[float],
        retries: Optional[int],
    ) -> Any:
        timeout = timeout if timeout is not None else self.ack_timeout
        retries = retries if retries is not None else self.retries
        self._next_id += 1
        id = self._next_id
        pending = _PendingAck(event, payload, namespace, id, timeout, retries)
        self._pending[id] = pending
        asyncio.create_task(self._send_with_retry(pending))
        return await pending.future

    async def _send_with_retry(self, pending: _PendingAck) -> None:
        while pending.attempts <= pending.retries:
            pending.attempts += 1
            try:
                await self._emit(
                    pending.namespace, pending.event, pending.payload, pending.id
                )
            except Exception as e:
                self._pending.pop(pending.id, None)
                if not pending.future.done():
                    pending.future.set_exception(e)
                return

            try:
                return await asyncio.wait_for(
                    asyncio.shield(pending.future), timeout=pending.timeout
                )
            except asyncio.TimeoutError:
                if pending.attempts > pending.retries:
                    self._pending.pop(pending.id, None)
                    if not pending.future.done():
                        pending.future.set_exception(
                            TimeoutError(f"ack timeout for {pending.event!r}")
                        )
                    return
            except Exception:
                return
