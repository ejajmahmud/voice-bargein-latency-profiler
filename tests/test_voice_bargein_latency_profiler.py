"""Unit tests for voice_bargein_latency_profiler."""
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

from voice_bargein_latency_profiler import (
    AudioEvent,
    VoiceProfilerError,
    percentile_linear,
    profile_voice_timeline,
)
from voice_bargein_latency_profiler.cli import main


class TestVoiceBargeInLatencyProfiler(unittest.TestCase):
    def test_bargein_latency_false_trigger_and_overlap(self) -> None:
        events = [
            AudioEvent(0.0, "agent", "tts_start", turn_id="a1"),
            AudioEvent(400.0, "user", "vad_start", turn_id="noise", energy_db=-45.0),
            AudioEvent(480.0, "user", "vad_end", turn_id="noise", energy_db=-45.0),
            AudioEvent(1000.0, "user", "vad_start", turn_id="u1", energy_db=-20.0),
            AudioEvent(1150.0, "agent", "tts_cancel_ack", turn_id="a1"),
            AudioEvent(1450.0, "user", "vad_end", turn_id="u1"),
            AudioEvent(1480.0, "user", "transcript_final", turn_id="u1", text="Stop"),
        ]
        rep = profile_voice_timeline(events, sla_p95_ms=250.0)
        self.assertEqual(rep.total_vad_segments, 2)
        self.assertEqual(rep.false_trigger_count, 1)
        self.assertAlmostEqual(rep.vad_false_trigger_rate, 0.5)
        self.assertEqual(rep.bargein_count, 1)
        self.assertAlmostEqual(rep.p50_cancel_ms, 150.0)
        self.assertTrue(rep.sla_compliant)

    def test_percentile_and_errors(self) -> None:
        self.assertAlmostEqual(percentile_linear([100.0, 200.0, 300.0], 50.0), 200.0)
        with self.assertRaises(VoiceProfilerError):
            AudioEvent(-1.0, "user", "vad_start")
        with self.assertRaises(VoiceProfilerError):
            AudioEvent(0.0, "bot", "vad_start")
        with self.assertRaises(VoiceProfilerError):
            profile_voice_timeline([])

    def test_cli_demo_and_error(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["report"]["bargein_count"], 2)

        err = io.StringIO()
        with redirect_stderr(err):
            bad_rc = main(["--demo", "--sla-p95-ms", "0"])
        self.assertEqual(bad_rc, 1)


if __name__ == "__main__":
    unittest.main()
