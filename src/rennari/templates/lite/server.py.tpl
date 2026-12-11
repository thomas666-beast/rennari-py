"""The server. Add your own event handlers below."""

import argparse
import asyncio
import logging
import sys

from rennari import Server

import config


def ping(ctx, payload):
    # Returning a value sends it back to the sender as a "reply" frame.
    return {"pong": payload}


def chat(ctx, payload):
    ctx.broadcast("chat", payload)


async def main(path: str) -> None:
    cfg = config.load_server(path)

    server = Server(
        app_token=cfg.token_app,
        allowed_origins=cfg.allowed_origins,
        recovery=cfg.recovery,
        serializer=cfg.serializer,
    )
    server.on("ping", ping)
    server.on("chat", chat)

    async with server.serve(cfg.host, cfg.port):
        logging.info("listening on ws://%s:%d", cfg.host, cfg.port)
        await asyncio.Future()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="__SERVER_CONFIG__", help="private server YAML file")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.config))
    except config.ConfigError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass
