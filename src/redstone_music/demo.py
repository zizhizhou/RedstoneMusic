"""Create a short original two-part MIDI and three synthesized mono samples."""

import mido
import numpy as np
import soundfile as sf

from .bank import RATE
from .project import dump, new_directory


def demo(path):
    with new_directory(path) as out:
        midi = mido.MidiFile(type=1, ticks_per_beat=480)
        conductor = midi.add_track("Tempo")
        conductor.append(mido.MetaMessage("set_tempo", tempo=600000))
        conductor.append(mido.MetaMessage("set_tempo", tempo=440000, time=1920))
        parts = [
            (
                "mallet",
                11,
                0,
                [
                    (0, 64, 240, 96),
                    (480, 67, 480, 76),
                    (960, 71, 240, 100),
                    (1440, 69, 420, 66),
                    (1920, 67, 240, 88),
                    (2400, 64, 720, 100),
                ],
            ),
            (
                "reed",
                71,
                1,
                [(480, 52, 900, 56), (1440, 55, 420, 66), (1920, 57, 450, 72), (2400, 52, 720, 58)],
            ),
        ]
        for key, program, channel, notes in parts:
            track = midi.add_track(key)
            track.append(mido.Message("program_change", channel=channel, program=program))
            events = []
            for tick, note, length, velocity in notes:
                events.extend([(tick, 1, note, velocity), (tick + length, 0, note, 0)])
            last = 0
            for tick, on, note, velocity in sorted(events):
                track.append(
                    mido.Message(
                        "note_on" if on else "note_off",
                        channel=channel,
                        note=note,
                        velocity=velocity,
                        time=tick - last,
                    )
                )
                last = tick
        midi.save(out / "demo.mid")
        for name, pitch, duration in [
            ("mallet-short", 67, 0.28),
            ("mallet-long", 67, 0.70),
            ("reed", 55, 0.85),
        ]:
            t = np.arange(round(duration * RATE)) / RATE
            phase = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * t
            if name == "reed":
                sound = np.sin(phase) + 0.3 * np.sin(3 * phase) + 0.10 * np.sin(5 * phase)
                env = np.minimum(1, t / 0.055) * np.minimum(1, (duration - t) / 0.12)
            else:
                sound = np.sin(phase) + 0.4 * np.sin(2 * phase) + 0.17 * np.sin(4 * phase)
                env = (
                    np.minimum(1, t / 0.004)
                    * np.exp(-3 * t / duration)
                    * np.minimum(1, (duration - t) / 0.025)
                )
            sf.write(out / (name + ".wav"), 0.35 * sound * env, RATE, subtype="PCM_24")
        dump(
            out / "project.json",
            {
                "midi": "demo.mid",
                "tps": 96,
                "takes": [
                    {
                        "name": "mallet",
                        "match": {"program": 11},
                        "samples": [
                            {"slot": "harp", "file": "mallet-short.wav", "root": 67},
                            {"slot": "bass", "file": "mallet-long.wav", "root": 67},
                        ],
                    },
                    {
                        "name": "reed",
                        "match": {"channel": 2},
                        "samples": [{"slot": "harp", "file": "reed.wav", "root": 55}],
                    },
                ],
            },
        )
