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


_VALUE_TYPES = {
    MessageCommand.CHANGE: dict,
    MessageCommand.CLOCK: type(None),
    MessageCommand.PEER_ADDED: str,
    MessageCommand.PEER_LEFT: type(None),
}


@dataclass(frozen=True, slots=True)
class Message:
    author: str
    lamport: int
    command: MessageCommand
    value: dict | str | None = None

    def to_dict(self) -> dict:
        return {
            "author": self.author,
            "lamport": self.lamport,
            "command": self.command.value,
            "value": self.value,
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
        if not isinstance(value, _VALUE_TYPES[command]):
            raise WireError(f"damaged message: {command} with value {value!r}")
        return cls(author, lamport, command, value)
