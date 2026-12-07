"""Describe which MIDI events belong to each intended sound."""

import re
from collections import defaultdict
from dataclasses import dataclass

from .instruments import BASES, ROOTS, Slot


def voices(notes):
    groups = defaultdict(list)
    for n in notes:
        if n.expression > 0:
            groups[n.channel, n.program].append(n)
    return groups


def preferred(program):
    family = program // 8
    return {
        0: "harp", 1: "iron_xylophone", 2: "pling", 3: "guitar", 4: "bass",
        5: "harp", 6: "harp", 7: "bit", 8: "flute", 9: "flute",
        10: "bit", 11: "pling", 12: "chime", 13: "banjo", 14: "xylophone",
    }.get(family, "harp")


def suggest(notes):
    groups = voices(notes)
    available = list(ROOTS)
    parts, melodic = [], []
    for (channel, program), group in sorted(groups.items()):
        match = {"channel": channel, "program": program}
        pitches = {n.pitch for n in group}
        name = f"ch{channel}_p{program}"
        if channel == 10:
            # General MIDI drum keys denote kit pieces, rather than a musical pitch.
            for drum, keys in [("basedrum", {35, 36}), ("snare", {37, 38, 39, 40})]:
                include = keys & pitches
                if include:
                    parts.append({"id": f"{name}_{drum}", "match": dict(match, pitches=sorted(include)),
                                  "slots": [{"instrument": drum, "tune": 12}]})
            others = pitches - {35, 36, 37, 38, 39, 40}
            if others:
                parts.append({"id": f"{name}_hat", "match": dict(match, pitches=sorted(others)),
                              "slots": [{"instrument": "hat", "tune": 12}]})
            continue
        part = {"id": name, "match": match, "slots": []}
        parts.append(part)
        melodic.append((part, pitches, preferred(program)))

    def covered(carrier, pitches):
        return {p for p in pitches if abs(p - ROOTS[carrier]) <= 12}

    def add(part, pitches, first):
        if not available:
            return set()
        carrier = max(available, key=lambda c: (len(covered(c, pitches)), c == first))
        hits = covered(carrier, pitches)
        if hits:
            part["slots"].append({"instrument": carrier})
            available.remove(carrier)
        return hits

    # Give each voice a distinct carrier before spending spare ones on wider registers.
    for part, pitches, first in melodic:
        pitches.difference_update(add(part, pitches, first))
    for part, pitches, first in melodic:
        while pitches:
            hits = add(part, pitches, first)
            if not hits:
                # Native instruments sound the same wherever their base is used.
                # Share a native register when all suitable spare ones are taken.
                carrier = max(ROOTS, key=lambda c: (len(covered(c, pitches)), c == first))
                hits = covered(carrier, pitches)
                if hits:
                    part["slots"].append({"instrument": carrier})
            if not hits:
                break
            pitches.difference_update(hits)
        if not part["slots"]:
            # Keep the draft editable. build() diagnoses a collision or missing pitch.
            part["slots"].append({"instrument": first})
    return {"parts": parts}


def for_custom_pack(notes):
    """Allocate one slot for each distinct 25-semitone register needed by a part."""
    parts = suggest(notes)["parts"]
    groups = voices(notes)
    used = {s["instrument"] for p in parts if p["match"]["channel"] == 10 for s in p["slots"]}
    for part in parts:
        match = part["match"]
        if match["channel"] == 10:
            continue
        pitches = sorted({n.pitch for n in groups[match["channel"], match["program"]]})
        first = preferred(match["program"])
        order = [first] + [s for s in BASES if s != first]
        part["slots"] = []
        local = set()
        while pitches:
            lowest = pitches[0]
            register = [k for k in pitches if k <= lowest + 24]
            pitches = pitches[len(register):]
            # If all carriers have been spent, the written mapping still works for
            # independent --part worlds, each with its own pack.
            candidates = [s for s in order if s not in used] or [s for s in order if s not in local]
            carrier = candidates[0]
            root = (lowest + register[-1]) // 2
            part["slots"].append({"instrument": carrier, "root": root})
            local.add(carrier)
            used.add(carrier)
    return {"parts": parts}


@dataclass
class Part:
    name: str
    match: dict
    slots: list

    def accepts(self, note):
        for key, value in self.match.items():
            if key == "pitches":
                if note.pitch not in value:
                    return False
            elif getattr(note, key) != value:
                return False
        return True


def parts_from_mapping(config, chosen=None):
    if not isinstance(config, dict) or set(config) != {"parts"} or not isinstance(config["parts"], list):
        raise ValueError("The mapping must contain a parts array.")
    result, names, carriers = [], set(), {}
    for item in config["parts"]:
        if not isinstance(item, dict) or set(item) != {"id", "match", "slots"}:
            raise ValueError("Each part needs id, match and slots.")
        name = item["id"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or name in names:
            raise ValueError(f"Invalid or duplicate part ID: {name!r}")
        names.add(name)
        if chosen is not None and name != chosen:
            continue
        match = item["match"]
        limits = {"track": (0, 65535), "channel": (1, 16), "program": (0, 127)}
        if not isinstance(match, dict) or match.keys() - (limits.keys() | {"pitches"}):
            raise ValueError(f"{name}: match accepts track, channel, program and pitches.")
        for key, value in match.items():
            if key == "pitches":
                if not isinstance(value, list) or not value or any(
                    type(p) is not int or not 0 <= p <= 127 for p in value
                ):
                    raise ValueError(f"{name}: pitches must be a list of MIDI keys in 0..127.")
            elif type(value) is not int or not limits[key][0] <= value <= limits[key][1]:
                raise ValueError(f"{name}: invalid {key} {value!r}.")
        if not isinstance(item["slots"], list) or not item["slots"]:
            raise ValueError(f"{name}: provide at least one note-block slot.")
        slots = [Slot.parse(entry) for entry in item["slots"]]
        if any(s.tune is not None for s in slots):
            if any(s.root is not None for s in slots) or (match.get("channel") != 10 and "pitches" not in match):
                raise ValueError(f"{name}: use fixed tunings only for a drum part selected by channel 10 "
                                 "or explicit drum keys. Use root for a melodic part.")
        for entry, slot in zip(item["slots"], slots):
            native = set(entry) == {"instrument"} or (
                slot.instrument in ("basedrum", "snare", "hat") and set(entry) == {"instrument", "tune"}
            )
            previous = carriers.get(slot.instrument)
            if previous:
                other_name, other_native, other_slot = previous
                if other_name == name or not (native and other_native and slot == other_slot):
                    raise ValueError(f"Carrier {slot.instrument} assigned twice ({other_name}, {name}). "
                                     "Assign distinct custom slots in one world or build one --part at a time.")
            carriers[slot.instrument] = name, native, slot
        result.append(Part(name, match, slots))
    if not result:
        raise ValueError(f"Unknown part {chosen!r}. Available: {sorted(names)}" if chosen else "No playable parts.")
    return result
