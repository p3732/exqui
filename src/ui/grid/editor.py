"""In-cell editing and formula reference picking. GridView mixin; the host owns the editor
widget and forwards its callbacks to the _editor_* methods."""

from typing import TYPE_CHECKING, Any, Callable, Protocol

from gi.repository import Gdk, Gtk

from ...core.editing import sheet_ops
from ...core.formula import ParseError
from ...core.model.address import Range
from ...core.presentation.userinput import edit_text
from ..dialog.validation_alert import ValidationAlert

_REF_PICK_PRECEDERS = set("=(,;+-*/^&<>:")


if TYPE_CHECKING:
    from ...core.editing.selection import Selection
    from ...core.model.sheet import Sheet
    from ...core.model.workbook import Workbook
    from ...core.presentation.localization import NumberLocale


class GridEditHost(Protocol):
    """What GridEditMixin needs from its host besides the Gtk.Widget API."""

    sheet: Sheet
    wb: Workbook
    selection: Selection
    locale: NumberLocale
    editor: Gtk.Widget
    _detached: bool
    _move_within: Callable[..., Any]
    _selection_changed: Callable[..., None]
    allowed: Callable[..., bool]
    scroll_to: Callable[[int, int], None]


class GridEditMixin:
    def start_edit(self, initial: str | None = None, mode: str = "edit") -> None:
        """Open the in-cell editor at the active cell.

        mode 'enter': arrow keys commit and move; 'correct': all arrow keys stay in the text.
        """
        if self.editor is None:
            return
        r, c = self.selection.active
        if not self.allowed("edit", Range.cell(r, c), retry=lambda: self.start_edit(initial, mode)):
            return
        self.scroll_to(r, c)
        self._edit_pos = (r, c)
        self._edit_mode = mode
        self.editing = True
        self._pick = None
        text = edit_text(self.sheet.cell(r, c), self.locale) if initial is None else initial
        self._suppress_edit_signal = True
        self.editor.set_text(text)
        self._suppress_edit_signal = False
        self.editor.set_visible(True)
        self.editor.grab_focus()
        self.editor.set_position(-1)
        self.queue_allocate()
        self.queue_draw()
        self.emit("edit-changed", text)

    def set_editor_text(self, text: str) -> None:
        """Update the editor text while editing, without emitting edit-changed."""
        if self.editing and self.editor.get_text() != text:
            self._suppress_edit_signal = True
            self.editor.set_text(text)
            self._suppress_edit_signal = False
            self.queue_allocate()

    def commit_edit(self, move: tuple[int, int] | None = None) -> bool:
        if not self.editing:
            return True
        r, c = self._edit_pos
        if not self.set_cell_text(
            r, c, self.editor.get_text(), on_accepted=lambda: self._finish_commit(move)
        ):
            return False
        self._finish_commit(move)
        return True

    def _finish_commit(self, move: tuple[int, int] | None) -> None:
        self._stop_edit()
        if move is not None:
            self._move_within(*move)
        self._selection_changed()

    def cancel_edit(self) -> None:
        if self.editing:
            self._stop_edit()
            self.emit("selection-changed")

    def _stop_edit(self) -> None:
        self.editing = False
        self._pick = None
        if not self._detached:
            self.editor.set_visible(False)
        self.grab_focus()
        self.queue_draw()

    def set_cell_text(self, r: int, c: int, text: str, on_accepted=None) -> bool:
        """Write user input to a cell (undoable).

        False for an invalid formula or a validation violation; the alert shown then runs
        on_accepted() if the value is kept after all.
        """
        if not self.allowed("edit", Range.cell(r, c)):
            return False
        try:
            command = sheet_ops.cell_input(self.sheet, r, c, text, self.locale)
        except ParseError as e:
            self.emit("message", _("Invalid formula: {error}").format(error=e))
            return False
        if command is None:
            return True
        rule = sheet_ops.input_violation(self.wb, self.sheet, r, c, command)
        if rule is not None and rule.show_error:
            root = self.get_root()
            alert = ValidationAlert(rule)
            # where the value was typed: the in-cell editor or the formula bar
            alert.typed_in = root.get_focus() if root is not None else None
            alert.connect("response", self._on_validation_response, command, on_accepted)
            alert.connect("closed", self._on_validation_closed)
            alert.present(root)
            return False
        self.wb.execute(command)
        return True

    def _on_validation_response(self, alert, response: str, command, on_accepted) -> None:
        # only the first response counts (closing may report "cancel" again)
        alert.disconnect_by_func(self._on_validation_response)
        if response in ("yes", "ok"):
            self.wb.execute(command)
            if on_accepted is not None:
                on_accepted()
            return
        if response == "cancel":
            # discard the input
            if self.editing:
                self.cancel_edit()
            else:  # typed into the formula bar: show the cell's content again
                self.emit("selection-changed")
            return
        # retry / no: back to the text for correcting it (refocused in _on_validation_closed)
        alert.retry = True
        if self.editing:
            self._edit_mode = "correct"

    def _on_validation_closed(self, alert) -> None:
        """Refocus the text here: the alert restores focus as it closes."""
        if not alert.retry:
            return
        target = alert.typed_in
        if self.editing and not self._detached and (target is None or not target.get_mapped()):
            target = self.editor
        if target is not None and target.grab_focus() and isinstance(target, Gtk.Editable):
            target.select_region(0, -1)

    # editor widget signals ----------------------------------------------

    def _editor_changed(self, editor) -> None:
        if self._suppress_edit_signal:
            return
        self._pick = None
        self.queue_allocate()
        self.emit("edit-changed", editor.get_text())

    def _editor_key(self, keyval: int, state: Gdk.ModifierType) -> bool:
        K = Gdk
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if keyval == K.KEY_Escape:
            self.cancel_edit()
            return True
        if keyval in (K.KEY_Tab, K.KEY_ISO_Left_Tab):
            self.commit_edit(move=(0, -1 if (shift or keyval == K.KEY_ISO_Left_Tab) else 1))
            return True
        if keyval in (K.KEY_Return, K.KEY_KP_Enter, K.KEY_ISO_Enter):
            if state & Gdk.ModifierType.ALT_MASK:
                return False
            if state & Gdk.ModifierType.CONTROL_MASK:  # confirm, stay
                self.commit_edit(move=None)
                return True
            self.commit_edit(move=(-1 if shift else 1, 0))
            return True
        arrows = {K.KEY_Up: (-1, 0), K.KEY_Down: (1, 0), K.KEY_Left: (0, -1), K.KEY_Right: (0, 1)}
        if (
            keyval in arrows
            and self._edit_mode == "enter"
            and not self.editor.get_text().startswith("=")
        ):
            if self.commit_edit(move=None):  # not when an invalid value is kept
                self.selection.move(*arrows[keyval])
                self._selection_changed()
            return True
        if keyval in (K.KEY_Up, K.KEY_Down) and self._edit_mode == "correct":
            # like a text field: to the start / end of the text
            self.editor.set_position(0 if keyval == K.KEY_Up else -1)
            return True
        if keyval in (K.KEY_Up, K.KEY_Down):
            self.commit_edit(move=arrows[keyval])
            return True
        return False

    # reference picking while typing a formula -----------------------------

    def _can_pick_ref(self) -> bool:
        text = self.editor.get_text()
        if not text.startswith("="):
            return False
        if self._pick is not None:
            return True
        pos = self.editor.get_position()
        before = text[:pos].rstrip()
        return bool(before) and before[-1] in _REF_PICK_PRECEDERS

    def _start_pick(self, r: int, c: int) -> None:
        if self._pick is not None:
            start, length = self._pick["start"], self._pick["length"]
        else:
            start, length = self.editor.get_position(), 0
        self._pick = {"start": start, "length": length, "anchor": (r, c)}
        self._extend_pick(r, c)

    def _extend_pick(self, r: int, c: int) -> None:
        pick = self._pick
        if pick is None:
            return
        rng = Range.of(*pick["anchor"], r, c)
        ref = rng.to_a1()
        text = self.editor.get_text()
        new = text[: pick["start"]] + ref + text[pick["start"] + pick["length"] :]
        self._suppress_edit_signal = True
        self.editor.set_text(new)
        self._suppress_edit_signal = False
        pick["length"] = len(ref)
        pick["range"] = rng
        self.editor.grab_focus_without_selecting()
        self.editor.set_position(pick["start"] + len(ref))
        self.emit("edit-changed", new)
        self.queue_allocate()
        self.queue_draw()
