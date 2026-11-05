import pytest

from rennari.protocol import (
    ProtocolError,
    decode,
    encode,
    valid_event_name,
    valid_namespace_name,
)


def from_hex(s: str) -> bytes:
    return bytes.fromhex(s)


def test_decode_perl_smile():
    frame = decode(from_hex("82a165a5736d696c65a16481a16e01"))
    assert frame.event == "smile"
    assert frame.data == {"n": 1}


def test_decode_perl_smile_id():
    frame = decode(from_hex("83a16481a16e01a269642aa165a5736d696c65"))
    assert frame.event == "smile"
    assert frame.id == 42


def test_decode_perl_smile_offset():
    frame = decode(from_hex("83a165a5736d696c65a16f07a16481a16e01"))
    assert frame.event == "smile"
    assert frame.offset == 7


def test_decode_perl_chat():
    frame = decode(from_hex("82a16481a474657874a568656c6c6fa165a463686174"))
    assert frame.event == "chat"
    assert frame.data == {"text": "hello"}


def test_decode_perl_nsp():
    frame = decode(from_hex("82a165aa6e73703a737769746368a16481a46e616d65a52f63686174"))
    assert frame.event == "nsp:switch"
    assert frame.data == {"name": "/chat"}


def test_round_trip():
    data = encode("chat", {"text": "hi"}, id=42, offset=7, namespace="/chat")
    frame = decode(data)
    assert frame.event == "chat"
    assert frame.id == 42
    assert frame.offset == 7
    assert frame.namespace == "/chat"
    assert frame.data == {"text": "hi"}


def test_round_trip_json():
    data = encode("chat", {"text": "hi"}, serializer="json")
    frame = decode(data, serializer="json")
    assert frame.event == "chat"
    assert frame.data == {"text": "hi"}


def test_decode_rejects_garbage():
    with pytest.raises(ProtocolError):
        decode(b"\xff\xff\xff")


def test_decode_rejects_empty():
    with pytest.raises(ProtocolError):
        decode(b"")


def test_decode_rejects_non_map():
    with pytest.raises(ProtocolError):
        decode(b"\x93\x01\x02\x03")


def test_valid_event_name():
    for s in ("smile", "chat.message", "ns:evt", "a-b_c.1:2"):
        assert valid_event_name(s)
    for s in ("", "bad\n", "with space", "ünïcode"):
        assert not valid_event_name(s)


def test_valid_namespace_name():
    assert valid_namespace_name("/chat")
    assert valid_namespace_name("/a/b")
    assert not valid_namespace_name("chat")
    assert not valid_namespace_name("")


def test_encode_rejects_bad_names():
    with pytest.raises(ProtocolError):
        encode("", {})
    with pytest.raises(ProtocolError):
        encode("bad\n", {})
