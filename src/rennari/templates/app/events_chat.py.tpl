def register(server) -> None:
    def chat(ctx, payload):
        ctx.broadcast("chat", payload)

    server.on("chat", chat)
