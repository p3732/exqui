# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

from gi.repository import Adw, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/preferences_dialog.ui")
class PreferencesDialog(Adw.PreferencesDialog):
    """App settings, changed by actions of the window it is presented on."""

    __gtype_name__ = "ExquiPreferencesDialog"


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/rename_dialog.ui")
class RenameDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiRenameDialog"

    entry: Gtk.Entry = Gtk.Template.Child()

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.entry.set_text(name)

    @property
    def name(self) -> str:
        return self.entry.get_text().strip()


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/save_changes_dialog.ui")
class SaveChangesDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiSaveChangesDialog"


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/csv_save_dialog.ui")
class CsvSaveDialog(Adw.AlertDialog):
    """Confirms a CSV save that loses parts of the workbook."""

    __gtype_name__ = "ExquiCsvSaveDialog"

    def __init__(self, name: str, lost: list[str], **kwargs):
        super().__init__(**kwargs)
        items = "\n".join(f"• {item}" for item in lost)
        self.set_body(
            _(
                "“{name}” is a CSV file, which holds only the cell contents of one sheet. Saving it loses:"
            ).format(name=name)
            + "\n\n"
            + items
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/file_changed_dialog.ui")
class FileChangedDialog(Adw.AlertDialog):
    """Asks before a save replaces changes another program made to the file."""

    __gtype_name__ = "ExquiFileChangedDialog"

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{name}” was changed by another program since it was opened or saved. Overwriting it loses those changes."
            ).format(name=name)
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/reload_dialog.ui")
class ReloadDialog(Adw.AlertDialog):
    """Confirms discarding unsaved changes on reload."""

    __gtype_name__ = "ExquiReloadDialog"

    def __init__(self, name: str, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{name}” was changed by another program. Reloading it discards your unsaved changes."
            ).format(name=name)
        )


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/import_report_dialog.ui")
class ImportReportDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiImportReportDialog"

    details: Gtk.Label = Gtk.Template.Child()

    def __init__(self, filename: str, report, **kwargs):
        super().__init__(**kwargs)
        self.set_body(
            _(
                "“{filename}” uses features Exqui does not support yet. The rest of the file was opened; saving creates an Exqui workbook and leaves the original file unchanged."
            ).format(filename=filename)
        )
        lines = [f"• {what}: {n}" for what, n in report.skipped.most_common()]
        self.details.set_label("\n".join(lines))
