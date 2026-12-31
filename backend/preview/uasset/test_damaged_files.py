"""A damaged or made-up .uasset gives a reason, never a full memory, a hang or a way out of the project."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from .niagara_vm import MAX_COMPONENTS, _layout, store_raw
from .package import load_package
from .props import Raw, export_properties, octets
from .reader import ReadError
from .resolve import asset_under, relative_to_package
from .test_sample_package import FLOAT, INT, OBJECT, Sample, fstring
from .umg_spec import build_umg_spec, project_resolver


def _props_of(make) -> dict:
    """Properties of a lone object whose tags ``make(sample)`` writes."""
    s = Sample("/Island/X")
    s.export("Thing", "X", 0, make(s))
    pkg = load_package(s.build())
    return export_properties(pkg, pkg.exports[0])


@pytest.mark.parametrize("index", [2_000_000_000, 5000, -7])
def test_an_array_index_out_of_the_file_is_refused(index):
    with pytest.raises(ReadError, match="array index"):
        _props_of(lambda s: s.tag("Slots", INT, struct.pack("<i", 1), index=index))


def test_a_static_array_still_reads():
    props = _props_of(lambda s: s.tag("Pair", INT, struct.pack("<i", 1)) + s.tag("Pair", INT, struct.pack("<i", 2), index=1))
    assert props["Pair"] == [1, 2]


def test_a_value_never_reads_past_its_own_size():
    # an array that claims more entries than its bytes hold, followed by a good property
    count = struct.pack("<i", 900_000)
    props = _props_of(lambda s: s.tag("Huge", ("ArrayProperty", ("StructProperty", ("Any",))), count) + s.tag("After", FLOAT, struct.pack("<f", 2.0)))
    assert isinstance(props["Huge"], Raw) and props["After"] == 2.0


def test_structs_inside_structs_stop_somewhere():
    def nested(s: Sample) -> bytes:
        block = s.end()
        for _ in range(400):
            block = s.tag("Inner", ("StructProperty", ("Any",)), block) + s.end()
        return block[:-8]

    assert "Inner" in _props_of(nested)


def test_a_number_where_bytes_belong_is_not_turned_into_zeros():
    assert octets(2_000_000_000) == b"" and octets(None) == b"" and octets([1, 2]) == b"\1\2"
    store = {"SortedParameterOffsets": Raw("x", bytes(64)), "ParameterData": 2_000_000_000}
    assert store_raw(load_package(Sample("/I/X").build()), store) == {}


def test_too_many_particle_attributes_are_refused():
    with pytest.raises(ReadError):
        _layout([(f"A{i}", "NiagaraFloat", b"") for i in range(MAX_COMPONENTS + 1)])


def _tree(slots: int, back_to: int) -> bytes:
    """A canvas with ``slots`` slots that all hold object ``back_to`` (3 is the canvas itself)."""
    s = Sample("/Island/UI/UW_Loop")
    s.export("WidgetBlueprint", "UW_Loop", 0)
    s.export("WidgetTree", "WidgetTree", 1, s.tag("RootWidget", OBJECT, struct.pack("<i", 3)))
    refs = struct.pack(f"<i{slots}i", slots, *([4] * slots))
    s.export("CanvasPanel", "Canvas", 2, s.tag("Slots", ("ArrayProperty", OBJECT), refs))
    s.export("CanvasPanelSlot", "Slot", 3, s.tag("Content", OBJECT, struct.pack("<i", back_to)))
    s.export("Image", "Icon", 2)
    return s.build()


@pytest.mark.parametrize("slots", [1, 2])
def test_a_widget_tree_that_leads_back_into_itself_is_refused(tmp_path, slots):
    file = tmp_path / "UW_Loop.uasset"
    file.write_bytes(_tree(slots, back_to=3))
    with pytest.raises(ReadError, match="too large or too deep"):
        build_umg_spec(file, project_resolver(tmp_path))
    file.write_bytes(_tree(slots, back_to=5))
    assert len(build_umg_spec(file, project_resolver(tmp_path))["root"]["children"]) == slots


def test_an_animation_whose_default_is_zero_opens(tmp_path):
    """UEFN leaves a value out of the file when it is 0: "Visible" is one of them."""
    s = Sample("/Island/UI/UW_Fade")
    array = lambda *refs: struct.pack(f"<i{len(refs)}i", len(refs), *refs)  # noqa: E731
    struct_of = lambda name: ("StructProperty", (name,))  # noqa: E731
    s.export("WidgetBlueprint", "UW_Fade", 0, s.tag("Animations", ("ArrayProperty", OBJECT), array(2)))
    s.export("WidgetAnimation", "Fade", 1, s.tag("MovieScene", OBJECT, struct.pack("<i", 3)) + s.tag(
        "AnimationBindings", ("ArrayProperty", struct_of("WidgetAnimationBinding")), struct.pack("<i", 1) + s.tag("WidgetName", ("NameProperty",), s.name("Icon")) + s.end()))
    s.export("MovieScene", "Scene", 2, s.tag("ObjectBindings", ("ArrayProperty", struct_of("MovieSceneBinding")),
                                             struct.pack("<i", 1) + s.tag("Tracks", ("ArrayProperty", OBJECT), array(4)) + s.end()))
    s.export("MovieSceneEnumTrack", "Track", 3, s.tag("PropertyBinding", struct_of("MovieScenePropertyBinding"), s.tag("PropertyPath", ("StrProperty",), fstring("Visibility")) + s.end())
             + s.tag("Sections", ("ArrayProperty", OBJECT), array(5)))
    s.export("MovieSceneEnumSection", "Section", 4, s.tag("EnumCurve", struct_of("MovieSceneByteChannel"), s.tag("bHasDefaultValue", ("BoolProperty",), b"", flags=0x10) + s.end()))
    file = tmp_path / "UW_Fade.uasset"
    file.write_bytes(s.build())
    (track,) = build_umg_spec(file, project_resolver(tmp_path))["animations"][0]["tracks"]
    assert track["widget"] == "Icon" and track["kind"] == "visibility" and track["default"] == 0


OUTSIDE = ["\\\\server\\share\\x", "\\\\server", "C:", "D:x", "..", ".", "", "a\0b"]


@pytest.mark.parametrize("part", OUTSIDE)
def test_an_asset_path_never_leaves_the_project(tmp_path, monkeypatch, part):
    with pytest.raises(ReadError):
        asset_under(tmp_path, ["UI", part])

    def asked(path):
        assert str(path).startswith(str(tmp_path)), f"asked the PC for {path}"
        return False

    monkeypatch.setattr(Path, "is_file", asked)
    assert project_resolver(tmp_path)(f"/Island/{part}/T_Icon.T_Icon") is None
    file = tmp_path / "UI" / "UW_Card.uasset"
    assert relative_to_package(file, "/Island/UI/UW_Card", f"/Island/UI/{part}/T_Icon.T_Icon") is None


def test_asset_under_keeps_plain_names(tmp_path):
    assert asset_under(tmp_path, ["UI", "T_Icon"]) == tmp_path / "UI" / "T_Icon.uasset"
