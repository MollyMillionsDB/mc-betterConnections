import fcntl
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import recover_connections as r


def s(name, value):
    return r.named(8, name, r.nbt_string(value))


def n(name, value):
    return r.named(3, name, struct.pack(">i", value))


def compound(name, *tags):
    return r.named(10, name, b"".join(tags) + b"\x00")


def state(name, modern=True, **props):
    if not props and modern:
        return s(b"", name.encode()) + b"\x00"
    fields = [s(b"id" if modern else b"Name", name.encode())]
    if props:
        fields.append(compound(b"properties" if modern else b"Properties",
                               *(s(k.encode(), v.encode()) for k, v in props.items())))
    return b"".join(fields) + b"\x00"


def section(palette, positions, sy=0, default=0):
    indices = [default] * 4096
    for (x, y, z), index in positions.items():
        indices[y * 256 + z * 16 + x] = index
    fields = [r.named(9, b"palette", b"\x0a" + struct.pack(">i", len(palette)) + b"".join(palette))]
    if len(palette) > 1:
        bits = max(4, (len(palette) - 1).bit_length())
        per = 64 // bits
        longs = [0] * ((4096 + per - 1) // per)
        for i, index in enumerate(indices):
            longs[i // per] |= index << ((i % per) * bits)
        fields.append(r.named(12, b"data", struct.pack(">i", len(longs)) + struct.pack(f">{len(longs)}Q", *longs)))
    return r.named(1, b"Y", struct.pack(">b", sy)) + compound(b"block_states", *fields) + b"\x00"


UNRELATED = compound(b"example", s(b"raw_mutf8", b"\xc0\x80"), n(b"number", 144))
ENTITY = compound(b"example_block_entity", r.named(7, b"payload", struct.pack(">i", 5) + b"abcde"))


def chunk(x, z, *sections, version=5023):
    return compound(b"", n(b"DataVersion", version), n(b"xPos", x), n(b"zPos", z),
                    r.named(9, b"sections", b"\x0a" + struct.pack(">i", len(sections)) + b"".join(sections)),
                    UNRELATED, ENTITY)


def region(path, chunks):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytearray(8192)
    records = []
    offset = 2
    for slot, raw in sorted(chunks.items()):
        record = b"\x02" + zlib.compress(raw)
        body = struct.pack(">I", len(record)) + record
        count = (len(body) + 4095) // 4096
        header[slot*4:slot*4+4] = ((offset << 8) | count).to_bytes(4, "big")
        header[4096+slot*4:4100+slot*4] = struct.pack(">I", 1234567)
        records.append(body + bytes(count * 4096 - len(body)))
        offset += count
    path.write_bytes(bytes(header) + b"".join(records))


class RecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.world = self.base / "data/world"
        self.world.mkdir(parents=True)
        (self.world / "session.lock").write_bytes(b"lock")
        (self.world / "level.dat").write_bytes(b"fixture")
        self.regions = self.world / "dimensions/minecraft/uwu/region"
        self.other = self.world / "dimensions/minecraft/overworld/region"
        region(self.other / "r.0.0.mca", {0: chunk(0, 0, section([state("minecraft:stone")], {}))})
        self.backup = self.base / "backups"
        self.plugins = self.base / "data/plugins"
        (self.plugins / "update").mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def command(self, *args, success=True):
        result = subprocess.run([sys.executable, str(ROOT / "tools/recover_connections.py"),
                                 "--world", str(self.world), *map(str, args)], capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        return result

    def snapshot(self):
        return {p: p.read_bytes() for p in self.world.rglob("*.mca")}

    def fixture(self):
        p = [state("minecraft:air"),
             state("minecraft:oak_fence", east="true", west="true", waterlogged="true"),
             state("minecraft:glass_pane", west="true"),
             state("minecraft:oak_fence", east="true"),
             state("minecraft:nether_brick_fence", west="true"),
             state("minecraft:cobblestone_wall", west="low", up="true", waterlogged="true"),
             state("minecraft:iron_bars", west="true"),
             state("minecraft:waxed_oxidized_copper_bars", west="true"),
             state("minecraft:blue_stained_glass_pane", west="true")]
        positions = {(1,0,1):1, (2,0,1):2, (0,0,1):3,
                     (1,0,3):1, (0,0,3):3, (2,0,3):3,  # same palette entry, vanilla branch preserved
                     (1,0,5):3, (2,0,5):4, (1,0,7):3, (2,0,7):5,
                     (1,0,9):3, (2,0,9):6, (1,0,11):3, (2,0,11):7,
                     (1,0,13):3, (2,0,13):8}
        path = self.regions / "r.0.0.mca"
        region(path, {0: chunk(0,0,section(p, positions)),
                      1: chunk(1,0,section([state("minecraft:stone")],{}))})
        return path

    def test_selective_repair_and_dry_run_and_idempotence(self):
        path = self.fixture()
        before = self.snapshot()
        clean_record = r.Region(path).record(1)
        scan = self.command("--dimension", "minecraft:uwu")
        self.assertIn("12 blocks, 12 connection faces", scan.stdout)
        self.assertEqual(before, self.snapshot())
        self.command("--dimension", "minecraft:uwu", "--apply", "--backup-dir", self.backup)
        after = r.Dimension(self.regions)
        def props(x,z):
            return {k:v.value for k,v in after.chunk(0,0).at(x,0,z).properties.items()}
        self.assertEqual(props(1,1), {b"east":b"false", b"west":b"true", b"waterlogged":b"true"})
        self.assertEqual(props(1,3)[b"east"], b"true")
        self.assertEqual(props(2,7), {b"west":b"none", b"up":b"true", b"waterlogged":b"true"})
        self.assertEqual(props(2,11)[b"west"], b"false")
        self.assertEqual(r.Region(path).record(1), clean_record)
        self.assertIn(UNRELATED, after.chunk(0,0).raw)
        self.assertIn(ENTITY, after.chunk(0,0).raw)
        self.assertEqual(self.other.joinpath("r.0.0.mca").read_bytes(), before[self.other/"r.0.0.mca"])
        saved = list(self.backup.rglob("r.0.0.mca"))
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].read_bytes(), before[path])
        again = self.snapshot()
        self.assertIn("0 blocks, 0 connection faces", self.command().stdout)
        self.command("--apply", "--backup-dir", self.backup)
        self.assertEqual(again, self.snapshot())

    def test_cross_region_negative_coordinates_and_old_palette(self):
        left = self.regions / "r.-1.0.mca"
        right = self.regions / "r.0.0.mca"
        region(left, {31: chunk(-1,0,section([state("minecraft:air", False),
                                              state("minecraft:oak_fence", False, east="true")],
                                             {(15,0,0):1}, sy=-1), version=4189)})
        region(right, {0: chunk(0,0,section([state("minecraft:air"),
                                             state("minecraft:glass_pane", west="true")],
                                            {(0,0,0):1}, sy=-1))})
        self.assertIn("2 blocks, 2 connection faces", self.command().stdout)
        self.command("--apply", "--backup-dir", self.backup)
        d = r.Dimension(self.regions)
        self.assertEqual(d.chunk(-1,0).at(-1,-16,0).properties[b"east"].value,b"false")
        self.assertEqual(d.chunk(0,0).at(0,-16,0).properties[b"west"].value,b"false")

    def test_uniform_palette_splits_and_pack_width_increases(self):
        a = state("minecraft:oak_fence", east="true")
        b = state("minecraft:glass_pane", west="true")
        region(self.regions/"r.0.0.mca", {0: chunk(0,0,section([a],{})),
                                        1: chunk(1,0,section([state("minecraft:air"), b], {(0,0,0):1}))})
        self.command("--apply", "--backup-dir", self.backup)
        d = r.Dimension(self.regions)
        self.assertEqual(d.chunk(0,0).at(15,0,0).properties[b"east"].value,b"false")
        self.assertEqual(d.chunk(0,0).at(14,0,0).properties[b"east"].value,b"true")
        # A 16-entry palette must expand to 17 entries (4 to 5 bits).
        p = [state("minecraft:air"), a, b] + [state(f"minecraft:test{i}") for i in range(13)]
        pos = {(1,0,0):1, (2,0,0):2, (1,0,1):1, (2,0,1):1}
        pos.update({(i,0,2):i for i in range(3,16)})
        pos[(4,0,0)] = 2  # retain unmodified pane state too
        region(self.regions/"r.0.0.mca",{0:chunk(0,0,section(p,pos))})
        self.command("--apply","--backup-dir",self.backup)
        d=r.Dimension(self.regions)
        sec=d.chunk(0,0).sections[0]
        self.assertEqual(len(sec.palette),18)
        self.assertEqual(sec.state(1).properties[b"east"].value,b"false")
        self.assertEqual(sec.state(17).properties[b"east"].value,b"true")
        self.assertEqual(sec.state(47).name,b"minecraft:test12")

    def test_strings_only_and_guardrails(self):
        # String-only palette uses native default states.
        st=r.named(1,b"Y",b"\x00")+compound(b"block_states",r.named(9,b"palette",b"\x08"+struct.pack(">i",1)+r.nbt_string(b"minecraft:stone")))+b"\x00"
        region(self.regions/"r.0.0.mca",{0:chunk(0,0,st)})
        self.assertIn("0 blocks",self.command().stdout)
        with (self.world / "session.lock").open("r+b") as lock:
            fcntl.lockf(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.assertIn("session.lock is held",self.command(success=False).stderr)
        path=self.fixture()
        bad=self.regions/"r.1.0.mca"
        region(bad,{0:chunk(32,0,section([state("minecraft:stone")],{}),version=9999)})
        before=self.snapshot()
        self.assertIn("Unsupported chunk DataVersion",self.command("--apply","--backup-dir",self.backup,success=False).stderr)
        self.assertEqual(before,self.snapshot())
        self.assertFalse(self.backup.exists())
        self.assertFalse(list(self.world.rglob(".bc-recovery-*")))

    def test_uninstall_archives_both_jars_and_keeps_config(self):
        self.fixture()
        active=self.plugins/"BetterConnections.jar"
        pending=self.plugins/"update/BetterConnections.jar"
        config=self.plugins/"BetterConnections/config.yml"
        config.parent.mkdir()
        config.write_text("worlds: [uwu]")
        active.write_bytes(b"active")
        pending.write_bytes(b"pending")
        args=("--uninstall","--plugins",self.plugins)
        self.command(*args)
        self.assertTrue(active.exists() and pending.exists())
        self.command(*args,"--apply","--backup-dir",self.backup)
        self.assertFalse(active.exists() or pending.exists())
        self.assertTrue(config.exists())
        manifest=json.loads(next(self.backup.rglob("manifest.json")).read_text())
        self.assertEqual(len(manifest["files"]),3)
        self.assertEqual(next(self.backup.glob("*/plugins/BetterConnections.jar")).read_bytes(),b"active")
        self.assertEqual(next(self.backup.glob("*/plugins/update/BetterConnections.jar")).read_bytes(),b"pending")
        self.assertIn("0 blocks, 0 connection faces",self.command().stdout)


if __name__ == "__main__":
    unittest.main()
