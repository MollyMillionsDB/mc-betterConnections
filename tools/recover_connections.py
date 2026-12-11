#!/usr/bin/env python3
"""Offline, targeted BetterConnections rollback for modern Java Anvil saves."""
import argparse
import collections
import contextlib
import dataclasses
import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import zlib

SECTOR = 4096
MAX_NBT = 64 * 1024 * 1024
MAX_VERSION = 5023  # Java 26.3; refuse newer formats until verified.
DIRECTIONS = ((b"north", 0, -1), (b"east", 1, 0),
              (b"south", 0, 1), (b"west", -1, 0))
REGION_NAME = re.compile(r"r\.(-?\d+)\.(-?\d+)\.mca\Z")


class RecoveryError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise RecoveryError(message)


@dataclasses.dataclass
class Node:
    kind: int
    start: int
    end: int
    value: object


class NBT:
    """Parse offsets, retaining original bytes (including modified UTF-8)."""
    def __init__(self, raw):
        self.raw = raw
        self.pos = 0
        require(self.read(1) == b"\x0a", "NBT root is not a compound")
        self.string()
        self.root = self.payload(10)
        require(self.pos == len(raw), "Trailing bytes in chunk NBT")

    def read(self, size):
        require(0 <= size <= len(self.raw) - self.pos, "Truncated NBT")
        pos = self.pos
        self.pos += size
        return self.raw[pos:self.pos]

    def skip(self, size):
        require(0 <= size <= len(self.raw) - self.pos, "Truncated NBT")
        self.pos += size

    def number(self, fmt):
        return struct.unpack(fmt, self.read(struct.calcsize(fmt)))[0]

    def string(self):
        return self.read(self.number(">H"))

    def payload(self, kind, depth=0):
        require(depth <= 128, "NBT nesting too deep")
        start = self.pos
        if kind in (1, 2, 3, 4):
            value = self.number({1: ">b", 2: ">h", 3: ">i", 4: ">q"}[kind])
        elif kind in (5, 6):
            self.skip(4 if kind == 5 else 8)
            value = None
        elif kind in (7, 11, 12):
            count = self.number(">i")
            require(count >= 0, "Negative NBT array size")
            self.skip(count * {7: 1, 11: 4, 12: 8}[kind])
            value = count
        elif kind == 8:
            value = self.string()
        elif kind == 9:
            child = self.number(">B")
            count = self.number(">i")
            require(0 <= count <= len(self.raw) - self.pos, "Invalid NBT list size")
            require(0 <= child <= 12 and (child != 0 or count == 0), "Invalid NBT list type")
            value = (child, [self.payload(child, depth + 1) for _ in range(count)])
        elif kind == 10:
            value = {}
            while (child := self.number(">B")) != 0:
                name = self.string()
                require(name not in value, "Duplicate NBT compound key")
                value[name] = self.payload(child, depth + 1)
        else:
            raise RecoveryError(f"Unknown NBT tag {kind}")
        return Node(kind, start, self.pos, value)


def tag(node, name, kind=None, optional=False):
    require(node.kind == 10, "Expected NBT compound")
    item = node.value.get(name)
    if optional and item is None:
        return None
    require(item is not None and (kind is None or item.kind == kind),
            f"Missing/invalid NBT field {name!r}")
    return item


def nbt_string(value):
    return struct.pack(">H", len(value)) + value


def named(kind, name, payload):
    return bytes([kind]) + nbt_string(name) + payload


def patches(raw, changes, begin=0, end=None):
    """Replace nonoverlapping spans only; all unrelated NBT is byte-identical."""
    end = len(raw) if end is None else end
    result = []
    pos = begin
    for start, stop, value in sorted(changes):
        require(pos <= start <= stop <= end, "Overlapping NBT edits")
        result.extend((raw[pos:start], value))
        pos = stop
    result.append(raw[pos:end])
    return b"".join(result)


def kind(name):
    if b":" in name and not name.startswith(b"minecraft:"):
        return "other"
    name = name.removeprefix(b"minecraft:")
    if name == b"nether_brick_fence":
        return "nether"
    if name.endswith(b"_fence"):
        return "wood"
    if name.endswith(b"glass_pane"):
        return "pane"
    if name.endswith(b"_bars"):
        return "bar"
    if name.endswith(b"_wall"):
        return "wall"
    return "other"


def extra_pair(a, b):
    fences = ("wood", "nether")
    if a in fences and b in fences:
        return a != b
    return ((a in fences and b in ("pane", "bar", "wall"))
            or (b in fences and a in ("pane", "bar", "wall")))


