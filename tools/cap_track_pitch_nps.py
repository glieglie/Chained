#!/usr/bin/env python3
"""Cap each (MIDI track, pitch) to 15 note-ons in any rolling one-second window."""
from __future__ import annotations

import collections
import lzma
from pathlib import Path

import mido

SOURCE = Path("toilet story 3 2020 ver 3840 black with tempo.mid.xz")
OUTPUT = Path("toilet_story_3_max15_per_track_note.mid")
OUTPUT_XZ = Path("toilet_story_3_max15_per_track_note.mid.xz")
LIMIT = 15
WINDOW_SECONDS = 1.0


def make_tempo_map(mid: mido.MidiFile):
    events = []
    for track_index, track in enumerate(mid.tracks):
        tick = 0
        for event_index, msg in enumerate(track):
            tick += msg.time
            if msg.type == "set_tempo":
                events.append((tick, track_index, event_index, msg.tempo))
    events.sort()
    points = [(0, 0.0, 500000)]
    tick_now, sec_now, tempo_now = 0, 0.0, 500000
    for tick, _, _, tempo in events:
        sec_now += (tick - tick_now) * tempo_now / 1_000_000 / mid.ticks_per_beat
        tick_now, tempo_now = tick, tempo
        points.append((tick_now, sec_now, tempo_now))

    def to_seconds(target_tick: int) -> float:
        lo, hi = 0, len(points) - 1
        while lo < hi:
            m = (lo + hi + 1) // 2
            if points[m][0] <= target_tick:
                lo = m
            else:
                hi = m - 1
        base_tick, base_sec, tempo = points[lo]
        return base_sec + (target_tick - base_tick) * tempo / 1_000_000 / mid.ticks_per_beat

    return to_seconds


def main():
    if not SOURCE.is_file():
        raise FileNotFoundError(f"Missing input: {SOURCE}")

    raw = lzma.decompress(SOURCE.read_bytes())
    temp_input = Path("_input.mid")
    temp_input.write_bytes(raw)
    mid = mido.MidiFile(temp_input)
    temp_input.unlink()
    tick_to_seconds = make_tempo_map(mid)

    removed = 0
    kept = 0
    rebuilt_tracks = []

    for track in mid.tracks:
        absolute_tick = 0
        events = []
        active = collections.defaultdict(collections.deque)
        notes = []

        for index, msg in enumerate(track):
            absolute_tick += msg.time
            events.append((absolute_tick, msg))
            if msg.type == "note_on" and msg.velocity > 0:
                key = (getattr(msg, "channel", 0), msg.note)
                record = {"start": absolute_tick, "start_index": index, "ends": []}
                notes.append((key, record))
                active[key].append(record)
            elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
                key = (getattr(msg, "channel", 0), msg.note)
                if active[key]:
                    active[key].popleft()["ends"].append(index)

        by_pitch = collections.defaultdict(list)
        for (channel, pitch), record in notes:
            by_pitch[pitch].append((tick_to_seconds(record["start"]), record))

        dropped_indices = set()
        for pitch_events in by_pitch.values():
            recent = collections.deque()
            for seconds, record in sorted(pitch_events, key=lambda item: (item[0], item[1]["start_index"])):
                while recent and seconds - recent[0] >= WINDOW_SECONDS:
                    recent.popleft()
                if len(recent) >= LIMIT:
                    dropped_indices.add(record["start_index"])
                    dropped_indices.update(record["ends"])
                    removed += 1
                else:
                    recent.append(seconds)
                    kept += 1

        rebuilt = mido.MidiTrack()
        previous_tick = 0
        for index, (tick, msg) in enumerate(events):
            if index in dropped_indices:
                continue
            copied = msg.copy()
            copied.time = tick - previous_tick
            rebuilt.append(copied)
            previous_tick = tick
        rebuilt_tracks.append(rebuilt)

    mid.tracks = rebuilt_tracks
    mid.save(OUTPUT)
    with lzma.open(OUTPUT_XZ, "wb", preset=6) as compressed:
        compressed.write(OUTPUT.read_bytes())

    # Re-open and verify every track/pitch rolling window.
    check = mido.MidiFile(OUTPUT)
    to_seconds = make_tempo_map(check)
    maximum = 0
    for track in check.tracks:
        tick = 0
        pitch_times = collections.defaultdict(list)
        for msg in track:
            tick += msg.time
            if msg.type == "note_on" and msg.velocity > 0:
                pitch_times[msg.note].append(to_seconds(tick))
        for times in pitch_times.values():
            recent = collections.deque()
            for seconds in times:
                while recent and seconds - recent[0] >= WINDOW_SECONDS:
                    recent.popleft()
                recent.append(seconds)
                maximum = max(maximum, len(recent))
                if len(recent) > LIMIT:
                    raise RuntimeError("NPS validation failed")

    print(f"Tracks: {len(check.tracks)}")
    print(f"Notes kept: {kept}")
    print(f"Notes removed: {removed}")
    print(f"Verified maximum rolling 1-second NPS per track/pitch: {maximum}")
    print(f"Output MIDI: {OUTPUT} ({OUTPUT.stat().st_size} bytes)")
    print(f"Output XZ: {OUTPUT_XZ} ({OUTPUT_XZ.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
