"""A common musical clock drives parallel, mirrored note-block lines."""

import math
from collections import defaultdict
from dataclasses import dataclass

from .instruments import BASES

STONE = "minecraft:smooth_stone"
CAMERA_Y = 64.5
LEAD_TICKS = 6
PULSE_TICKS = 32
RADII = range(3, 44, 4)


@dataclass
class Event:
    note: object
    part: str
    instrument: str
    tune: int
    gate_ms: float
    tick: int
    x: int = 0
    y: int = 0
    z: int = 0


def stations(ticks):
    """Use the longest repeater that still lands on the next requested beat."""
    time = 0
    times, delays = [0], [1]
    for target in sorted({tick // 2 for tick in ticks}):
        while time < target:
            delay = min(4, target - time)
            time += delay
            times.append(2 * time)
            delays.append(delay)
    return times, delays


def repeater(delay):
    return f"minecraft:repeater[delay={delay},facing=west,locked=false,powered=false]"


def acoustic_positions(parity, simultaneous):
    # Two adjacent notes can share one powered stone on each mirror. Add vertical
    # rails for very large chords; only offer spots inside the audible radius.
    options = []
    y_levels = (62, 74, 50, 86, 38) if parity == 0 else (56, 68, 44, 80, 32)
    for y in y_levels:
        for radius in RADII:
            for z in (radius - 1, radius + 1):
                distance = math.hypot(CAMERA_Y - (y + 0.5), z)
                if distance < 48:
                    options.append((y, radius, z, max(0.001, 1 - distance / 48)))
        if len(options) >= simultaneous:
            return options
    raise ValueError(f"This chord needs {simultaneous} note pairs in one game tick. "
                     f"The audible layout fits {len(options)}. Generate selected parts separately.")


def layout(events):
    groups = defaultdict(list)
    for event in events:
        groups[event.tick].append(event)
    times, delays = stations(groups)
    index = {time: i for i, time in enumerate(times)}
    blocks, rails = {}, {}
    for tick, notes in sorted(groups.items()):
        stage = index[tick - tick % 2]
        options = acoustic_positions(tick % 2, len(notes))
        # Place the quietest notes first so a large chord does not exhaust the
        # few positions near the edge of the audible range.
        for event in sorted(notes, key=lambda e: e.note.velocity ** 1.5 * e.note.expression):
            gain = (event.note.velocity / 127) ** 1.5 * event.note.expression
            best = min(range(len(options)), key=lambda i: abs(math.log(options[i][3] / gain)))
            y, radius, z, _ = options.pop(best)
            x = 2 * stage + 1
            event.x, event.y, event.z = x, y, z
            rails[tick % 2, y, radius] = max(stage, rails.get((tick % 2, y, radius), 0))
            base = BASES[event.instrument]
            for side in (-1, 1):
                blocks[x, y, side * z] = (
                    f"minecraft:note_block[instrument={event.instrument},note={event.tune},powered=false]"
                )
                blocks[x, y - 1, side * z] = "minecraft:" + base
                if base == "sand":
                    blocks[x, y - 2, side * z] = STONE
    inputs = []
    for (odd, y, radius), last in sorted(rails.items()):
        for z in (-radius, radius):
            for stage in range(last + 1):
                x = 2 * stage
                blocks[x, y - 1, z] = STONE
                blocks[x, y, z] = repeater(delays[stage])
                blocks[x + 1, y, z] = STONE
            if odd:
                # The second piston receives power when the first moves its block.
                # This advances the input of the first repeater after five game ticks.
                blocks[-4, y, z - 2] = "minecraft:sticky_piston[extended=false,facing=south]"
                blocks[-4, y, z - 1] = "minecraft:redstone_block"
                blocks[-3, y, z] = "minecraft:sticky_piston[extended=false,facing=east]"
                blocks[-2, y, z] = "minecraft:redstone_block"
                inputs.append((-4, y, z - 3))
            else:
                blocks[-1, y - 1, z] = STONE
                blocks[-1, y, z] = repeater(2)
                inputs.append((-2, y, z))
    for x in range(-13, -6):
        for z in range(-2, 3):
            blocks[x, 68, z] = STONE
    return blocks, inputs, times
