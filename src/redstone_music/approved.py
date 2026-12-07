"""Rebuild an approved recording plan without fitting its notes a second time."""

import csv
import json
import math
from collections import defaultdict
from io import BytesIO, StringIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .bank import BASES, RADIUS, RATE, make_slates, pack_slates
from .project import dump, new_directory, validate_name
from .world import make_world


def table(archive, name):
    return csv.DictReader(StringIO(archive.read(name + ".tsv").decode("utf-8-sig")), delimiter="\t")


def with_slates(source, target, slates):
    with ZipFile(BytesIO(source)) as old, ZipFile(target, "w", ZIP_DEFLATED) as pack:
        if any(n.startswith("assets/rsm/") for n in old.namelist()):
            raise ValueError("The input pack already uses the recording namespace rsm.")
        for f in old.infolist():
            pack.writestr(f, old.read(f))
        pack_slates(pack, slates)


def rebuild(archive, destination, template=None):
    with ZipFile(archive) as z, new_directory(destination) as out:
        model = json.loads(z.read("model.json"))
        tps = model["tps"]
        if (
            type(tps) is not int
            or not 20 <= tps <= 120
            or model["rate"] != RATE
            or model["speed_blocks_per_second"] != tps / 8
            or model["attenuation_radius"] != RADIUS
        ):
            raise ValueError(
                "This circuit uses the 8-game-tick clock column, radius 46 and 48 kHz audio."
            )
        slots = defaultdict(dict)
        events = defaultdict(list)
        for s in table(z, "slots"):
            name = s["take"]
            validate_name(name)
            i = int(s["slot"])
            instrument = s["instrument"]
            if (
                i in slots[name]
                or not 0 <= i < 20
                or instrument not in BASES
                or s["base_block"] != "minecraft:" + BASES[instrument]
            ):
                raise ValueError(f"Invalid physical slot {name}/{i}.")
            slots[name][i] = {"instrument": instrument, "base_block": s["base_block"]}
        for row in table(z, "triggers"):
            event = {k: int(row[k]) for k in ("id", "tick", "slot", "tune", "x", "z")}
            name = row["take"]
            if (
                event["tick"] < 0
                or not 0 <= event["tune"] <= 24
                or not 2 <= event["z"] <= 45
                or event["slot"] not in slots.get(name, {})
                or int(row["y"]) != 64
            ):
                raise ValueError(f"Invalid trigger in {name}: {event}")
            events[name].append(event)
        if not events or events.keys() != slots.keys():
            raise ValueError("Each take must have slots and triggers.")
        frames = int(model["frames"])
        if frames <= 0 or max(r["tick"] for group in events.values() for r in group) > math.ceil(
            frames * tps / RATE
        ):
            raise ValueError("Events extend beyond the recording plan.")
        (out / "packs").mkdir()
        slates = make_slates(out)
        info = {
            "format": 1,
            "minecraft": "26.3",
            "tps": tps,
            "frames": frames,
            "end_tick": math.ceil(frames * tps / RATE),
            "slate_before_ticks": tps,
            "slate_after_ticks": tps,
            "takes": {},
        }
        for name, rows in events.items():
            if len({(r["x"], r["z"]) for r in rows}) != len(rows):
                raise ValueError(f"Duplicate note positions in {name}.")
            pack = out / "packs" / (name + ".zip")
            with_slates(z.read("packs/" + name + ".zip"), pack, slates)
            if template:
                rows = make_world(
                    out / "worlds" / name, name, Path(template), rows, slots[name], pack, info
                )
            for row in rows:
                row["instrument"] = slots[name][row["slot"]]["instrument"]
            with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            info["takes"][name] = {"notes": len(rows)}
        dump(out / "performance.json", info)
    return info
