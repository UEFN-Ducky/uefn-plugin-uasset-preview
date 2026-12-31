"""Where UEFN finds a file, what the caches keep, and what a mesh may ask for."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from . import host, mesh_preview, service
from .uasset import ReadError
from .uasset.mesh_description import Attribute, MeshDescription
from .uasset.test_sample_package import widget_blueprint

REL = "Content/Copied/UW_Card.uasset"


@pytest.fixture()
def copied(tmp_path: Path, monkeypatch) -> Path:
    """A widget copied from another project: the name it carries inside is not where it lives now."""
    file = tmp_path / "Island" / REL
    file.parent.mkdir(parents=True)
    file.write_bytes(widget_blueprint("/OldProject/UI/UW_Card"))
    monkeypatch.setattr(service.pf, "resolve_project_file_path", lambda rel: str(tmp_path / "Island" / rel))
    return file


def _open(monkeypatch, root: str, folder: str) -> None:
    monkeypatch.setattr(service, "_content_root", lambda: root)
    monkeypatch.setattr(service, "_open_island_dir", lambda: folder)


def test_uefn_finds_a_copied_asset_where_it_lives(copied: Path, tmp_path: Path, monkeypatch):
    _open(monkeypatch, "/Island/", str(tmp_path / "Island"))
    assert service.asset_path_of(REL) == "/Island/Copied/UW_Card"
    _open(monkeypatch, "/Island/", "")  # an app that does not say which island is open: as before
    assert service.asset_path_of(REL) == "/Island/Copied/UW_Card"


def test_the_name_in_the_file_stands_in_for_an_island_that_is_not_open(copied: Path, tmp_path: Path, monkeypatch):
    _open(monkeypatch, "/Other/", str(tmp_path / "Other"))
    assert service.asset_path_of(REL) == "/OldProject/UI/UW_Card"
    _open(monkeypatch, "/Game/", "")  # UEFN closed
    assert service.asset_path_of(REL) == "/OldProject/UI/UW_Card"
    assert service.asset_path_of("Content/Maps/Main.umap") == "/Game/Maps/Main"  # no name read from a map


def test_a_record_from_another_islands_turn_is_corrected_from_the_file(copied: Path):
    stale = {"asset_class": "None", "asset_path": "/Another/Copied/UW_Card", "mode": "badge"}
    kept = service._annotate_preview(dict(stale), REL)
    assert kept["asset_class"] == "WidgetBlueprint" and kept["preview_kind"] == "widget"
    assert kept["asset_path"] == stale["asset_path"]  # the copy's own name says nothing about this place
    copied.write_bytes(widget_blueprint("/Island/Copied/UW_Card"))
    assert service._annotate_preview(dict(stale), REL)["asset_path"] == "/Island/Copied/UW_Card"


def test_a_cache_drops_its_oldest_files_and_nothing_else(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(host, "cache_root", lambda for_write=False: tmp_path)
    monkeypatch.setattr(host, "CACHE_BYTES", 250)
    folder = host.cache_folder("umg")
    (folder / "sub").mkdir()
    for age, name in enumerate(["new.png", "middle.png", "old.png"]):
        (folder / name).write_bytes(bytes(100))
        os.utime(folder / name, (1_000_000 - age, 1_000_000 - age))
    assert host.cache_folder("umg") == folder
    assert sorted(p.name for p in folder.iterdir()) == ["middle.png", "new.png", "sub"]


def _mesh(vertex_of: list[int], corners: list[int]) -> MeshDescription:
    import array

    def ints(values: list[int], size: int = 4) -> Attribute:
        return Attribute(4, 1, size, [array.array("i", values).tobytes()])

    return MeshDescription({}, {
        "Vertices": {"Position": Attribute(1, 1, 4, [array.array("f", [0, 0, 0, 1, 0, 0, 0, 1, 0]).tobytes()])},
        "VertexInstances": {"VertexIndex": ints(vertex_of)},
        "Triangles": {"VertexInstanceIndex": ints(corners)},
    }, [])


def test_a_mesh_is_drawn_and_a_broken_or_huge_one_says_why(monkeypatch):
    assert mesh_preview.build_glb(_mesh([0, 1, 2], [0, 1, 2]), [], lambda _p: None)[:4] == b"glTF"
    for vertex_of, corners in (([0, 1, -2], [0, 1, 2]), ([0, 1, 2], [0, 1, -1]), ([0, 1, 2], [0, 1]), ([0, 1, 9], [0, 1, 2])):
        with pytest.raises(ReadError, match="point outside"):
            mesh_preview.build_glb(_mesh(vertex_of, corners), [], lambda _p: None)
    monkeypatch.setattr(mesh_preview, "MAX_CORNERS", 2)
    with pytest.raises(ReadError, match="too many"):
        mesh_preview.build_glb(_mesh([0, 1, 2], [0, 1, 2]), [], lambda _p: None)


def test_mesh_info_passes_only_numbers_on():
    assert "lod_for_collision" not in mesh_preview._info({"LODForCollision": "<img src=x onerror=alert(1)>"}, None)
    assert mesh_preview._info({"LODForCollision": 2}, None)["lod_for_collision"] == 2
