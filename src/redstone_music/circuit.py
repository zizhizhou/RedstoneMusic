"""Physical clocks and Java 26.3 region encoding from the original recording pipeline.

The even line advances eight game ticks per block. A five-game-tick piston
offset supplies the opposite parity. Each note branches independently to two
mirrored blocks. Keep the route timing identity in sync with the transport.
"""

import math
import random
import struct
import zlib
from collections import defaultdict
from io import BytesIO

import nbtlib as nb
import numpy as np

W = 264
PRE = W + 8
STONE = "minecraft:smooth_stone"
NONCONDUCTING = {"glass", "glowstone"}
DIR = ((0, 1), (0, -1), (1, 0), (-1, 0))


def observer(facing):
    return f"minecraft:observer[facing={facing},powered=false]"


def repeater(facing, delay):
    return f"minecraft:repeater[delay={delay},facing={facing},locked=false,powered=false]"


def side_ports(x, r, occupied):
    for dx, dz in DIR:
        a, b = x + dx, r + dz
        if (a, b) in occupied or b < 2:
            continue
        if any((a + u, b + v) in occupied and (a + u, b + v) != (x, r) for u, v in DIR):
            continue
        yield (a, b, 63)


def route(data, slots, order=0):
    # A conducting instrument support can be powered directly from underneath.
    # Other supports use an adjacent, strongly powered stone, giving only weak
    # power to the note and leaving the space above it open.
    occupied = {(n["x"], n["z"]) for n in data}
    assert len(occupied) == len(data)

    def solid(e):
        return slots[e["slot"]]["base_block"].split(":")[1] not in NONCONDUCTING

    moved = []
    for e in data:
        if solid(e) or list(side_ports(e["x"], e["z"], occupied)):
            continue
        x, r = e["x"], e["z"]
        occupied.remove((x, r))

        def cost(q, tick=e["tick"], old_x=x, old_z=r):
            a, b = q
            return (
                sum(
                    (math.hypot(a - tick / 8 - d, b) - math.hypot(old_x - tick / 8 - d, old_z)) ** 2
                    for d in (0, 2, 5)
                )
                + 0.003 * (a - old_x) ** 2
            )

        options = sorted(
            ((x + dx, r + dz) for dx in range(-6, 7) for dz in range(-3, 4) if 3 <= r + dz <= 45),
            key=cost,
        )
        for a, b in options:
            if (a, b) in occupied:
                continue
            updated = occupied | {(a, b)}
            if not list(side_ports(a, b, updated)):
                continue
            # Keep every other nonconducting note connected to at least one port.
            if any(
                not solid(o)
                and o is not e
                and abs(o["x"] - a) <= 2
                and abs(o["z"] - b) <= 2
                and not list(side_ports(o["x"], o["z"], updated))
                for o in data
            ):
                continue
            e["x"], e["z"] = a, b
            occupied.add((a, b))
            moved.append((e["id"], x, r, a, b))
            break
        else:
            raise ValueError(("no acoustic port", x, r))
    blocks = {}

    def setb(p, s):
        old = blocks.setdefault(p, s)
        assert old == s, (p, old, s)

    for e in data:
        s = slots[e["slot"]]
        x, r = e["x"], e["z"]
        for sign in (-1, 1):
            setb(
                (x, 64, sign * r),
                f"minecraft:note_block[instrument={s['instrument']},note={e['tune']},powered=false]",
            )
            setb((x, 63, sign * r), s["base_block"])
    used = set()

    def choices(e):
        x, r = e["x"], e["z"]
        return ([(x, r, 62)] if solid(e) else []) + list(side_ports(x, r, occupied))

    # Assign constrained keys before the generous ones. Each feed has a private
    # X slice below the crossing layers. All acoustic positions are in world coordinates.
    rng = random.Random(order)
    for e in sorted(data, key=lambda n: (len(choices(n)), rng.random() if order else n["tick"])):
        ok = False
        for xd, rd, top in choices(e):
            for offset in (0, -1, 1, -2, 2, -3, 3, -4, 4, -6, 6):
                bus_r = rd + offset
                if bus_r < 2:
                    continue
                for shift in (0, *[v for a in range(1, 33) for v in (-a, a)]):
                    f = xd + shift
                    if f in used or f < 0:
                        continue
                    odd = e["tick"] % 2
                    y0 = 58 if odd else 54
                    z0 = odd
                    horizontal = bus_r - z0
                    bend = abs(bus_r - rd)
                    steps = (e["tick"] + W - 8 * f - 5 * odd) // 2
                    two_h = y0 + top + horizontal + bend + abs(xd - f) + odd - steps
                    short = two_h % 2
                    h = (two_h - short) // 2
                    if h < -62 or h > 45 or horizontal < 1 or (short and horizontal < 3):
                        continue
                    for bridge in range(48, 62) if f != xd or bend else (50,):
                        path = {}

                        def put(x, y, z, s, branch=path):
                            p = (x, y, z)
                            if p in blocks or p in branch:
                                raise KeyError(p)
                            branch[p] = s

                        try:
                            for sign in (1, -1) if odd else (1,):
                                if odd:
                                    put(f, y0, sign, observer("north" if sign == 1 else "south"))
                                for y in range(h, y0):
                                    put(f, y, sign * z0, observer("up"))
                            for sign in (1, -1):
                                facing = "north" if sign == 1 else "south"
                                for dist in range(1, horizontal + 1):
                                    z = sign * (z0 + dist)
                                    if short and dist == 2:
                                        put(f, h, z, STONE)
                                    elif short and dist == 3:
                                        put(f, h, z, repeater(facing, 1))
                                        put(f, h - 1, z, STONE)
                                    else:
                                        put(f, h, z, observer(facing))
                                z = sign * bus_r
                                for y in range(h + 1, (bridge if f != xd or bend else top) + 1):
                                    put(f, y, z, observer("down"))
                                if f != xd:
                                    direction = 1 if xd > f else -1
                                    for x in range(f + direction, xd + direction, direction):
                                        put(x, bridge, z, observer("west" if direction == 1 else "east"))
                                if bend:
                                    dz = 1 if rd > bus_r else -1
                                    for step_r in range(bus_r + dz, rd + dz, dz):
                                        put(
                                            xd,
                                            bridge,
                                            sign * step_r,
                                            observer("north" if sign * dz == 1 else "south"),
                                        )
                                z = sign * rd
                                if f != xd or bend:
                                    for y in range(bridge + 1, top + 1):
                                        put(xd, y, z, observer("down"))
                                if top == 63:
                                    put(xd, 64, z, STONE)
                        except KeyError:
                            continue
                        blocks.update(path)
                        used.add(f)
                        ok = True
                        assert (
                            8 * (f + 1)
                            + 5 * odd
                            + 2 * (odd + y0 - h + horizontal + bend + abs(xd - f) + top - h - short)
                            == PRE + e["tick"]
                        )
                        e.update(
                            feed=f,
                            driver=[xd, rd, top],
                            branch=h,
                            bridge=bridge,
                            bus_radius=bus_r,
                            shortcut=short,
                        )
                        break
                    if ok:
                        break
                if ok:
                    break
            if ok:
                break
        if not ok:
            raise ValueError(("routing", e, choices(e)))
    for e in data:
        if slots[e["slot"]]["base_block"] == "minecraft:sand":
            for sign in (-1, 1):
                blocks.setdefault((e["x"], 62, sign * e["z"]), STONE)
    for x in range(max(used) + 1):
        for y in (54, 58):
            setb((x, y, 0), repeater("west", 4))
            blocks.setdefault((x, y - 1, 0), STONE)
    # The odd clock starts exactly five game ticks later through two real sticky pistons.
    for pos, state in [
        ((-4, 58, -2), "minecraft:sticky_piston[extended=false,facing=south]"),
        ((-4, 58, -1), "minecraft:redstone_block"),
        ((-3, 58, 0), "minecraft:sticky_piston[extended=false,facing=east]"),
        ((-2, 58, 0), "minecraft:redstone_block"),
    ]:
        setb(pos, state)
    return blocks, moved


