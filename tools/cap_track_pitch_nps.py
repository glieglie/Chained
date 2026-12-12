#!/usr/bin/env python3
"""Stream an SMF MIDI and cap each (track, pitch) to 15 note-ons per rolling second.

The input is XZ-compressed. It is decompressed to disk in chunks; MIDI tracks are
scanned one at a time, so the complete MIDI/event list is never held in RAM.
"""
from __future__ import annotations

import bisect
import collections
import lzma
import shutil
import struct
from pathlib import Path

SOURCE = Path("toilet story 3 2020 ver 3840 black with tempo.mid.xz")
TEMP_INPUT = Path("_toilet_story_3_input.mid")
OUTPUT = Path("toilet_story_3_max15_per_track_note.mid")
OUTPUT_XZ = Path("toilet_story_3_max15_per_track_note.mid.xz")
LIMIT = 15
WINDOW_SECONDS = 1.0


def read_exact(f, size):
    data = f.read(size)
    if len(data) != size:
        raise EOFError("Unexpected end of MIDI file")
    return data


def read_vlq(f):
    value = 0
    for _ in range(4):
        b = read_exact(f, 1)[0]
        value = (value << 7) | (b & 0x7F)
        if not (b & 0x80):
            return value
    raise ValueError("Invalid MIDI variable-length quantity")


def encode_vlq(value):
    if value < 0 or value > 0x0FFFFFFF:
        raise ValueError(f"MIDI delta time out of range: {value}")
    out = bytearray([value & 0x7F])
    value >>= 7
    while value:
        out.insert(0, 0x80 | (value & 0x7F))
        value >>= 7
    return bytes(out)


def parse_track_events(f, offset, length):
    """Yield parsed events without retaining the track in memory."""
    end = offset + length
    f.seek(offset)
    tick = 0
    running_status = None

    while f.tell() < end:
        delta = read_vlq(f)
        tick += delta
        first = read_exact(f, 1)[0]

        if first < 0x80:
            if running_status is None:
                raise ValueError("Running-status data byte without prior channel status")
            status = running_status
            first_data = first
        else:
            status = first
            first_data = None
            if 0x80 <= status <= 0xEF:
                running_status = status
            elif status in (0xF0, 0xF7):
                running_status = None

        if 0x80 <= status <= 0xEF:
            kind = status & 0xF0
            count = 1 if kind in (0xC0, 0xD0) else 2
            if first_data is None:
                data = read_exact(f, count)
            else:
                data = bytes([first_data]) + read_exact(f, count - 1)
            event_bytes = bytes([status]) + data
            channel = status & 0x0F
            pitch = data[0] if kind in (0x80, 0x90) else None
            velocity = data[1] if kind in (0x80, 0x90) and count == 2 else None
            yield tick, event_bytes, kind, channel, pitch, velocity, None
        elif status == 0xFF:
            meta_type = read_exact(f, 1)[0]
            size = read_vlq(f)
            payload = read_exact(f, size)
            event_bytes = b"\xFF" + bytes([meta_type]) + encode_vlq(size) + payload
            yield tick, event_bytes, 0xFF, None, None, None, (meta_type, payload)
        elif status in (0xF0, 0xF7):
            size = read_vlq(f)
            payload = read_exact(f, size)
            event_bytes = bytes([status]) + encode_vlq(size) + payload
            yield tick, event_bytes, status, None, None, None, None
        else:
            # System-common/realtime events occasionally found in nonstandard SMFs.
            lengths = {0xF1: 1, 0xF2: 2, 0xF3: 1, 0xF6: 0}
            count = lengths.get(status, 0)
            payload = read_exact(f, count)
            event_bytes = bytes([status]) + payload
            yield tick, event_bytes, status, None, None, None, None

    if f.tell() != end:
        raise ValueError("MIDI track parser crossed the track boundary")


