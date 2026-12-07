"""Read a synchronous MIDI performance on one absolute tempo map."""

import warnings
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from pathlib import Path

import mido


@dataclass(frozen=True)
class Note:
    track: int
    channel: int
    program: int
    pitch: int
    velocity: int
    expression: float
    start: float
    end: float = 0.0
    bent: bool = False


def read_midi(path: Path):
    midi = mido.MidiFile(path)
    if midi.type not in (0, 1) or midi.ticks_per_beat <= 0:
        raise ValueError("Use a type 0 or 1 MIDI file with PPQ timing.")
    timeline = []
    ports = set()
    for track, messages in enumerate(midi.tracks):
        tick = 0
        port = 0
        for index, message in enumerate(messages):
            tick += message.time
            if message.type == "midi_port":
                port = message.port
            if hasattr(message, "channel"):
                ports.add(port)
            timeline.append((tick, track, index, message))
    if len(ports) > 1:
        raise ValueError("Export one MIDI port per file to keep channel state unambiguous.")
    program, volume, expression = [0] * 16, [100] * 16, [127] * 16
    pedal = [False] * 16
    held = defaultdict(deque)
    sustained = defaultdict(list)
    notes = []
    tempo, last_tick, seconds = 500000, 0, 0.0
    bends = [0] * 16
    bent_notes = set()

    def finish(note):
        notes.append(replace(note, end=seconds, bent=note.bent or id(note) in bent_notes))
        bent_notes.discard(id(note))

    def release(channel, note):
        if pedal[channel]:
            sustained[channel].append(note)
        else:
            finish(note)

    for tick, track, _, msg in sorted(timeline, key=lambda item: item[:3]):
        seconds += mido.tick2second(tick - last_tick, midi.ticks_per_beat, tempo)
        last_tick = tick
        if msg.type == "set_tempo":
            tempo = msg.tempo
        if not hasattr(msg, "channel"):
            continue
        ch = msg.channel
        if msg.type == "program_change":
            program[ch] = msg.program
        elif msg.type == "control_change":
            if msg.control == 7:
                volume[ch] = msg.value
            elif msg.control == 11:
                expression[ch] = msg.value
            elif msg.control == 64:
                pedal[ch] = msg.value >= 64
                if not pedal[ch]:
                    for note in sustained.pop(ch, []):
                        finish(note)
            elif msg.control in (120, 123):
                for key in [key for key in held if key[0] == ch]:
                    for note in held.pop(key):
                        if msg.control == 120:
                            finish(note)
                        else:
                            release(ch, note)
                if msg.control == 120:
                    for note in sustained.pop(ch, []):
                        finish(note)
            elif msg.control == 121:
                expression[ch], pedal[ch] = 127, False
                bends[ch] = 0
                for note in sustained.pop(ch, []):
                    finish(note)
        elif msg.type == "note_on" and msg.velocity:
            held[ch, msg.note].append(
                Note(
                    track,
                    ch + 1,
                    program[ch],
                    msg.note,
                    msg.velocity,
                    volume[ch] * expression[ch] / 127**2,
                    seconds,
                    bent=bool(bends[ch]),
                )
            )
        elif msg.type in ("note_off", "note_on"):
            queue = held.get((ch, msg.note))
            if queue:
                note = next((n for n in queue if n.track == track), queue[0])
                queue.remove(note)
                release(ch, note)
                if not queue:
                    del held[ch, msg.note]
        elif msg.type == "pitchwheel":
            bends[ch] = msg.pitch
            if msg.pitch:
                for (channel, _), queue in held.items():
                    if channel == ch:
                        bent_notes.update(id(n) for n in queue)
                bent_notes.update(id(n) for n in sustained[ch])
    if held:
        warnings.warn("MIDI has held keys at end of file; using the end of the score.")
    for queue in [*held.values(), *sustained.values()]:
        for note in queue:
            finish(note)
    return sorted(notes, key=lambda n: (n.start, n.track, n.channel, n.pitch)), seconds