@dataclasses.dataclass
class State:
    node: Node
    name: bytes
    properties: dict

    @classmethod
    def parse(cls, node):
        if node.kind == 8:
            return cls(node, node.value, {})
        require(node.kind == 10, "Unexpected block palette entry type")
        wrapped = tag(node, b"", 8, optional=True)
        if wrapped is not None:
            require(len(node.value) == 1, "Invalid wrapped default state")
            return cls(node, wrapped.value, {})
        modern = b"id" in node.value
        name = tag(node, b"id" if modern else b"Name", 8).value
        props = tag(node, b"properties" if modern else b"Properties", 10, optional=True)
        if props is not None:
            require(all(p.kind == 8 for p in props.value.values()), "Non-string block property")
        return cls(node, name, {} if props is None else props.value)

    @property
    def kind(self):
        return kind(self.name)

    def changes(self, raw, sides):
        return patches(raw, [(self.properties[side].start, self.properties[side].end,
                              nbt_string(value)) for side, value in sides],
                       self.node.start, self.node.end)


class Section:
    def __init__(self, raw, node):
        self.raw = raw
        self.y = tag(node, b"Y", 1).value
        self.states = tag(node, b"block_states", 10, optional=True)
        if self.states is None:
            self.palette = []
            self.indices = None
            return
        self.palette_tag = tag(self.states, b"palette", 9)
        self.palette_kind, entries = self.palette_tag.value
        require(1 <= len(entries) <= 4096, "Invalid block palette size")
        self.palette = [State.parse(p) for p in entries]
        self.data_tag = tag(self.states, b"data", 12, optional=True)
        self.indices = None
        if len(entries) == 1 and self.data_tag is None:
            return
        require(self.data_tag is not None, "Missing packed block indices")
        bits = max(4, (len(entries) - 1).bit_length())
        per = 64 // bits
        count = (4096 + per - 1) // per
        require(self.data_tag.value == count, "Invalid packed block index length")
        longs = struct.unpack_from(f">{count}Q", raw, self.data_tag.start + 4)
        mask = (1 << bits) - 1
        self.indices = [(longs[i // per] >> (i % per * bits)) & mask for i in range(4096)]
        require(all(i < len(entries) for i in self.indices), "Invalid palette index")

    def state(self, idx):
        if not self.palette:
            return None
        return self.palette[0 if self.indices is None else self.indices[idx]]

    def edits(self, replacements):
        """Split shared palette states by location; compact unused states."""
        if not replacements:
            return []
        require(self.palette_kind == 10, "Cannot modify a string-only palette")
        # Never change an existing shared entry globally: every position gets its own choice.
        raw_entries = [self.raw[s.node.start:s.node.end] for s in self.palette]
        new_entries = []
        lookup = {}
        new_indices = []
        for i in range(4096):
            old = 0 if self.indices is None else self.indices[i]
            value = replacements.get(i, raw_entries[old])
            if value not in lookup:
                lookup[value] = len(new_entries)
                new_entries.append(value)
            new_indices.append(lookup[value])
        palette_payload = b"\x0a" + struct.pack(">i", len(new_entries)) + b"".join(new_entries)
        edits = [(self.palette_tag.start, self.palette_tag.end, palette_payload)]
        # Keep a packed array even for one palette entry if originally present;
        # when compacting to one, omit it instead (the canonical uniform encoding).
        if len(new_entries) == 1:
            if self.data_tag is not None:
                # The named tag header is fixed: type, u16 name length, 'data'.
                edits.append((self.data_tag.start - 7, self.data_tag.end, b""))
        else:
            bits = max(4, (len(new_entries) - 1).bit_length())
            per = 64 // bits
            longs = [0] * ((4096 + per - 1) // per)
            for i, index in enumerate(new_indices):
                longs[i // per] |= index << (i % per * bits)
            payload = struct.pack(">i", len(longs)) + struct.pack(f">{len(longs)}Q", *longs)
            if self.data_tag is None:
                edits.append((self.states.end - 1, self.states.end - 1, named(12, b"data", payload)))
            else:
                edits.append((self.data_tag.start, self.data_tag.end, payload))
        return edits


class Chunk:
    def __init__(self, raw, x, z):
        self.raw = raw
        root = NBT(raw).root
        version = tag(root, b"DataVersion", 3).value
        require(2860 <= version <= MAX_VERSION, f"Unsupported chunk DataVersion {version}")
        require(tag(root, b"xPos", 3).value == x and tag(root, b"zPos", 3).value == z,
                "Chunk coordinates do not match region location")
        t, nodes = tag(root, b"sections", 9).value
        require(t == 10 or not nodes, "Unexpected chunk section list")
        self.sections = {}
        for node in nodes:
            sec = Section(raw, node)
            require(sec.y not in self.sections, "Duplicate chunk section")
            self.sections[sec.y] = sec

    def at(self, x, y, z):
        section = self.sections.get(y // 16)
        if section is None:
            return None
        return section.state(((y & 15) << 8) | ((z & 15) << 4) | (x & 15))


def decompress(record):
    codec = record[0]
    require(codec in (1, 2, 3), f"Unsupported region compression {codec} (external/LZ4/custom)")
    if codec == 3:
        raw = record[1:]
        require(len(raw) <= MAX_NBT, "Chunk exceeds NBT limit")
        return raw
    d = zlib.decompressobj(31 if codec == 1 else 15)
    raw = d.decompress(record[1:], MAX_NBT + 1)
    require(len(raw) <= MAX_NBT and d.eof and not d.unused_data and not d.unconsumed_tail,
            "Invalid or oversized compressed chunk")
    return raw


class Region:
    def __init__(self, path):
        self.path = path
        match = REGION_NAME.fullmatch(path.name)
        require(match is not None, f"Unexpected region name: {path}")
        self.x, self.z = map(int, match.groups())
        require(not path.is_symlink() and path.is_file(), f"Not a regular region file: {path}")
        size = path.stat().st_size
        require(size >= 2 * SECTOR and size % SECTOR == 0, f"Invalid region size: {path}")
        with path.open("rb") as f:
            self.header = f.read(2 * SECTOR)
        self.locations = {}
        used = {0, 1}
        for slot in range(1024):
            item = int.from_bytes(self.header[slot * 4:slot * 4 + 4], "big")
            if item == 0:
                continue
            offset, count = item >> 8, item & 255
            require(offset >= 2 and count and offset + count <= size // SECTOR,
                    f"Invalid region offset: {path} slot {slot}")
            span = set(range(offset, offset + count))
            require(not (span & used), f"Overlapping region chunks: {path}")
            used.update(span)
            self.locations[slot] = (offset, count)

    def record(self, slot):
        offset, count = self.locations[slot]
        with self.path.open("rb") as f:
            f.seek(offset * SECTOR)
            length = struct.unpack(">I", f.read(4))[0]
            require(1 <= length <= count * SECTOR - 4, "Invalid chunk record length")
            record = f.read(length)
            require(len(record) == length, "Truncated chunk record")
        return record

    def stage(self, replacements, path):
        # Copy unchanged compressed records verbatim; preserve the timestamp table.
        header = bytearray(self.header)
        offset = 2
        with path.open("wb") as f:
            f.write(header)
            for slot in self.locations:
                record = replacements[slot] if slot in replacements else self.record(slot)
                body = struct.pack(">I", len(record)) + record
                count = (len(body) + SECTOR - 1) // SECTOR
                require(count <= 255 and offset < 1 << 24, "Region record too large")
                header[slot * 4:slot * 4 + 4] = ((offset << 8) | count).to_bytes(4, "big")
                f.write(body)
                f.write(bytes(count * SECTOR - len(body)))
                offset += count
            f.seek(0)
            f.write(header)
            f.flush()
            os.fsync(f.fileno())
        preserve_metadata(self.path, path)


class Dimension:
    def __init__(self, folder):
        self.folder = folder
        self.regions = {}
        for path in sorted(folder.glob("*.mca")):
            region = Region(path)
            self.regions[(region.x, region.z)] = region
        self.cache = collections.OrderedDict()

    def chunk(self, x, z):
        key = (x, z)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        region = self.regions.get((x // 32, z // 32))
        slot = (z & 31) * 32 + (x & 31)
        value = None
        if region and slot in region.locations:
            try:
                value = Chunk(decompress(region.record(slot)), x, z)
            except (RecoveryError, OSError, zlib.error, struct.error) as error:
                raise RecoveryError(f"{region.path} chunk ({x}, {z}): {error}") from error
        self.cache[key] = value
        if len(self.cache) > 24:
            self.cache.popitem(last=False)
        return value

    def repair_chunk(self, x, z, counts, report=None):
        chunk = self.chunk(x, z)
        edits = []
        for sy, sec in chunk.sections.items():
            candidates = {}
            for index, state in enumerate(sec.palette):
                if state.kind != "other":
                    sides = [(side, dx, dz, b"none" if state.kind == "wall" else b"false")
                             for side, dx, dz in DIRECTIONS
                             if side in state.properties and state.properties[side].value in
                             ((b"low", b"tall") if state.kind == "wall" else (b"true",))]
                    if sides:
                        candidates[index] = sides
            if not candidates:
                continue
            replacements = {}
            for i in range(4096):
                index = 0 if sec.indices is None else sec.indices[i]
                if index not in candidates:
                    continue
                state = sec.palette[index]
                bx, by, bz = x * 16 + (i & 15), sy * 16 + (i >> 8), z * 16 + ((i >> 4) & 15)
                changes = []
                for side, dx, dz, replacement in candidates[index]:
                    nx, nz = bx + dx, bz + dz
                    neighbor_chunk = self.chunk(nx // 16, nz // 16)
                    if neighbor_chunk is None:
                        # No proof of a matching neighbor; do not guess at missing chunks.
                        counts["unknown_edges"] += 1
                        continue
                    neighbor = neighbor_chunk.at(nx, by, nz)
                    if neighbor and extra_pair(state.kind, neighbor.kind):
                        changes.append((side, replacement))
                        counts["faces"] += 1
                if changes:
                    counts["blocks"] += 1
                    if report is not None:
                        report(bx, by, bz, state, changes)
                    replacements[i] = state.changes(chunk.raw, changes)
            edits.extend(sec.edits(replacements))
        if edits:
            counts["chunks"] += 1
            return patches(chunk.raw, edits)
        return None


def dimensions(root):
    result = {}
    if (root / "region").is_dir():
        result["minecraft:overworld"] = root / "region"
    for folder, name in (("DIM-1", "minecraft:the_nether"), ("DIM1", "minecraft:the_end")):
        if (root / folder / "region").is_dir():
            result[name] = root / folder / "region"
    modern = root / "dimensions"
    if modern.is_dir():
        for base, dirs, _ in os.walk(modern, followlinks=False):
            for d in dirs:
                require(not (Path(base) / d).is_symlink(), f"Symlink under dimensions: {Path(base) / d}")
            if "region" in dirs:
                parent = Path(base)
                parts = parent.relative_to(modern).parts
                require(len(parts) >= 2, f"Unexpected dimension path: {parent}")
                name = parts[0] + ":" + "/".join(parts[1:])
                require(name not in result, f"Multiple region folders for {name}")
                result[name] = parent / "region"
                dirs.remove("region")
    for path in result.values():
        require(path.resolve() == path, f"Symlinked region path: {path}")
    require(result, "No dimension region directories found")
    return result


@contextlib.contextmanager
def offline_lock(root):
    require((root / "level.dat").is_file(), f"No level.dat in {root}")
    lock = root / "session.lock"
    require(lock.is_file() and not lock.is_symlink(), "Missing or symlinked session.lock")
    with lock.open("r+b") as f:
        try:
            fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RecoveryError("World session.lock is held; stop Minecraft before proceeding") from error
        yield


def plugin_files(plugins, update):
    require(plugins.is_dir() and plugins.resolve() == plugins, "Invalid plugins directory")
    folder = plugins / update
    require(not folder.is_symlink(), "Symlinked plugin update directory")
    result = []
    for path in (plugins, folder):
        if path.is_dir():
            for child in sorted(path.iterdir()):
                if re.fullmatch(r"better-?connections.*\.jar", child.name, re.IGNORECASE):
                    require(child.is_file() and not child.is_symlink(), f"Not a regular plugin JAR: {child}")
                    result.append(child)
    return result


def temporary_near(path):
    fd, name = tempfile.mkstemp(prefix=".bc-recovery-", dir=path.parent)
    os.close(fd)
    return Path(name)


def preserve_metadata(source, destination):
    original = source.stat()
    current = destination.stat()
    if (original.st_uid, original.st_gid) != (current.st_uid, current.st_gid):
        os.chown(destination, original.st_uid, original.st_gid)
    shutil.copystat(source, destination)


def atomic_copy(source, destination):
    temp = temporary_near(destination)
    try:
        shutil.copy2(source, temp)
        preserve_metadata(source, temp)
        with temp.open("rb") as f:
            os.fsync(f.fileno())
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def run(args):
    root = args.world.resolve(strict=True)
    require(args.apply == bool(args.backup_dir), "--apply and --backup-dir must be used together")
    require(not args.uninstall or not args.dimension, "Uninstall must scan every dimension")
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", args.update_folder), "Invalid update folder")
    backup_base = args.backup_dir.resolve() if args.backup_dir else None
    if backup_base:
        require(not backup_base.is_relative_to(root), "Backup directory must be outside the world")
    staged = {}
    backup = None
    with offline_lock(root):
        try:
            dirs = dimensions(root)
            if args.dimension:
                require(args.dimension in dirs, f"Unknown dimension {args.dimension}; available: {', '.join(dirs)}")
                dirs = {args.dimension: dirs[args.dimension]}
            jars = plugin_files(args.plugins.resolve(strict=True), args.update_folder) if args.uninstall else []
            if args.uninstall and backup_base:
                require(not backup_base.is_relative_to(args.plugins.resolve()), "Backup must be outside plugins")
            totals = collections.Counter()
            for name, folder in sorted(dirs.items()):
                d = Dimension(folder)
                counts = collections.Counter()
                def report(x, y, z, state, changes):
                    sides = ", ".join(side.decode("ascii") + "=" + value.decode("ascii")
                                      for side, value in changes)
                    print(f"{name} ({x}, {y}, {z}) {state.name.decode('ascii')}: {sides}")

                for region in d.regions.values():
                    replacements = {}
                    for slot in region.locations:
                        x, z = region.x * 32 + slot % 32, region.z * 32 + slot // 32
                        counts["scanned"] += 1
                        raw = d.repair_chunk(x, z, counts, report if args.verbose else None)
                        if raw is not None and args.apply:
                            replacements[slot] = b"\x02" + zlib.compress(raw)
                    if replacements:
                        tmp = temporary_near(region.path)
                        staged[region.path] = tmp
                        region.stage(replacements, tmp)
                totals.update(counts)
                print(f"{name}: {counts['scanned']} chunks scanned, {counts['blocks']} blocks, "
                      f"{counts['faces']} connection faces in {counts['chunks']} chunks", flush=True)
            print(f"TOTAL: {totals['scanned']} chunks scanned; {totals['blocks']} blocks, "
                  f"{totals['faces']} faces in {totals['chunks']} chunks; "
                  f"{totals['unknown_edges']} faces bordering missing chunks (left unchanged).")
            for jar in jars:
                print(f"Plugin JAR to archive: {jar}")
            if not args.apply:
                print("DRY RUN: no region files or plugin files changed.")
                return
            backup_base.mkdir(parents=True, exist_ok=True)
            backup = Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("bc-recovery-%Y%m%d-%H%M%S-"),
                                           dir=backup_base))
            originals = {}
            for path in staged:
                originals[path] = backup / "world" / path.relative_to(root)
            for path in jars:
                originals[path] = backup / "plugins" / path.relative_to(args.plugins.resolve())
            for path, dest in originals.items():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
                preserve_metadata(path, dest)
                with dest.open("rb") as f:
                    os.fsync(f.fileno())
                sync_dir(dest.parent)
            manifest = backup / "manifest.json"
            manifest.write_text(json.dumps({"world": str(root), "dimension": args.dimension,
                "files": [{"original": str(p), "backup": str(b)} for p, b in originals.items()]}, indent=2) + "\n")
            with manifest.open("rb") as f:
                os.fsync(f.fileno())
            sync_dir(backup)
            sync_dir(backup_base)
            print(f"Original files preserved in: {backup}", flush=True)
            changed = []
            try:
                for path, tmp in staged.items():
                    os.replace(tmp, path)
                    changed.append(path)
                    sync_dir(path.parent)
                for path in jars:
                    path.unlink()
                    changed.append(path)
                    sync_dir(path.parent)
            except BaseException:
                for path in reversed(changed):
                    try:
                        atomic_copy(originals[path], path)
                        sync_dir(path.parent)
                    except OSError as error:
                        print(f"ROLLBACK FAILED for {path}: {error}. Restore from {originals[path]}", file=sys.stderr)
                raise
            print(f"APPLIED: {len(staged)} region files repaired, {len(jars)} plugin JARs archived.")
            if args.uninstall:
                print("Plugin configuration retained; reset world allowlist before any reinstall.")
        finally:
            for tmp in staged.values():
                tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--world", type=Path, required=True, help="World root containing level.dat and session.lock")
    parser.add_argument("--dimension", help="Exact dimension key (default: all dimensions)")
    parser.add_argument("--verbose", action="store_true", help="List affected block coordinates")
    parser.add_argument("--apply", action="store_true", help="Write corrections; otherwise scan only")
    parser.add_argument("--backup-dir", type=Path, help="Required with --apply; outside the world")
    parser.add_argument("--uninstall", action="store_true", help="Also archive plugin JARs; requires --plugins")
    parser.add_argument("--plugins", type=Path)
    parser.add_argument("--update-folder", default="update")
    args = parser.parse_args()
    try:
        require(not args.uninstall or args.plugins is not None, "--uninstall requires --plugins")
        run(args)
    except (RecoveryError, OSError, zlib.error, struct.error) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