def read_midi_layout(path):
    f = path.open("rb")
    if read_exact(f, 4) != b"MThd":
        f.close()
        raise ValueError("Input is not a Standard MIDI File")
    header_len = struct.unpack(">I", read_exact(f, 4))[0]
    header_body = read_exact(f, header_len)
    if header_len < 6:
        f.close()
        raise ValueError("Invalid MIDI header")
    midi_format, track_count, division = struct.unpack(">HHH", header_body[:6])
    if division & 0x8000:
        f.close()
        raise ValueError("SMPTE time division is not supported by this processor")
    tracks = []
    for _ in range(track_count):
        if read_exact(f, 4) != b"MTrk":
            f.close()
            raise ValueError("Missing MTrk chunk")
        length = struct.unpack(">I", read_exact(f, 4))[0]
        tracks.append((f.tell(), length))
        f.seek(length, 1)
    return f, b"MThd" + struct.pack(">I", header_len) + header_body, midi_format, division, tracks


def build_tempo_map(f, tracks, division):
    tempo_events = []
    for track_index, (offset, length) in enumerate(tracks):
        event_index = 0
        for tick, _, kind, _, _, _, meta in parse_track_events(f, offset, length):
            if kind == 0xFF and meta and meta[0] == 0x51 and len(meta[1]) == 3:
                tempo = int.from_bytes(meta[1], "big")
                if tempo:
                    tempo_events.append((tick, track_index, event_index, tempo))
            event_index += 1

    tempo_events.sort()
    points = [(0, 0.0, 500000)]
    tick_now, sec_now, tempo_now = 0, 0.0, 500000
    for tick, _, _, tempo in tempo_events:
        sec_now += (tick - tick_now) * tempo_now / 1_000_000 / division
        tick_now = tick
        tempo_now = tempo
        if points[-1][0] == tick:
            points[-1] = (tick, sec_now, tempo)
        else:
            points.append((tick, sec_now, tempo))

    ticks = [p[0] for p in points]

    def to_seconds(target_tick):
        i = bisect.bisect_right(ticks, target_tick) - 1
        base_tick, base_sec, tempo = points[i]
        return base_sec + (target_tick - base_tick) * tempo / 1_000_000 / division

    return to_seconds


def process_track(src, dst, offset, length, to_seconds):
    recent_by_pitch = collections.defaultdict(collections.deque)
    active_notes = collections.defaultdict(collections.deque)
    previous_written_tick = 0
    removed = kept = 0
    track_start = dst.tell()
    dst.write(b"MTrk" + b"\x00\x00\x00\x00")

    for tick, event_bytes, kind, channel, pitch, velocity, _ in parse_track_events(src, offset, length):
        should_write = True

        if kind == 0x90 and velocity and pitch is not None:
            recent = recent_by_pitch[pitch]
            seconds = to_seconds(tick)
            while recent and seconds - recent[0] >= WINDOW_SECONDS:
                recent.popleft()
            if len(recent) >= LIMIT:
                should_write = False
                active_notes[(channel, pitch)].append(False)
                removed += 1
            else:
                recent.append(seconds)
                active_notes[(channel, pitch)].append(True)
                kept += 1
        elif (kind == 0x80 or (kind == 0x90 and velocity == 0)) and pitch is not None:
            queue = active_notes[(channel, pitch)]
            if queue:
                should_write = queue.popleft()
                if not should_write:
                    removed += 0

        if should_write:
            dst.write(encode_vlq(tick - previous_written_tick))
            dst.write(event_bytes)
            previous_written_tick = tick

    track_end = dst.tell()
    track_length = track_end - (track_start + 8)
    if track_length > 0xFFFFFFFF:
        raise ValueError("Output MIDI track exceeds the SMF 4 GB track limit")
    dst.seek(track_start + 4)
    dst.write(struct.pack(">I", track_length))
    dst.seek(track_end)
    return kept, removed


def verify_output(path, division):
    f, _, _, _, tracks = read_midi_layout(path)
    try:
        # The output retains the original tempo events, so the same map is valid.
        to_seconds = build_tempo_map(f, tracks, division)
        overall_max = 0
        for offset, length in tracks:
            recent_by_pitch = collections.defaultdict(collections.deque)
            for tick, _, kind, _, pitch, velocity, _ in parse_track_events(f, offset, length):
                if kind == 0x90 and velocity and pitch is not None:
                    recent = recent_by_pitch[pitch]
                    seconds = to_seconds(tick)
                    while recent and seconds - recent[0] >= WINDOW_SECONDS:
                        recent.popleft()
                    recent.append(seconds)
                    overall_max = max(overall_max, len(recent))
                    if len(recent) > LIMIT:
                        raise RuntimeError("NPS validation failed")
        return len(tracks), overall_max
    finally:
        f.close()


