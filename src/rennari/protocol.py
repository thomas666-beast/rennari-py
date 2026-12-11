
import json
import re
from dataclasses import dataclass
from typing import Any, Optional

import msgpack

DEFAULT_MAX_BYTES = 64 * 1024
MAX_INT64 = 2**63 - 1

_EVENT_RE = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_NSP_RE = re.compile(r"/[A-Za-z0-9_.:/-]{0,63}")
_ID_RE = re.compile(r"[0-9]{1,20}")
_OFFSET_RE = re.compile(r"[0-9]+")


def valid_event_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_EVENT_RE.fullmatch(name))


def valid_namespace_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_NSP_RE.fullmatch(name))


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def valid_id(value: Any) -> bool:
    return _is_int(value) and 0 <= value <= MAX_INT64 and bool(_ID_RE.fullmatch(str(value)))


def valid_offset(value: Any) -> bool:
    return _is_int(value) and 0 <= value <= MAX_INT64 and bool(_OFFSET_RE.fullmatch(str(value)))


def to_int(value: Any) -> Optional[int]:
    if _is_int(value):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return None


@dataclass
class Frame:
    event: str
    data: Any
    id: Optional[int] = None
    offset: Optional[int] = None
    namespace: str = ""


class ProtocolError(Exception):
    pass


def _check_serializer(serializer):
    if serializer is None:
        return "msgpack"
    if serializer not in ("msgpack", "json"):
        raise ProtocolError(f"unsupported serializer {serializer!r}")
    return serializer


def encode(event, payload, *, serializer=None, id=None, offset=None, namespace=""):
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
    try:
        if serializer == "json":
            return json.dumps(frame, separators=(",", ":"), allow_nan=False).encode("utf-8")
        return msgpack.packb(frame, use_bin_type=True)
    except (TypeError, ValueError, OverflowError) as e:
        raise ProtocolError(f"encode: payload cannot be serialized: {e}") from e


def _reject_constant(name):
    raise ValueError(f"invalid JSON constant {name}")


def decode(data, *, serializer=None, max_bytes=DEFAULT_MAX_BYTES):
    if not data:
        raise ProtocolError("decode: empty input")
    serializer = _check_serializer(serializer)
    if len(data) > max_bytes:
        raise ProtocolError("decode: frame exceeds max_bytes")
    try:
        if serializer == "json":
            raw = json.loads(data, parse_constant=_reject_constant)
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
        v = to_int(raw["id"])
        if v is None or not valid_id(v):
            raise ProtocolError("decode: invalid id")
        frame.id = v
    if "o" in raw:
        v = to_int(raw["o"])
        if v is None or not valid_offset(v):
            raise ProtocolError("decode: invalid offset")
        frame.offset = v
    if "n" in raw:
        if not valid_namespace_name(raw["n"]):
            raise ProtocolError("decode: invalid namespace")
        frame.namespace = raw["n"]
    return frame
