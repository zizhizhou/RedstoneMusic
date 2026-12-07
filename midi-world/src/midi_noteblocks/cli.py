import argparse
import json
import sys
from pathlib import Path

from .mapping import for_custom_pack, suggest, voices
from .midi import read_midi
from .project import build


def main(argv=None):
    parser = argparse.ArgumentParser(prog="midi-noteblocks", description="Build playable redstone music from MIDI.")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="List MIDI channels, programs, pitch ranges and tracks.")
    inspect.add_argument("midi", type=Path)
    init = commands.add_parser("init", help="Write an editable instrument mapping for this MIDI.")
    init.add_argument("midi", type=Path)
    init.add_argument("mapping", type=Path)
    init.add_argument("--custom", action="store_true", help="Allocate pitched registers for your own resource pack.")
    make = commands.add_parser("build", help="Write a new Minecraft Java 26.3 save.")
    make.add_argument("midi", type=Path)
    make.add_argument("output", type=Path)
    make.add_argument("--template", required=True, type=Path, help="An existing closed Java 26.3 save.")
    make.add_argument("--mapping", type=Path, help="Use an edited JSON mapping instead of vanilla suggestions.")
    make.add_argument("--part", help="Generate just this part ID, keeping its absolute MIDI timing.")
    make.add_argument("--tps", type=int, default=20, help="Target game ticks per second (20..120, default 20).")
    make.add_argument("--pack", type=Path, help="Optionally embed your own Java resource-pack ZIP in the new world.")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            config = json.loads(args.mapping.read_text(encoding="utf-8-sig")) if args.mapping else None
            counts = build(args.midi, args.output, args.template, config, args.part, args.tps, args.pack)
            print(f"World: {(args.output / 'world').resolve()}")
            print(f"{sum(counts.values())} MIDI notes, {2 * sum(counts.values())} note blocks, {args.tps} TPS.")
            for name, count in counts.items():
                print(f"  {name}: {count}")
            if args.tps != 20:
                print(f"In the world, run /tick rate {args.tps} before pressing the button.")
            return 0
        notes, end = read_midi(args.midi)
        if args.command == "init":
            mapping = for_custom_pack(notes) if args.custom else suggest(notes)
            with args.mapping.open("x", encoding="utf-8") as out:
                json.dump(mapping, out, ensure_ascii=False, indent=2)
                out.write("\n")
            print(args.mapping.resolve())
        else:
            print(f"Duration {end:.3f}s. Channels are 1-based, tracks and programs are 0-based.")
            for (ch, program), group in sorted(voices(notes).items()):
                tracks = sorted({n.track for n in group})
                print(f"ch{ch}_p{program}  tracks={tracks}  notes={len(group)}  "
                      f"keys={min(n.pitch for n in group)}..{max(n.pitch for n in group)}")
            print("Suggested parts and slots:")
            for part in suggest(notes)["parts"]:
                print(f"  {part['id']}: " + ", ".join(slot["instrument"] for slot in part["slots"]))
        return 0
    except (ValueError, OSError, EOFError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
