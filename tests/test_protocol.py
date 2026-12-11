import json

import msgpack
import pytest

from rennari import (
    DEFAULT_MAX_BYTES,
    Frame,
    ProtocolError,
    decode,
    encode,
    to_int,
    valid_event_name,
    valid_id,
    valid_namespace_name,
    valid_offset,
)


@pytest.mark.parametrize("serializer", [None, "msgpack", "json"])
def test_round_trip(serializer):
    data = encode(
        "chat", {"text": "hi", "n": [1, 2, None]},
        serializer=serializer, id=42, offset=7, namespace="/chat",
    )
    frame = decode(data, serializer=serializer)
    assert frame == Frame(
        event="chat", data={"text": "hi", "n": [1, 2, None]},
        id=42, offset=7, namespace="/chat",
    )


def test_default_namespace_is_omitted():
    for ns in ("", "/"):
        raw = json.loads(encode("ping", None, serializer="json", namespace=ns))
        assert "n" not in raw


def test_null_payload_is_allowed_but_d_is_required():
    assert decode(b'{"e":"ping","d":null}', serializer="json").data is None
    with pytest.raises(ProtocolError):
        decode(b'{"e":"ping"}', serializer="json")


@pytest.mark.parametrize(
    "hex_bytes, event, id_, offset",
    [
        ("82a165a5736d696c65a16481a16e01", "smile", None, None),
        ("83a16481a16e01a269642aa165a5736d696c65", "smile", 42, None),
        ("83a165a5736d696c65a16f07a16481a16e01", "smile", None, 7),
    ],
)
def test_perl_fixtures(hex_bytes, event, id_, offset):
    frame = decode(bytes.fromhex(hex_bytes))
    assert frame.event == event
    assert frame.data == {"n": 1}
    assert frame.id == id_
    assert frame.offset == offset


def test_decimal_strings_from_perl():
    frame = decode(b'{"e":"ping","d":{},"id":"0007","o":"3"}', serializer="json")
    assert frame.id == 7
    assert frame.offset == 3


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff\xff\xff",
        b"[1,2,3]",
        b'{"d":1}',
        b'{"e":"bad name","d":1}',
        b'{"e":"ping","d":1,"id":"x"}',
        b'{"e":"ping","d":1,"id":true}',
        b'{"e":"ping","d":1,"id":1.5}',
        b'{"e":"ping","d":1,"id":-1}',
        b'{"e":"ping","d":1,"o":-1}',
        b'{"e":"ping","d":1,"id":9223372036854775808}',
        b'{"e":"ping","d":1,"n":"chat"}',
        b'{"e":"ping","d":NaN}',
    ],
)
def test_json_rejects(raw):
    with pytest.raises(ProtocolError):
        decode(raw, serializer="json")


def test_msgpack_rejects_non_map_and_garbage():
    with pytest.raises(ProtocolError):
        decode(msgpack.packb(["ping", {}]))
    with pytest.raises(ProtocolError):
        decode(b"\xff\xff\xff")
    with pytest.raises(ProtocolError):
        decode(msgpack.packb({"e": "ping", "d": 1}) + b"extra")


def test_size_limit():
    big = encode("ping", "x" * 200, serializer="json")
    with pytest.raises(ProtocolError):
        decode(big, serializer="json", max_bytes=100)
    assert decode(big, serializer="json", max_bytes=DEFAULT_MAX_BYTES).event == "ping"


def test_deeply_nested_input_is_a_protocol_error_not_a_crash():
    deep = b"[" * 5000 + b"]" * 5000
    with pytest.raises(ProtocolError):
        decode(deep, serializer="json")


def test_encode_validates():
    with pytest.raises(ProtocolError):
        encode("bad name", 1)
    with pytest.raises(ProtocolError):
        encode("ping", 1, id=-1)
    with pytest.raises(ProtocolError):
        encode("ping", 1, id=True)
    with pytest.raises(ProtocolError):
        encode("ping", 1, offset=-1)
    with pytest.raises(ProtocolError):
        encode("ping", 1, namespace="chat")
    with pytest.raises(ProtocolError):
        encode("ping", 1, serializer="xml")


def test_unserializable_payloads_raise_protocol_error():
    with pytest.raises(ProtocolError):
        encode("ping", object())
    with pytest.raises(ProtocolError):
        encode("ping", b"bytes", serializer="json")
    with pytest.raises(ProtocolError):
        encode("ping", float("nan"), serializer="json")


def test_to_int():
    for value in (7, "7", "0007"):
        assert to_int(value) == 7
    for value in (None, "", "abc", "-1", 1.5, True, False, [], {}):
        assert to_int(value) is None


def test_validators():
    assert valid_event_name("a-b_c.1:2")
    for name in ("", "bad\n", "with space", "ünïcode", "x" * 65, 5, None):
        assert not valid_event_name(name)
    assert valid_namespace_name("/") and valid_namespace_name("/chat/room-1")
    for name in ("", "chat", "/bad name", "/" + "x" * 64, None):
        assert not valid_namespace_name(name)
    assert valid_id(0) and valid_id(2**63 - 1)
    assert not valid_id(-1) and not valid_id(2**63) and not valid_id(True)
    assert valid_offset(0) and not valid_offset(-1) and not valid_offset(False)
