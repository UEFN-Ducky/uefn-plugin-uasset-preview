"""What the offline previews use of the app, in one place."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from .paths_plugin import PLUGIN_ID, cache_root

CACHE_BYTES = 256 * 1024 * 1024  # per cache folder


def project_file(relative_path: str) -> Path:
    """The file on disk behind a path of the open project; raises when it is not one."""
    try:
        from backend.plugin_api import project_files as pf
    except ImportError:  # app older than backend.plugin_api
        from frontend.ui_web import project_files as pf

    return Path(pf.resolve_project_file_path((relative_path or "").strip().replace("\\", "/")))


def ask_uefn(command: str, payload: dict[str, Any], timeout: float) -> Any:
    """One command to UEFN; raises when UEFN is closed or refuses it."""
    try:
        from backend.plugin_api import PANEL_LISTENER_PORT, post_command_to_listener
    except ImportError:  # app older than backend.plugin_api
        from backend.bridge import post_command_to_listener
        from frontend.settings import PANEL_LISTENER_PORT

    return post_command_to_listener(PANEL_LISTENER_PORT, command, payload, timeout=timeout)


def backup_root() -> Optional[Path]:
    """Folder for the copies of files the person changed here; None when the app has no such place.

    Never the plugin's own folder: an update replaces that one whole, copies included.
    """
    try:
        from backend.plugin_api import plugin_local_dir
    except (ImportError, AttributeError):  # app older than plugin_local_dir
        return None
    return Path(plugin_local_dir(PLUGIN_ID, "umg_backups"))


def cache_folder(name: str) -> Path:
    """``cache/<name>``, without its oldest files once they take more than ``CACHE_BYTES``.

    Ask for it before writing a preview's files: what a preview has just written is never dropped.
    """
    folder = cache_root(for_write=True) / name
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for path in folder.iterdir():
        try:
            if path.is_file():
                stat = path.stat()
                files.append((stat.st_mtime, stat.st_size, path))
        except OSError:
            continue
    total = sum(size for _mtime, size, _path in files)
    for _mtime, size, path in sorted(files, key=lambda f: f[0]):
        if total <= CACHE_BYTES:
            break
        try:
            path.unlink()
            total -= size
        except OSError:  # open somewhere: next time
            continue
    return folder
