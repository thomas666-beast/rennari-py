"""Starts the server: python -m server"""

import argparse
import asyncio
import logging
import sys

from rennari import Server

import config
from server.events import register


async def main(path: str) -> None:
    cfg = config.load_server(path)

    srv = Server(
        app_token=cfg.token_app,
        allowed_origins=cfg.allowed_origins,
        recovery=cfg.recovery,
        serializer=cfg.serializer,
    )
    register(srv)

    async with srv.serve(cfg.host, cfg.port):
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
