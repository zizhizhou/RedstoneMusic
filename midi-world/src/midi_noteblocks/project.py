"""Convert the selected MIDI events and write one playable world."""

import csv
import math
import shutil
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from .circuit import Event, layout
from .instruments import BASES, select_slot
from .mapping import parts_from_mapping, suggest
from .midi import read_midi
from .playback import write_transport
from .storage import metadata, write_regions


@contextmanager
def destination(path):
    path = Path(path).resolve()
    if path.exists():
        raise ValueError(f"Output already exists: {path}. Choose a new folder.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".midi-build-") as temp:
        stage = Path(temp) / "result"
        stage.mkdir()
        yield stage
        for wait in (0, 0.05, 0.15, 0.4, 1.0):
            time.sleep(wait)
            if path.exists():
                raise ValueError(f"Another build created {path}.")
            try:
                stage.rename(path)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or wait == 1:
                    raise


def plan(notes, parts, tps, selected):
    events = []
    counts = Counter()
    for n in notes:
        if n.expression <= 0:
            continue
        matches = [part for part in parts if part.accepts(n)]
        location = f"track {n.track}, channel {n.channel}, program {n.program}, t={n.start:.4f}s"
        if not matches and selected:
            continue
        if len(matches) != 1:
            raise ValueError(f"{location}: expected one matching part, found {[p.name for p in matches]}.")
        part = matches[0]
        if n.bent:
            raise ValueError(f"{location}, {part.name}: a sounding note has pitch bend. "
                             "Convert the slide to discrete pitches before building this part.")
        try:
            slot, tune, gate = select_slot(part.slots, n.pitch, (n.end - n.start) * 1000)
        except ValueError as err:
            raise ValueError(f"{part.name}, {location}: {err}") from err
        tick = math.floor(n.start * tps + 0.5)
        events.append(Event(n, part.name, slot.instrument, tune, gate, tick))
        counts[part.name] += 1
    for part in parts:
        if not counts[part.name]:
            raise ValueError(f"{part.name}: no audible notes match the selector.")
    return events, counts


def write_notes(path, events, tps):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["part", "track", "channel", "program", "midi_key", "velocity", "expression",
                         "midi_start_s", "midi_duration_ms", "game_tick", "onset_error_ms",
                         "instrument", "base_block", "tune", "sample_gate_ms", "x", "y", "z_left", "z_right"])
        for e in events:
            n = e.note
            writer.writerow([e.part, n.track, n.channel, n.program, n.pitch, n.velocity, round(n.expression, 5),
                             round(n.start, 6), round((n.end - n.start) * 1000, 3), e.tick,
                             round((e.tick / tps - n.start) * 1000, 3), e.instrument, BASES[e.instrument],
                             e.tune, round(e.gate_ms, 3) if e.gate_ms is not None else "", e.x, e.y, -e.z, e.z])


def build(midi, output, template, config=None, selected=None, tps=20, pack=None):
    midi, output, template = Path(midi), Path(output).resolve(), Path(template).resolve()
    if output == template or template in output.parents:
        raise ValueError("Choose an output folder outside the template save.")
    if type(tps) is not int or not 20 <= tps <= 120:
        raise ValueError("Choose an integral tick rate from 20 to 120.")
    if pack:
        try:
            with ZipFile(pack) as archive:
                if "pack.mcmeta" not in archive.namelist():
                    raise ValueError("The resource pack needs pack.mcmeta at the ZIP root.")
        except BadZipFile as err:
            raise ValueError("The resource pack must be a ZIP file.") from err
    notes, score_end = read_midi(midi)
    parts = parts_from_mapping(suggest(notes) if config is None else config, selected)
    events, counts = plan(notes, parts, tps, selected)
    with destination(output) as out:
        world = out / "world"
        name = midi.stem + (" · " + selected if selected else "")
        metadata(template, world, name)
        blocks, inputs, times = layout(events)
        write_regions(world, blocks)
        (world / "datapacks").mkdir()
        last_sound = max(e.tick + math.ceil((e.gate_ms or 0) * tps / 1000) for e in events)
        end_tick = max(last_sound, math.ceil(score_end * tps))
        write_transport(world / "datapacks/midi.zip", inputs, times, end_tick, tps)
        if pack:
            (world / "resourcepacks").mkdir()
            shutil.copyfile(pack, world / "resourcepacks/resources.zip")
        write_notes(out / "notes.csv", events, tps)
    return counts
