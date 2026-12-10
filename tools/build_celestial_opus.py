from collections import defaultdict, deque
from pathlib import Path
import random
import mido

ROOT = Path(".")  # MIDI build root
MELODY = ROOT / "toilet story 3 thatzachguy remix.mid"
ARTS = [
    ROOT / "midi-art-to-midi (1).mid",
    ROOT / "midi-art-to-midi (2).mid",
    ROOT / "midi-art-to-midi (3).mid",
    ROOT / "midi-art-to-midi (4).mid",
    ROOT / "midi-art-to-midi (5).mid",
    ROOT / "midi-art-to-midi (6).mid",
    ROOT / "midi-art-to-midi (7).mid",
    ROOT / "midi-art-to-midi (8).mid",
    ROOT / "midi-art-to-midi (9).mid",
    ROOT / "midi-art-to-midi (10).mid",
    ROOT / "midi-art-to-midi (11).mid",
    ROOT / "midi-art-to-midi (12).mid",
    ROOT / "midi-art-to-midi (13).mid",
    ROOT / "midi-art-to-midi (14).mid",
    ROOT / "midi-art-to-midi (15).mid",
    ROOT / "midi-art-to-midi (16).mid",
    ROOT / "midi-art-to-midi (17).mid",
    ROOT / "midi-art-to-midi (18).mid",
    ROOT / "midi-art-to-midi (19).mid",
    ROOT / "midi-art-to-midi (20).mid",
    ROOT / "midi-art-to-midi (21).mid",
    ROOT / "midi-art-to-midi (22).mid",
    ROOT / "midi-art-to-midi (23).mid",
    ROOT / "midi-art-to-midi (24).mid",
    ROOT / "midi-art-to-midi (25).mid",
    ROOT / "midi-art-to-midi (26).mid",
    ROOT / "midi-art-to-midi (27).mid",
    ROOT / "midi-art-to-midi (28).mid",
    ROOT / "midi-art-to-midi (29).mid",
    ROOT / "midi-art-to-midi (30).mid",
    ROOT / "midi-art-to-midi (31).mid",
    ROOT / "midi-art-to-midi (32).mid",
    ROOT / "midi-art-to-midi (33).mid",
    ROOT / "midi-art-to-midi (34).mid",
    ROOT / "midi-art-to-midi (35).mid",
    ROOT / "midi-art-to-midi (36).mid",
    ROOT / "midi-art-to-midi (37).mid",
    ROOT / "midi-art-to-midi (48) (1).mid",
]
OUTPUT = ROOT / "Toilet_Story_3_with_Rainbow_Arts.mid"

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
    """Randomly assign each note-on to a rainbow track and keep its note-off with it."""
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
        elif msg.type == "note_off" or (
            msg.type == "note_on" and msg.velocity == 0
        ):
            if active.get(key, 0) > 0:
                active[key] -= 1
        track.append(msg.copy(time=tick - previous))
        previous = tick
    for (channel, note), count in active.items():
        for _ in range(count):
            track.append(mido.Message(
                "note_off", channel=channel, note=note, velocity=0, time=0
            ))
    track.append(mido.MetaMessage(
        "end_of_track", time=max(0, end_tick - previous)
    ))
    return track

def main():
    if not MELODY.exists() or any(not p.exists() for p in ARTS):
        missing = [str(p) for p in [MELODY, *ARTS] if not p.exists()]
        raise SystemExit("Missing MIDI files: " + ", ".join(missing))

    melody = mido.MidiFile(MELODY)
    ppq = melody.ticks_per_beat
    _, melody_end = absolute_events(melody)
    if melody_end <= 0:
        raise SystemExit("Could not determine melody duration.")

    result = mido.MidiFile(type=1, ticks_per_beat=ppq)
    # Copy every original melody track and message unchanged.
    for source_track in melody.tracks:
        result.tracks.append(mido.MidiTrack(msg.copy() for msg in source_track))

    # Each art file occupies 16 beats: four repeats scaled to four beats each.
    # All art sections cycle until the melody ends.
    loop_ticks = 4 * ppq
    section_ticks = 4 * loop_ticks
    cycle_ticks = len(ARTS) * section_ticks
    scheduled = {i: [] for i in range(len(RAINBOW))}
    rng = random.Random(20261210)

    for art_index, path in enumerate(ARTS):
        art = mido.MidiFile(path)
        art_events, art_end = absolute_events(art)
        if art_end <= 0:
            raise SystemExit(f"Empty art MIDI: {path.name}")
        assignments = assign_random_tracks(art_events, rng)

        cycle_start = art_index * section_ticks
        while cycle_start < melody_end:
            for repeat in range(4):
                loop_start = cycle_start + repeat * loop_ticks
                for event_index, (source_tick, msg) in enumerate(art_events):
                    track_index = assignments[event_index]
                    if track_index is None:
                        continue
                    scaled = int(round(source_tick * loop_ticks / art_end))
                    target_tick = loop_start + scaled
                    if target_tick > melody_end:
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
        result.tracks.append(to_track(events, f"{color} - Random Art Notes", melody_end))

    result.save(OUTPUT)
    check = mido.MidiFile(OUTPUT)
    print(f"Created {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")
    print(f"Original melody tracks preserved: {len(melody.tracks)}")
    print(f"Random rainbow art tracks: {len(RAINBOW)}")
    print(f"Total tracks: {len(check.tracks)}")
    print(f"PPQ: {ppq}; melody end: {melody_end} ticks")

if __name__ == "__main__":
    main()

# Trigger a fresh build using the corrected Toilet Story 3 workflow configuration.