def packed(values, bits):
    per = 64 // bits
    arr = np.zeros(((len(values) + per - 1) // per) * per, dtype=np.uint64)
    arr[: len(values)] = values
    out = np.bitwise_or.reduce(arr.reshape(-1, per) << (np.arange(per, dtype=np.uint64) * bits), axis=1)
    return nb.LongArray(out.view(np.int64))


def state_tag(name):
    if "[" not in name:
        return nb.Compound({"": nb.String(name)})
    block, props = name[:-1].split("[")
    return nb.Compound(
        {
            "id": nb.String(block),
            "properties": nb.Compound(
                {k: nb.String(v) for k, v in (kv.split("=") for kv in props.split(","))}
            ),
        }
    )


def regions(world, blocks, ocean=False):
    sections = defaultdict(lambda: defaultdict(list))
    for (x, y, z), state in blocks.items():
        sections[x // 16, z // 16][y // 16].append(((y % 16) * 256 + (z % 16) * 16 + x % 16, state))
    basebio = nb.Compound({"palette": nb.List[nb.String](["minecraft:plains"])})
    empty = nb.Compound({"palette": nb.List[nb.String](["minecraft:air"])})
    water = nb.Compound({"palette": nb.List[nb.String](["minecraft:water"])})
    folder = world / "dimensions/minecraft/overworld/region"
    folder.mkdir(parents=True, exist_ok=True)
    files = defaultdict(dict)
    for (cx, cz), secs in sections.items():
        layers = []
        height = np.zeros(256, dtype=np.uint64)
        solid = np.zeros(256, dtype=np.uint64)
        for y in range(-4, 20):
            submerged = ocean and y < 4
            states = water if submerged else empty
            if y in secs:
                rows = secs[y]
                names = ["minecraft:water" if submerged else "minecraft:air"] + list(
                    dict.fromkeys(state for _, state in rows)
                )
                index = {state: i for i, state in enumerate(names)}
                v = np.zeros(4096, dtype="u4")
                for i, state in rows:
                    v[i] = index[state]
                    h = y * 16 + i // 256 + 65
                    height[i % 256] = max(height[i % 256], h)
                    if ocean and not state.startswith(
                        ("minecraft:redstone_wire", "minecraft:repeater", "minecraft:comparator")
                    ):
                        solid[i % 256] = max(solid[i % 256], h)
                states = nb.Compound(
                    {
                        "palette": nb.List[nb.Compound]([state_tag(n) for n in names]),
                        "data": packed(v, max(4, (len(names) - 1).bit_length())),
                    }
                )
            layers.append(nb.Compound({"Y": nb.Byte(y), "block_states": states, "biomes": basebio}))
        heights = nb.Compound(
            {
                k: packed(height, 9)
                for k in ("WORLD_SURFACE", "OCEAN_FLOOR", "MOTION_BLOCKING", "MOTION_BLOCKING_NO_LEAVES")
            }
        )
        if ocean:
            heights["WORLD_SURFACE"] = packed(np.maximum(height, 128), 9)
            heights["OCEAN_FLOOR"] = packed(solid, 9)
            for key in ("MOTION_BLOCKING", "MOTION_BLOCKING_NO_LEAVES"):
                heights[key] = packed(np.maximum(solid, 128), 9)
        chunk = nb.File(
            {
                "DataVersion": nb.Int(5023),
                "xPos": nb.Int(cx),
                "yPos": nb.Int(-4),
                "zPos": nb.Int(cz),
                "Status": nb.String("minecraft:full"),
                "LastUpdate": nb.Long(0),
                "InhabitedTime": nb.Long(0),
                "sections": nb.List[nb.Compound](layers),
                "Heightmaps": heights,
                "structures": nb.Compound({"starts": nb.Compound(), "References": nb.Compound()}),
                "block_entities": nb.List[nb.Compound]([]),
                "block_ticks": nb.List[nb.Compound]([]),
                "fluid_ticks": nb.List[nb.Compound]([]),
                "isLightOn": nb.Byte(0),
            }
        )
        buf = BytesIO()
        chunk.write(buf)
        raw = zlib.compress(buf.getvalue(), 3)
        files[cx // 32, cz // 32][cx % 32 + (cz % 32) * 32] = struct.pack(">IB", len(raw) + 1, 2) + raw
    for (rx, rz), chunks in files.items():
        head = bytearray(8192)
        body = bytearray()
        for i, blob in sorted(chunks.items()):
            sector = 2 + len(body) // 4096
            count = (len(blob) + 4095) // 4096
            head[4 * i : 4 * i + 4] = ((sector << 8) | count).to_bytes(4, "big")
            body.extend(blob)
            body.extend(bytes(count * 4096 - len(blob)))
        (folder / f"r.{rx}.{rz}.mca").write_bytes(head + body)
