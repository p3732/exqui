# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Communication message with a  `Session` of a shared document."""

import enum
from dataclasses import dataclass

from .codec import WireError


class MessageCommand(enum.StrEnum):
    CHANGE = "change"  # value: codec data of a document command
    CLOCK = "clock"  # next changes sort after `lamport`, value: None
    PEER_ADDED = "peer_added"  # value: new peer, changes sort after `lamport`
    PEER_LEFT = "peer_left"  # the author's last message
    NETWORK_SPLIT = "network_split"  # value: `NetworkSplit`


@dataclass(frozen=True, slots=True)
class NetworkSplit:
    """Drop `dropped` in favor of the message's author."""

    dropped: str
    latest: int  # `dropped`'s latest message the author has

    def to_dict(self) -> dict:
        return {"dropped": self.dropped, "latest": self.latest}

    @classmethod
    def from_dict(cls, data: object) -> NetworkSplit:
        try:
            dropped, latest = data["dropped"], data["latest"]
        except (KeyError, TypeError) as e:
            raise WireError(f"damaged network split: {e}") from e
        if not isinstance(dropped, str) or type(latest) is not int or latest < 0:
            raise WireError(f"damaged network split: {data!r}")
        return cls(dropped, latest)


_VALUE_TYPES = {
    MessageCommand.CHANGE: dict,
    MessageCommand.CLOCK: type(None),
    MessageCommand.PEER_ADDED: str,
    MessageCommand.PEER_LEFT: type(None),
}
_VALUE_STRUCTS = {MessageCommand.NETWORK_SPLIT: NetworkSplit}


@dataclass(frozen=True, slots=True)
class Message:
    author: str
    lamport: int
    command: MessageCommand
    value: dict | str | NetworkSplit | None = None

    def to_dict(self) -> dict:
        match self.value:
            case NetworkSplit():
                value = self.value.to_dict()
            case _:
                value = self.value
        return {
            "author": self.author,
            "lamport": self.lamport,
            "command": self.command.value,
            "value": value,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Message:
        try:
            author, lamport = data["author"], data["lamport"]
            command, value = MessageCommand(data["command"]), data.get("value")
        except (AttributeError, KeyError, TypeError, ValueError) as e:
            raise WireError(f"damaged message: {e}") from e
        if not isinstance(author, str) or type(lamport) is not int or lamport < 0:
            raise WireError(f"damaged message: author {author!r}, lamport {lamport!r}")
        if struct := _VALUE_STRUCTS.get(command):
            value = struct.from_dict(value)
        elif not isinstance(value, _VALUE_TYPES[command]):
            raise WireError(f"damaged message: {command} with value {value!r}")
        return cls(author, lamport, command, value)
