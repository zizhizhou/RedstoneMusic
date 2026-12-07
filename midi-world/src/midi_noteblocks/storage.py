"""Write block states into a fresh Java 26.3 Anvil save."""

import struct
import zlib
from collections import defaultdict
from io import BytesIO
from pathlib import Path

import nbtlib as nb
import numpy as np

DATA_VERSION = 5023


def metadata(template, dest, name):
    core = Path("data/minecraft")
    for rel in (Path("level.dat"), core / "world_gen_settings.dat", core / "game_rules.dat"):
        if not (template / rel).is_file():
            raise ValueError(f"Choose a saved Java 26.3 world as template. Missing {template / rel}")
    level = nb.load(template / "level.dat")
    data = level["Data"]
    if int(data.get("DataVersion", 0)) != DATA_VERSION:
        raise ValueError("This world writer requires Java 26.3 (DataVersion 5023).")
    for key in ("Player", "singleplayer_uuid"):
        data.pop(key, None)
    data.update(LevelName=nb.String("MIDI · " + name), GameType=nb.Int(1),
                hardcore=nb.Byte(0), allowCommands=nb.Byte(1), Time=nb.Long(0))
    data["spawn"].update(pos=nb.IntArray([-12, 69, 0]), yaw=nb.Float(-90), pitch=nb.Float(5))
    data["DataPacks"] = nb.Compound({"Enabled": nb.List[nb.String](["vanilla", "file/midi.zip"]),
                                     "Disabled": nb.List[nb.String]([])})
    (dest / core).mkdir(parents=True)
    level.save(dest / "level.dat")
    rules = nb.load(template / core / "game_rules.dat")
    for key in ("spawn_mobs", "advance_weather", "block_drops", "command_block_output"):
        rules["data"]["minecraft:" + key] = nb.Byte(0)
    rules["data"]["minecraft:command_blocks_work"] = nb.Byte(1)
    rules["data"]["minecraft:respawn_radius"] = nb.Int(0)
    rules.save(dest / core / "game_rules.dat")
    gen = nb.load(template / core / "world_gen_settings.dat")
    gen["data"]["dimensions"]["minecraft:overworld"]["generator"] = nb.Compound({
        "type": nb.String("minecraft:flat"),
        "settings": nb.Compound({"biome": nb.String("minecraft:plains"), "features": nb.Byte(0),
                                 "lakes": nb.Byte(0), "layers": nb.List[nb.Compound]([
                                     nb.Compound({"block": nb.String("minecraft:air"), "height": nb.Int(1)})
                                 ])}),
    })
    gen.save(dest / core / "world_gen_settings.dat")


def packed(values, bits):
    per = 64 // bits
    padded = np.zeros(((len(values) + per - 1) // per) * per, dtype=np.uint64)
    padded[:len(values)] = values
    words = np.bitwise_or.reduce(padded.reshape(-1, per) << (np.arange(per, dtype=np.uint64) * bits), axis=1)
    return nb.LongArray(words.view(np.int64))


def state_tag(name):
    if "[" not in name:
        return nb.Compound({"": nb.String(name)})
    block, props = name[:-1].split("[")
    properties = {k: nb.String(v) for k, v in (kv.split("=") for kv in props.split(","))}
    return nb.Compound({"id": nb.String(block), "properties": nb.Compound(properties)})


def encode_chunk(cx, cz, sections):
    biome = nb.Compound({"palette": nb.List[nb.String](["minecraft:plains"])})
    air = nb.Compound({"palette": nb.List[nb.String](["minecraft:air"])})
    layers = []
    height = np.zeros(256, dtype=np.uint64)
    for cy in range(-4, 20):
        states = air
        if cy in sections:
            rows = sections[cy]
            names = ["minecraft:air", *dict.fromkeys(state for _, state in rows)]
            palette = {state: i for i, state in enumerate(names)}
            values = np.zeros(4096, dtype="u4")
            for index, state in rows:
                values[index] = palette[state]
                height[index % 256] = max(height[index % 256], cy * 16 + index // 256 + 65)
            states = nb.Compound({"palette": nb.List[nb.Compound]([state_tag(n) for n in names]),
                                  "data": packed(values, max(4, (len(names) - 1).bit_length()))})
        layers.append(nb.Compound({"Y": nb.Byte(cy), "block_states": states, "biomes": biome}))
    heights = nb.Compound({k: packed(height, 9) for k in
                          ("WORLD_SURFACE", "OCEAN_FLOOR", "MOTION_BLOCKING", "MOTION_BLOCKING_NO_LEAVES")})
    chunk = nb.File({
        "DataVersion": nb.Int(DATA_VERSION), "xPos": nb.Int(cx), "yPos": nb.Int(-4), "zPos": nb.Int(cz),
        "Status": nb.String("minecraft:full"), "LastUpdate": nb.Long(0), "InhabitedTime": nb.Long(0),
        "sections": nb.List[nb.Compound](layers), "Heightmaps": heights,
        "structures": nb.Compound({"starts": nb.Compound(), "References": nb.Compound()}),
        "block_entities": nb.List[nb.Compound]([]), "block_ticks": nb.List[nb.Compound]([]),
        "fluid_ticks": nb.List[nb.Compound]([]), "isLightOn": nb.Byte(0),
    })
    buf = BytesIO()
    chunk.write(buf)
    raw = zlib.compress(buf.getvalue(), 3)
    return struct.pack(">IB", len(raw) + 1, 2) + raw


def write_regions(world, blocks):
    chunks = defaultdict(lambda: defaultdict(list))
    for (x, y, z), state in blocks.items():
        chunks[x // 16, z // 16][y // 16].append(((y % 16) * 256 + (z % 16) * 16 + x % 16, state))
    regions = defaultdict(dict)
    for (cx, cz), sections in chunks.items():
        regions[cx // 32, cz // 32][cx % 32 + (cz % 32) * 32] = encode_chunk(cx, cz, sections)
    folder = world / "dimensions/minecraft/overworld/region"
    folder.mkdir(parents=True, exist_ok=True)
    for (rx, rz), entries in regions.items():
        header, body = bytearray(8192), bytearray()
        for index, blob in sorted(entries.items()):
            sector = 2 + len(body) // 4096
            count = (len(blob) + 4095) // 4096
            header[4 * index:4 * index + 4] = ((sector << 8) | count).to_bytes(4, "big")
            body.extend(blob)
            body.extend(bytes(count * 4096 - len(blob)))
        (folder / f"r.{rx}.{rz}.mca").write_bytes(header + body)
