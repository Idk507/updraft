"""One answer to one Confirm card: good for one execution of exactly the command the card showed (INV-5)."""

from __future__ import annotations

from updraft_protocol import Command


class Approval:
    def __init__(self, command: Command) -> None:
        self.command = command.model_copy(deep=True)  # as shown, whatever happens to the original
        self._used = False

    def take(self, command: Command) -> bool:
        """Use it up for ``command``. False if it was used before or was given for something else."""
        if self._used or command != self.command:
            return False
        self._used = True
        return True
