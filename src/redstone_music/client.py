"""Run an installed vanilla client in a private game directory for each take."""

import csv
import math
import os
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from .audio import measure_capture, performance, read_slates, record, take_lock


def launcher_values(path):
    path = Path(path).resolve()
    lines = [
        v.strip()
        for v in path.read_text(encoding="utf-8-sig").splitlines()
        if v.strip() and not v.lstrip().startswith("#")
    ]
    args = [s[1:-1] if len(s) > 1 and s[0] == s[-1] and s[0] in ('"', "'") else s for s in lines]
    if "net.minecraft.client.main.Main" not in args:
        raise ValueError(
            "Use vanilla Java launcher arguments, one argument per line, including net.minecraft.client.main.Main."
        )

    def option(*names):
        for i, arg in enumerate(args[:-1]):
            if arg in names:
                return args[i + 1]
        raise ValueError("Launch arguments are missing " + names[0])

    cp = os.pathsep.join(
        str((path.parent / p).resolve())
        for p in option("-cp", "-classpath", "--class-path").split(os.pathsep)
    )
    native = next((a.partition("=")[2] for a in args if a.startswith("-Djava.library.path=")), None)
    if not native:
        raise ValueError("Launch arguments are missing -Djava.library.path=<natives directory>.")
    paths = os.pathsep.join(str((path.parent / p).resolve()) for p in native.split(os.pathsep))
    game = [
        "--assetsDir",
        str((path.parent / option("--assetsDir")).resolve()),
        "--assetIndex",
        option("--assetIndex"),
    ]
    for flag in (
        "--version",
        "--username",
        "--uuid",
        "--accessToken",
        "--userType",
        "--versionType",
        "--xuid",
        "--clientId",
        "--userProperties",
    ):
        if flag in args:
            game.extend([flag, option(flag)])
    if "--version" not in game:
        game.extend(["--version", "26.3"])
    return cp, paths, game


def java_args(path, values):
    def quote(value):
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'

    path.write_text("\n".join(quote(v) for v in values) + "\n", encoding="utf-8")


def build_agent(jdk, cp, folder):
    source = Path(__file__).with_name("Recorder.java")
    classes = folder / "classes"
    classes.mkdir()
    java_args(
        folder / "compile.args", ["-proc:none", "-encoding", "UTF-8", "-cp", cp, "-d", classes, source]
    )
    subprocess.run([str(jdk / "bin" / "javac"), "@compile.args"], cwd=folder, check=True)
    agent = folder / "recorder.jar"
    with ZipFile(agent, "w") as jar:
        jar.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nPremain-Class: Recorder\r\n\r\n")
        for file in classes.rglob("*.class"):
            jar.write(file, file.relative_to(classes).as_posix())
    return agent


OPTIONS = {
    "version": "5023",
    "onboardAccessibility": "false",
    "pauseOnLostFocus": "false",
    "soundDevice": '""',
    "resourcePacks": '["file/take.zip"]',
    "preferredGraphicsBackend": '"opengl"',
    "lang": "en_us",
    "maxFps": "192",
    "enableVsync": "false",
    "inactivityFpsLimit": '"minimized"',
    "mipmapLevels": "0",
    "entityShadows": "false",
    "renderDistance": "4",
    "simulationDistance": "5",
    "directionalAudio": "false",
    "fullscreen": "false",
    "soundCategory_master": "1.0",
    "soundCategory_record": "1.0",
    "particles": "2",
    **{
        "soundCategory_" + key: "0.0"
        for key in (
            "music",
            "weather",
            "block",
            "hostile",
            "neutral",
            "player",
            "ambient",
            "voice",
            "ui",
        )
    },
}


def check_events(plan, trace):
    expected, heard = Counter(), Counter()
    with plan.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            for sign in (-1, 1):
                expected[
                    int(row["x"]), 64, sign * int(row["z"]), row["instrument"], int(row["tune"])
                ] += 1
    with trace.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            x, y, z = (math.floor(float(row[k])) for k in ("x", "y", "z"))
            tune = 12 + 12 * math.log2(float(row["pitch"]))
            if abs(tune - round(tune)) > 0.001:
                raise ValueError(f"Unexpected in-game tuning {tune} at {(x, y, z)}.")
            heard[x, y, z, row["sound"].removeprefix("minecraft:block.note_block."), round(tune)] += 1
    if heard != expected:
        raise ValueError(
            f"Game events differ from the circuit plan: missing {list((expected - heard).items())[:3]}, "
            f"extra {list((heard - expected).items())[:3]}."
        )


