"""CLI entrypoint for voice-bargein-latency-profiler."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import AudioEvent, VoiceProfilerError, profile_voice_timeline


def _demo_events() -> List[AudioEvent]:
    return [
        AudioEvent(0.0, "agent", "tts_start", turn_id="a1"),
        AudioEvent(600.0, "user", "vad_start", turn_id="u_noise", energy_db=-46.0),
        AudioEvent(690.0, "user", "vad_end", turn_id="u_noise", energy_db=-46.0),
        AudioEvent(1200.0, "user", "vad_start", turn_id="u1", energy_db=-22.0),
        AudioEvent(1340.0, "agent", "tts_cancel_ack", turn_id="a1"),
        AudioEvent(1750.0, "user", "vad_end", turn_id="u1"),
        AudioEvent(1780.0, "user", "transcript_final", turn_id="u1", text="Actually cancel that"),
        AudioEvent(2100.0, "agent", "tts_start", turn_id="a2"),
        AudioEvent(3100.0, "user", "vad_start", turn_id="u2", energy_db=-21.0),
        AudioEvent(3290.0, "agent", "tts_cancel_ack", turn_id="a2"),
        AudioEvent(3620.0, "user", "vad_end", turn_id="u2"),
        AudioEvent(3650.0, "user", "transcript_final", turn_id="u2", text="Book Tuesday instead"),
    ]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="voice-bargein-latency-profiler",
        description="Profile full-duplex voice barge-in latency, overlap, and VAD false triggers.",
    )
    parser.add_argument("--events-file", default=None, help="JSON file containing audio timeline events")
    parser.add_argument("--sla-p95-ms", type=float, default=250.0, help="Target p95 cancel latency SLA in ms")
    parser.add_argument("--demo", action="store_true", help="Run built-in full-duplex timeline demo")
    args = parser.parse_args(argv)

    try:
        if args.events_file:
            raw = json.loads(Path(args.events_file).read_text(encoding="utf-8"))
            events = [
                AudioEvent(
                    timestamp_ms=float(item["timestamp_ms"]),
                    speaker=item["speaker"],
                    event_type=item["event_type"],
                    turn_id=item.get("turn_id", ""),
                    text=item.get("text", ""),
                    energy_db=float(item.get("energy_db", -25.0)),
                )
                for item in raw
            ]
        else:
            events = _demo_events()

        report = profile_voice_timeline(events, sla_p95_ms=args.sla_p95_ms)
        print(json.dumps({"status": "ok", "report": report.to_dict()}, indent=2))
        return 0
    except (VoiceProfilerError, OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "message": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
