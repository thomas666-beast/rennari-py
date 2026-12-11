"""Client-side event handlers."""

import logging


def register(client) -> None:
    client.on("reply", lambda payload: logging.info("reply: %s", payload))
    client.on("chat", lambda payload: logging.info("chat: %s", payload))
