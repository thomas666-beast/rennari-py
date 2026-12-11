from rennari import tokens_match, valid_token_format
from rennari.auth import parse_bearer

TOKEN = "test-only-application-token-1234567890"


def test_token_format():
    assert valid_token_format(TOKEN)
    assert valid_token_format("a" * 32) and valid_token_format("a" * 256)
    assert not valid_token_format("a" * 31)
    assert not valid_token_format("a" * 257)
    assert not valid_token_format(TOKEN + " ")
    assert not valid_token_format(TOKEN + "!")
    assert not valid_token_format("CHANGE_ME")
    assert not valid_token_format(None)
    assert not valid_token_format(123)


def test_tokens_match():
    assert tokens_match(TOKEN, TOKEN)
    assert not tokens_match(TOKEN, "test-only-application-token-1234567891")
    assert not tokens_match("short", TOKEN)
    assert not tokens_match(None, TOKEN)
    assert not tokens_match(TOKEN, None)


def test_parse_bearer():
    assert parse_bearer("Bearer abc") == "abc"
    assert parse_bearer("bearer abc") == "abc"
    assert parse_bearer("Basic abc") is None
    assert parse_bearer("Bearer a b") is None
    assert parse_bearer("Bearer") is None
    assert parse_bearer("") is None
    assert parse_bearer(None) is None
