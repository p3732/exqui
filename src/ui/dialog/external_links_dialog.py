"""Lists unreadable linked workbooks, offering to open them."""

from gi.repository import Adw, Gtk


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/external_links_dialog.ui")
class ExternalLinksDialog(Adw.AlertDialog):
    __gtype_name__ = "ExquiExternalLinksDialog"

    files_list: Gtk.ListBox = Gtk.Template.Child()

    def __init__(self, files: list[tuple[str, str]], **kwargs):
        """files: (name, path looked up)."""
        super().__init__(**kwargs)
        for name, path in files:
            row = Adw.ActionRow(title=name, subtitle=path, subtitle_selectable=True)
            row.set_title_lines(1)
            self.files_list.append(row)