def publish_recording(source, target):
    # Hard links are atomic on common filesystems. Removable drives may only
    # support copying, so reserve the filename exclusively before writing.
    try:
        os.link(source, target)
        return
    except FileExistsError:
        raise
    except OSError:
        pass
    with source.open("rb") as src:
        dst = target.open("xb")
        try:
            with dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        except BaseException:
            target.unlink()
            raise


def capture_take(folder, target, info, markers, launch, jdk, agent, run, attempt):
    name, recordings = target.stem, target.parent
    cp, natives, game = launch
    seconds = math.ceil(info["frames"] / 48000)
    shutil.copytree(folder / "worlds" / name, run / "saves/RsmTake")
    # Load the pack once at client startup. Switching on a world
    # pack at join reopens the Wave device during the recording.
    (run / "resourcepacks").mkdir()
    (run / "saves/RsmTake/resourcepacks/resources.zip").replace(run / "resourcepacks/take.zip")
    (run / "options.txt").write_text("".join(f"{k}:{v}\n" for k, v in OPTIONS.items()), encoding="utf-8")
    (run / "jtmp").mkdir()
    args = [
        "-Xms1g",
        "-Xmx3g",
        "-XX:+UseZGC",
        "-XX:ActiveProcessorCount=4",
        "--enable-native-access=ALL-UNNAMED",
        "-Djava.io.tmpdir=" + str(run / "jtmp"),
        "-Djava.library.path=" + natives,
        "-javaagent:" + str(agent),
        f"-Drsm.tps={info['tps']}",
        f"-Drsm.seconds={seconds}",
        f"-Drsm.notes={info['takes'][name]['notes']}",
        "-cp",
        cp,
        "net.minecraft.client.main.Main",
        "--gameDir",
        str(run),
        "--width",
        "640",
        "--height",
        "360",
        *game,
    ]
    java_args(run / "client.args", args)
    local = run / "capture"
    try:
        with (recordings / f"{name}-client-{attempt}.log").open("wb") as log:
            wav = record(
                folder,
                name,
                local,
                [str(jdk / "bin" / "java"), "@client.args"],
                cwd=run,
                log=log,
                timeout=seconds + 390,
            )
    finally:
        device_log = local / (name + "-openal.log")
        if device_log.is_file():
            shutil.copyfile(device_log, recordings / f"{name}-openal-{attempt}.log")
    if not (run / "capture-ok.txt").is_file():
        error = run / "capture-error.txt"
        detail = error.read_text(encoding="utf-8") if error.exists() else "See the client log."
        raise ValueError(f"Incomplete recording for {name}: {detail}")
    trace = recordings / (name + "-events.csv")
    shutil.copyfile(run / "events.csv", trace)
    check_events(folder / (name + ".csv"), trace)
    measure_capture(wav, info, markers)
    publish_recording(wav, target)
    print(f"{name}: {(run / 'capture-ok.txt').read_text()} note-block callbacks", flush=True)


def capture_all(folder, recordings, launch, jdk, take=None):
    folder, recordings, jdk = Path(folder).resolve(), Path(recordings).resolve(), Path(jdk).resolve()
    info = performance(folder)
    names = [take] if take else list(info["takes"])
    if any(n not in info["takes"] for n in names):
        raise ValueError(f"Unknown take {take!r}")
    for name in names:
        if not (folder / "worlds" / name / "level.dat").is_file():
            raise ValueError("Build with --template before automatic recording.")
        if (recordings / (name + ".wav")).exists():
            raise ValueError(f"{name}.wav already exists. Choose a new directory or --take.")
    recordings.mkdir(parents=True, exist_ok=True)
    launch = launcher_values(launch)
    markers = read_slates(folder)
    with TemporaryDirectory(prefix=".rsm-client-", dir=recordings) as temp:
        work = Path(temp)
        agent = build_agent(jdk, launch[0], work)
        for name in names:
            with take_lock(recordings, name) as target:
                for attempt in (1, 2):
                    try:
                        with TemporaryDirectory(dir=work) as sub:
                            capture_take(
                                folder, target, info, markers, launch, jdk, agent, Path(sub), attempt
                            )
                        break
                    except (ValueError, subprocess.CalledProcessError) as error:
                        if attempt == 2:
                            raise
                        print(f"{name}: {error}. Retrying in a fresh world.", flush=True)
