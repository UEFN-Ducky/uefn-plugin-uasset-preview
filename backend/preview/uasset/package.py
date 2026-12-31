"""Read the tables of an uncooked UE5 package: names, imports, exports.

Only what the previews need. Covers the editor packages UEFN writes (UE5 object
versions 1000+); cooked or older packages raise ``ReadError``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .reader import ReadError, Reader

PACKAGE_TAG = 0x9E2A83C1
PKG_FILTER_EDITOR_ONLY = 0x80000000

# EUnrealEngineObjectUE5Version
UE5_OPTIONAL_RESOURCES = 1003
UE5_REMOVE_OBJECT_EXPORT_PACKAGE_GUID = 1005
UE5_TRACK_OBJECT_EXPORT_IS_INHERITED = 1006
UE5_SOFTOBJECTPATH_REMOVE_ASSET_PATH_FNAMES = 1007
UE5_ADD_SOFTOBJECTPATH_LIST = 1008
UE5_DATA_RESOURCES = 1009
UE5_SCRIPT_SERIALIZATION_OFFSET = 1010
UE5_PROPERTY_TAG_EXTENSION = 1011
UE5_PROPERTY_TAG_COMPLETE_TYPE_NAME = 1012
UE5_METADATA_SERIALIZATION_OFFSET = 1014
UE5_VERSE_CELLS = 1015
UE5_PACKAGE_SAVED_HASH = 1016
UE5_IMPORT_TYPE_HIERARCHIES = 1018


@dataclass
class Import:
    class_package: str
    class_name: str
    outer_index: int
    object_name: str


@dataclass
class Export:
    index: int
    class_index: int
    super_index: int
    template_index: int
    outer_index: int
    object_name: str
    object_flags: int
    serial_size: int
    serial_offset: int
    script_start: int = 0
    script_end: int = 0
    size_pos: int = 0  # file position of serial_size (serial_offset follows)
    script_pos: int = 0  # file position of script_start (script_end follows); 0 if absent


@dataclass
class Package:
    data: bytes
    ue4_version: int = 0
    ue5_version: int = 0
    package_name: str = ""
    package_flags: int = 0
    names: list[str] = field(default_factory=list)
    imports: list[Import] = field(default_factory=list)
    exports: list[Export] = field(default_factory=list)
    soft_object_paths: list[str] = field(default_factory=list)
    bulk_data_start: int = 0
    payload_toc_offset: int = 0
    # file positions of the summary's absolute offsets that sit after the export data
    bulk_data_start_pos: int = 0
    payload_toc_pos: int = 0
    data_resource_offset: int = 0
    data_resource_pos: int = 0
    fields: dict[str, tuple[int, int, bool]] = field(default_factory=dict)  # summary field -> (pos, value, 64-bit)
    names_end: int = 0
    total_header_size: int = 0

    # -- names -------------------------------------------------------------

    def read_name(self, r: Reader) -> str:
        """FName as stored in export data: name-table index + instance number."""
        index = r.i32()
        number = r.i32()
        if not 0 <= index < len(self.names):
            raise ReadError(f"name index {index} out of range at {r.pos - 8}")
        base = self.names[index]
        return f"{base}_{number - 1}" if number > 0 else base

    # -- object references ---------------------------------------------------

    def object_name(self, index: int) -> str:
        if index > 0 and index <= len(self.exports):
            return self.exports[index - 1].object_name
        if index < 0 and -index <= len(self.imports):
            return self.imports[-index - 1].object_name
        return ""

    def object_path(self, index: int) -> str:
        """``/Package/Path.Object`` (imports) or ``Outer.Object`` chain (exports)."""
        parts: list[str] = []
        seen = 0
        while index != 0 and seen < 64:
            seen += 1
            if index > 0:
                if index > len(self.exports):
                    break
                exp = self.exports[index - 1]
                parts.append(exp.object_name)
                index = exp.outer_index
            else:
                if -index > len(self.imports):
                    break
                imp = self.imports[-index - 1]
                parts.append(imp.object_name)
                index = imp.outer_index
        parts.reverse()
        if not parts:
            return ""
        if parts[0].startswith("/"):
            head = parts[0]
            if len(parts) == 1:
                return head
            return head + "." + ":".join([parts[1]] + [".".join(parts[2:])] if len(parts) > 2 else [parts[1]])
        return ".".join(parts)

    def class_name(self, export: Export) -> str:
        return self.object_name(export.class_index)

    def class_path(self, export: Export) -> str:
        return self.object_path(export.class_index)

    def export_children(self, export: Export) -> list[Export]:
        return [e for e in self.exports if e.outer_index == export.index]

    def find_export(self, name: str, class_name: str = "") -> Optional[Export]:
        for exp in self.exports:
            if exp.object_name == name and (not class_name or self.class_name(exp) == class_name):
                return exp
        return None


def main_asset_class(source: Path | str) -> str:
    """Class of the asset a .uasset holds (``WidgetBlueprint``, ``Texture2D``…); '' if unreadable."""
    try:
        return header_class(load_header(source))
    except (ReadError, OSError):
        return ""


def header_class(pkg: Package) -> str:
    """Class of the asset ``pkg`` holds; '' when no top-level object carries the package's name."""
    stem = pkg.package_name.rsplit("/", 1)[-1]
    for exp in pkg.exports:
        if exp.outer_index == 0 and exp.object_name == stem:
            return pkg.class_name(exp)
    return ""


