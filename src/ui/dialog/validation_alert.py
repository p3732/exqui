"""Alert for a value violating a data validation rule."""

from gi.repository import Adw, Gtk

from ...core.features import validation

# per error style: (kept responses, as in Excel; default)
_RESPONSES = {
    "stop": (("retry", "cancel"), "retry"),
    "warning": (("yes", "no", "cancel"), "no"),
    "information": (("ok", "cancel"), "ok"),
}


@Gtk.Template(resource_path="/io/github/p3732/exqui/ui/validation_alert.ui")
class ValidationAlert(Adw.AlertDialog):
    """Responses: 'yes'/'ok' keep the value, 'retry'/'no' return to editing,
    'cancel' discards the input."""

    __gtype_name__ = "ExquiValidationAlert"

    def __init__(self, rule: validation.Rule, **kwargs):
        super().__init__(**kwargs)
        self.typed_in: Gtk.Widget | None = None  # gets the focus back on retry
        self.retry = False  # 'retry' or 'no' was chosen
        title, message = validation.error_texts(rule)
        if rule.style == "warning":
            message += "\n\nKeep this value?"
        self.set_heading(title)
        self.set_body(message)
        keep, default = _RESPONSES[rule.style]
        for response in ("cancel", "no", "retry", "yes", "ok"):
            if response not in keep:
                self.remove_response(response)
        self.set_default_response(default)
