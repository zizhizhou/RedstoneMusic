"""Plan independent continuous takes against the same score clock."""

import csv
import json
import math
import re
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from .bank import BASES, RADIUS, choose, make_slates, read_bank, write_pack
from .score import read_midi


def dump(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


@contextmanager
def new_directory(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise ValueError(f"Output already exists: {path}. Choose a new directory.")
    with TemporaryDirectory(dir=path.parent, prefix=".redstone-music-") as temp:
        stage = Path(temp) / "result"
        stage.mkdir()
        yield stage
        # Windows indexers can briefly hold a just-written pack or directory.
        # Retry only the final rename; never replace a concurrent result.
        for delay in (0, 0.05, 0.15, 0.4, 1.0):
            if delay:
                time.sleep(delay)
            if path.exists():
                raise ValueError(f"Another build created {path}.")
            try:
                stage.rename(path)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in (5, 32, 33) or delay == 1.0:
                    raise


def validate_name(name):
    reserved = {"con", "prn", "aux", "nul"} | {f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)}
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", name) or name in reserved:
        raise ValueError(f"Use a portable lowercase take ID starting with a letter: {name!r}")


def validate_takes(config):
    takes = config["takes"]
    if not isinstance(takes, list) or not takes:
        raise ValueError("Define at least one take.")
    names = set()
    for take in takes:
        name = take["name"]
        validate_name(name)
        if name in names:
            raise ValueError(f"Duplicate take ID: {name}")
        names.add(name)
        if take.keys() - {"name", "match", "samples"}:
            raise ValueError(f"Unknown take fields in {name}.")
        match = take.get("match", {})
        if not isinstance(match, dict) or match.keys() - {"track", "channel", "program"}:
            raise ValueError(f"{name}: match supports track, channel and program.")
        for key, value in match.items():
            minimum = 1 if key == "channel" else 0
            maximum = {"channel": 16, "program": 127, "track": 65535}[key]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name}: invalid {key} {value!r}.")
    return takes


def position(tick, gain, occupied):
    # The spectated camera interpolates along +X. A centered pair is one musical
    # note. Choose free cells near the listener, then refine the onset level.
    center = tick / 8
    height = 4.62
    wanted = max(0.005, min(1.0, gain))
    radius = RADIUS * (1 - wanted)
    options = []
    for x in range(math.floor(center) - 5, math.ceil(center) + 6):
        lateral = math.sqrt(max(0.0, radius**2 - (x - center) ** 2 - height**2))
        for z in range(max(3, round(lateral) - 3), min(44, max(3, round(lateral)) + 3) + 1):
            if (x, z) in occupied:
                continue
            actual = max(0.00001, 1 - math.sqrt((x - center) ** 2 + z * z + height**2) / RADIUS)
            options.append((abs(math.log(actual / wanted)), abs(x - center), x, z))
    if not options:
        raise ValueError(
            f"No free acoustic position at game tick {tick}. Split a dense part into separate takes."
        )
    _, _, x, z = min(options)
    occupied.add((x, z))
    return x, z


def build(config_path, destination, template=None):
    from .world import make_world

    config_path = Path(config_path).resolve()
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if config.keys() - {"midi", "tps", "takes", "ignore_unmatched"}:
        raise ValueError("Unknown project field.")
    takes = validate_takes(config)
    tps = config.get("tps", 96)
    if type(tps) is not int or not 20 <= tps <= 120:
        raise ValueError("This recording transport supports integral rates from 20 to 120 TPS.")
    if type(config.get("ignore_unmatched", False)) is not bool:
        raise ValueError("ignore_unmatched must be true or false.")
    notes, score_end = read_midi(config_path.parent / config["midi"])
    groups = {t["name"]: [] for t in takes}
    skipped = 0
    for note in notes:
        matches = [
            t["name"] for t in takes if all(getattr(note, k) == v for k, v in t.get("match", {}).items())
        ]
        if len(matches) > 1:
            raise ValueError(
                f"Overlapping take selectors {matches} for track {note.track}, channel {note.channel}."
            )
        if not matches:
            if not config.get("ignore_unmatched"):
                raise ValueError(
                    f"Unmatched track {note.track}, channel {note.channel}, program {note.program}."
                )
            skipped += 1
        elif note.expression > 0:
            groups[matches[0]].append(note)
        else:
            skipped += 1
    with new_directory(destination) as out:
        packs = out / "packs"
        packs.mkdir()
        slates = make_slates(out)
        prepared = {}
        limit = score_end
        for take in takes:
            name = take["name"]
            if not groups[name]:
                raise ValueError(f"{name}: selector has no audible notes.")
            slots = read_bank(config_path.parent, take["samples"])
            rows, occupied = [], set()
            for i, note in enumerate(groups[name]):
                duration = note.end - note.start
                try:
                    slot, tune, gate, tail = choose(slots, note.pitch, duration)
                except ValueError as err:
                    raise ValueError(f"{name}, track {note.track}, {note.start:.3f}s: {err}") from err
                tick = math.floor(note.start * tps + 0.5)
                gain = (note.velocity / 127) ** 1.5 * note.expression
                x, z = position(tick, gain, occupied)
                rows.append(
                    dict(
                        id=i,
                        **asdict(note),
                        tick=tick,
                        slot=slot,
                        tune=tune,
                        x=x,
                        z=z,
                        target_gain=gain,
                        actual_gate_s=gate,
                        sound_tail_s=tail,
                        onset_error_ms=1000 * (tick / tps - note.start),
                        gate_error_ms=1000 * (gate - duration),
                    )
                )
                limit = max(limit, tick / tps + tail)
            shape = {
                i: {"instrument": s.instrument, "base_block": "minecraft:" + BASES[s.instrument]}
                for i, s in enumerate(slots)
            }
            prepared[name] = rows, shape
            write_pack(packs / (name + ".zip"), name, slots, slates)
        end_tick = math.ceil(limit * tps)
        manifest = {
            "format": 1,
            "minecraft": "26.3",
            "tps": tps,
            "end_tick": end_tick,
            "frames": round(end_tick * 48000 / tps),
            "slate_before_ticks": tps,
            "slate_after_ticks": tps,
            "skipped_notes": skipped,
            "takes": {},
        }
        for name, (rows, shape) in prepared.items():
            if template:
                rows = make_world(
                    out / "worlds" / name,
                    name,
                    Path(template),
                    rows,
                    shape,
                    packs / (name + ".zip"),
                    manifest,
                )
            for r in rows:
                r["instrument"] = shape[r["slot"]]["instrument"]
                dist = math.sqrt((r["x"] - r["tick"] / 8) ** 2 + r["z"] ** 2 + 4.62**2)
                r["onset_gain_estimate"] = max(0.0, 1 - dist / RADIUS)
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            manifest["takes"][name] = {
                "notes": len(rows),
                "max_onset_error_ms": max(abs(r["onset_error_ms"]) for r in rows),
                "max_gate_error_ms": max(abs(r["gate_error_ms"]) for r in rows),
            }
        dump(out / "performance.json", manifest)
    return manifest
