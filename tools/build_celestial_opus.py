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

def absolute_events(mid):
    events = []
    end_tick = 0
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            end_tick = max(end_tick, tick)
            if not msg.is_meta or msg.type not in ("end_of_track", "track_name", "instrument_name", "set_tempo", "time_signature", "key_signature"):
                events.append((tick, msg.copy(time=0)))
    events.sort(key=lambda item: (item[0], 0 if item[1].type == "note_off" or (item[1].type == "note_on" and item[1].velocity == 0) else 1))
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
    if not MELODY.exists() or any(not p.exists() for p in ARTS):
        missing = [str(p) for p in [MELODY, *ARTS] if not p.exists()]
        raise SystemExit("Missing MIDI files: " + ", ".join(missing))

    melody = mido.MidiFile(MELODY)
    ppq = melody.ticks_per_beat
    melody_events, melody_end = absolute_events(melody)
    if melody_end <= 0:
        raise SystemExit("Could not determine melody duration.")

    result = mido.MidiFile(type=1, ticks_per_beat=ppq)
    for source_track in melody.tracks:
        result.tracks.append(mido.MidiTrack(msg.copy() for msg in source_track))

    # Each art gets 16 beats total: four repeats of its complete source MIDI,
    # each repeat scaled to four beats. Five art sections cycle until the melody ends.
    loop_ticks = 4 * ppq
    section_ticks = 4 * loop_ticks
    cycle_ticks = 5 * section_ticks
    palette = ["RED", "ORANGE", "YELLOW", "GREEN", "BLUE"]

    for art_index, path in enumerate(ARTS):
        art = mido.MidiFile(path)
        art_events, art_end = absolute_events(art)
        if art_end <= 0:
            raise SystemExit(f"Empty art MIDI: {path.name}")
        scheduled = []
        section_start = art_index * section_ticks
        cycle_start = section_start
        while cycle_start < melody_end:
            for repeat in range(4):
                loop_start = cycle_start + repeat * loop_ticks
                for source_tick, msg in art_events:
                    scaled = int(round(source_tick * loop_ticks / art_end))
                    target_tick = loop_start + scaled
                    if target_tick <= melody_end:
                        if msg.type == "note_on" and msg.velocity > 0:
                            msg = msg.copy(time=0, velocity=1)
                        else:
                            msg = msg.copy(time=0)
                        scheduled.append((target_tick, msg))
            cycle_start += cycle_ticks
        scheduled.sort(key=lambda item: (item[0], 0 if item[1].type == "note_off" or (item[1].type == "note_on" and item[1].velocity == 0) else 1))
        result.tracks.append(to_track(scheduled, f"{palette[art_index]} - Art {art_index + 1}", melody_end))

    result.save(OUTPUT)
    check = mido.MidiFile(OUTPUT)
    print(f"Created {OUTPUT} ({OUTPUT.stat().st_size:,} bytes)")
    print(f"Melody tracks preserved: {len(melody.tracks)}")
    print(f"Art tracks: {len(ARTS)}; total tracks: {len(check.tracks)}")
    print(f"PPQ: {ppq}; melody end: {melody_end} ticks")

if __name__ == "__main__":
    main()

# Workflow trigger: run the MIDI assembly in GitHub Actions.
