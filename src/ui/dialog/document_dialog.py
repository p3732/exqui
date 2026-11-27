# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Base class of dialogs that stay current with the window's document while open."""

from gi.repository import Adw


class DocumentDialog(Adw.Dialog):
    """Calls on_document_changed() after each document change (edit, undo, redo) until closed.
    Subclass templates: `template $ExquiXDialog: $ExquiDocumentDialog`."""

    __gtype_name__ = "ExquiDocumentDialog"

    def __init__(self, window, **kwargs):
        super().__init__(**kwargs)
        self.window = window
        self.document = window.document
        self.workbook = window.workbook
        self._listener = self.document.connect(
            "changed", lambda _doc, _cs: self.on_document_changed()
        )
        self.connect("closed", self._on_closed)

    def on_document_changed(self) -> None:
        """Update the shown state from the document."""

    def _on_closed(self, _dialog) -> None:
        if self._listener:
            self.document.disconnect(self._listener)
            self._listener = 0
