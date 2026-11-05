import json
import re
from dataclasses import dataclass
from typing import Any, Optional

import msgpack

DEFAULT_MAX_BYTES = 64 * 1024

_EVENT_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_NSP_RE = re.compile(r"/[A-Za-z0-9_.:/-]{0,63}")
_ID_RE = re.compile(r"[0-9]{1,20}")
_OFFSET_RE = re.compile(r"[0-9]+")


def valid_event_name(name: str) -> bool:
    return isinstance(name, str) and bool(_EVENT_RE.fullmatch(name))


def valid_namespace_name(name: str) -> bool:
    return isinstance(name, str) and bool(_NSP_RE.fullmatch(name))


def valid_id(value: int) -> bool:
    return isinstance(value, int) and value >= 0 and bool(_ID_RE.fullmatch(str(value)))


def valid_offset(value: int) -> bool:
    return isinstance(value, int) and value >= 0 and bool(_OFFSET_RE.fullmatch(str(value)))

@dataclass
class Frame:
    event: str
    data: Any
    id: Optional[int] = None
    offset: Optional[int] = None
    namespace: str = ""


class ProtocolError(Exception):
    pass


def _check_serializer(serializer: Optional[str]) -> str:
    if serializer is None:
        return "msgpack"
    if serializer not in ("msgpack", "json"):
        raise ProtocolError(f"unsupported serializer {serializer!r}")
    return serializer


def encode(
    event: str,
    payload: Any,
    *,
    serializer: Optional[str] = None,
    id: Optional[int] = None,
    offset: Optional[int] = None,
    namespace: str = "",
) -> bytes:
    if not valid_event_name(event):
        raise ProtocolError("encode: invalid event name")
    serializer = _check_serializer(serializer)

    frame: dict = {"e": event, "d": payload}
    if id is not None:
        if not valid_id(id):
            raise ProtocolError("encode: invalid id")
        frame["id"] = id
    if offset is not None:
        if not valid_offset(offset):
            raise ProtocolError("encode: invalid offset")
        frame["o"] = offset
    if namespace and namespace != "/":
        if not valid_namespace_name(namespace):
            raise ProtocolError("encode: invalid namespace")
        frame["n"] = namespace

    if serializer == "json":
        return json.dumps(frame, separators=(",", ":")).encode("utf-8")
    return msgpack.packb(frame, use_bin_type=True)


def decode(
    data: bytes,
    *,
    serializer: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> Frame:
    if not data:
        raise ProtocolError("decode: empty input")

    serializer = _check_serializer(serializer)
    if len(data) > max_bytes:
        raise ProtocolError("decode: frame exceeds max_bytes")

    try:
        if serializer == "json":
            raw = json.loads(data)
        else:
            raw = msgpack.unpackb(data, raw=False)
    except Exception as e:
        raise ProtocolError(f"decode: {e}") from e

    if not isinstance(raw, dict):
        raise ProtocolError("decode: not a map")

    event = raw.get("e")
    if not valid_event_name(event):
        raise ProtocolError("decode: invalid event name")

    if "d" not in raw:
        raise ProtocolError("decode: missing d")

    frame = Frame(event=event, data=raw["d"])

    if "id" in raw:
        id_val = raw["id"]
        if not isinstance(id_val, int) or not valid_id(id_val):
            raise ProtocolError("decode: invalid id")
        frame.id = id_val

    if "o" in raw:
        off_val = raw["o"]
        if not isinstance(off_val, int) or not valid_offset(off_val):
            raise ProtocolError("decode: invalid offset")
        frame.offset = off_val

    if "n" in raw:
        nsp_val = raw["n"]
        if not valid_namespace_name(nsp_val):
            raise ProtocolError("decode: invalid namespace")
        frame.namespace = nsp_val

    return frame
