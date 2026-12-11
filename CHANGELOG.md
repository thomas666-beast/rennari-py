# Changelog

## 0.2.0

### Added

- `Server` and `Client` on `asyncio` and `websockets`, with events, namespaces, rooms, replies and acknowledgements.
- Two-layer authentication: a required app token (the `X-Rennari-App-Token` header, or a first `auth` frame for browsers) compared in constant time, then an optional `auth_cb`. A failed login closes the socket with code 4001.
- `allowed_origins`, with HTTP 403 for other origins through `Server.process_request`.
- `Server.serve(host, port)`, which applies the size limit and the Origin check.
- Session recovery with a replay buffer (`recovery_window`, `recovery_buffer_limit`), identity matching on resume, and offsets on every event frame.
- Async handlers, hooks and auth callbacks, in addition to plain functions.
- `Client.wait_closed()` and `Client.close_code`, which expose the close code, for example 4001. `Client.connect()` resumes the previous session automatically.
- Acknowledgement retries that reuse one id, and failure of waiting acknowledgements when the connection drops.
- `rennari generate lite_app` and `rennari generate app`, which create projects with private YAML files and a generated `TOKEN_APP`.
- `to_int`, `valid_token_format` and `tokens_match` helpers.

### Fixed

- Decimal-string ids and offsets (`"0007"`) are accepted, as the Perl implementation sends them.
- Booleans, floats and `NaN` are rejected in ids, offsets and JSON payloads.
- Payloads that cannot be serialized no longer raise out of `broadcast` and `send_to`.
- Recovery buffers broadcasts while a client is offline and replays them on resume.

### Known limits

- The Python client does not reconnect automatically and has no offline outbox. Call `connect()` again to resume.
- Browsers must use the JSON serializer. A server uses one serializer for all connections.
- Recovery state is kept in memory in one process.
- There is no rate limiting.
