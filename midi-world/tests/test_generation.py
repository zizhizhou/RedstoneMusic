import csv
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

import mido
import nbtlib as nb

from midi_noteblocks.circuit import layout, stations
from midi_noteblocks.instruments import BASES, Slot, select_slot
from midi_noteblocks.mapping import for_custom_pack, parts_from_mapping, suggest
from midi_noteblocks.midi import Note, read_midi
from midi_noteblocks.project import build, plan


def fixture(path):
    midi = mido.MidiFile(ticks_per_beat=480)
    conductor = midi.add_track()
    conductor.append(mido.MetaMessage("set_tempo", tempo=500000))
    conductor.append(mido.MetaMessage("set_tempo", tempo=1000000, time=480))
    keys = midi.add_track()
    keys.append(mido.Message("control_change", control=64, value=127))
    keys.append(mido.Message("note_on", note=60, velocity=95))
    keys.append(mido.Message("note_on", note=64, velocity=100))
    keys.append(mido.Message("note_off", note=60, time=240))
    keys.append(mido.Message("note_off", note=64))
    keys.append(mido.Message("control_change", control=64, value=0, time=480))
    wind = midi.add_track()
    wind.append(mido.Message("program_change", channel=1, program=73))
    wind.append(mido.Message("note_on", channel=1, note=72, velocity=65, time=485))
    wind.append(mido.Message("note_off", channel=1, note=72, time=235))
    midi.save(path)


