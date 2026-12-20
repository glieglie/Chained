from collections import defaultdict, deque
from pathlib import Path
import random
import mido

ROOT = Path(".")
MELODY = ROOT / "[Audio] Level Exclaim Ex Yaju Ver.mid"
ARTS = [ROOT / f"midi-art-to-midi ({n}).mid" for n in (87, 51, 50, 56, 81)]
OUTPUT = ROOT / "Level_Exclaim_Ex_Yaju_with_Rainbow_Arts.mid"
RAINBOW = ["RED", "ORANGE", "YELLOW", "GREEN", "BLUE", "INDIGO", "VIOLET"]


def absolute_events(mid):
    events = []
    end_tick = 0
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            end_tick = max(end_tick, tick)
            if not msg.is_meta or msg.type not in (
                "end_of_track", "track_name", "instrument_name",
                "set_tempo", "time_signature", "key_signature"
            ):
                events.append((tick, msg.copy(time=0)))
    events.sort(key=lambda item: (
        item[0],
        0 if item[1].type == "note_off" or
        (item[1].type == "note_on" and item[1].velocity == 0) else 1
    ))
    return events, end_tick


def assign_random_tracks(events, rng):
    """Assign each note-on to a rainbow track and keep its note-off with it."""
    active = defaultdict(deque)
    assignments = []
    for _, msg in events:
        if msg.type not in ("note_on", "note_off"):
            assignments.append(None)
            continue
        key = (getattr(msg, "channel", 0), msg.note)
        is_on = msg.type == "note_on" and msg.velocity > 0
        if is_on:
            track_index = rng.randrange(len(RAINBOW))
            active[key].append(track_index)
        else:
            track_index = active[key].popleft() if active[key] else rng.randrange(len(RAINBOW))
        assignments.append(track_index)
    return assignments


def to_track(events, name, end_tick):
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("track_name", name=name, time=0))
    previous = 0
    active = {}
    for tick, msg in events:
        tick = max(0, min(int(round(tick)), end_tick))
        key = (getattr(msg, "channel", 0), getattr(msg, "note", -1))
        if msg.type == "note_on" and msg.velocity > 0:
            active[key] = active.get(key, 0) + 1
        elif msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0):
            if active.get(key, 0) > 0:
                active[key] -= 1
        track.append(msg.copy(time=tick - previous))
        previous = tick
    for (channel, note), count in active.items():
        for _ in range(count):
            track.append(mido.Message("note_off", channel=channel, note=note, velocity=0, time=0))
    track.append(mido.MetaMessage("end_of_track", time=max(0, end_tick - previous)))
    return track


def main():
    missing = [str(p) for p in [MELODY, *ARTS] if not p.exists()]
    if missing:
        raise SystemExit("Missing MIDI files: " + ", ".join(missing))

    melody = mido.MidiFile(MELODY)
    ppq = melody.ticks_per_beat
    _, melody_end = absolute_events(melody)
    final_slam_tick = 0
    for source_track in melody.tracks:
        tick = 0
        for msg in source_track:
            tick += msg.time
            if msg.type in ("note_on", "note_off") and (
                msg.type == "note_off" or msg.velocity > 0
            ):
                final_slam_tick = max(final_slam_tick, tick)
    if melody_end <= 0 or final_slam_tick <= 0:
        raise SystemExit("Could not determine melody duration or final slam.")

    result = mido.MidiFile(type=1, ticks_per_beat=ppq)
    # Copy every original melody track and message unchanged, including velocities.
    for source_track in melody.tracks:
        result.tracks.append(mido.MidiTrack(msg.copy() for msg in source_track))

    # Each art file occupies 16 beats (four 4-beat repeats); the art sequence
    # cycles only through the final slam. The original melody tracks remain
    # untouched, including any tail after the final note. Art note-on velocities are set to 1.
    loop_ticks = 4 * ppq
    section_ticks = 4 * loop_ticks
    cycle_ticks = len(ARTS) * section_ticks
    scheduled = {i: [] for i in range(len(RAINBOW))}
    rng = random.Random(20261211)

    for art_index, path in enumerate(ARTS):
        art = mido.MidiFile(path)
        art_events, art_end = absolute_events(art)
        if art_end <= 0:
            raise SystemExit(f"Empty art MIDI: {path.name}")
        assignments = assign_random_tracks(art_events, rng)

        cycle_start = art_index * section_ticks
        while cycle_start < final_slam_tick:
            for repeat in range(4):
                loop_start = cycle_start + repeat * loop_ticks
                for event_index, (source_tick, msg) in enumerate(art_events):
                    track_index = assignments[event_index]
                    if track_index is None:
                        continue
                    scaled = int(round(source_tick * loop_ticks / art_end))
                    target_tick = loop_start + scaled
                    if target_tick > final_slam_tick:
                        continue
                    if msg.type == "note_on" and msg.velocity > 0:
                        msg = msg.copy(time=0, velocity=1)
                    else:
                        msg = msg.copy(time=0)
                    scheduled[track_index].append((target_tick, msg))
            cycle_start += cycle_ticks

    for track_index, color in enumerate(RAINBOW):
        events = scheduled[track_index]
        events.sort(key=lambda item: (
            item[0],
            0 if item[1].type == "note_off" or
            (item[1].type == "note_on" and item[1].velocity == 0) else 1
        ))
        result.tracks.append(to_track(events, f"{color} - Random Art Notes", final_slam_tick))

    result.save(OUTPUT)

    # Verify the original melody tracks are byte-for-byte equivalent at the
    # MIDI-message level after saving and reloading the combined file.
    check = mido.MidiFile(OUTPUT)
    for index, source_track in enumerate(melody.tracks):
        if [msg.bytes() for msg in check.tracks[index]] != [msg.bytes() for msg in source_track]:
            raise SystemExit(f"Melody track {index} changed during assembly.")
    print(f"Created {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")
    print(f"Melody: {MELODY.name}; original tracks preserved: {len(melody.tracks)}")
    print("Art files: 87, 51, 50, 56, 81")
    print(f"Rainbow art tracks: {len(RAINBOW)}")
    print(f"Total tracks: {len(check.tracks)}")
    print(f"PPQ: {ppq}; melody end: {melody_end} ticks; art cutoff at final slam: {final_slam_tick} ticks")


if __name__ == "__main__":
    main()

# Rebuild trigger for Level Exclaim Ex Yaju with selected art.
