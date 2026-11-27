# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Scenarios as stored: named sets of constant values for input cells of a sheet."""

from dataclasses import dataclass

from ..base.address import cell_name, parse_cell


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    # ((row, col), canonical raw constant) per changing cell, in input order
    cells: tuple[tuple[tuple[int, int], str], ...]
    comment: str = ""
    user: str = ""
    locked: bool = True  # "Prevent changes" while the sheet is protected
    hidden: bool = False  # not listed while the sheet is protected

    @property
    def positions(self) -> list[tuple[int, int]]:
        return [pos for pos, _raw in self.cells]

    def to_dict(self) -> dict:
        out: dict = {
            "name": self.name,
            "cells": [[cell_name(*pos), raw] for pos, raw in self.cells],
        }
        for key, default in (("comment", ""), ("user", ""), ("locked", True), ("hidden", False)):
            if getattr(self, key) != default:
                out[key] = getattr(self, key)
        return out

    @classmethod
    def from_dict(cls, data: dict) -> Scenario:
        return cls(
            str(data["name"]),
            tuple((parse_cell(name), str(raw)) for name, raw in data.get("cells", [])),
            str(data.get("comment", "")),
            str(data.get("user", "")),
            bool(data.get("locked", True)),
            bool(data.get("hidden", False)),
        )
