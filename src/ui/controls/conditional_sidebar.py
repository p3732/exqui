# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Sidebar with the conditional formatting rules of a sheet."""

from dataclasses import replace

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ...core.base.address import Range
from ...core.features import conditional_formatting
from ...core.model.format_rule import FormatRule, make_format
from ...core.model.sheet import Sheet
from ...core.text.localization import CANONICAL
from ...core.text.userinput import localize_formula
from ..util import color_conversion
from ..util.feedback import mark_error
from ..util.lifetime import connect_weak, weak_callback
from ..util.list_entry import ListEntry, show_entries
from ..widgets import color_button  # noqa: F401  (registers ExquiColorButton)
from ..widgets.color_blob import ColorBlob  # also registers ExquiColorBlob
from .sidebar import SidebarContent

# entries of type_row, format_row (then "Custom Format"), the threshold type rows and scale_row
RULE_TYPES = conditional_formatting.RULE_TYPES
FORMATS = conditional_formatting.FORMATS
CUSTOM_FORMAT = len(FORMATS)  # the "Custom Format" entry of format_row
MIN_KINDS, MID_KINDS, MAX_KINDS = (
    conditional_formatting.MIN_KINDS,
    conditional_formatting.MID_KINDS,
    conditional_formatting.MAX_KINDS,
)
SCALES = conditional_formatting.SCALES


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/format_rule_row.ui")
class FormatRuleRow(Adw.ActionRow):
    """Item value: (index, FormatRule); `moves`: menu of places to move it to. Emits "delete"."""

    __gtype_name__ = "ExquiFormatRuleRow"
    __gsignals__ = {"delete": (GObject.SignalFlags.RUN_FIRST, None, ())}

    item = GObject.Property(type=ListEntry)  # shown via Blueprint bindings
    moves = GObject.Property(type=Gio.MenuModel)

    preview: ColorBlob = Gtk.Template.Child()

    @Gtk.Template.Callback()
    def has_moves(self, _row, moves) -> bool:
        return moves is not None and moves.get_n_items() > 0

    @Gtk.Template.Callback()
    def on_delete(self, _button):
        self.emit("delete")


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/conditional_sidebar.ui")
class ConditionalSidebar(SidebarContent):
    """Add rules for the selection; list, edit, reorder and delete the sheet's rules. Emits
    "changed" with the new rules and a label for the undo step."""

    __gtype_name__ = "ExquiConditionalSidebar"
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, (object, str))}

    new_group: Adw.PreferencesGroup = Gtk.Template.Child()
    type_row: Adw.ComboRow = Gtk.Template.Child()
    value_row: Adw.EntryRow = Gtk.Template.Child()
    value2_row: Adw.EntryRow = Gtk.Template.Child()
    format_row: Adw.ComboRow = Gtk.Template.Child()
    scale_row: Adw.ComboRow = Gtk.Template.Child()
    style_row: Adw.ActionRow = Gtk.Template.Child()
    colors_row: Adw.ActionRow = Gtk.Template.Child()
    bold_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    italic_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    underline_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    strikethrough_toggle: Gtk.ToggleButton = Gtk.Template.Child()
    text_color = Gtk.Template.Child()
    fill_color = Gtk.Template.Child()
    min_type_row: Adw.ComboRow = Gtk.Template.Child()
    min_value_row: Adw.EntryRow = Gtk.Template.Child()
    mid_type_row: Adw.ComboRow = Gtk.Template.Child()
    mid_value_row: Adw.EntryRow = Gtk.Template.Child()
    max_type_row: Adw.ComboRow = Gtk.Template.Child()
    max_value_row: Adw.EntryRow = Gtk.Template.Child()
    cancel_button: Gtk.Button = Gtk.Template.Child()
    add_button: Gtk.Button = Gtk.Template.Child()
    list_group: Adw.PreferencesGroup = Gtk.Template.Child()  # shown while there are entries
    rules_list: Gtk.ListBox = Gtk.Template.Child()
    rule_entries: Gio.ListStore = Gtk.Template.Child()

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.locale = CANONICAL
        self.ranges: tuple[Range, ...] = ()  # selected
        self._edited: tuple[int, FormatRule] | None = None  # index and rule
        self._extra_colors = None  # edited scale's colors if not a preset
        # rows.move(i32 index, i32 position): reorder rules
        actions = Gio.SimpleActionGroup()
        move = Gio.SimpleAction.new("move", GLib.VariantType.new("(ii)"))
        connect_weak(move, "activate", self._on_move)
        actions.add_action(move)
        self.insert_action_group("rules", actions)
        self.mid_type_row.set_selected(MID_KINDS.index("percentile"))
        self.mid_value_row.set_text("50")
        self.rules_list.bind_model(self.rule_entries, weak_callback(self._create_row))
        self.clear()

    def clear(self) -> None:
        """Forget the workbook."""
        self.sheet = None
        self.ranges = ()
        self._shown: list[FormatRule] = []
        self.rule_entries.remove_all()
        self._stop_editing()

    def show_rules(self, sheet: Sheet, ranges: tuple[Range, ...], locale) -> None:
        """Rules of `sheet`, new ones are for `ranges`. Inputs stay while a rule is edited, as
        long as it exists."""
        if sheet is not self.sheet and self._edited is not None:
            self._stop_editing()
        rules = list(sheet.conditional)
        listed = sheet is self.sheet and rules == self._shown and locale == self.locale
        self.sheet, self.ranges, self.locale = sheet, ranges, locale
        if not listed:
            self._shown = rules
            self._list_rules()
            self._follow_edited_rule()
        self._show_ranges()
        self.on_changed()

    def _show_ranges(self) -> None:
        self.new_group.set_description(", ".join(r.to_a1() for r in self._ranges()))

    def _follow_edited_rule(self) -> None:
        """It may be moved, removed or changed by undo or by other edits."""
        if self._edited is None:
            return
        index, rule = self._edited
        if rule in self._shown:
            self._edited = self._shown.index(rule), rule
        elif (
            index < len(self._shown) and replace(self._shown[index], ranges=rule.ranges) == rule
        ):  # only its cells moved
            self._edited = index, self._shown[index]
        else:
            self._stop_editing()

    # ------------------------------------------------------------ list

    def _describe(self, rule: FormatRule) -> str:
        if rule.kind in ("cell", "formula"):
            loc = self.locale
            rule = replace(
                rule, values=tuple(localize_formula("=" + v, loc)[1:] for v in rule.values)
            )
        return conditional_formatting.describe(rule)

    @staticmethod
    def _show_preview(blob: ColorBlob, rule: FormatRule) -> None:
        if rule.kind == "scale":
            blob.set_colors(
                "exqui-fill-color-symbolic",
                color_conversion.rgba(rule.colors[0]),
                color_conversion.rgba(rule.colors[-1]),
            )
        else:
            changes = rule.changes()
            blob.set_colors(
                "format-text-bold-symbolic" if changes.get("bold") else "exqui-text-color-symbolic",
                color_conversion.rgba(changes.get("bg")),
                color_conversion.rgba(changes.get("fg")),
            )

    def _list_rules(self) -> None:
        show_entries(
            self.rule_entries,
            [
                ListEntry(
                    self._describe(rule),
                    ", ".join(r.to_a1() for r in rule.ranges),
                    (index, rule),
                )
                for index, rule in enumerate(self._shown)
            ],
        )

    def _create_row(self, item: ListEntry) -> FormatRuleRow:
        index, rule = item.value
        row = FormatRuleRow(item=item, moves=self._move_menu(index, len(self._shown)))
        self._show_preview(row.preview, rule)
        self._make_draggable(row, index)
        connect_weak(row, "delete", self._on_delete)
        return row

    # ----------------------------------------------------------- reordering

    @staticmethod
    def _move_menu(index: int, count: int) -> Gio.Menu:
        """Only entries that would move the rule."""
        menu = Gio.Menu()
        entries = []
        if index > 0:
            entries += [(_("Move _Up"), index - 1), (_("Move to _Top"), 0)]
        if index < count - 1:
            entries += [(_("Move _Down"), index + 1), (_("Move to _Bottom"), count - 1)]
        for label, position in entries:
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("rules.move", GLib.Variant("(ii)", (index, position)))
            menu.append_item(item)
        return menu

    def _make_draggable(self, row: Adw.ActionRow, index: int) -> None:
        """A rule dropped here takes this row's place."""
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", lambda *_: Gdk.ContentProvider.new_for_value(index))
        source.connect("drag-begin", self._on_drag_begin)
        row.add_controller(source)
        target = Gtk.DropTarget.new(GObject.TYPE_INT, Gdk.DragAction.MOVE)
        target.connect("drop", weak_callback(self._on_drop), index)
        row.add_controller(target)

    def _on_drop(self, _target, value: int, _x, _y, index: int) -> bool:
        self._move(value, index)
        return True

    @staticmethod
    def _on_drag_begin(source, _drag):
        row = source.get_widget()
        paintable = Gtk.WidgetPaintable.new(row)
        source.set_icon(paintable, row.get_width() // 2, row.get_height() // 2)

    def _on_move(self, _action, param) -> None:
        self._move(*param.unpack())

    def _move(self, index: int, position: int) -> None:
        rules = list(self.sheet.conditional)
        if not (0 <= index < len(rules) and 0 <= position < len(rules)) or index == position:
            return
        rules.insert(position, rules.pop(index))
        self.emit("changed", rules, "Reorder Conditional Formats")

    def _on_delete(self, row: FormatRuleRow) -> None:
        index = row.item.value[0]
        rules = list(self.sheet.conditional)
        if 0 <= index < len(rules):
            del rules[index]
            self.emit("changed", rules, "Delete Conditional Format")

    # --------------------------------------------------------- new rule

    def _ranges(self) -> tuple:
        return self.ranges if self._edited is None else self._edited[1].ranges

    def _scale_colors(self) -> tuple[str, ...]:
        index = self.scale_row.get_selected()
        return SCALES[index] if index < len(SCALES) else self._extra_colors

    def _thresholds(self, count: int) -> tuple | None:
        """() for the defaults; None if invalid."""
        rows = [(self.min_type_row, self.min_value_row, MIN_KINDS)]
        if count == 3:
            rows.append((self.mid_type_row, self.mid_value_row, MID_KINDS))
        rows.append((self.max_type_row, self.max_value_row, MAX_KINDS))
        stops = [(kinds[t.get_selected()], v.get_text()) for t, v, kinds in rows]
        return conditional_formatting.parse_thresholds(stops, self.locale)

    def _custom_format(self) -> tuple:
        def hex_color(button):
            rgba = button.get_rgba()
            return None if rgba is None else color_conversion.to_hex(rgba)

        return make_format(
            bold=self.bold_toggle.get_active(),
            italic=self.italic_toggle.get_active(),
            underline=self.underline_toggle.get_active(),
            strikethrough=self.strikethrough_toggle.get_active(),
            fg=hex_color(self.text_color),
            bg=hex_color(self.fill_color),
        )

    def _rule_from_inputs(self) -> FormatRule | None:
        """None if the inputs are invalid."""
        kind, operator = RULE_TYPES[self.type_row.get_selected()]
        loc = self.locale
        ranges = self._ranges()
        if not ranges:
            return None
        if kind == "scale":
            colors = self._scale_colors()
            thresholds = self._thresholds(len(colors))
            if thresholds is None:
                return None
            rule = FormatRule(ranges, "scale", colors=colors, thresholds=thresholds)
            return rule if conditional_formatting.is_valid(rule) else None
        index = self.format_row.get_selected()
        fmt = self._custom_format() if index == CUSTOM_FORMAT else FORMATS[index]
        texts = [self.value_row.get_text(), self.value2_row.get_text()]
        return conditional_formatting.rule_from_input(ranges, kind, operator, texts, fmt, loc)

    @Gtk.Template.Callback()
    def on_type_changed(self, *_args):
        kind, operator = RULE_TYPES[self.type_row.get_selected()]
        scale = kind == "scale"
        self.value_row.set_visible(not scale)
        self.value2_row.set_visible(operator in ("between", "notBetween"))
        self.format_row.set_visible(not scale)
        custom = not scale and self.format_row.get_selected() == CUSTOM_FORMAT
        self.style_row.set_visible(custom)
        self.colors_row.set_visible(custom)
        self.scale_row.set_visible(scale)
        three = scale and len(self._scale_colors()) == 3
        for type_row, value_row, kinds in (
            (self.min_type_row, self.min_value_row, MIN_KINDS),
            (self.mid_type_row, self.mid_value_row, MID_KINDS),
            (self.max_type_row, self.max_value_row, MAX_KINDS),
        ):
            shown = scale and (type_row is not self.mid_type_row or three)
            type_row.set_visible(shown)
            value_row.set_visible(shown and kinds[type_row.get_selected()] not in ("min", "max"))
        self.value_row.set_title(
            {"text": _("Text"), "formula": _("Formula, e.g. =A1>B1")}.get(kind, _("Value"))
        )
        self.on_changed()

    @Gtk.Template.Callback()
    def on_changed(self, *_args):
        kind, _operator = RULE_TYPES[self.type_row.get_selected()]
        if kind == "scale":  # value rows follow their threshold types
            for type_row, value_row, kinds in (
                (self.min_type_row, self.min_value_row, MIN_KINDS),
                (self.mid_type_row, self.mid_value_row, MID_KINDS),
                (self.max_type_row, self.max_value_row, MAX_KINDS),
            ):
                value_row.set_visible(
                    type_row.get_visible() and kinds[type_row.get_selected()] not in ("min", "max")
                )
        rule = self._rule_from_inputs()
        self.add_button.set_sensitive(rule is not None)
        typed = self.value_row.get_text().strip()
        mark_error(
            self.value_row,
            bool(typed)
            and rule is None
            and self.value_row.get_visible()
            and (not self.value2_row.get_visible() or bool(self.value2_row.get_text().strip())),
        )

    @Gtk.Template.Callback()
    def on_add(self, *_args):
        rule = self._rule_from_inputs()
        if rule is None:
            return
        rules = list(self.sheet.conditional)
        if self._edited is not None:  # the edited rule keeps its place
            index, edited = self._edited
            rules[index] = replace(rule, stop=edited.stop)
            self.emit("changed", rules, "Edit Conditional Format")
        else:  # new rules take precedence
            rules.insert(0, rule)
            self.emit("changed", rules, "Add Conditional Format")
        if self.sheet.conditional == rules:  # not refused
            self._stop_editing()

    # ------------------------------------------------------------ editing

    @Gtk.Template.Callback()
    def on_rule_activated(self, _list, row):
        self.load_rule(row.get_index())

    def load_rule(self, index: int) -> None:
        """Load rule `index` into the fields; saving replaces it."""
        rule = self.sheet.conditional[index]
        self._edited = index, rule
        loc = self.locale
        self.type_row.set_selected(RULE_TYPES.index((rule.kind, rule.operator)))
        if rule.kind == "scale":
            self._set_scale(rule)
        else:
            texts = [conditional_formatting.value_text(rule.kind, v, loc) for v in rule.values]
            self.value_row.set_text(texts[0] if texts else "")
            self.value2_row.set_text(texts[1] if len(texts) > 1 else "")
            self._set_format(rule.format)
        self.new_group.set_title(_("Edit Rule"))
        self.add_button.set_label(_("_Save Rule"))
        self.cancel_button.set_visible(True)
        self._show_ranges()
        self.on_type_changed()
        self.type_row.grab_focus()  # also scrolls up to it

    def _set_format(self, fmt: tuple) -> None:
        if fmt in FORMATS:
            self.format_row.set_selected(FORMATS.index(fmt))
            return
        self.format_row.set_selected(CUSTOM_FORMAT)
        changes = dict(fmt)
        for attr in ("bold", "italic", "underline", "strikethrough"):
            getattr(self, f"{attr}_toggle").set_active(bool(changes.get(attr)))
        self.text_color.set_rgba(color_conversion.rgba(changes.get("fg")))
        self.fill_color.set_rgba(color_conversion.rgba(changes.get("bg")))

    def _set_scale(self, rule: FormatRule) -> None:
        model = self.scale_row.get_model()
        if model.get_n_items() > len(SCALES):  # drop the previous "current colors" entry
            model.remove(len(SCALES))
        if rule.colors in SCALES:
            self._extra_colors = None
            self.scale_row.set_selected(SCALES.index(rule.colors))
        else:
            self._extra_colors = rule.colors
            model.append(_("Current Colors"))
            self.scale_row.set_selected(len(SCALES))
        stops = rule.scale_thresholds()
        rows = [(self.min_type_row, self.min_value_row, MIN_KINDS)]
        if len(stops) == 3:
            rows.append((self.mid_type_row, self.mid_value_row, MID_KINDS))
        rows.append((self.max_type_row, self.max_value_row, MAX_KINDS))
        for (type_row, value_row, kinds), (kind, text) in zip(rows, stops, strict=True):
            type_row.set_selected(kinds.index(kind))
            value_row.set_text(text.replace(".", self.locale.decimal) if text else "")

    @Gtk.Template.Callback()
    def on_cancel_edit(self, *_args):
        self._stop_editing()

    def _stop_editing(self) -> None:
        self._edited = None
        self.new_group.set_title(_("New Rule"))
        self._show_ranges()
        self.add_button.set_label(_("_Add Rule"))
        self.cancel_button.set_visible(False)
        self.value_row.set_text("")
        self.value2_row.set_text("")
        self.on_type_changed()
