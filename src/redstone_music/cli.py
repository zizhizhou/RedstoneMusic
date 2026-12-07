import argparse
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from zipfile import BadZipFile

from .approved import rebuild
from .audio import mix, record
from .client import capture_all
from .demo import demo
from .project import build
from .score import read_midi


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="redstone-music", description="Record MIDI with physical Minecraft note blocks."
    )
    commands = parser.add_subparsers(dest="action", required=True)
    ex = commands.add_parser("demo", help="Create a self-contained original MIDI and sample bank.")
    ex.add_argument("directory", type=Path)
    ls = commands.add_parser("inspect", help="Show track, channel, program and pitch ranges.")
    ls.add_argument("midi", type=Path)
    make = commands.add_parser(
        "build", help="Build resource packs, event tables and optional playable worlds."
    )
    make.add_argument("project", type=Path)
    make.add_argument("output", type=Path)
    make.add_argument("--template", type=Path, help="Metadata of a closed vanilla Java 26.3 world.")
    approved = commands.add_parser(
        "rebuild", help="Use an existing plan ZIP with slots.tsv, triggers.tsv and per-take packs."
    )
    approved.add_argument("plan", type=Path)
    approved.add_argument("output", type=Path)
    approved.add_argument("--template", type=Path)
    rec = commands.add_parser("record", help="Capture an OpenAL Soft game process to a take WAV.")
    rec.add_argument("performance", type=Path)
    rec.add_argument("take")
    rec.add_argument("recordings", type=Path)
    rec.add_argument("command", nargs=argparse.REMAINDER)
    auto = commands.add_parser(
        "capture",
        help="Open and record each world automatically with your installed vanilla Java client.",
    )
    auto.add_argument("performance", type=Path)
    auto.add_argument("recordings", type=Path)
    auto.add_argument(
        "--launch",
        type=Path,
        required=True,
        help="Private, one-Java-argument-per-line vanilla launcher file.",
    )
    auto.add_argument("--jdk", type=Path, required=True, help="Root of the JDK used with this game.")
    auto.add_argument("--take", help="Record only the named take.")
    combine = commands.add_parser("mix", help="Align recorded WAVs and export stems and stereo FLAC.")
    combine.add_argument("performance", type=Path)
    combine.add_argument("recordings", type=Path)
    combine.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == "demo":
            demo(args.directory)
            print(args.directory / "project.json")
        elif args.action == "inspect":
            notes, seconds = read_midi(args.midi)
            parts = defaultdict(list)
            for n in notes:
                parts[n.track, n.channel, n.program].append(n.pitch)
            print("track  channel  program  notes  pitch-range")
            for (track, ch, program), pitches in sorted(parts.items()):
                print(
                    f"{track:5}  {ch:7}  {program:7}  {len(pitches):5}  {min(pitches)}..{max(pitches)}"
                )
            print(f"{seconds:.3f} s")
        elif args.action == "build":
            info = build(args.project, args.output, args.template)
            for name, stats in info["takes"].items():
                print(
                    f"{name}: {stats['notes']} notes; max onset error {stats['max_onset_error_ms']:.2f} ms; "
                    f"max gate error {stats['max_gate_error_ms']:.2f} ms"
                )
            print(args.output / "performance.json")
        elif args.action == "rebuild":
            info = rebuild(args.plan, args.output, args.template)
            print(
                f"{len(info['takes'])} takes; {sum(t['notes'] for t in info['takes'].values())} triggers"
            )
            print(args.output / "performance.json")
        elif args.action == "record":
            command = args.command[1:] if args.command[:1] == ["--"] else args.command
            print(record(args.performance, args.take, args.recordings, command))
        elif args.action == "capture":
            capture_all(args.performance, args.recordings, args.launch, args.jdk, args.take)
        else:
            mix(args.performance, args.recordings, args.output)
            print(args.output / "mix.flac")
    except (
        OSError,
        EOFError,
        ValueError,
        KeyError,
        BadZipFile,
        RuntimeError,
        subprocess.SubprocessError,
    ) as err:
        print(f"redstone-music: {err}", file=sys.stderr)
        return 1
    return 0
