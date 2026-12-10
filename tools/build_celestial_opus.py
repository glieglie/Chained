from pathlib import Path
import mido

ROOT = Path(".")
MELODY = ROOT / "Celestial Opus by ace.mid"
ARTS = [
    ROOT / "Screenshot-2026-11-29-215347-to-midi.mid",
    ROOT / "Screenshot-2026-11-30-164914-to-midi.mid",
    ROOT / "Screenshot-2026-11-30-165221-to-midi.mid",
    ROOT / "Screenshot-2026-11-30-170802-to-midi.mid",
    ROOT / "screenshot-to-midi.mid",
]
OUTPUT = ROOT / "Celestial_Opus_with_5_Arts.mid"

# Seven note-letter tracks. Accidentals are grouped with the preceding letter:
# C/C#, D/D#, E, F/F#, G/G#, A/A#, B.
PITCH_CLASS_TO_LETTER = {
    0: "C", 1: "C",
    2: "D", 3: "D",
    4: "E",
    5: "F", 6: "F",
    7: "G", 8: "G",
    9: "A", 10: "A",
    11: "B",
}
NOTE_LETTERS = ["C", "D", "E", "F", "G", "A", "B"]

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

def to_track(events, name, end_tick):
    track = mido.MidiTrack()
    track.append(mido.MetaMessage("track_name", name=name, time=0))
    previous = 0
    active = {}
    for tick, msg in events:
        tick = max(0, min(int(round(tick)), end_tick))
        if not msg.is_meta:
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

    # Each art file occupies a 16-beat section: four repeats of its complete
    # source, each scaled to four beats. The five sections cycle until melody end.
    loop_ticks = 4 * ppq
    section_ticks = 4 * loop_ticks
    cycle_ticks = len(ARTS) * section_ticks
    scheduled_by_letter = {letter: [] for letter in NOTE_LETTERS}

    for art_index, path in enumerate(ARTS):
        art = mido.MidiFile(path)
        art_events, art_end = absolute_events(art)
        if art_end <= 0:
            raise SystemExit(f"Empty art MIDI: {path.name}")

        section_start = art_index * section_ticks
        cycle_start = section_start
        while cycle_start < melody_end:
            for repeat in range(4):
                loop_start = cycle_start + repeat * loop_ticks
                for source_tick, msg in art_events:
                    # Only note events belong in the seven note-letter tracks.
                    if msg.type not in ("note_on", "note_off"):
                        continue
                    letter = PITCH_CLASS_TO_LETTER[msg.note % 12]
                    scaled = int(round(source_tick * loop_ticks / art_end))
                    target_tick = loop_start + scaled
                    if target_tick > melody_end:
                        continue
                    if msg.type == "note_on" and msg.velocity > 0:
                        msg = msg.copy(time=0, velocity=1)
                    else:
                        msg = msg.copy(time=0)
                    scheduled_by_letter[letter].append((target_tick, msg))
            cycle_start += cycle_ticks

    for letter in NOTE_LETTERS:
        events = scheduled_by_letter[letter]
        events.sort(key=lambda item: (
            item[0],
            0 if item[1].type == "note_off" or
            (item[1].type == "note_on" and item[1].velocity == 0) else 1
        ))
        result.tracks.append(to_track(events, f"{letter} - Art Notes", melody_end))

    result.save(OUTPUT)
    check = mido.MidiFile(OUTPUT)
    print(f"Created {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")
    print(f"Original melody tracks preserved: {len(melody.tracks)}")
    print("Art note tracks: 7 (C, D, E, F, G, A, B)")
    print(f"Total tracks: {len(check.tracks)}")
    print(f"PPQ: {ppq}; melody end: {melody_end} ticks")

if __name__ == "__main__":
    main()
