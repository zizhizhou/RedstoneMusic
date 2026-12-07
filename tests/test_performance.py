import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import mido
import numpy as np
import soundfile as sf

from redstone_music.approved import rebuild
from redstone_music.audio import mix
from redstone_music.bank import RATE, Slot, choose, ogg, read_bank
from redstone_music.circuit import PRE, route
from redstone_music.demo import demo
from redstone_music.project import build, new_directory
from redstone_music.score import read_midi


class PerformanceTests(unittest.TestCase):
    def test_atomic_publication_survives_a_transient_windows_sharing_error(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / "performance"
            rename = Path.rename
            calls = []

            def busy_once(source, target):
                calls.append(target)
                if len(calls) == 1:
                    error = PermissionError("temporarily locked")
                    error.winerror = 32
                    raise error
                return rename(source, target)

            with patch.object(Path, "rename", busy_once), new_directory(dest) as stage:
                (stage / "finished").write_text("ok", encoding="utf-8")
            self.assertEqual(calls, [dest, dest])
            self.assertEqual((dest / "finished").read_text(encoding="utf-8"), "ok")

    def test_external_resource_pack_keeps_vorbis_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            asset = ogg(0.25 * np.sin(np.arange(9600) * 2 * np.pi * 440 / RATE), RATE)
            with ZipFile(root / "bank.zip", "w") as z:
                z.writestr("assets/private_bank/sounds/strings/a4.ogg", asset)
            entry = {"pack": "bank.zip", "sound": "private_bank:strings/a4", "root": 69, "slot": "banjo"}
            slot = read_bank(root, [entry])[0]
            self.assertEqual((slot.instrument, slot.root, slot.sound), ("banjo", 69, asset))
            self.assertAlmostEqual(slot.seconds, 0.2)
            with self.assertRaisesRegex(ValueError, "missing sound asset"):
                read_bank(root, [{**entry, "sound": "private_bank:other"}])

    def test_approved_plan_preserves_repeated_ids_and_sample_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plan = root / "plan.zip"
            nested = io.BytesIO()
            with ZipFile(nested, "w") as pack:
                pack.writestr(
                    "assets/minecraft/sounds.json", b'{"block.note_block.harp":{"replace":true}}'
                )
            with ZipFile(plan, "w") as out:
                out.writestr(
                    "model.json",
                    json.dumps(
                        {
                            "tps": 96,
                            "rate": 48000,
                            "frames": 48000,
                            "speed_blocks_per_second": 12,
                            "attenuation_radius": 46,
                        }
                    ),
                )
                out.writestr(
                    "slots.tsv", "take\tslot\tinstrument\tbase_block\ncustom\t0\tharp\tminecraft:dirt\n"
                )
                out.writestr(
                    "triggers.tsv",
                    "id\ttake\ttick\tslot\ttune\tx\ty\tz\n"
                    "9\tcustom\t2\t0\t14\t1\t64\t12\n9\tcustom\t7\t0\t14\t2\t64\t12\n",
                )
                out.writestr("packs/custom.zip", nested.getvalue())
            info = rebuild(plan, root / "out")
            self.assertEqual(info["takes"]["custom"]["notes"], 2)
            with (root / "out/custom.csv").open(encoding="utf-8") as f:
                self.assertEqual(
                    [(r["id"], r["tick"]) for r in csv.DictReader(f)], [("9", "2"), ("9", "7")]
                )
            with ZipFile(root / "out/packs/custom.zip") as result, ZipFile(nested) as source:
                self.assertEqual(
                    result.read("assets/minecraft/sounds.json"),
                    source.read("assets/minecraft/sounds.json"),
                )
                self.assertIn("assets/rsm/sounds/sync_start.ogg", result.namelist())

    def test_tuning_changes_pitch_and_sample_duration(self):
        bank = [Slot("harp", 60, 0.2, 0.25, b""), Slot("bass", 60, 0.8, 1.0, b"")]
        self.assertEqual(choose(bank, 72, 0.4), (1, 24, 0.4, 0.5))
        self.assertEqual(choose(bank, 48, 0.4), (0, 0, 0.4, 0.5))
        with self.assertRaisesRegex(ValueError, "pitch 73"):
            choose(bank, 73, 0.2)

    def test_global_tempo_and_pedal_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.mid"
            midi = mido.MidiFile(ticks_per_beat=480)
            conductor = midi.add_track()
            conductor.append(mido.MetaMessage("set_tempo", tempo=1000000, time=480))
            part = midi.add_track()
            part.append(mido.Message("note_on", note=60, velocity=72))
            part.append(mido.Message("control_change", control=64, value=127))
            part.append(mido.Message("note_off", note=60, time=480))
            part.append(mido.Message("control_change", control=64, value=0, time=480))
            midi.save(path)
            notes, end = read_midi(path)
            self.assertEqual((len(notes), notes[0].start, notes[0].end, end), (1, 0, 1.5, 1.5))

    def test_physical_delay_for_even_and_odd_ticks(self):
        rows = [
            {"tick": t, "x": t // 8, "z": 9 + i, "tune": 10, "slot": 0, "id": i}
            for i, t in enumerate((0, 13, 38, 65))
        ]
        blocks, _ = route(rows, {0: {"instrument": "harp", "base_block": "minecraft:dirt"}})
        for r in rows:
            odd = r["tick"] % 2
            xd, rd, top = r["driver"]
            f, h, radius = r["feed"], r["branch"], r["bus_radius"]
            delay = (
                8 * (f + 1)
                + 5 * odd
                + 2
                * (
                    odd
                    + (58 if odd else 54)
                    - h
                    + radius
                    - odd
                    + abs(radius - rd)
                    + abs(xd - f)
                    + top
                    - h
                    - r["shortcut"]
                )
            )
            self.assertEqual(delay, PRE + r["tick"])
            for z in (-r["z"], r["z"]):
                self.assertIn("note=10", blocks[r["x"], 64, z])

    def test_packs_csv_and_atomic_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo(root / "song")
            cfg = root / "song/project.json"
            target = root / "built"
            info = build(cfg, target)
            self.assertEqual([v["notes"] for v in info["takes"].values()], [6, 4])
            for name in info["takes"]:
                with ZipFile(target / "packs" / (name + ".zip")) as pack:
                    definitions = json.loads(pack.read("assets/minecraft/sounds.json"))
                    self.assertIn("block.note_block.harp", definitions)
                    self.assertIsNone(pack.testzip())
                with (target / (name + ".csv")).open(encoding="utf8") as f:
                    for row in csv.DictReader(f):
                        self.assertLessEqual(
                            abs(float(row["onset_error_ms"])), 500 / info["tps"] + 0.000001
                        )
            bad = json.loads(cfg.read_bytes())
            for s in bad["takes"][0]["samples"]:
                s["root"] = 10
            cfg.write_text(json.dumps(bad), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "outside all sample ranges"):
                build(cfg, root / "incomplete")
            self.assertFalse((root / "incomplete").exists())
            self.assertTrue((target / "performance.json").is_file())

    def test_independent_capture_offsets_preserve_stem_balance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo(root / "song")
            info = build(root / "song/project.json", root / "built")
            start, end = [sf.read(root / "built" / f"sync_{m}.ogg")[0] for m in ("start", "end")]
            recordings = root / "takes"
            recordings.mkdir()
            for i, name in enumerate(info["takes"]):
                prefix = 1800 + 3000 * i
                gap = round((info["end_tick"] + 2 * info["tps"]) * RATE / info["tps"])
                audio = np.zeros((prefix + gap + len(end) + 100, 2))
                audio[prefix : prefix + len(start)] = start[:, None]
                audio[prefix + gap : prefix + gap + len(end)] = end[:, None]
                audio[prefix + RATE + 100 : prefix + RATE + 200] = 0.2 * (i + 1)
                sf.write(recordings / (name + ".wav"), audio, RATE, subtype="FLOAT")
            mix(root / "built", recordings, root / "mix")
            master, _ = sf.read(root / "mix/mix.flac")
            self.assertEqual(master.shape, (info["frames"], 2))
            self.assertAlmostEqual(master[150, 0], 0.6, places=5)
            self.assertEqual(float(np.abs(master[:80]).max()), 0)
            bass, _ = sf.read(root / "mix/stems/reed.flac")
            self.assertAlmostEqual(bass[150, 0], 0.4, places=5)
