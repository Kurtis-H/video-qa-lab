"""Write the source WebVTT captions: one cue per beep, so captions can be checked against the beeps."""

import sys

DURATION = int(sys.argv[1]) if len(sys.argv) > 1 else 40
EVERY = 2  # a flash and a beep every 2 seconds


def stamp(seconds: float) -> str:
    whole = int(seconds)
    return f"00:{whole // 60:02d}:{whole % 60:02d}.{round((seconds - whole) * 1000):03d}"


print("WEBVTT\n")
for n, start in enumerate(range(0, DURATION, EVERY), 1):
    print(f"{n}\n{stamp(start + 0.1)} --> {stamp(start + 1.5)}\nBeep {n}\n")
