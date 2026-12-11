def register(server) -> None:
    def ping(ctx, payload):
        # Returning a value sends it back to the sender as a "reply" frame.
        return {"pong": payload}

    server.on("ping", ping)
