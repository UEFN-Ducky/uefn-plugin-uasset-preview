"""Orchestrate asset previews: cache, listener, offline fallbacks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .badge import make_badge_png
from .cache import get_cached, get_latest_cached, put_cached, record_to_dict
from . import mesh_cache
from .kinds import (
    clean_listener_error,
    guess_preview_kind,
    supports_material_preview,
    supports_mesh_preview,
    supports_texture_preview,
)
from .paths import disk_path_to_asset_path, is_previewable_binary
from .thumbnail import embedded_thumbnail_png, extract_source_image
from .widget_tree import summarize_widget_tree
from .verse_link import find_verse_source, stem_from_relative_path
try:
    from backend.plugin_api import PANEL_LISTENER_PORT
except ImportError:  # app older than backend.plugin_api
    from frontend.settings import PANEL_LISTENER_PORT
try:
    from backend.plugin_api import project_files as pf
except ImportError:  # app older than backend.plugin_api
    from frontend.ui_web import project_files as pf


def _listener_online() -> bool:
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        res = post_command_to_listener(PANEL_LISTENER_PORT, "ping", {}, timeout=2.0)
        return str(res.get("status", "")).lower() == "ok"
    except Exception:
        return False


def _content_root() -> str:
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        res = post_command_to_listener(PANEL_LISTENER_PORT, "get_project_info", {}, timeout=4.0)
        root = str(res.get("content_root") or "").strip()
        return root or "/Game/"
    except Exception:
        return "/Game/"


def _open_island_dir() -> str:
    """Folder on disk of the island UEFN has open; '' when nothing says so."""
    try:
        try:
            from backend.plugin_api import listener_get_health
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import listener_get_health

        return str((listener_get_health(PANEL_LISTENER_PORT, timeout=2.0) or {}).get("island_dir") or "").strip()
    except Exception:
        return ""


def _fetch_asset_class(asset_path: str) -> str:
    """One lightweight registry lookup — no export, no load of heavy assets."""
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        res = post_command_to_listener(
            PANEL_LISTENER_PORT,
            "get_asset_info",
            {"asset_path": asset_path},
            timeout=8.0,
        )
        asset = res.get("asset") if isinstance(res, dict) else None
        if isinstance(asset, dict):
            return str(asset.get("asset_class") or "").strip()
    except Exception:
        return ""
    return ""


def _identity_from_file(relative_path: str) -> tuple[str, str]:
    """(class, asset path) read from the .uasset itself; ("", "") when it cannot be read.

    The file is the authority: the class UEFN reports depends on which island UEFN has
    open (another island answers "None"), and a cached record may come from such a moment.
    """
    if not relative_path.lower().endswith(".uasset"):
        return "", ""
    from .uasset import header_class, load_header

    try:
        pkg = load_header(pf.resolve_project_file_path(relative_path))
    except Exception:  # noqa: BLE001 - unreadable, or not a project file: the identity stays unknown
        return "", ""
    return header_class(pkg), pkg.package_name


def _names_its_place(relative_path: str, package_name: str) -> bool:
    """Whether the name saved in a file is where the file is now (not so for one copied from elsewhere)."""
    here = disk_path_to_asset_path(relative_path, "/x").removeprefix("/x/")
    return package_name.strip("/").partition("/")[2].lower() == here.lower()


def _is_open_island(relative_path: str) -> bool:
    """Whether the file belongs to the island UEFN has open (yes when nothing says which one that is)."""
    island = _open_island_dir()
    if not island:
        return True
    try:
        return Path(pf.resolve_project_file_path(relative_path)).resolve().is_relative_to(Path(island).resolve())
    except Exception:  # noqa: BLE001 - an unresolvable path belongs to no island
        return False


def asset_path_of(relative_path: str, name_in_file: str | None = None) -> str:
    """UEFN path of a project file.

    UEFN names a package after its file, whatever name a file copied from another project still
    carries inside. The name in the file only stands in while UEFN is closed or has another
    island open (that island's root would be wrong).
    """
    root = _content_root()
    if root != "/Game/" and _is_open_island(relative_path):
        return disk_path_to_asset_path(relative_path, root)
    if name_in_file is None:
        name_in_file = _identity_from_file(relative_path)[1]
    return name_in_file or disk_path_to_asset_path(relative_path, root)


def _annotate_preview(result: dict[str, Any], relative_path: str) -> dict[str, Any]:
    file_class, file_path = _identity_from_file(relative_path)
    if file_path and _names_its_place(relative_path, file_path):
        result["asset_path"] = file_path  # a cached one may date from another island's turn in UEFN
    reported = str(result.get("asset_class") or "")
    asset_class = file_class or ("" if reported == "None" else reported)
    kind = guess_preview_kind(relative_path, asset_class)
    result["preview_kind"] = kind
    result["asset_class"] = asset_class or result.get("asset_class") or ""
    result["supports_mesh_preview"] = kind == "static_mesh"
    result["supports_material_preview"] = kind == "material"
    result["supports_texture_preview"] = kind == "texture"
    result["supports_widget_tree"] = kind == "widget"
    result["supports_sound_preview"] = kind == "sound"
    return result


def _local_result(
    relative_path: str,
    project_root: str,
    *,
    online: bool,
    asset_class: str = "",
) -> dict[str, Any]:
    """Build a preview record locally, WITHOUT pulling/exporting from UEFN.

    We deliberately never ask the listener to render a thumbnail automatically.
    """
    verse_stem = stem_from_relative_path(relative_path) or ""
    verse_source = find_verse_source(project_root, relative_path=relative_path, verse_class_stem=verse_stem)
    mode = "verse" if verse_source or verse_stem else "asset"
    file_class, file_path = _identity_from_file(relative_path)
    asset_path = asset_path_of(relative_path, file_path) if online else file_path or disk_path_to_asset_path(relative_path)
    badge_label = verse_stem or Path(relative_path).stem[:8] or "asset"
    stat = pf.stat_project_file(relative_path)
    mtime_ns = int(stat.get("mtime_ns") or 0)
    size = int(stat.get("size") or 0)
    resolved_class = asset_class or ("Verse" if verse_stem else "") or file_class
    if online and not resolved_class:
        resolved_class = _fetch_asset_class(asset_path)
    preview_id = put_cached(
        relative_path,
        mtime_ns,
        size,
        make_badge_png(badge_label),
        mode=mode,
        asset_class=resolved_class,
        asset_path=asset_path,
        metadata={},
        verse_source=verse_source,
    )
    from .cache import preview_url

    result: dict[str, Any] = {
        "mode": mode,
        "asset_class": resolved_class,
        "asset_path": asset_path,
        "preview_url": preview_url(preview_id),
        "preview_id": preview_id,
        "verse_source": verse_source,
        "metadata": {},
        "listener_online": online,
    }
    if not online:
        result["fallback"] = "hex"
    return _annotate_preview(result, relative_path)


def preview_project_asset(relative_path: str) -> dict[str, Any]:
    rel = (relative_path or "").strip().replace("\\", "/")
    if not is_previewable_binary(rel):
        raise ValueError(f"Not a previewable binary asset: {relative_path}")

    stat = pf.stat_project_file(rel)
    if not stat.get("exists"):
        raise ValueError(f"Not a file: {relative_path}")
    mtime_ns = int(stat.get("mtime_ns") or 0)
    size = int(stat.get("size") or 0)

    out = _preview_project_asset(rel, mtime_ns, size)
    mode = out.get("mode")
    is_widget = out.get("preview_kind") == "widget"
    if (is_widget and (mode != "image" or out.get("stale"))) or (not is_widget and mode == "asset"):
        # Widget Blueprints have no UEFN export; their saved designer thumbnail is the preview.
        # Anything else that would show a badge (mode "asset"): source image or saved thumbnail.
        thumb = _embedded_thumbnail_preview(
            rel,
            mtime_ns,
            size,
            mode="image",
            asset_class=str(out.get("asset_class") or ""),
            asset_path=str(out.get("asset_path") or ""),
        )
        if thumb is not None:
            thumb["listener_online"] = bool(out.get("listener_online"))
            return thumb
    return out


def _preview_project_asset(rel: str, mtime_ns: int, size: int) -> dict[str, Any]:
    cached = get_cached(rel, mtime_ns, size)
    online = _listener_online()
    if cached is not None:
        out = record_to_dict(cached, listener_online=online)
        asset_class = str(out.get("asset_class") or "")
        # Older cache entries may lack class — enrich once while online (no re-export).
        # Also refresh ObjectRedirector: registry class is a stub; follow destination.
        if online and (not asset_class or asset_class.lower() == "objectredirector"):
            asset_path = asset_path_of(rel)
            asset_class = _fetch_asset_class(asset_path)
            if asset_class:
                out["asset_class"] = asset_class
        return _annotate_preview(out, rel)

    # Offline (or exact-key miss): prefer last real preview over a badge.
    latest = get_latest_cached(rel)
    if latest is not None and latest.mode in {"texture", "material", "image"}:
        out = record_to_dict(latest, listener_online=online, stale=True)
        if not online:
            out["fallback"] = "hex"
        return _annotate_preview(out, rel)

    project_root = str(pf._project_root().resolve())  # noqa: SLF001
    return _local_result(rel, project_root, online=online)


def open_asset_in_uefn(relative_path: str) -> dict[str, Any]:
    """Reveal an asset in UEFN's Content Browser and open its editor."""
    rel = (relative_path or "").strip().replace("\\", "/")
    if not _listener_online():
        return {"ok": False, "error": "UEFN is not running — start UEFN to open assets."}
    asset_path = asset_path_of(rel)
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        res = post_command_to_listener(
            PANEL_LISTENER_PORT,
            "open_asset_in_uefn",
            {"asset_path": asset_path},
            timeout=15.0,
        )
    except Exception as exc:
        return {"ok": False, "error": clean_listener_error(str(exc)), "asset_path": asset_path}
    ok = bool(res.get("success", True)) if isinstance(res, dict) else True
    opened = bool(res.get("opened")) if isinstance(res, dict) else None
    return {"ok": ok, "asset_path": asset_path, "opened": opened}


def load_static_mesh_preview(relative_path: str) -> dict[str, Any]:
    """On-demand StaticMesh → FBX export for the in-panel 3D viewer."""
    rel = (relative_path or "").strip().replace("\\", "/")
    if not rel.lower().endswith(".uasset"):
        return {"ok": False, "error": "Only .uasset static meshes can be 3D-previewed."}

    # No path-only reject: meshes without an SM_ prefix are common. UEFN's
    # registry class (checked below, before any export) is the authority.

    stat = pf.stat_project_file(rel)
    if not stat.get("exists"):
        return {"ok": False, "error": f"Not a file: {relative_path}"}
    mtime_ns = int(stat.get("mtime_ns") or 0)
    size = int(stat.get("size") or 0)

    cached = mesh_cache.get_cached_mesh(rel, mtime_ns, size)
    online = _listener_online()
    if cached is not None:
        return mesh_cache.record_to_dict(cached, listener_online=online)

    if not online:
        latest = mesh_cache.get_latest_cached_mesh(rel)
        if latest is not None:
            return mesh_cache.record_to_dict(latest, listener_online=False, stale=True)
        return {
            "ok": False,
            "error": "UEFN is offline — start UEFN to load a 3D preview.",
            "listener_online": False,
        }

    asset_path = asset_path_of(rel)
    asset_class = _fetch_asset_class(asset_path)
    # ObjectRedirector means the package was moved/renamed — let the listener
    # follow destination_object instead of rejecting by registry class.
    if (
        asset_class
        and asset_class.lower() != "objectredirector"
        and not supports_mesh_preview(rel, asset_class)
    ):
        kind = guess_preview_kind(rel, asset_class)
        return {
            "ok": False,
            "error": f"Not a StaticMesh (got {asset_class}).",
            "asset_class": asset_class,
            "preview_kind": kind,
        }

    cache_id = mesh_cache.cache_key(rel, mtime_ns, size)
    is_leader, event = mesh_cache.begin_inflight(cache_id)
    if not is_leader:
        try:
            return mesh_cache.wait_inflight(cache_id, event)
        except Exception as exc:
            return {"ok": False, "error": clean_listener_error(str(exc)), "listener_online": True}

    out_dir = mesh_cache.cache_dir_for_id(cache_id, for_write=True)
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        payload = post_command_to_listener(
            PANEL_LISTENER_PORT,
            "preview_static_mesh",
            {
                "asset_path": asset_path,
                "output_directory": str(out_dir),
                "filename": "model.fbx",
            },
            timeout=120.0,
        )
        if not isinstance(payload, dict):
            raise RuntimeError("Unexpected listener response for mesh preview")

        exported = str(payload.get("exported_file") or "")
        filename = str(payload.get("filename") or "model.fbx")
        metadata = dict(payload.get("metadata") or {})
        if not exported:
            candidate = out_dir / "model.fbx"
            if candidate.is_file():
                exported = str(candidate)
            else:
                raise RuntimeError("Mesh export returned no file")

        record = mesh_cache.put_cached_mesh(
            rel,
            mtime_ns,
            size,
            asset_path=str(payload.get("asset_path") or asset_path),
            exported_file=exported,
            filename=filename,
            metadata=metadata,
            siblings_dir=str(payload.get("output_directory") or out_dir),
        )
        result = mesh_cache.record_to_dict(record, listener_online=True)
        mesh_cache.finish_inflight(cache_id, result=result)
        return result
    except Exception as exc:
        mesh_cache.finish_inflight(cache_id, error=exc)
        return {
            "ok": False,
            "error": clean_listener_error(str(exc)),
            "asset_path": asset_path,
            "listener_online": True,
        }


def load_material_preview(relative_path: str) -> dict[str, Any]:
    """On-demand material thumbnail from UEFN (one export, AppData-cached)."""
    return _load_uefn_image_preview(relative_path, expected="material")


def load_texture_preview(relative_path: str) -> dict[str, Any]:
    """On-demand Texture2D PNG from UEFN (one export, AppData-cached per project)."""
    return _load_uefn_image_preview(relative_path, expected="texture")


def _embedded_thumbnail_preview(
    rel: str,
    mtime_ns: int,
    size: int,
    *,
    mode: str,
    asset_class: str = "",
    asset_path: str = "",
) -> dict[str, Any] | None:
    """Serve the imported source image, else the Content Browser thumbnail in the .uasset (no UEFN)."""
    source = "embedded_thumbnail"
    try:
        disk_path = pf.resolve_project_file_path(rel)
        image = extract_source_image(disk_path)
        if image:
            source = "source_file"
        else:
            image = embedded_thumbnail_png(disk_path)
    except Exception:
        return None
    if not image:
        return None
    return _store_thumbnail_preview(
        rel,
        mtime_ns,
        size,
        image,
        mode=mode,
        asset_class=asset_class,
        asset_path=asset_path,
        source=source,
    )


#: Delay between polls of a live UEFN thumbnail render (it lands in ~0.3 s).
_CAPTURE_POLL_SECONDS = 0.1
_CAPTURE_TIMEOUT_SECONDS = 10.0


def _live_capture_preview(
    rel: str, mtime_ns: int, size: int, *, mode: str, asset_class: str = ""
) -> dict[str, Any] | None:
    """Render the asset's thumbnail live in UEFN (current state, level untouched)."""
    import time

    asset_path = asset_path_of(rel)
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        start = post_command_to_listener(
            PANEL_LISTENER_PORT, "capture_asset_image_start", {"asset_path": asset_path}, timeout=10.0
        )
        token = str((start or {}).get("token") or "")
        deadline = time.monotonic() + _CAPTURE_TIMEOUT_SECONDS
        while token and time.monotonic() < deadline:
            res = post_command_to_listener(
                PANEL_LISTENER_PORT, "capture_asset_image_poll", {"token": token}, timeout=5.0
            )
            if res.get("done"):
                image = Path(str(res.get("preview_file") or "")).read_bytes()
                return _store_thumbnail_preview(
                    rel,
                    mtime_ns,
                    size,
                    image,
                    mode=mode,
                    asset_class=asset_class,
                    asset_path=asset_path,
                    source="live_capture",
                )
            time.sleep(_CAPTURE_POLL_SECONDS)
    except Exception:
        return None
    return None


def _store_thumbnail_preview(
    rel: str,
    mtime_ns: int,
    size: int,
    image: bytes,
    *,
    mode: str,
    asset_class: str,
    asset_path: str,
    source: str,
) -> dict[str, Any]:
    try:
        from PIL import Image
        import io

        with Image.open(io.BytesIO(image)) as img:
            buf = io.BytesIO()
            img.convert("RGBA").save(buf, format="PNG")
            image = buf.getvalue()
    except Exception:
        pass  # browsers sniff JPEG bytes even when served as .png

    previous = get_cached(rel, mtime_ns, size) or get_latest_cached(rel)
    if previous is not None:
        asset_class = previous.asset_class or asset_class
        asset_path = previous.asset_path or asset_path
    preview_id = put_cached(
        rel,
        mtime_ns,
        size,
        image,
        mode=mode,
        asset_class=asset_class,
        asset_path=asset_path,
        metadata={"source": source},
    )
    from .cache import preview_url

    # The panel merges this into the asset it already shows: omit what we do not
    # know (asset_path, listener state) rather than blank it out.
    out: dict[str, Any] = {
        "ok": True,
        "mode": mode,
        "asset_class": asset_class,
        "preview_url": preview_url(preview_id),
        "preview_id": preview_id,
        "metadata": {"source": source},
        f"from_{source}": True,
    }
    if asset_path:
        out["asset_path"] = asset_path
    return _annotate_preview(out, rel)


def _load_uefn_image_preview(relative_path: str, *, expected: str) -> dict[str, Any]:
    """Shared material/texture thumbnail path via listener ``preview_asset``."""
    rel = (relative_path or "").strip().replace("\\", "/")
    supports = supports_material_preview if expected == "material" else supports_texture_preview
    label = "Material" if expected == "material" else "Texture"
    # No path-only reject: names like Lobby/chut carry no T_/M_ hint. UEFN's
    # registry class (checked below, before any export) is the authority.

    stat = pf.stat_project_file(rel)
    if not stat.get("exists"):
        return {"ok": False, "error": f"Not a file: {relative_path}"}
    mtime_ns = int(stat.get("mtime_ns") or 0)
    size = int(stat.get("size") or 0)

    if expected == "material":
        # A lit thumbnail beats a flat render-target draw, which only captures
        # emissive (surface materials come out blank). Live render first (current
        # state), else the one UEFN saved in the package.
        if _listener_online():
            live = _live_capture_preview(rel, mtime_ns, size, mode=expected, asset_class=label)
            if live is not None:
                return live
        embedded = _embedded_thumbnail_preview(
            rel, mtime_ns, size, mode=expected, asset_class=label
        )
        if embedded is not None:
            return embedded

    # Exact-key hit: skip re-export (online or offline).
    cached = get_cached(rel, mtime_ns, size)
    online = _listener_online()
    if cached is not None and cached.mode == expected:
        out = record_to_dict(cached, listener_online=online)
        out["ok"] = True
        out["from_cache"] = True
        return _annotate_preview(out, rel)

    if not online:
        latest = get_latest_cached(rel)
        if latest is not None and latest.mode == expected:
            out = record_to_dict(latest, listener_online=False, stale=True)
            out["ok"] = True
            out["from_cache"] = True
            return _annotate_preview(out, rel)
        # mode "image", not expected: the next online open still exports the real one.
        fallback = _embedded_thumbnail_preview(rel, mtime_ns, size, mode="image", asset_class=label)
        if fallback is not None:
            return fallback
        return {
            "ok": False,
            "error": f"UEFN is offline — start UEFN to preview {expected}s.",
            "listener_online": False,
        }

    asset_path = asset_path_of(rel)
    asset_class = _fetch_asset_class(asset_path)
    if (
        asset_class
        and asset_class.lower() != "objectredirector"
        and not supports(rel, asset_class)
    ):
        return {
            "ok": False,
            "error": f"Not a {label} (got {asset_class}).",
            "asset_class": asset_class,
            "preview_kind": guess_preview_kind(rel, asset_class),
        }

    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        payload = post_command_to_listener(
            PANEL_LISTENER_PORT,
            "preview_asset",
            {"asset_path": asset_path},
            timeout=60.0,
        )
    except Exception as exc:
        return {"ok": False, "error": clean_listener_error(str(exc)), "asset_path": asset_path}

    preview_file = str(payload.get("preview_file") or "") if isinstance(payload, dict) else ""
    if not preview_file or not os.path.isfile(preview_file):
        return {
            "ok": False,
            "error": f"UEFN did not return a {expected} preview image. Use Open in UEFN.",
            "asset_path": asset_path,
            "asset_class": asset_class or (payload.get("asset_class") if isinstance(payload, dict) else ""),
        }

    # Convert TGA/BMP exports to PNG when needed so the HTTP preview path stays .png.
    preview_path = Path(preview_file)
    suffix = preview_path.suffix.lower()
    if suffix == ".png":
        png_bytes = preview_path.read_bytes()
    else:
        try:
            from PIL import Image

            with Image.open(preview_path) as img:
                import io

                buf = io.BytesIO()
                img.convert("RGBA").save(buf, format="PNG")
                png_bytes = buf.getvalue()
        except Exception:
            png_bytes = preview_path.read_bytes()

    meta = dict(payload.get("metadata") or {}) if isinstance(payload, dict) else {}
    cls = asset_class or str(payload.get("asset_class") or label)
    mode = expected
    preview_id = put_cached(
        rel,
        mtime_ns,
        size,
        png_bytes,
        mode=mode,
        asset_class=cls,
        asset_path=asset_path,
        metadata=meta,
    )
    from .cache import preview_url

    return _annotate_preview(
        {
            "ok": True,
            "mode": mode,
            "asset_class": cls,
            "asset_path": asset_path,
            "preview_url": preview_url(preview_id),
            "preview_id": preview_id,
            "metadata": meta,
            "listener_online": True,
            "from_uefn": True,
        },
        rel,
    )


def load_widget_tree(relative_path: str) -> dict[str, Any]:
    """Widget Blueprint hierarchy + variables from UEFN (read-only)."""
    rel = (relative_path or "").strip().replace("\\", "/")
    if not _listener_online():
        return {"ok": False, "error": "UEFN is offline — start UEFN to read the widget tree."}
    asset_path = asset_path_of(rel)
    try:
        try:
            from backend.plugin_api import post_command_to_listener
        except ImportError:  # app older than backend.plugin_api
            from backend.bridge import post_command_to_listener

        info = post_command_to_listener(
            PANEL_LISTENER_PORT,
            "get_widget_blueprint_info",
            {"widget_path": asset_path},
            timeout=20.0,
        )
    except Exception as exc:
        return {"ok": False, "error": clean_listener_error(str(exc)), "asset_path": asset_path}
    if not isinstance(info, dict):
        return {"ok": False, "error": "Unexpected listener response for widget tree"}
    return {"ok": True, "asset_path": asset_path, **summarize_widget_tree(info)}
