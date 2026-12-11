"""The client."""

import argparse
import asyncio
import logging
import sys

from rennari import Client

import config

async def main(path: str) -> None:
    cfg = config.load_client(path)
    client = Client(cfg.url, app_token=cfg.token_app, serializer=cfg.serializer)
    client.on("reply", lambda payload: logging.info("reply: %s", payload))
    client.on("chat", lambda payload: logging.info("chat: %s", payload))

    await client.connect()
    try:
        ack = await client.emit_with_ack("ping", {"n": 1})
        logging.info("ping acknowledged: %s", ack)
        await client.emit("chat", {"text": "hello"})
        code = await client.wait_closed()
    except (ConnectionError, TimeoutError):
        code = await client.wait_closed()
    finally:
        await client.disconnect()

    if code == 4001:
        sys.exit("login failed (4001): check that TOKEN_APP matches the server")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="__CLIENT_CONFIG__", help="private client YAML file")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.config))
    except config.ConfigError as e:
        sys.exit(f"error: {e}")
    except KeyboardInterrupt:
        pass
