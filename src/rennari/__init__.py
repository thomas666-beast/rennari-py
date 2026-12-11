"""Python client and server for the Rennari protocol."""

from .auth import APP_TOKEN_HEADER, tokens_match, valid_token_format
from .client import Client, Namespace
from .protocol import (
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
from .server import AuthInfo, Context, Server

__version__ = "0.2.0"

__all__ = [
    "APP_TOKEN_HEADER",
    "AuthInfo",
    "Client",
    "Context",
    "DEFAULT_MAX_BYTES",
    "Frame",
    "Namespace",
    "ProtocolError",
    "Server",
    "decode",
    "encode",
    "to_int",
    "tokens_match",
    "valid_event_name",
    "valid_id",
    "valid_namespace_name",
    "valid_offset",
    "valid_token_format",
]
