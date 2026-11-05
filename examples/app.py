import asyncio
import logging
import os

from websockets.asyncio.server import serve as ws_serve

from rennari.server import Server

TOKENS = {
    "alice-token": {"id": "alice", "userId": 1, "name": "alice"},
    "bob-token": {"id": "bob", "userId": 2, "name": "bob"},
}


async def main():
    logging.basicConfig(level=logging.INFO, format="[server] %(message)s")

    async def auth(ws):
        path = ws.request.path
        token = None
        if "?" in path:
            for part in path.split("?", 1)[1].split("&"):
                if part.startswith("token="):
                    token = part[6:]
                    break
        return TOKENS.get(token)

    srv = Server(auth_cb=auth, recovery=True)

    srv.on_connect(lambda ctx, identity: logging.info("connect conn=%d identity=%s", ctx.conn_id, identity))

    srv.on_disconnect(lambda ctx, identity: logging.info("disconnect conn=%d identity=%s", ctx.conn_id, identity))

    def chat_handler(ctx, p):
        room = p.get("room")
        ctx.join(room)
        ctx.broadcast_to_room(
            room,
            "chat",
            {"room": room, "from": ctx.conn_id, "text": p.get("text", "")},
        )
        return None

    srv.on("chat", chat_handler)

    srv.on("ping", lambda ctx, p: (ctx.send_to_self("pong", {"got": p}), None)[1])

    srv.on("whoami", lambda ctx, p: {"userId": 1, "name": "alice"})

    srv.namespace("/chat").on(
        "hello",
        lambda ctx, p: (
            ctx.send_to_self("hello_back", {"from": ctx.namespace, "got": p}),
            None,
        )[1],
    )

    port = int(os.environ.get("PORT", "3000"))
    async with ws_serve(srv.handle, "127.0.0.1", port) as server:
        logging.info("listening on ws://127.0.0.1:%d/", port)
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
