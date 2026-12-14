# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Alert for a value violating a data validation rule."""

from gi.repository import Adw, Gtk

from ...core.features import validation
from ...core.model.validation_rule import Severity, ValidationRule

# per severity: (kept responses, as in Excel; default)
_RESPONSES = {
    Severity.STOP: (("retry", "cancel"), "retry"),
    Severity.WARNING: (("yes", "no", "cancel"), "no"),
    Severity.INFORMATION: (("ok", "cancel"), "ok"),
}


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/validation_alert.ui")
class ValidationAlert(Adw.AlertDialog):
    """Responses: 'yes'/'ok' keep the value, 'retry'/'no' re-edit, 'cancel' discards input."""

    __gtype_name__ = "ExquiValidationAlert"

    def __init__(self, rule: ValidationRule, **kwargs):
        super().__init__(**kwargs)
        title, message = validation.error_texts(rule)
        if rule.severity is Severity.WARNING:
            message += "\n\n" + _("Keep this value?")
        self.set_heading(title)
        self.set_body(message)
        keep, default = _RESPONSES[rule.severity]
        for response in ("cancel", "no", "retry", "yes", "ok"):
            if response not in keep:
                self.remove_response(response)
        self.set_default_response(default)
