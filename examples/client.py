import asyncio
import sys

from rennari.client import Client


async def main():
    port = sys.argv[1] if len(sys.argv) > 1 else "3000"
    url = f"ws://127.0.0.1:{port}/?token=alice-token"

    c = Client(url, ack_timeout=2.0, retries=1)

    c.on("connect", lambda p: None)  # not fired by client, placeholder
    c.on("chat", lambda p: print("[client] chat", p))
    c.on("pong", lambda p: print("[client] pong", p))
    c.on("reply", lambda p: print("[client] reply", p))

    chat = c.of("/chat")
    chat.on("hello_back", lambda p: print("[client] hello_back", p))

    await c.connect()
    print("[client] connected")

    await asyncio.sleep(0.2)
    print("[client] session", c.session_id)

    await c.emit("chat", {"room": "lobby", "text": "hello from python"})
    await chat.emit("hello", {"n": 1})

    ack = await c.emit_with_ack("ping", {"n": 42})
    print("[client] ack", ack)

    await asyncio.sleep(0.3)
    await c.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