def load_header(source: Path | str) -> Package:
    """The package's tables (names, imports, exports), without reading the whole file: an asset
    can be hundreds of MB, while its name and class sit in the first KB. No property can be read
    from the result (``data`` is only the start of the file)."""
    with open(source, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        data = b""
        for wanted in (256 * 1024, 4 * 1024 * 1024):
            data += f.read(wanted - len(data))
            if len(data) >= size:
                break
            try:
                return load_package(data, file_size=size)
            except ReadError:
                if not data.startswith(PACKAGE_TAG.to_bytes(4, "little")):
                    raise
        data += f.read()
    return load_package(data)


def _custom_versions(r: Reader) -> None:
    count = r.i32()
    if not 0 <= count < 4096:
        raise ReadError(f"implausible custom version count {count}")
    r.raw(count * 20)


def _engine_version(r: Reader) -> None:
    r.raw(10)  # major, minor, patch (uint16 each) + changelist (uint32)
    r.fstring()


def load_package(source: Path | str | bytes, *, file_size: int = 0) -> Package:
    data = source if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    data = bytes(data)
    size = max(len(data), file_size)  # ``load_header`` hands over the start of a larger file
    r = Reader(data)
    if len(data) < 64 or r.u32() != PACKAGE_TAG:
        raise ReadError("not an Unreal package (bad tag)")
    legacy = r.i32()
    if legacy > -8:
        raise ReadError(f"unsupported package (legacy file version {legacy}, need UE5)")
    r.i32()  # LegacyUE3Version
    pkg = Package(data=data)

    def mark(name: str, wide: bool = False) -> int:
        """Read a summary field and remember where it is, for the writer."""
        position = r.pos
        value = r.i64() if wide else r.i32()
        pkg.fields[name] = (position, value, wide)
        return value

    pkg.ue4_version = r.i32()
    pkg.ue5_version = r.i32()
    r.i32()  # licensee version
    if pkg.ue5_version == 0:
        raise ReadError("unversioned (cooked) package — only editor packages are supported")
    ue5 = pkg.ue5_version
    if ue5 >= UE5_PACKAGE_SAVED_HASH:
        r.raw(20)  # SavedHash
        pkg.total_header_size = mark("total_header_size")
    _custom_versions(r)
    if ue5 < UE5_PACKAGE_SAVED_HASH:
        pkg.total_header_size = mark("total_header_size")
    pkg.package_name = r.fstring()
    pkg.package_flags = r.u32()
    editor = not (pkg.package_flags & PKG_FILTER_EDITOR_ONLY)
    if not editor:
        raise ReadError("cooked package (editor-only data stripped) is not supported")
    name_count, name_offset = mark("name_count"), mark("name_offset")
    soft_count = soft_offset = 0
    if ue5 >= UE5_ADD_SOFTOBJECTPATH_LIST:
        soft_count, soft_offset = r.i32(), mark("soft_object_paths_offset")
    r.fstring()  # LocalizationId
    r.i32(), mark("gatherable_text_offset")
    export_count, export_offset = r.i32(), mark("export_offset")
    import_count, import_offset = mark("import_count"), mark("import_offset")
    if ue5 >= UE5_VERSE_CELLS:
        r.i32(), mark("cell_export_offset"), r.i32(), mark("cell_import_offset")
    if ue5 >= UE5_METADATA_SERIALIZATION_OFFSET:
        mark("metadata_offset")
    mark("depends_offset")
    r.i32(), mark("soft_package_references_offset")
    mark("searchable_names_offset")
    mark("thumbnail_table_offset")
    if ue5 >= UE5_IMPORT_TYPE_HIERARCHIES:
        r.i32(), mark("import_type_hierarchies_offset")
    if ue5 < UE5_PACKAGE_SAVED_HASH:
        r.guid()
    r.guid()  # PersistentGuid
    generations = r.i32()
    if not 0 <= generations < 1024:
        raise ReadError(f"implausible generation count {generations}")
    r.raw(generations * 8)
    _engine_version(r)
    _engine_version(r)
    r.u32()  # CompressionFlags
    if r.i32() != 0:
        raise ReadError("package-level compression is not supported")
    r.u32()  # PackageSource
    for _ in range(r.i32()):
        r.fstring()
    mark("asset_registry_data_offset")
    pkg.bulk_data_start_pos = r.pos
    pkg.bulk_data_start = mark("bulk_data_start", True)
    mark("world_tile_info_offset")
    chunk_ids = r.i32()
    if not 0 <= chunk_ids < 4096:
        raise ReadError(f"implausible chunk id count {chunk_ids}")
    r.raw(chunk_ids * 4)
    r.i32(), mark("preload_dependency_offset")
    mark("names_referenced_from_export_data_count")
    pkg.payload_toc_pos = r.pos
    pkg.payload_toc_offset = mark("payload_toc_offset", True)
    if ue5 >= UE5_DATA_RESOURCES:
        pkg.data_resource_pos = r.pos
        pkg.data_resource_offset = mark("data_resource_offset")

    for count, offset, what in (
        (name_count, name_offset, "name"),
        (export_count, export_offset, "export"),
        (import_count, import_offset, "import"),
    ):
        if not (0 <= count < 5_000_000 and 0 <= offset <= size):
            raise ReadError(f"implausible {what} table ({count} entries at {offset})")

    r.pos = name_offset
    for _ in range(name_count):
        pkg.names.append(r.fstring())
        r.raw(4)  # two 16-bit hashes
    pkg.names_end = r.pos

    if soft_count:
        r.pos = soft_offset
        for _ in range(soft_count):
            package_name = pkg.read_name(r)
            asset_name = pkg.read_name(r)
            sub_path = r.fstring()
            path = package_name if asset_name in ("", "None") else f"{package_name}.{asset_name}"
            pkg.soft_object_paths.append(f"{path}:{sub_path}" if sub_path else path)

    r.pos = import_offset
    for _ in range(import_count):
        class_package = pkg.read_name(r)
        class_name = pkg.read_name(r)
        outer_index = r.i32()
        object_name = pkg.read_name(r)
        r.raw(8)  # PackageName (editor)
        if ue5 >= UE5_OPTIONAL_RESOURCES:
            r.i32()  # bImportOptional
        pkg.imports.append(Import(class_package, class_name, outer_index, object_name))

    r.pos = export_offset
    for i in range(export_count):
        class_index, super_index, template_index, outer_index = r.i32(), r.i32(), r.i32(), r.i32()
        object_name = pkg.read_name(r)
        object_flags = r.u32()
        size_pos = r.pos
        serial_size, serial_offset = r.i64(), r.i64()
        r.raw(12)  # bForcedExport, bNotForClient, bNotForServer
        if ue5 < UE5_REMOVE_OBJECT_EXPORT_PACKAGE_GUID:
            r.guid()
        if ue5 >= UE5_TRACK_OBJECT_EXPORT_IS_INHERITED:
            r.i32()
        r.u32()  # PackageFlags
        r.raw(8)  # bNotAlwaysLoadedForEditorGame, bIsAsset
        if ue5 >= UE5_OPTIONAL_RESOURCES:
            r.i32()  # bGeneratePublicHash
        r.raw(20)  # dependency header
        script_start = script_end = script_pos = 0
        if ue5 >= UE5_SCRIPT_SERIALIZATION_OFFSET:
            script_pos = r.pos
            script_start, script_end = r.i64(), r.i64()
        if not (0 <= serial_offset <= size and 0 <= serial_size <= size):
            raise ReadError(f"export {i} ({object_name}) points outside the file")
        pkg.exports.append(
            Export(
                index=i + 1,
                class_index=class_index,
                super_index=super_index,
                template_index=template_index,
                outer_index=outer_index,
                object_name=object_name,
                object_flags=object_flags,
                serial_size=serial_size,
                serial_offset=serial_offset,
                script_start=script_start,
                size_pos=size_pos,
                script_pos=script_pos,
                script_end=script_end,
            )
        )
    return pkg
