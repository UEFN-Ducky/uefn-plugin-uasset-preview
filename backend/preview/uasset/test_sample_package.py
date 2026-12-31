"""A small package made in memory, laid out as UEFN saves one, and the reader on it.

No project asset is shipped with the plugin: this is what the tests read, edit and damage.
"""

from __future__ import annotations

import struct

from .package import load_header, load_package, main_asset_class
from .props import Ref, export_properties

FLOAT, OBJECT, INT, NAME = ("FloatProperty",), ("ObjectProperty",), ("IntProperty",), ("NameProperty",)
TAIL = b"what follows the objects"


def fstring(text: str) -> bytes:
    return struct.pack("<i", len(text) + 1) + text.encode("ascii") + b"\0" if text else struct.pack("<i", 0)


class Sample:
    """Objects first (their names are collected on the way), then ``build`` writes the tables around them."""

    def __init__(self, package_name: str) -> None:
        self.package_name = package_name
        self.names = ["None"]
        self.imports: list[tuple[str, str, int, str]] = []
        self.exports: list[tuple[int, int, str, bytes]] = []  # class, outer, name, properties

    def name(self, text: str) -> bytes:
        if text not in self.names:
            self.names.append(text)
        return struct.pack("<ii", self.names.index(text), 0)

    def add_import(self, class_name: str, name: str, outer: int = 0, module: str = "/Script/CoreUObject") -> int:
        entry = (module, class_name, outer, name)
        if entry not in self.imports:
            self.imports.append(entry)
        return -(self.imports.index(entry) + 1)

    def export(self, class_name: str, name: str, outer: int, props: bytes = b"") -> int:
        cls = self.add_import("Class", class_name, self.add_import("Package", "/Script/UMG"))
        self.exports.append((cls, outer, name, props))
        return len(self.exports)

    def type(self, tree: tuple) -> bytes:
        inner = tree[1:]
        return self.name(tree[0]) + struct.pack("<i", len(inner)) + b"".join(self.type(t) for t in inner)

    def tag(self, name: str, tree: tuple, value: bytes, *, flags: int = 0, index: int = 0) -> bytes:
        head = self.name(name) + self.type(tree) + struct.pack("<iB", len(value), flags | (1 if index else 0))
        return head + (struct.pack("<i", index) if index else b"") + value

    def end(self) -> bytes:
        return self.name("None")

    def build(self) -> bytes:
        objects = [b"\0" + props + self.end() + bytes(4) for _cls, _outer, _name, props in self.exports]
        imports = b"".join(self.name(module) + self.name(cls) + struct.pack("<i", outer) + self.name(name)
                           + self.end() + struct.pack("<i", 0) for module, cls, outer, name in self.imports)
        export_names = [self.name(name) for _cls, _outer, name, _props in self.exports]
        names = b"".join(fstring(n) + bytes(4) for n in self.names)  # after the last name was asked for
        bits = struct.pack("<i", len(self.imports)) + bytes(4 * ((len(self.imports) + 31) // 32)) + struct.pack("<i", 0)

        def summary(at: dict[str, int]) -> bytes:
            zero = struct.pack("<i", 0)
            return b"".join((
                struct.pack("<Iiiiii", 0x9E2A83C1, -9, 0, 522, 1018, 0), bytes(20), struct.pack("<i", at["header"]), zero,
                fstring(self.package_name), struct.pack("<I", 0), struct.pack("<ii", len(self.names), at["names"]),
                zero * 2, fstring(""), zero * 2,  # soft object paths, localization id, gatherable text
                struct.pack("<iiii", len(self.exports), at["exports"], len(self.imports), at["imports"]),
                zero * 4, zero, zero, zero * 2, zero, zero, zero * 2,  # cells, metadata, depends, soft refs, searchable, thumbnails, hierarchies
                bytes(16), zero, bytes(10), fstring(""), bytes(10), fstring(""),  # guid, generations, engine versions
                zero, zero, zero, zero,  # compression flags, chunks, source, packages to cook
                struct.pack("<iq", at["registry"], at["objects_end"]), zero, zero, zero * 2,  # registry, bulk data, tile info, chunks, preload
                struct.pack("<i", len(self.names)), struct.pack("<q", 0), zero,  # names in export data, payloads, data resources
            ))

        at = dict.fromkeys(("header", "names", "exports", "imports", "registry", "objects_end"), 0)
        at["names"] = len(summary(at))
        at["imports"] = at["names"] + len(names)
        at["exports"] = at["imports"] + len(imports)
        at["registry"] = at["exports"] + 112 * len(self.exports)
        at["header"] = at["registry"] + 8 + len(bits)
        table, position = b"", at["header"]
        for (cls, outer, _name, _props), name, data in zip(self.exports, export_names, objects):
            table += struct.pack("<iiii", cls, 0, 0, outer) + name + struct.pack("<Iqq", 0, len(data), position)
            table += bytes(12 + 4 + 4 + 8 + 4 + 20) + struct.pack("<qq", 0, 0)
            position += len(data)
        at["objects_end"] = position
        return summary(at) + names + imports + table + struct.pack("<q", at["registry"] + 8) + bits + b"".join(objects) + TAIL


def widget_blueprint(package_name: str = "/Island/UI/UW_Card") -> bytes:
    """A Widget Blueprint whose tree is one image, ``Icon``."""
    s = Sample(package_name)
    blueprint = s.export("WidgetBlueprint", package_name.rsplit("/", 1)[-1], 0)
    tree = s.export("WidgetTree", "WidgetTree", blueprint, s.tag("RootWidget", OBJECT, struct.pack("<i", 3)))
    s.export("Image", "Icon", tree, s.tag("RenderOpacity", FLOAT, struct.pack("<f", 1.0)))
    return s.build()


def test_the_sample_reads_back():
    pkg = load_package(widget_blueprint())
    assert pkg.package_name == "/Island/UI/UW_Card"
    assert [(e.object_name, pkg.class_name(e), e.outer_index) for e in pkg.exports] == [
        ("UW_Card", "WidgetBlueprint", 0), ("WidgetTree", "WidgetTree", 1), ("Icon", "Image", 2)]
    assert export_properties(pkg, pkg.exports[1]) == {"RootWidget": Ref(3)}
    assert export_properties(pkg, pkg.exports[2]) == {"RenderOpacity": 1.0}


def test_the_header_alone_names_the_asset_without_reading_a_large_file(tmp_path):
    data = widget_blueprint()
    file = tmp_path / "UW_Card.uasset"
    file.write_bytes(data + bytes(6 * 1024 * 1024))
    header = load_header(file)
    assert main_asset_class(file) == "WidgetBlueprint"
    assert header.package_name == "/Island/UI/UW_Card" and len(header.data) < 1024 * 1024
    file.write_bytes(data)
    assert load_header(file).data == data
    file.write_bytes(b"not a package" * 100)
    assert main_asset_class(file) == ""
