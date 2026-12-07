"""Write a standalone recording world using metadata from the user's Java world."""

import json
import math
import shutil
from copy import deepcopy
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import nbtlib as nb

from . import circuit


def metadata(template, dest, name):
    core = Path("data/minecraft")
    for rel in (Path("level.dat"), core / "world_gen_settings.dat", core / "game_rules.dat"):
        if not (template / rel).is_file():
            raise ValueError(f"Need a saved Java 26.3 world; missing {template / rel}")
    level = nb.load(template / "level.dat")
    data = level["Data"]
    if int(data.get("DataVersion", 0)) != 5023:
        raise ValueError("The region and pack writer targets Java 26.3 (DataVersion 5023).")
    for key in ("Player", "singleplayer_uuid"):
        data.pop(key, None)
    data.update(
        LevelName=nb.String("Redstone Music · " + name),
        GameType=nb.Int(1),
        allowCommands=nb.Byte(1),
        Time=nb.Long(0),
    )
    data["spawn"].update(pos=nb.IntArray([-7, 69, 0]), yaw=nb.Float(-90), pitch=nb.Float(5))
    data["DataPacks"]["Enabled"] = nb.List[nb.String](["vanilla", "file/recording.zip"])
    (dest / core).mkdir(parents=True)
    level.save(dest / "level.dat")
    rules = nb.load(template / core / "game_rules.dat")
    for key in ("spawn_mobs", "advance_weather", "advance_time", "block_drops", "command_block_output"):
        rules["data"]["minecraft:" + key] = nb.Byte(0)
    rules["data"]["minecraft:command_blocks_work"] = nb.Byte(1)
    rules["data"]["minecraft:respawn_radius"] = nb.Int(0)
    rules.save(dest / core / "game_rules.dat")
    gen = nb.load(template / core / "world_gen_settings.dat")
    gen["data"]["dimensions"]["minecraft:overworld"]["generator"] = nb.Compound(
        {
            "type": nb.String("minecraft:flat"),
            "settings": nb.Compound(
                {
                    "biome": nb.String("minecraft:plains"),
                    "features": nb.Byte(0),
                    "lakes": nb.Byte(0),
                    "layers": nb.List[nb.Compound](
                        [nb.Compound({"block": nb.String("minecraft:air"), "height": nb.Int(1)})]
                    ),
                }
            ),
        }
    )
    gen.save(dest / core / "world_gen_settings.dat")


def transport(path, info, xmax):
    pre = circuit.PRE
    tps = info["tps"]
    end = pre + info["end_tick"] + info["slate_after_ticks"]
    cam = "@e[type=minecraft:item_display,tag=rsm_camera,limit=1]"
    with ZipFile(path, "w", ZIP_DEFLATED) as pack:

        def write(name, *commands):
            pack.writestr("data/rsm/function/" + name + ".mcfunction", "\n".join(commands) + "\n")

        pack.writestr(
            "pack.mcmeta",
            json.dumps(
                {
                    "pack": {
                        "description": "Redstone Music transport",
                        "min_format": [121, 0],
                        "max_format": [121, 0],
                    }
                }
            ),
        )
        pack.writestr("data/minecraft/tags/function/load.json", '{"values":["rsm:load"]}')
        write(
            "load",
            "scoreboard objectives add rsm_run dummy",
            "execute unless score #run rsm_run matches 0.. run scoreboard players set #run rsm_run 0",
            "forceload add -48 -48 31 47",
            "schedule function rsm:station 20t replace",
        )
        write(
            "station",
            "setblock -4 69 0 minecraft:air",
            'setblock -4 69 0 minecraft:command_block[facing=west]{Command:"function rsm:start",TrackOutput:0b}',
            "setblock -5 69 0 minecraft:stone_button[face=wall,facing=west]",
        )
        write(
            "start",
            "execute unless score #run rsm_run matches 0 run return 0",
            "scoreboard players set #run rsm_run 1",
            "function rsm:warm/0",
        )
        chunks = list(range(-48, xmax + 49, 256))
        for i, x in enumerate(chunks):
            last = min(x + 255, xmax + 48)
            write(
                f"warm/{i}",
                f"forceload add {x} -48 {last} 47",
                f"schedule function rsm:ready/{i} 4t replace",
            )
            waits = [
                f"execute unless loaded {cx * 16} 64 {cz * 16} run return run schedule function rsm:ready/{i} 5t replace"
                for cx in range(x // 16, last // 16 + 1)
                for cz in range(-3, 3)
            ]
            following = f"warm/{i + 1}" if i + 1 < len(chunks) else "prepare"
            write(f"ready/{i}", *waits, "function rsm:" + following)
        x0 = 0.5 - pre / 8
        write(
            "prepare",
            "gamemode spectator @a",
            f"tp @a {x0} 69.12 0.5 -90 0",
            "kill @e[tag=rsm_camera]",
            f'summon minecraft:item_display {x0} 69.12 0.5 {{Tags:["rsm_camera"],Rotation:[-90f,0f],teleport_duration:8}}',
            f"execute as @a run spectate {cam} @s",
            f"schedule function rsm:fire {4 * tps}t replace",
        )
        write(
            "fire",
            "setblock -1 54 0 minecraft:redstone_block",
            "setblock -4 58 -3 minecraft:redstone_block",
            "function rsm:camera/0",
            f"schedule function rsm:sync_start {pre - info['slate_before_ticks']}t replace",
            f"schedule function rsm:sync_end {end}t replace",
            f"schedule function rsm:done {end + tps}t replace",
        )
        for marker in ("start", "end"):
            write(
                "sync_" + marker, f"execute at {cam} run playsound rsm:sync_{marker} master @a ~ ~ ~ 1 1"
            )
        for step in range(math.ceil(end / 8) + 1):
            x = 0.5 + (8 * (step + 1) - pre) / 8
            later = [f"schedule function rsm:camera/{step + 1} 8t replace"] if step * 8 < end else []
            write(f"camera/{step}", f"tp {cam} {x:.4f} 69.12 0.5 -90 0", *later)
        write(
            "done",
            "execute as @a run spectate",
            "gamemode creative @a",
            "tp @a -7 69 0 -90 0",
            "kill @e[tag=rsm_camera]",
            "forceload remove all",
            "scoreboard players set #run rsm_run 2",
            'tellraw @a {"text":"Recording complete. You can close the game."}',
        )


def make_world(dest, name, template, rows, slots, pack, info):
    for attempt in range(12):
        routed = deepcopy(rows)
        try:
            blocks, _ = circuit.route(routed, slots, attempt)
            break
        except ValueError as err:
            if attempt == 11:
                raise ValueError(
                    f"{name}: cannot fit an independent physical branch for this passage: {err}"
                ) from err
    for x in range(-8, -1):
        for z in range(-2, 3):
            blocks[x, 68, z] = circuit.STONE
    metadata(template, dest, name)
    circuit.regions(dest, blocks)
    (dest / "resourcepacks").mkdir()
    shutil.copyfile(pack, dest / "resourcepacks/resources.zip")
    (dest / "datapacks").mkdir()
    xmax = max(max(x for x, _, _ in blocks), math.ceil(info["end_tick"] / 8))
    transport(dest / "datapacks/recording.zip", info, xmax)
    return routed
