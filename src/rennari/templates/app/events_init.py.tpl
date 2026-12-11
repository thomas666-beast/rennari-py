"""One module per server event. Register each one here."""

from . import chat, ping


def register(server) -> None:
    ping.register(server)
    chat.register(server)
