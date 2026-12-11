# rennari

**Python server and client for the Rennari real-time protocol.** Send named events with JSON-like payloads between Python programs, other servers and browsers over a single WebSocket. It has namespaces, rooms, acknowledgements with retries, session recovery and a project generator. It is wire-compatible with the Perl, Node, Rust and Go implementations.

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)

## Contents

1. [What you get](#what-you-get)
2. [Install](#install)
3. [Quick start with the generator](#quick-start-with-the-generator)
4. [The generator in detail](#the-generator-in-detail)
5. [Build a server and a client by hand](#build-a-server-and-a-client-by-hand)
6. [Server guide](#server-guide)
7. [Client guide](#client-guide)
8. [Browsers and JSON](#browsers-and-json)
9. [Authentication](#authentication)
10. [Namespaces and rooms](#namespaces-and-rooms)
11. [Acknowledgements](#acknowledgements)
12. [Session recovery](#session-recovery)
13. [Wire protocol](#wire-protocol)
14. [Close codes and errors](#close-codes-and-errors)
15. [Deployment](#deployment)
16. [Testing your application](#testing-your-application)
17. [Security checklist](#security-checklist)
18. [Troubleshooting](#troubleshooting)
19. [FAQ](#faq)
20. [Development](#development)

## What you get

Rennari moves **frames** between a server and its clients. A frame has an event name and a payload. The server routes it to the handler registered for that event, optionally replies, and can push events to one client, a room or everybody.

| Module | Purpose |
| --- | --- |
| `rennari.server` | `Server`, `Context` and `AuthInfo`: events, rooms, recovery and the login gate. |
| `rennari.client` | `Client` and `Namespace`: acknowledgements, namespaces and session resume. |
| `rennari.protocol` | `encode`, `decode`, `Frame` and the validation rules (MessagePack or JSON). |
| `rennari.auth` | `valid_token_format` and `tokens_match` for app tokens. |
| `rennari.generator`, `rennari.cli` | The `rennari generate` command that creates ready-to-run projects. |

Main behaviors:

- It is built on `asyncio` and the `websockets` library.
- Frames are MessagePack by default, or JSON. A server uses one format for all its connections.
- A frame is limited to 64 KiB by default.
- Every connection must log in before any handler runs. See [Authentication](#authentication).
- Handlers for one connection run one at a time, in the order frames arrive. A handler may be a plain function or a coroutine function.
- Recovery is optional. When on, a client that drops can resume and receive the frames it missed.

### How a message travels

```
client                                   server
  |  -- handshake (header X-Rennari-App-Token, or nothing for a browser) -->  |
  |  -- {"e":"auth","d":{"app_token":...}}   (browsers only) ------------->   |  login gate
  |  <------------------------ {"e":"rennari_session","d":{"id":...}} ----    |  (recovery only)
  |  -- {"e":"chat","d":{...},"id":7} -------------------------------->       |  handler("chat")
  |  <---------------------------------- {"e":"reply","d":{...}} --------     |  handler returned a value
  |  <---------------------------------- {"e":"rennari_ack","d":{"id":7}}     |  after the handler
```

## Install

```sh
python -m venv .venv
. .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install rennari
```

Requires Python 3.10 or newer. Dependencies are `websockets` (13 or newer) and `msgpack`.

From a checkout, for development:

```sh
git clone https://github.com/thomas666-beast/rennari-python
cd rennari-python
pip install -e ".[dev]"
```

Check the install:

```sh
rennari --version
python -c "import rennari; print(rennari.__version__)"
```

## Quick start with the generator

The fastest way to a working server and client is the generator. It writes a small project with private configuration, a random token and a handful of example events.

```sh
rennari generate lite_app my_chat
cd my_chat

python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
```

Start the server:

```sh
python server.py
```

In a second terminal, from the same folder and with the same virtual environment:

```sh
python client.py
```

What happens: the client connects with the app token from `client.yml`, sends `ping` and waits for the acknowledgement, then sends a `chat` message. The server answers `ping` with a `reply` and broadcasts `chat` to everyone, so the client prints both.

If you have not published the package yet, or you work on the library itself, install it from your checkout instead:

```sh
rennari generate lite_app my_chat --path /path/to/rennari-python
```

## The generator in detail

```sh
rennari generate lite_app [NAME] [--path DIR | --version VERSION]   # alias: lite
rennari generate app      [NAME] [--path DIR | --version VERSION]
rennari --version
rennari help
```

`python -m rennari ...` works too.

### The two kinds

| Kind | Layout | Run with |
| --- | --- | --- |
| `lite_app` (alias `lite`) | `server.py`, `client.py`, `config.py`, `server.yml`, `client.yml`, `requirements.txt` | `python server.py` and `python client.py` |
| `app` | `server/__main__.py`, `server/events/` (one module per event), `server/server.yml`, `client/__main__.py`, `client/events.py`, `client/client.yml`, `config.py`, `requirements.txt` | `python -m server` and `python -m client` |

Choose `lite_app` to read the whole program in two files. Choose `app` when you expect many events: each event lives in its own module under `server/events/` and is registered in `server/events/__init__.py`.

Both kinds also write `README.md`, `.gitignore` and a `requirements.txt` with `rennari` and `PyYAML`.

### Options and rules

- **`--path DIR`** makes `requirements.txt` install `rennari` from a local checkout (`rennari @ file:///...`). The folder must contain a `pyproject.toml`.
- **`--version X.Y.Z`** pins a released version (`rennari==X.Y.Z`). With neither option the file asks for the latest release.
- **Names** start with a lowercase letter and use lowercase letters, digits, `-` and `_`, up to 64 characters. Names that would shadow a library or a project package (`server`, `client`, `config`, `rennari`, `json`, `yaml` and similar) are reserved. Defaults are `rennari_lite` and `rennari_app`.
- **Existing folders** are never overwritten. If a step fails, everything the generator wrote is removed.
- **Exit codes:** 0 on success, 2 for a usage error or an invalid project name, 1 for any other failure.

### Tokens and private files

The generator creates a random 48-character `TOKEN_APP` and writes the same value into both YAML files, so you do not copy anything. The files:

- are readable by you only (mode 0600) and listed in `.gitignore`;
- are refused by the loader if group or other users can read them (`chmod 600 server.yml` fixes that);
- reject unknown keys, so a typo is an error and not a silent default.

A token is never accepted on the command line, and the generated programs never read it from an environment variable.

To rotate the token, put a new random value into both files and restart both programs. A quick way to make one:

```sh
python -c "import secrets; print(secrets.token_hex(24))"
```

### Generated configuration

`server.yml`:

| Key | Default | Meaning |
| --- | --- | --- |
| `LISTEN` | `127.0.0.1:8080` | Address and port to listen on. |
| `TOKEN_APP` | generated | The shared app token, 32 to 256 characters from `A-Za-z0-9._~-`. |
| `ALLOWED_ORIGINS` | `[]` | Browser origins that may connect, for example `["https://app.example.com"]`. Leave empty only when no browser connects. |
| `RECOVERY` | `false` | `true` to keep sessions for reconnecting clients. |
| `SERIALIZER` | `msgpack` | `msgpack` or `json`. **Browsers need `json`.** |

`client.yml`:

| Key | Default | Meaning |
| --- | --- | --- |
| `URL` | `ws://127.0.0.1:8080` | Server address. Use `wss://` in production. |
| `TOKEN_APP` | generated | Must equal the server's value. |
| `SERIALIZER` | `msgpack` | Must equal the server's value. |

Both programs accept `--config PATH` to use another file.

## Build a server and a client by hand

This walks through the smallest complete setup without the generator.

### Step 1: make a token and keep it private

```sh
mkdir demo && cd demo
python -c "import secrets; print(secrets.token_hex(24))" > token.txt
chmod 600 token.txt
```

The same file is read by both sides in this demo. In a real project, keep one private config file per side, as the generator does.

### Step 2: write the server

`server.py`:

```python
import asyncio
import pathlib

from rennari import Server

TOKEN = pathlib.Path("token.txt").read_text().strip()


def ping(ctx, payload):
    # Returning a value sends it back to the sender as a "reply" frame.
    return {"pong": payload}


def chat(ctx, payload):
    ctx.broadcast("chat", payload)


async def main():
    server = Server(app_token=TOKEN, allowed_origins=["https://app.example.com"])
    server.on("ping", ping)
    server.on("chat", chat)

    async with server.serve("127.0.0.1", 8080):
        print("listening on ws://127.0.0.1:8080")
        await asyncio.Future()  # run forever


asyncio.run(main())
```

### Step 3: write the client

`client.py`:

```python
import asyncio
import pathlib

from rennari import Client

TOKEN = pathlib.Path("token.txt").read_text().strip()


async def main():
    client = Client("ws://127.0.0.1:8080", app_token=TOKEN)
    client.on("chat", lambda payload: print("chat:", payload))
    client.on("reply", lambda payload: print("reply:", payload))

    await client.connect()
    print("acknowledged:", await client.emit_with_ack("ping", {"n": 1}))
    await client.emit("chat", {"text": "hello"})

    await asyncio.sleep(0.5)      # let the broadcast arrive
    await client.disconnect()


asyncio.run(main())
```

### Step 4: run both

```sh
python server.py          # terminal 1
python client.py          # terminal 2
```

Expected client output (the order of `reply` and `acknowledged` can differ by a moment):

```
reply: {'pong': {'n': 1}}
acknowledged: {'id': 1}
chat: {'text': 'hello'}
```

### Step 5: try a wrong token

Change one character in `token.txt` for the client only. The client connects, then closes with code 4001 and nothing runs:

```python
await client.connect()
print(await client.wait_closed())   # 4001
```

## Server guide

```python
import asyncio

from rennari import Server


async def main():
    server = Server(
        app_token=TOKEN,
        allowed_origins=["https://app.example.com"],
        recovery=True,
    )
    server.on("ping", lambda ctx, payload: {"pong": payload})

    async with server.serve("127.0.0.1", 8080):
        await asyncio.Future()
```

`Server(...)` raises `ValueError` when `app_token` is missing or malformed (unless `mock=True`), so a misconfigured server never starts.

### Starting the listener

`server.serve(host, port)` returns the `websockets` server, to use with `async with`. It sets the message size limit to `max_bytes` and refuses a disallowed browser `Origin` with HTTP 403 before the upgrade. Extra keyword arguments go to `websockets.asyncio.server.serve`, for example `ssl=` or `ping_interval=`.

If you start `websockets` yourself, pass `server.handle` as the handler, and also `process_request=server.process_request` and `max_size=server.max_bytes`:

```python
from websockets.asyncio.server import serve

async with serve(server.handle, "127.0.0.1", 8080,
                 process_request=server.process_request,
                 max_size=server.max_bytes):
    ...
```

Without `process_request`, `handle` still closes a disallowed origin with code 1008, but only after the upgrade. The server ignores the URL path, so any path works, which helps behind a reverse proxy.

### Handlers

A handler is called as `handler(ctx, payload)`. It may be a function or a coroutine function.

```python
async def lookup(ctx, payload):
    row = await db.fetch_user(payload["id"])        # your own async code
    return {"user": row}

server.on("lookup", lookup)
```

- **Return a value** to send a `reply` frame back to the sender. Return `None` to send nothing.
- **Acknowledgement:** when the client asked for one, the server sends it after the handler returns.
- **Exceptions** are logged. The connection is closed with code 4004 and the `on_error` hook runs. Validate payloads and return an error reply instead of raising, if you do not want to drop the client.
- **Unknown events** close the connection with 4003, unless `mock=True`.
- **Blocking code:** a plain function runs on the event loop and delays every connection. Do slow work in a coroutine, or move it to a thread with `asyncio.to_thread`.
- **Payload types:** objects arrive as `dict`, arrays as `list`. MessagePack may also deliver `bytes`, which cannot be re-sent over the JSON serializer.

Validating a payload and replying with an error:

```python
def say(ctx, payload):
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not 0 < len(text) <= 500:
        return {"error": "text must be 1-500 characters"}
    ctx.broadcast("say", {"from": ctx.conn_id, "text": text})
```

### Hooks

```python
server.on_connect(lambda ctx, identity: print("hello", ctx.conn_id))
server.on_disconnect(lambda ctx, identity: print("bye", ctx.conn_id))
server.on_error(lambda ctx, kind, detail: print("problem", kind, detail))
```

`kind` is one of `bad_frame`, `unknown_event`, `handler_error`, `unknown_namespace` or `recovery_disabled`. Hooks may be functions or coroutine functions. Exceptions inside them are logged and never reach the connection. With recovery on, `on_disconnect` fires when the socket closes, even though the session lives on for the recovery window.

### Context

Every handler receives a `Context` for the connection and namespace that triggered it.

| Member | Purpose |
| --- | --- |
| `ctx.conn_id` | The numeric connection id. |
| `ctx.namespace` | The namespace of this event. |
| `ctx.identity()` | The identity your auth callback returned. |
| `ctx.join(room)`, `ctx.leave(room)` | Enter or leave a room in this namespace. |
| `ctx.rooms()`, `ctx.members_of(room)` | This connection's rooms, or the member ids of a room. |
| `ctx.send_to_self(event, payload)` | Send to the current connection. |
| `ctx.send_to(conn_id, event, payload)` | Send to another connection. |
| `ctx.broadcast(event, payload)` | Send to every member of the namespace. Returns the number of sends. |
| `ctx.broadcast_to_room(room, event, payload)` | Send to one room. |
| `ctx.close(code)` | Close the connection. |

### Server options

| Option | Default | Meaning |
| --- | --- | --- |
| `app_token` | none | Required unless `mock=True`. 32 to 256 characters from `A-Za-z0-9._~-`. |
| `allowed_origins` | `[]` | Allowed browser origins. A request from another origin gets HTTP 403. |
| `auth_timeout` | 5.0 s | How long a browser has to send its first `auth` frame. |
| `auth_cb` | none | Optional user-level check. See [Authentication](#authentication). |
| `serializer` | `msgpack` | `msgpack` or `json`. |
| `max_bytes` | 65536 | Largest accepted frame. |
| `recovery` | `False` | Keep sessions for resuming clients. |
| `recovery_window` | 120.0 s | How long a dropped session is kept. |
| `recovery_buffer_limit` | 1000 | Frames buffered for an offline client. Overflow discards the session. |
| `mock` | `False` | Skips authentication and ignores unknown events. For local development only. |

### Shutting down

```python
await server.close()     # closes every connection with 1001 and discards all sessions
```

A client that cannot keep up (its queue of 256 frames is full) is closed with 1013, so that it cannot stall broadcasts. Keepalive pings are handled by `websockets`.

## Client guide

```python
import asyncio

from rennari import Client


async def main():
    client = Client("ws://127.0.0.1:8080", app_token=TOKEN)
    client.on("chat", lambda payload: print("chat:", payload))

    await client.connect()
    await client.emit("chat", {"text": "hello"})
    ack = await client.emit_with_ack("ping", {"n": 1})
    code = await client.wait_closed()
```

### Client API

| Call | Purpose |
| --- | --- |
| `Client(url, **options)` | Create a client. |
| `client.on(event, handler)` | Handle an event in the default namespace. Handlers may be functions or coroutine functions. |
| `client.of("/chat")` | A namespace handle with its own `on`, `emit` and `emit_with_ack`. |
| `await client.connect()` | Connect and log in. Resumes the previous session when the client holds one. |
| `await client.emit(event, payload)` | Send without waiting. |
| `await client.emit_with_ack(event, payload, timeout=, retries=)` | Send and wait for the acknowledgement. |
| `await client.wait_closed()` | Wait until the connection ends and return its close code. |
| `await client.disconnect()` | Close normally. |
| `client.session_id`, `client.last_offset` | The recovery session id and the highest frame offset seen. |
| `client.close_code`, `client.connected` | The last close code, and whether a connection is open. |

### Client options

| Option | Default | Meaning |
| --- | --- | --- |
| `app_token` | none | Sent as the `X-Rennari-App-Token` header. |
| `token` | none | The user token, sent as `Authorization: Bearer <token>`. |
| `serializer` | `msgpack` | Must match the server. |
| `max_bytes` | 65536 | Largest accepted frame. |
| `ack_timeout` | 5.0 s | Wait per attempt for an acknowledgement. |
| `retries` | 3 | Extra attempts after the first send. `0` means none. |
| `extra_headers` | none | Extra handshake headers. |

### Reconnecting by hand

The client does not reconnect on its own yet. A simple loop that also resumes the session:

```python
async def run_forever(client):
    delay = 1.0
    while True:
        try:
            await client.connect()          # resumes the session when there is one
            delay = 1.0
            code = await client.wait_closed()
            if code == 4001:
                raise SystemExit("login failed: check TOKEN_APP")
        except (ConnectionError, OSError):
            pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30.0)
```

Calling `emit` while disconnected raises `ConnectionError`. There is no offline outbox.

## Browsers and JSON

**A browser client must use the JSON serializer.** Set `serializer="json"` on the server (or `SERIALIZER: json` in `server.yml`). A server uses one serializer for all of its connections, so a server that serves browsers speaks JSON to every client, and its Python clients must pass `serializer="json"` as well.

Browsers differ from other clients in four ways:

1. **No custom headers.** A browser cannot set `X-Rennari-App-Token`. It sends the token in a first `auth` frame instead.
2. **Frames are JSON.** Each frame is a JSON object. The server accepts it as a text or a binary message.
3. **The server sends binary messages.** Set `ws.binaryType = "arraybuffer"` and decode each message as UTF-8 JSON.
4. **Origin checks apply.** Set `allowed_origins` to your site.

Server setup for browsers, with a real user check:

```python
async def verify(info):
    user = await lookup_user(info.token)   # your own check of the user's token
    if user is None:
        return None                        # rejects the connection with 4001
    return {"id": user.id}


server = Server(
    app_token=APP_TOKEN,
    allowed_origins=["https://app.example.com"],
    serializer="json",
    auth_cb=verify,
)
```

### A minimal browser example

```js
const ws = new WebSocket("wss://app.example.com/ws");
ws.binaryType = "arraybuffer";

const decoder = new TextDecoder();
let nextId = 0;

function send(event, data, extra = {}) {
  ws.send(JSON.stringify({ e: event, d: data, ...extra }));
}

ws.onopen = () => {
  // The first message must be the auth frame.
  send("auth", { app_token: APP_TOKEN, token: userToken });
  send("chat", { text: "hello" });
  send("ping", { n: 1 }, { id: ++nextId });          // asks for an acknowledgement
};

ws.onmessage = (message) => {
  const frame = JSON.parse(decoder.decode(message.data));
  switch (frame.e) {
    case "rennari_ack": console.log("acknowledged", frame.d.id); break;
    case "reply":       console.log("reply", frame.d); break;
    case "chat":        console.log("chat", frame.d); break;
  }
};

ws.onclose = (event) => {
  if (event.code === 4001) console.error("login failed");
};
```

### A browser client with reconnect and resume

This keeps the session id and the last offset, and sends `rennari_resume` after every reconnect. It needs `recovery=True` on the server.

```js
class RennariBrowser {
  constructor(url, { appToken, token }) {
    this.url = url; this.appToken = appToken; this.token = token;
    this.handlers = new Map(); this.pending = new Map();
    this.nextId = 0; this.retry = 0;
    this.sessionId = null; this.lastOffset = -1;
    this.decoder = new TextDecoder();
  }

  on(event, handler) { this.handlers.set(event, handler); return this; }

  connect() {
    const ws = (this.ws = new WebSocket(this.url));
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      this.retry = 0;
      this.send("auth", { app_token: this.appToken, token: this.token });
      if (this.sessionId) {
        this.send("rennari_resume", { session_id: this.sessionId, offset: this.lastOffset });
      }
    };

    ws.onmessage = (message) => this.receive(JSON.parse(this.decoder.decode(message.data)));

    ws.onclose = (event) => {
      for (const call of this.pending.values()) call.reject(new Error("connection closed"));
      if (event.code === 4001) return;                       // wrong token: do not retry
      const delay = Math.min(1000 * 2 ** this.retry++, 15000);
      setTimeout(() => this.connect(), delay);
    };
  }

  send(event, data, extra = {}) {
    this.ws.send(JSON.stringify({ e: event, d: data, ...extra }));
  }

  emitWithAck(event, data) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.send(event, data, { id });
    }).finally(() => this.pending.delete(id));
  }

  receive(frame) {
    if (typeof frame.o === "number" && frame.o > this.lastOffset) this.lastOffset = frame.o;
    switch (frame.e) {
      case "rennari_session": this.sessionId = frame.d.id; return;
      case "rennari_resumed": this.sessionId = frame.d.session_id; return;
      case "rennari_resume_failed": this.sessionId = null; this.lastOffset = -1; return;
      case "rennari_nsp_ok": return;
      case "rennari_ack": {
        const call = this.pending.get(frame.d.id);
        if (call) call.resolve(frame.d);
        return;
      }
    }
    const handler = this.handlers.get(frame.e);
    if (handler) handler(frame.d);
  }
}
```

Notes for browser code:

- **The app token is visible to anyone who loads your page.** It keeps strangers' scripts and other sites out, together with `allowed_origins`, but it cannot identify a user. Put real user authentication in `auth_cb`, using the `token` field, and keep that token short-lived.
- **Serve over TLS.** Use `wss://`, with a proxy that terminates TLS in front of the server. See [Deployment](#deployment).
- **Never put a token in the URL.** URLs end up in logs and browser history.
- **Namespaces and rooms:** send `{"e":"rennari_nsp","d":{"name":"/chat"}}` and wait for `rennari_nsp_ok`, then add `"n":"/chat"` to frames for that namespace.
- **Numbers:** ids and offsets may be integers or decimal strings such as `"7"`. Booleans and floats are rejected.

## Authentication

Every connection passes two layers, in this order, before any handler can run.

### Layer 1: the app token (required)

A shared secret of 32 to 256 characters from `A-Za-z0-9._~-`. It is compared in constant time (`hmac.compare_digest`). `Server(...)` raises `ValueError` if it is missing or malformed, unless `mock=True`.

| Client | How it sends the app token |
| --- | --- |
| Python, Go, Rust, Node.js, Perl | The `X-Rennari-App-Token` header during the handshake. It is the raw token, not a Bearer token. |
| Browser | A first message: the frame `{"e":"auth","d":{"app_token":"...","token":"..."}}`. |

If the first frame does not arrive within `auth_timeout`, or it is not an `auth` frame, or the token is wrong, the server closes the socket with code **4001**. Nothing else runs first.

### Layer 2: your callback (optional)

`auth_cb` runs after the app token is accepted. It may be a function or a coroutine function:

```python
def auth(info):
    # info.request     the handshake request (path, headers)
    # info.connection  the WebSocket connection
    # info.token       the bearer token, from "Authorization: Bearer" or the auth frame's "token"
    # info.auth        the other fields of the auth frame (app_token removed)
    return {"id": "user-42"}
```

- Return an **identity**. It is available later as `ctx.identity()`.
- Return `None`, or raise, to reject the connection with 4001.
- Without a callback, every connection gets an empty identity (`{}`).

Python clients send the user token with the `token` option, which becomes `Authorization: Bearer <token>`:

```python
client = Client("wss://app.example.com", app_token=APP_TOKEN, token=user_token)
```

**Recovery and identity:** a session can only be resumed by a connection whose identity equals the session's identity. When you turn recovery on, return a stable, unique identity (such as the user id) from `auth_cb`. With the default empty identity, any client that knows a session id could resume it.

### Origin check

With `allowed_origins` set, a request that carries a different `Origin` header gets HTTP 403 before the upgrade. Requests without an `Origin` header, such as Python clients, are not affected. If you leave `allowed_origins` empty, the server logs a warning and does not check origins.

## Namespaces and rooms

A **namespace** is a separate event space inside one socket, named like a path (`/chat`). The default namespace is `/`. A **room** is a named group inside a namespace.

### A small chat room

Server:

```python
def join(ctx, payload):
    room = payload.get("room") if isinstance(payload, dict) else None
    if not isinstance(room, str) or not room:
        return {"error": "room required"}
    ctx.join(room)
    ctx.broadcast_to_room(room, "joined", {"who": ctx.conn_id})
    return {"room": room, "members": ctx.members_of(room)}


def say(ctx, payload):
    for room in ctx.rooms():
        ctx.broadcast_to_room(room, "say", {"who": ctx.conn_id, "text": payload.get("text")})


chat = server.namespace("/chat")
chat.on("join", join)
chat.on("say", say)
```

Client:

```python
chat = client.of("/chat")
chat.on("joined", lambda p: print("joined:", p))
chat.on("say", lambda p: print("say:", p))

await client.connect()
info = await chat.emit_with_ack("join", {"room": "lobby"})
await chat.emit("say", {"text": "hi"})
```

Rules:

- A client joins a namespace with the `rennari_nsp` event. `client.of` does this for you, also after `connect()`.
- Sending an event to a namespace the connection has not joined closes it with 4005. So does joining a namespace that does not exist on the server.
- `join` and `leave` change the membership of the current connection. Rooms disappear when empty. Membership ends when the connection ends, unless recovery keeps the session.
- Names are validated: namespaces look like `/chat` (up to 64 characters from `A-Za-z0-9_.:/-`). Event names use 1 to 64 characters from `A-Za-z0-9_.:-`.

## Acknowledgements

`emit_with_ack` sends the event with a numeric id and waits for a `rennari_ack` frame with that id:

```python
ack = await client.emit_with_ack("ping", {"n": 1}, timeout=2.0, retries=1)
```

- The server sends the acknowledgement after the handler finishes. If the handler returned a value, the `reply` frame arrives first.
- If no acknowledgement arrives within the timeout, the client sends the same frame again with the **same id**, up to `retries` times. After that it raises `TimeoutError`.
- If the connection drops, waiting calls raise `ConnectionError` immediately.
- Delivery is at least once with retries, so make handlers safe to run twice for the same id.

## Session recovery

With `recovery=True`:

1. The server sends a `rennari_session` frame with a session id when a client connects.
2. Every event frame the server sends carries a growing **offset** (`o`).
3. When the socket drops, the session stays for `recovery_window` seconds. The connection keeps its namespaces and rooms, and everything sent to it is buffered, up to `recovery_buffer_limit` frames.
4. A new connection logs in again and sends `rennari_resume` with the session id and the last offset it saw. The Python client does this on its own when you call `connect()` again.
5. The server checks that the identity matches, replays every buffered frame with a higher offset, then sends `rennari_resumed`.
6. If the session is unknown, expired or discarded, the server answers `rennari_resume_failed`. The client forgets the session and carries on as a new one.

Example, with a client that drops and returns:

```python
await client.connect()
...                                  # connection drops here
await client.connect()               # resumes and replays what was missed
print(client.session_id, client.last_offset)
```

If the buffer overflows, the session is discarded and the client has to start over. Recovery state lives in memory in one process, so it does not survive a server restart and does not work across several server processes without sticky routing.

## Wire protocol

A frame is a map with these keys:

| Key | Meaning |
| --- | --- |
| `e` | Event name. Required. |
| `d` | Payload. Required, but may be `null`. |
| `id` | Acknowledgement id. Optional, a non-negative integer. |
| `o` | Offset, set by the server when recovery is on. Optional, a non-negative integer. |
| `n` | Namespace. Omitted for `/`. |

```json
{"e":"chat","d":{"text":"hello"},"n":"/chat","id":7}
```

Rules:

- A frame larger than `max_bytes` (64 KiB by default) is rejected.
- A frame that is not a map, lacks `e` or `d`, or has an invalid event name, id, offset or namespace closes the connection with 4002. JSON constants such as `NaN` are rejected.
- Ids and offsets may be integers or decimal strings (`"7"`, `"0007"`), up to 2^63 - 1.
- MessagePack and JSON carry the same structure. The server never mixes them on one connection.
- The server always sends binary WebSocket messages, whichever serializer is used.

Control events used by the protocol:

| Event | Direction | Meaning |
| --- | --- | --- |
| `auth` | client to server | First message of a browser: `app_token`, optional `token` and other fields. |
| `rennari_session` | server to client | The session id, when recovery is on. |
| `rennari_nsp` | client to server | Join a namespace: `{"name":"/chat"}`. |
| `rennari_nsp_ok` | server to client | The join succeeded. |
| `rennari_resume` | client to server | `{"session_id":"...","offset":N}`. |
| `rennari_resumed` | server to client | Resume succeeded. Buffered frames came before it. |
| `rennari_resume_failed` | server to client | The session cannot be resumed. |
| `rennari_ack` | server to client | `{"id":N}`, the acknowledgement. |
| `reply` | server to client | The value a handler returned. |

You can use the codec on its own, for tools and tests:

```python
from rennari import encode, decode

data = encode("chat", {"text": "hi"}, serializer="json", id=7, namespace="/chat")
frame = decode(data, serializer="json")
print(frame.event, frame.data, frame.id, frame.namespace)
```

## Close codes and errors

| Code | Meaning |
| --- | --- |
| 1001 | Server shutting down. |
| 1008 | Origin not allowed (only when `process_request` is not used). |
| 1009 | A message was larger than the size limit. |
| 1013 | Client too slow: its queue was full. |
| 4001 | Authentication failed: wrong or missing token, timeout, or the callback rejected it. |
| 4002 | Bad frame. |
| 4003 | Unknown event. |
| 4004 | A handler raised an exception. |
| 4005 | Unknown or unjoined namespace. |
| 4006 | Recovery is disabled but the client tried to resume. |

Exceptions raised by the Python client:

| Exception | When |
| --- | --- |
| `ConnectionError` | `emit` while disconnected, a refused handshake (with the HTTP status), or the connection dropped before an acknowledgement. |
| `TimeoutError` | No acknowledgement after all retries. |
| `ProtocolError` | An invalid event name, id, offset or namespace, or a payload that cannot be serialized. |
| `RuntimeError` | `connect()` while already connected. |

## Deployment

Run the server on a local port and put a reverse proxy with TLS in front of it.

### nginx

```nginx
server {
    listen 443 ssl;
    server_name app.example.com;

    # ssl_certificate and ssl_certificate_key go here

    location /ws {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 120s;
    }
}
```

Browsers then connect to `wss://app.example.com/ws`. Keep `proxy_read_timeout` above the keepalive ping interval of `websockets` (20 seconds by default).

### systemd

```ini
[Unit]
Description=Rennari server
After=network.target

[Service]
User=rennari
WorkingDirectory=/srv/my_chat
ExecStart=/srv/my_chat/.venv/bin/python server.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Make `server.yml` owned by the `rennari` user with mode 0600.

### Scaling

Sessions, rooms and namespaces live in the memory of one process. To run several processes, route each client to the same process (sticky routing) and do not rely on `ctx.broadcast` to reach clients on other processes.

## Testing your application

Start a real server on a free port inside a test. With `pytest-asyncio` in `auto` mode:

```python
from rennari import Client, Server

TOKEN = "test-only-application-token-1234567890"


async def test_ping():
    server = Server(app_token=TOKEN, allowed_origins=["https://app.example.com"])
    server.on("ping", lambda ctx, payload: {"pong": payload})

    async with server.serve("127.0.0.1", 0) as running:
        port = running.sockets[0].getsockname()[1]

        client = Client(f"ws://127.0.0.1:{port}", app_token=TOKEN)
        replies = []
        client.on("reply", replies.append)

        await client.connect()
        await client.emit_with_ack("ping", {"n": 1}, timeout=2, retries=0)
        await client.disconnect()

    assert replies == [{"pong": {"n": 1}}]


async def test_wrong_token_is_rejected():
    server = Server(app_token=TOKEN, allowed_origins=["https://app.example.com"])
    async with server.serve("127.0.0.1", 0) as running:
        port = running.sockets[0].getsockname()[1]
        client = Client(f"ws://127.0.0.1:{port}", app_token="another-application-token-1234567890ab")
        await client.connect()
        assert await client.wait_closed() == 4001
```

Use `mock=True` only in tests where login is not the subject.

## Security checklist

- Use a random token of at least 32 characters. The generator makes one for you.
- Keep the token in a private file (mode 0600). Do not commit it. Never put it in a URL, an environment variable or a command-line argument.
- Run behind TLS (`wss://`).
- Set `allowed_origins` for browser deployments.
- Put real user authentication in `auth_cb`, and return a stable identity if recovery is on.
- Never enable `mock` in production. There is no automatic guard against it.
- Keep `max_bytes` as low as your payloads allow, and validate every payload in your handlers.
- The library does not rate-limit. Add per-connection limits in your handlers or at a reverse proxy.
- Rotate the token by changing it in the server and client files and restarting both.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `Server(...)` raises `ValueError` about `app_token` | The token is missing, shorter than 32 characters, or has characters outside `A-Za-z0-9._~-`. |
| Connection opens, then closes with 4001 | Wrong token, no `auth` frame within 5 seconds, or `auth_cb` returned `None` or raised. |
| Handshake fails with HTTP 403 | The browser's `Origin` is not in `allowed_origins`. |
| Browser sees unreadable binary data | Set `ws.binaryType = "arraybuffer"` and decode with `TextDecoder`. |
| Close code 4002 from a browser | The server is on MessagePack. Set the serializer to `json` on the server and the Python clients. |
| Close code 4003 | The event has no handler. Check the name and the namespace. |
| Close code 4004 | A handler raised. Read the server log and validate the payload. |
| Close code 4005 | The namespace was not joined first, or it is not registered on the server. |
| `emit_with_ack` raises `TimeoutError` | The server did not answer in time, or the event name is wrong. Raise `timeout` or `retries`. |
| `rennari_resume_failed` after reconnecting | The session expired, was discarded by an overflow, or the identity differs. |
| Generated config refused: "must be private" | Run `chmod 600` on the YAML file. |
| Generated config refused: "unknown keys" | A key in the YAML file is misspelled. |
| The server stops answering while a handler runs | A plain function is blocking the event loop. Use a coroutine or `asyncio.to_thread`. |
| `ModuleNotFoundError: No module named 'yaml'` in a generated project | Run `pip install -r requirements.txt` inside the project's virtual environment. |

## FAQ

**Can I use it without the generator?** Yes. See [Build a server and a client by hand](#build-a-server-and-a-client-by-hand).

**Does a Python client work with the Node, Perl, Rust or Go server?** Yes, if both sides use the same serializer and the same app token. The wire format is the same.

**Why does the client connect and then close with 4001?** The WebSocket handshake succeeds first. The server then checks the token and closes with 4001. Read the code with `await client.wait_closed()`.

**Can handlers be async?** Yes. Handlers, hooks and `auth_cb` may all be coroutine functions.

**Is there a rate limit?** No. Add one in your handlers or at the proxy.

**Can I send binary data?** Over MessagePack, `bytes` payloads work. Over JSON they cannot be serialized, so browsers should send base64 text.

**What happens to messages sent while a client is offline?** With `recovery=True` they are buffered for `recovery_window` seconds, up to `recovery_buffer_limit` frames. Without recovery they are dropped.

## Development

```sh
pip install -e ".[dev]"
pytest
```

The tests start real servers on a local port, so they need no network. To try the generator from a checkout, run `python -m rennari generate lite_app demo --path .` in an empty folder and delete the `demo` folder afterwards.

## License

MIT. See [LICENSE](LICENSE).