TARGET_BYTES = 20 * 1024 * 1024
COMPACT_TEMP = Path("_toilet_story_3_compact.mid")


def compact_to_size_limit(path):
    """Thin note-on/off pairs until the uncompressed SMF is strictly below 20 MiB."""
    stride = 1
    while True:
        src, header, _, division, tracks = read_midi_layout(path)
        global_note_index = 0
        try:
            with COMPACT_TEMP.open("wb") as dst:
                dst.write(header)
                for offset, length in tracks:
                    active = collections.defaultdict(collections.deque)
                    previous_tick = 0
                    start = dst.tell()
                    dst.write(b"MTrk" + b"\x00\x00\x00\x00")
                    for tick, event_bytes, kind, channel, pitch, velocity, _ in parse_track_events(src, offset, length):
                        keep = True
                        if kind == 0x90 and velocity and pitch is not None:
                            global_note_index += 1
                            keep = (global_note_index % stride == 0)
                            active[(channel, pitch)].append(keep)
                        elif (kind == 0x80 or (kind == 0x90 and velocity == 0)) and pitch is not None:
                            queue = active[(channel, pitch)]
                            if queue:
                                keep = queue.popleft()
                        if keep:
                            dst.write(encode_vlq(tick - previous_tick))
                            dst.write(event_bytes)
                            previous_tick = tick
                    end = dst.tell()
                    dst.seek(start + 4)
                    dst.write(struct.pack(">I", end - start - 8))
                    dst.seek(end)
        finally:
            src.close()

        size = COMPACT_TEMP.stat().st_size
        print(f"Size pass: kept roughly 1/{stride} of note-ons; MIDI is {size:,} bytes", flush=True)
        if size < TARGET_BYTES:
            COMPACT_TEMP.replace(path)
            print(f"SUCCESS: uncompressed MIDI is below 20 MiB ({size:,} bytes)", flush=True)
            return
        if stride == 1 and global_note_index == 0:
            raise RuntimeError("MIDI exceeds 20 MiB even with no note events to thin.")
        stride *= 2
        if stride > max(global_note_index, 1) * 2:
            raise RuntimeError("Could not reach the 20 MiB target; non-note MIDI data alone is too large.")

def main():
    if not SOURCE.is_file():
        raise FileNotFoundError(f"Missing input: {SOURCE}")

    print("Decompressing XZ to a temporary file in chunks...", flush=True)
    with lzma.open(SOURCE, "rb") as compressed, TEMP_INPUT.open("wb") as raw:
        shutil.copyfileobj(compressed, raw, length=8 * 1024 * 1024)

    src, header, midi_format, division, tracks = read_midi_layout(TEMP_INPUT)
    try:
        print(f"Found {len(tracks)} tracks; building tempo map...", flush=True)
        to_seconds = build_tempo_map(src, tracks, division)
        kept_total = removed_total = 0

        print("Filtering tracks one at a time...", flush=True)
        with OUTPUT.open("wb") as dst:
            dst.write(header)
            for index, (offset, length) in enumerate(tracks, 1):
                kept, removed = process_track(src, dst, offset, length, to_seconds)
                kept_total += kept
                removed_total += removed
                print(f"Track {index}/{len(tracks)}: kept {kept}, removed {removed}", flush=True)
    finally:
        src.close()

    print("Reducing total note data to fit under 20 MiB uncompressed...", flush=True)
    compact_to_size_limit(OUTPUT)

    print("Compressing output XZ in chunks...", flush=True)
    with OUTPUT.open("rb") as raw, lzma.open(OUTPUT_XZ, "wb", preset=3) as compressed:
        shutil.copyfileobj(raw, compressed, length=8 * 1024 * 1024)

    tracks_count, maximum = verify_output(OUTPUT, division)
    TEMP_INPUT.unlink(missing_ok=True)
    print(f"Tracks: {tracks_count}")
    print(f"Notes kept: {kept_total}")
    print(f"Notes removed: {removed_total}")
    print(f"Verified maximum rolling 1-second NPS per track/pitch: {maximum}")
    print(f"Output MIDI: {OUTPUT} ({OUTPUT.stat().st_size} bytes)")
    print(f"Output XZ: {OUTPUT_XZ} ({OUTPUT_XZ.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
