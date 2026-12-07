"""Map user-owned mono samples to the 25 tunings of ordinary note blocks."""

import json
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import soundfile as sf

BASES = {
    "harp": "dirt",
    "basedrum": "stone",
    "snare": "sand",
    "hat": "glass",
    "bass": "oak_planks",
    "flute": "clay",
    "bell": "gold_block",
    "guitar": "white_wool",
    "chime": "packed_ice",
    "xylophone": "bone_block",
    "iron_xylophone": "iron_block",
    "cow_bell": "soul_sand",
    "didgeridoo": "pumpkin",
    "bit": "emerald_block",
    "banjo": "hay_block",
    "pling": "glowstone",
    "trumpet": "waxed_copper_block",
    "trumpet_exposed": "waxed_exposed_copper",
    "trumpet_weathered": "waxed_weathered_copper",
    "trumpet_oxidized": "waxed_oxidized_copper",
}
RATE = 48000
RADIUS = 46
RESOURCE_FORMAT = [97, 1]


def ogg(samples, rate):
    buf = BytesIO()
    sf.write(buf, samples, rate, format="OGG", subtype="VORBIS")
    return buf.getvalue()


def slate(kind):
    t = np.arange(round(0.30 * RATE)) / RATE
    sweep = (900 * t + 10300 * t**2) if kind == "start" else (7100 * t - 9000 * t**2)
    return ogg(0.4 * np.sin(2 * np.pi * sweep) * np.sin(np.pi * t / 0.30) ** 2, RATE)


def make_slates(folder):
    sounds = {name: slate(name) for name in ("start", "end")}
    for name, data in sounds.items():
        (folder / f"sync_{name}.ogg").write_bytes(data)
    return sounds


def pack_slates(pack, slates):
    definitions = {f"sync_{k}": {"sounds": [{"name": f"rsm:sync_{k}", "preload": True}]} for k in slates}
    pack.writestr("assets/rsm/sounds.json", json.dumps(definitions))
    for name, sound in slates.items():
        pack.writestr(f"assets/rsm/sounds/sync_{name}.ogg", sound)


@dataclass
class Slot:
    instrument: str
    root: int
    gate: float
    seconds: float
    sound: bytes


def sample_bytes(folder, entry):
    if "file" in entry and "pack" not in entry and "sound" not in entry:
        path = folder / entry["file"]
        return path.read_bytes(), str(path)
    if "file" in entry or "pack" not in entry or "sound" not in entry:
        raise ValueError("Specify either file, or both pack and sound, for each sample.")
    asset = entry["sound"]
    if not isinstance(asset, str) or not re.fullmatch(r"[a-z0-9_.-]+:[a-z0-9_./-]+", asset):
        raise ValueError(f"Use a Minecraft sound identifier such as mybank:keys/c4: {asset!r}")
    namespace, sound = asset.split(":")
    if any(part in ("", ".", "..") for part in sound.split("/")):
        raise ValueError(f"Invalid sound path: {asset!r}")
    member = f"assets/{namespace}/sounds/{sound}.ogg"
    path = folder / entry["pack"]
    with ZipFile(path) as archive:
        try:
            return archive.read(member), f"{path} / {asset}"
        except KeyError as error:
            raise ValueError(f"{path}: missing sound asset {member}") from error


def read_bank(folder, entries):
    if not isinstance(entries, list) or not 1 <= len(entries) <= len(BASES):
        raise ValueError("A take needs 1–20 sample slots.")
    slots = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or "root" not in entry:
            raise ValueError(f"Slot {index} requires a root pitch and a sample.")
        extra = entry.keys() - {"file", "pack", "sound", "root", "slot", "gate_ms"}
        if extra:
            raise ValueError(f"Unknown sample fields: {sorted(extra)}")
        name = entry.get("slot", list(BASES)[index])
        if name not in BASES or any(s.instrument == name for s in slots):
            raise ValueError(f"Unknown or repeated note-block slot {name!r}.")
        root = entry["root"]
        if type(root) is not int or not 0 <= root <= 127:
            raise ValueError("root must be an integer MIDI pitch in 0..127.")
        original, path = sample_bytes(folder, entry)
        with sf.SoundFile(BytesIO(original)) as source:
            rate = source.samplerate
            vorbis = source.format == "OGG" and source.subtype == "VORBIS"
            audio = source.read(dtype="float32", always_2d=True)
        if audio.shape[1] != 1 or not len(audio) or not np.isfinite(audio).all() or not np.any(audio):
            raise ValueError(
                f"{path}: supply a non-silent, finite, mono sample for positional playback."
            )
        seconds = len(audio) / rate
        gate = float(entry.get("gate_ms", seconds * 1000)) / 1000
        if not 0 < gate <= seconds + 1 / rate:
            raise ValueError(f"{path}: gate_ms must fall within the sound file.")
        sound = original if vorbis else ogg(audio, rate)
        slots.append(Slot(name, root, gate, seconds, sound))
    return slots


def choose(slots, pitch, gate):
    options = []
    for index, s in enumerate(slots):
        semitones = pitch - s.root
        if abs(semitones) <= 12:
            rate = 2 ** (semitones / 12)
            gate_at_pitch = s.gate / rate
            options.append(
                (
                    abs(gate_at_pitch - gate),
                    abs(semitones),
                    index,
                    12 + semitones,
                    gate_at_pitch,
                    s.seconds / rate,
                )
            )
    if not options:
        raise ValueError(
            f"MIDI pitch {pitch} is outside all sample ranges (roots {[s.root for s in slots]} ±12)."
        )
    _, _, index, tune, actual, tail = min(options)
    return index, tune, actual, tail


def write_pack(path: Path, name, slots, slates):
    definitions = {}
    with ZipFile(path, "w", ZIP_DEFLATED) as out:
        out.writestr(
            "pack.mcmeta",
            json.dumps(
                {
                    "pack": {
                        "description": name,
                        "min_format": RESOURCE_FORMAT,
                        "max_format": RESOURCE_FORMAT,
                    }
                }
            ),
        )
        for index, slot in enumerate(slots):
            key = f"bank/{index}"
            definitions["block.note_block." + slot.instrument] = {
                "replace": True,
                "subtitle": "subtitles.block.note_block.note",
                "sounds": [
                    {
                        "name": "rsm:" + key,
                        "volume": 1 / 3,
                        "preload": True,
                        "attenuation_distance": RADIUS,
                    }
                ],
            }
            out.writestr(f"assets/rsm/sounds/{key}.ogg", slot.sound)
        out.writestr("assets/minecraft/sounds.json", json.dumps(definitions))
        pack_slates(out, slates)
