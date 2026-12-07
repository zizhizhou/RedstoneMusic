"""Map a MIDI pitch to an ordinary note-block instrument and one of its 25 tunings."""

import math
from dataclasses import dataclass


# Each material below selects the named sound even after a neighbour update.
BASES = {
    "harp": "dirt", "bass": "oak_planks", "guitar": "white_wool", "flute": "clay",
    "bell": "gold_block", "chime": "packed_ice", "xylophone": "bone_block",
    "iron_xylophone": "iron_block", "cow_bell": "soul_sand", "didgeridoo": "pumpkin",
    "bit": "emerald_block", "banjo": "hay_block", "pling": "glowstone",
    "basedrum": "stone", "snare": "sand", "hat": "glass",
    "trumpet": "waxed_copper_block", "trumpet_exposed": "waxed_exposed_copper",
    "trumpet_weathered": "waxed_weathered_copper", "trumpet_oxidized": "waxed_oxidized_copper",
}

# Nominal fundamental at note=12, where the sample plays at its original rate.
# Only unambiguous pitched sounds are used for automatic melodic assignments.
ROOTS = {
    "harp": 66, "bass": 42, "guitar": 54, "flute": 78, "bell": 90,
    "xylophone": 90, "iron_xylophone": 66, "didgeridoo": 42, "bit": 66,
    "banjo": 78, "pling": 66, "chime": 90,
}


@dataclass(frozen=True)
class Slot:
    instrument: str
    root: int = None
    gate_ms: float = None
    tune: int = None

    @classmethod
    def parse(cls, item):
        if not isinstance(item, dict) or item.keys() - {"instrument", "root", "gate_ms", "tune"}:
            raise ValueError(f"Invalid slot: {item!r}")
        name = item.get("instrument")
        if not isinstance(name, str) or name not in BASES:
            raise ValueError(f"Unknown note-block instrument: {name!r}")
        if "tune" in item:
            value = item["tune"]
            if "root" in item or type(value) is not int or not 0 <= value <= 24:
                raise ValueError(f"{name}: fixed drum tune must be 0..24 and replaces root.")
            root = None
        else:
            value = None
            root = item.get("root", ROOTS.get(name))
            if type(root) is not int or not 0 <= root <= 127:
                raise ValueError(f"{name}: specify the sample's MIDI root at note=12, or a fixed drum tune.")
        gate = item.get("gate_ms")
        if gate is not None and (type(gate) not in (float, int) or not math.isfinite(gate) or gate <= 0):
            raise ValueError(f"{name}: gate_ms must be a positive finite duration.")
        return cls(name, root, gate, value)


def select_slot(slots, pitch, duration_ms):
    candidates = []
    for index, slot in enumerate(slots):
        tune = slot.tune if slot.tune is not None else 12 + pitch - slot.root
        if 0 <= tune <= 24:
            rate = 2 ** ((tune - 12) / 12)
            gate = slot.gate_ms / rate if slot.gate_ms is not None else None
            error = abs(duration_ms - gate) if gate is not None else math.inf
            candidates.append((error, abs(tune - 12), index, tune, gate))
    if not candidates:
        ranges = ", ".join(f"{s.instrument} {s.root - 12}..{s.root + 12}" for s in slots)
        raise ValueError(f"MIDI pitch {pitch} is outside this part's slots ({ranges}). "
                         "Assign an additional register or use a resource pack with a suitable root.")
    _, _, index, tune, gate = min(candidates)
    return slots[index], tune, gate
