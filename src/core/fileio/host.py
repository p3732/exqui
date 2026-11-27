# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Exqui Contributors

"""Real paths of document-portal files (/run/user/…/doc/…) in a sandbox.

Newer portals store the host path in an xattr; elsewhere paths are real.
"""

import os

_HOST_PATH = "user.document-portal.host-path"


def host_path(path: str) -> str:
    """Host path of `path`, else `path` itself."""
    try:
        real = os.getxattr(path, _HOST_PATH).decode("utf-8", "replace").rstrip("\0")
    except OSError, AttributeError:  # no portal file, or no xattr support
        return path
    return real or path


def host_dir(path: str | None) -> str | None:
    """Host directory of `path` (None without a path)."""
    return os.path.dirname(host_path(path)) if path else None
