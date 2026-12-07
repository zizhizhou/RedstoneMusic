"""Capture the actual game output, align its two audible slates and mix the takes."""

import json
import os
import subprocess
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf
from scipy import signal

from .bank import RATE
from .project import dump, new_directory, validate_name


def performance(folder):
    info = json.loads((folder / "performance.json").read_text(encoding="utf-8"))
    if info.get("format") != 1:
        raise ValueError("Unsupported performance.json format.")
    if not isinstance(info.get("takes"), dict) or not info["takes"]:
        raise ValueError("performance.json has no takes.")
    for name in info["takes"]:
        validate_name(name)
    return info


@contextmanager
def take_lock(recordings, take):
    lock = recordings / (take + ".lock")
    lock.touch(exist_ok=False)
    try:
        target = recordings / (take + ".wav")
        if target.exists():
            raise ValueError(f"Recording exists: {target}")
        yield target
    finally:
        lock.unlink()


def record(folder, take, recordings, command, *, cwd=None, log=None, timeout=None):
    if take not in performance(folder)["takes"]:
        raise ValueError(f"Unknown take {take!r}.")
    if not command:
        raise ValueError("Supply the foreground game or launcher command after --.")
    recordings = Path(recordings).resolve()
    recordings.mkdir(parents=True, exist_ok=True)
    with take_lock(recordings, take) as target:
        with TemporaryDirectory(prefix="rsm-openal-") as temp:
            config = Path(temp) / "alsoft.ini"
            config.write_text(
                "[general]\nfrequency=48000\nsample-type=float32\nchannels=stereo\n"
                "hrtf=false\ndither=false\nperiod_size=128\nperiods=6\n"
                "[wave]\nfile=" + target.as_posix() + "\n",
                encoding="utf-8",
            )
            env = dict(
                os.environ,
                ALSOFT_DRIVERS="wave",
                ALSOFT_CONF=str(config),
                ALSOFT_LOGFILE=str(recordings / (take + "-openal.log")),
                ALSOFT_LOGLEVEL="2",
            )
            subprocess.run(
                command,
                env=env,
                cwd=cwd,
                stdout=log,
                stderr=subprocess.STDOUT if log else None,
                timeout=timeout,
                check=True,
            )
        if not target.is_file() or sf.info(target).frames < 1:
            raise ValueError(
                f"No game PCM received. Check {take}-openal.log and use a launcher that waits for Java."
            )
    return target


def locate(raw, marker):
    if len(raw) < len(marker):
        raise ValueError("Recording is shorter than its sync tone.")
    energy = np.concatenate(([0.0], np.cumsum(raw * raw, dtype="float64")))
    norm = np.sqrt(
        np.maximum(0, energy[len(marker) :] - energy[: -len(marker)]) * float(np.dot(marker, marker))
    )
    corr = signal.oaconvolve(raw, marker[::-1], mode="valid")
    scores = np.divide(corr, norm, out=np.zeros_like(corr), where=norm > 1e-5)
    at = int(np.argmax(scores))
    confidence = float(scores[at])
    if confidence < 0.70:
        raise ValueError(f"Sync tone missing or obscured (correlation {confidence:.3f}).")
    scores[max(0, at - len(marker)) : at + len(marker) + 1] = 0
    if np.max(scores) > 0.78 and np.max(scores) > confidence - 0.10:
        raise ValueError("Multiple matching sync tones; use one continuous performance per file.")
    return at, confidence


def read_slates(folder):
    return [sf.read(folder / f"sync_{m}.ogg", dtype="float32")[0] for m in ("start", "end")]


def measure_capture(source, info, markers):
    raw, rate = sf.read(source, dtype="float32", always_2d=True)
    if rate != RATE or raw.shape[1] != 2 or not np.isfinite(raw).all():
        raise ValueError(f"{source}: expected finite 48 kHz stereo PCM.")
    mono = raw.mean(axis=1)
    (first, conf_a), (last, conf_b) = [locate(mono, m) for m in markers]
    before = info["slate_before_ticks"] * RATE / info["tps"]
    gap = (
        (info["slate_before_ticks"] + info["end_tick"] + info["slate_after_ticks"]) * RATE / info["tps"]
    )
    delta = (last - first) - gap
    if last <= first or abs(delta) > max(0.04 * RATE, 0.005 * gap):
        raise ValueError(
            f"{source}: sync interval differs by {delta / RATE:.3f} s. Check TPS, stalls and capture completeness."
        )
    scale = (last - first) / gap
    report = {
        "start_sample": first,
        "end_sample": last,
        "drift_ms": 1000 * delta / RATE,
        "start_confidence": conf_a,
        "end_confidence": conf_b,
    }
    return raw, first + before * scale, scale, report


def align(source, aligned, info, markers):
    raw, zero, scale, report = measure_capture(source, info, markers)
    length = info["frames"]
    with sf.SoundFile(aligned, "w", RATE, 2, subtype="FLOAT") as dest:
        for start in range(0, length, RATE * 4):
            t = zero + np.arange(start, min(start + RATE * 4, length)) * scale
            left = np.floor(t).astype(np.int64)
            frac = (t - left)[:, None]
            dest.write(raw[left] * (1 - frac) + raw[left + 1] * frac)
    return report


def mix(folder, recordings, destination):
    folder, recordings = Path(folder), Path(recordings)
    info = performance(folder)
    markers = read_slates(folder)
    with new_directory(destination) as out, TemporaryDirectory(dir=out) as cache:
        aligned = {}
        reports = {}
        peak = 0.0
        for name in info["takes"]:
            source = recordings / (name + ".wav")
            if not source.is_file():
                raise ValueError(f"Missing recording: {source}")
            aligned[name] = Path(cache) / (name + ".wav")
            reports[name] = align(source, aligned[name], info, markers)
        stereo = Path(cache) / "_mix.wav"
        with ExitStack() as stack:
            inputs = [stack.enter_context(sf.SoundFile(p)) for p in aligned.values()]
            dest = stack.enter_context(sf.SoundFile(stereo, "w", RATE, 2, subtype="FLOAT"))
            for start in range(0, info["frames"], RATE * 4):
                blocks = [s.read(min(RATE * 4, info["frames"] - start)) for s in inputs]
                total = sum(blocks)
                peak = max(peak, float(np.abs(total).max()), *(float(np.abs(b).max()) for b in blocks))
                dest.write(total)
        gain = min(1.0, 0.95 / max(peak, 1e-12))
        (out / "stems").mkdir()
        for source, target in [(p, out / "stems" / (n + ".flac")) for n, p in aligned.items()] + [
            (stereo, out / "mix.flac")
        ]:
            with (
                sf.SoundFile(source) as src,
                sf.SoundFile(target, "w", RATE, 2, subtype="PCM_24") as dst,
            ):
                for block in src.blocks(blocksize=RATE * 4):
                    dst.write(block * gain)
        dump(
            out / "alignment.json",
            {"rate": RATE, "frames": info["frames"], "common_gain": gain, "takes": reports},
        )