def template(root):
    core = root / "data/minecraft"
    core.mkdir(parents=True)
    data = nb.Compound({"DataVersion": nb.Int(5023), "spawn": nb.Compound(), "DataPacks": nb.Compound()})
    nb.File({"Data": data}).save(root / "level.dat", gzipped=True)
    nb.File({"data": nb.Compound()}).save(core / "game_rules.dat", gzipped=True)
    dims = nb.Compound({"minecraft:overworld": nb.Compound()})
    nb.File({"data": nb.Compound({"dimensions": dims})}).save(core / "world_gen_settings.dat", gzipped=True)


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.song = self.root / "song.mid"
        fixture(self.song)

    def test_global_tempo_pedal_and_absolute_solo(self):
        notes, end = read_midi(self.song)
        self.assertEqual(len(notes), 3)
        self.assertAlmostEqual(end, 1.0)
        self.assertEqual([n.end for n in notes[:2]], [1.0, 1.0])
        config = suggest(notes)
        solo = "ch2_p73"
        together, _ = plan(notes, parts_from_mapping(config), 96, None)
        selected, _ = plan(notes, parts_from_mapping(config, solo), 96, solo)
        self.assertEqual([e.tick for e in together], [0, 0, 49])
        self.assertEqual([e.tick for e in selected], [49])
        self.assertEqual([e.instrument for e in together], ["harp", "harp", "flute"])

    def test_custom_sample_pitch_and_duration(self):
        slots = [Slot.parse({"instrument": name, "root": 60, "gate_ms": ms})
                 for name, ms in [("harp", 400), ("bass", 900)]]
        slot, tuning, duration = select_slot(slots, 72, 445)
        self.assertEqual((slot.instrument, tuning, duration), ("bass", 24, 450))
        with self.assertRaisesRegex(ValueError, "pitch 73"):
            select_slot(slots, 73, 445)

    def test_custom_registers_cover_full_keyboard(self):
        keys = [Note(0, 1, 0, p, 95, 1.0, 0, 1) for p in range(21, 109)]
        parts = parts_from_mapping(for_custom_pack(keys))
        self.assertEqual(len(parts[0].slots), 4)
        for note in keys:
            slot, tune, _ = select_slot(parts[0].slots, note.pitch, 400)
            self.assertEqual(slot.root + tune - 12, note.pitch)

    def test_carrier_reuse_between_independent_worlds(self):
        config = {"parts": [{"id": f"p{ch}", "match": {"channel": ch},
                             "slots": [{"instrument": "harp", "root": 60 + ch}]}
                            for ch in (1, 2)]}
        with self.assertRaisesRegex(ValueError, "assigned twice"):
            parts_from_mapping(config)
        self.assertEqual(parts_from_mapping(config, "p2")[0].slots[0].root, 62)

    def test_shared_native_registers_can_play_together(self):
        notes = [Note(ch, ch, 0, key, 95, 1, 0, 1) for ch in range(1, 10) for key in (40, 65, 88)]
        config = suggest(notes)
        events, counts = plan(notes, parts_from_mapping(config), 20, None)
        self.assertEqual(len(counts), 9)
        self.assertEqual(len(events), 27)
        self.assertTrue(all(Slot.parse({"instrument": e.instrument}).root + e.tune - 12 == e.note.pitch
                            for e in events))

    def test_drum_keys_select_fixed_tunings(self):
        notes = [Note(0, 10, 0, p, 90, 1, 0, 1) for p in (35, 40, 42, 46)]
        parts = parts_from_mapping(suggest(notes))
        events, _ = plan(notes, parts, 20, None)
        self.assertEqual([(e.instrument, e.tune) for e in events],
                         [("basedrum", 12), ("snare", 12), ("hat", 12), ("hat", 12)])

    def test_physical_chords_and_clock(self):
        notes, _ = read_midi(self.song)
        events, _ = plan(notes, parts_from_mapping(suggest(notes)), 96, None)
        blocks, inputs, times = layout(events)
        self.assertEqual(len({(e.x, e.y, e.z) for e in events}), 3)
        self.assertEqual(events[0].x, events[1].x)
        self.assertEqual(times[-1], 48)
        self.assertTrue(any(s.startswith("minecraft:sticky_piston") for s in blocks.values()))
        self.assertTrue(all(pos not in blocks for pos in inputs))
        for e in events:
            for z in (-e.z, e.z):
                self.assertIn(f"instrument={e.instrument},note={e.tune},", blocks[e.x, e.y, z])
                self.assertEqual(blocks[e.x, e.y - 1, z], "minecraft:" + BASES[e.instrument])
                self.assertNotIn((e.x, e.y + 1, z), blocks)
        times, delays = stations([0, 1, 8, 9, 28])
        self.assertEqual(times, [0, 8, 16, 24, 28])
        self.assertEqual(delays, [1, 4, 4, 4, 2])

    def test_bend_in_other_part_does_not_block_solo(self):
        midi = mido.MidiFile(self.song)
        wind = midi.tracks[-1]
        off = next(i for i, msg in enumerate(wind) if msg.type == "note_off")
        wind[off].time -= 5
        wind.insert(off, mido.Message("pitchwheel", channel=1, pitch=2000, time=5))
        midi.save(self.song)
        notes, _ = read_midi(self.song)
        cfg = suggest(notes)
        with self.assertRaisesRegex(ValueError, "pitch bend"):
            plan(notes, parts_from_mapping(cfg), 96, None)
        self.assertEqual(len(plan(notes, parts_from_mapping(cfg, "ch1_p0"), 96, "ch1_p0")[0]), 2)

    def test_world_with_and_without_external_pack(self):
        source = self.root / "template"
        template(source)
        before = {p: p.read_bytes() for p in source.rglob("*.dat")}
        out = self.root / "together"
        counts = build(self.song, out, source, tps=96)
        self.assertEqual(sum(counts.values()), 3)
        world = out / "world"
        self.assertTrue(list((world / "dimensions/minecraft/overworld/region").glob("*.mca")))
        self.assertFalse((world / "resourcepacks").exists())
        with ZipFile(world / "datapacks/midi.zip") as pack:
            self.assertNotIn("playsound", "".join(pack.read(n).decode() for n in pack.namelist()))
        with (out / "notes.csv").open() as report:
            rows = list(csv.DictReader(report))
        source_pack = self.root / "user.zip"
        with ZipFile(source_pack, "w") as pack:
            pack.writestr("pack.mcmeta", '{"pack":{"description":"test","min_format":[97,1],"max_format":[97,1]}}')
        solo = self.root / "solo"
        build(self.song, solo, source, selected="ch2_p73", tps=96, pack=source_pack)
        with (solo / "notes.csv").open() as report:
            only = list(csv.DictReader(report))
        self.assertEqual([r["game_tick"] for r in only], [rows[2]["game_tick"]])
        self.assertEqual((solo / "world/resourcepacks/resources.zip").read_bytes(), source_pack.read_bytes())
        with self.assertRaisesRegex(ValueError, "already exists"):
            build(self.song, out, source)
        self.assertEqual(before, {p: p.read_bytes() for p in source.rglob("*.dat")})

    def test_invalid_template_leaves_no_output(self):
        out = self.root / "bad"
        with self.assertRaisesRegex(ValueError, "26.3"):
            build(self.song, out, self.root / "missing")
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
