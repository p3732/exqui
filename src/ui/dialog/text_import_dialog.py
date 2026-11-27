# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Pick an unclear text file's encoding/delimiter (fileio.csv_io), with column preview."""

from gi.repository import Adw, GObject, Gtk

from ...core.fileio import csv_io

PREVIEW_ROWS = 12
PREVIEW_BYTES = 16 * 1024
COLUMN_WIDTH = 18  # max characters per preview column


def delimiter_label(delimiter: str) -> str:
    return {
        ",": _("Comma"),
        ";": _("Semicolon"),
        "\t": _("Tab"),
        "|": _("Vertical Bar"),
    }[delimiter]


def table_text(rows: list[list[str]]) -> str:
    """Rows as aligned columns for a monospace preview."""
    cells = [[" ".join(f.split()) for f in row] for row in rows]  # flatten in-field line breaks
    n = max((len(row) for row in cells), default=0)
    widths = [
        min(COLUMN_WIDTH, max((len(row[i]) for row in cells if i < len(row)), default=0))
        for i in range(n)
    ]

    def fit(text: str, width: int) -> str:
        return (text[: width - 1] + "…" if len(text) > width else text).ljust(width)

    return "\n".join(
        " │ ".join(fit(row[i] if i < len(row) else "", widths[i]) for i in range(n)).rstrip()
        for row in cells
    )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/text_import_dialog.ui")
class TextImportDialog(Adw.Dialog):
    """encoding None: not UTF-8, candidates offered most plausible first. delimiters: ranked,
    first preselected. Emits "chosen" (encoding, delimiter)."""

    __gtype_name__ = "ExquiTextImportDialog"
    __gsignals__ = {"chosen": (GObject.SignalFlags.RUN_FIRST, None, (str, str))}

    window_title: Adw.WindowTitle = Gtk.Template.Child()
    group: Adw.PreferencesGroup = Gtk.Template.Child()
    encoding_row: Adw.ComboRow = Gtk.Template.Child()
    delimiter_row: Adw.ComboRow = Gtk.Template.Child()
    preview: Gtk.TextView = Gtk.Template.Child()

    def __init__(
        self, name: str, data: bytes, encoding: str | None, delimiters: list[str], **kwargs
    ):
        super().__init__(**kwargs)
        self.data = data[:PREVIEW_BYTES]
        self.window_title.set_subtitle(name)
        self.codecs = [encoding] if encoding else csv_io.guesses(data)
        self.delimiters = delimiters
        self.encoding_row.set_visible(encoding is None)
        labels = [csv_io.encoding_label(c) for c in self.codecs] if encoding is None else [encoding]
        self.encoding_row.set_model(Gtk.StringList.new(labels))
        self.delimiter_row.set_model(Gtk.StringList.new([delimiter_label(d) for d in delimiters]))
        if encoding is None:
            self.group.set_description(
                _(
                    "The file is not in UTF-8. Choose the encoding and the separator that make the preview look right; saving writes UTF-8."
                )
            )
            self.props.focus_widget = self.encoding_row  # default: delimiter_row (Blueprint)
        else:
            self.group.set_description(
                _(
                    "The columns of the file are not clear. Choose the separator that makes the preview look right."
                )
            )
        self.ready = True
        self.on_changed()

    @property
    def encoding(self) -> str:
        return self.codecs[self.encoding_row.get_selected()]

    @property
    def delimiter(self) -> str:
        return self.delimiters[self.delimiter_row.get_selected()]

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        if not getattr(self, "ready", False):
            return
        text = csv_io.decode(self.data, self.encoding)
        rows = csv_io.preview_rows(text, self.delimiter, PREVIEW_ROWS)
        self.preview.get_buffer().set_text(table_text(rows))

    @Gtk.Template.Callback()
    def on_open(self, *_args):
        self.emit("chosen", self.encoding, self.delimiter)
        self.close()
