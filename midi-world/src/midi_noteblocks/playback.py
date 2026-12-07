"""Start the physical circuit and move the listener along its time axis."""

import bisect
import json
from zipfile import ZIP_DEFLATED, ZipFile

from .circuit import CAMERA_Y, LEAD_TICKS, PULSE_TICKS


def camera_x(times, tick):
    if tick <= 0:
        return 1.5
    i = bisect.bisect_right(times, tick) - 1
    fraction = (tick - times[i]) / (times[i + 1] - times[i]) if i + 1 < len(times) else 0
    return 1.5 + 2 * (i + fraction)


def write_transport(path, inputs, times, end_tick, tps):
    camera = "@e[type=minecraft:item_display,tag=midi_camera,limit=1]"
    xmax = 2 * len(times) + 8
    radius = max(abs(z) for _, _, z in inputs) + 5
    end = LEAD_TICKS + max(end_tick + 2 * tps, times[-1] + PULSE_TICKS + 12)
    with ZipFile(path, "w", ZIP_DEFLATED) as pack:
        def function(name, *lines):
            pack.writestr(f"data/midi/function/{name}.mcfunction", "\n".join(lines) + "\n")

        pack.writestr("pack.mcmeta", json.dumps({"pack": {"description": "MIDI note-block playback",
                                                         "min_format": [121, 0], "max_format": [121, 0]}}))
        pack.writestr("data/minecraft/tags/function/load.json", '{"values":["midi:load"]}')
        function("load", "scoreboard objectives add midi_music dummy",
                 "execute unless score #running midi_music matches 0.. run scoreboard players set #running midi_music 0",
                 "forceload add -16 -16 15 15", "schedule function midi:station 10t replace")
        function("station",
                 'setblock -9 69 0 minecraft:command_block[facing=west]{Command:"function midi:start",TrackOutput:0b}',
                 "setblock -10 69 0 minecraft:stone_button[face=wall,facing=west]")
        function("start", "execute if score #running midi_music matches 1 run return 0",
                 "scoreboard players set #running midi_music 1", "function midi:warm/0")
        starts = list(range(-16, xmax + 1, 256))
        for i, x in enumerate(starts):
            last = min(xmax, x + 255)
            function(f"warm/{i}", f"forceload add {x} {-radius} {last} {radius}",
                     f"schedule function midi:ready/{i} 4t replace")
            waits = [f"execute unless loaded {cx * 16} 64 {cz * 16} run return run schedule function midi:ready/{i} 5t replace"
                     for cx in range(x // 16, last // 16 + 1)
                     for cz in range((-radius) // 16, radius // 16 + 1)]
            following = f"warm/{i + 1}" if i + 1 < len(starts) else "prepare"
            function(f"ready/{i}", *waits, f"function midi:{following}")
        function("prepare", "gamemode spectator @a", f"tp @a 1.5 {CAMERA_Y} 0.5 -90 3",
                 "kill @e[tag=midi_camera]",
                 f'summon minecraft:item_display 1.5 {CAMERA_Y} 0.5 {{Tags:["midi_camera"],Rotation:[-90f,3f],teleport_duration:8}}',
                 f"execute as @a run spectate {camera} @s", f"schedule function midi:fire {tps}t replace")
        function("fire", *(f"setblock {x} {y} {z} minecraft:redstone_block" for x, y, z in inputs),
                 f"schedule function midi:release {PULSE_TICKS}t replace",
                 f"schedule function midi:camera/0 {LEAD_TICKS}t replace",
                 f"schedule function midi:done {end}t replace")
        function("release", *(f"setblock {x} {y} {z} minecraft:air" for x, y, z in inputs))
        for tick in range(0, times[-1] + 1, 8):
            next_x = camera_x(times, tick + 8)
            more = [f"schedule function midi:camera/{tick + 8} 8t replace"] if tick + 8 <= times[-1] else []
            function(f"camera/{tick}", f"tp {camera} {next_x:.4f} {CAMERA_Y} 0.5 -90 3", *more)
        cleanup = [f"forceload remove {x} {-radius} {min(xmax, x + 255)} {radius}" for x in starts]
        function("done", "execute as @a run spectate", "gamemode creative @a", "tp @a -12 69 0 -90 5",
                 "kill @e[tag=midi_camera]", *cleanup, "forceload add -16 -16 15 15",
                 "scoreboard players set #running midi_music 0")
