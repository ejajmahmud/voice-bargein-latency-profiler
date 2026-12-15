"""Core full-duplex voice agent barge-in latency, VAD false-trigger, and overlap profiler."""
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Set, Tuple


VALID_SPEAKERS: Tuple[str, ...] = ("user", "agent")
VALID_EVENTS: Tuple[str, ...] = (
    "vad_start",
    "vad_end",
    "tts_start",
    "tts_stop",
    "tts_cancel_ack",
    "transcript_final",
)


class VoiceProfilerError(ValueError):
    """Raised on malformed audio timeline events or invalid profiler thresholds."""


@dataclass(frozen=True)
class AudioEvent:
    """Timestamped voice pipeline event in milliseconds."""

    timestamp_ms: float
    speaker: str
    event_type: str
    turn_id: str = ""
    text: str = ""
    energy_db: float = -25.0

    def __post_init__(self) -> None:
        if self.timestamp_ms < 0.0:
            raise VoiceProfilerError("timestamp_ms cannot be negative.")
        if self.speaker not in VALID_SPEAKERS:
            raise VoiceProfilerError(f"Unsupported speaker '{self.speaker}'.")
        if self.event_type not in VALID_EVENTS:
            raise VoiceProfilerError(f"Unsupported event_type '{self.event_type}'.")


@dataclass(frozen=True)
class BargeInInstance:
    """Single detected user barge-in interruption against active agent TTS."""

    bargein_start_ms: float
    cancel_ms: float
    cancel_latency_ms: float
    overlap_duration_ms: float
    agent_turn_id: str
    user_turn_id: str
    false_trigger: bool


@dataclass(frozen=True)
class VoiceTimelineReport:
    """Aggregated full-duplex voice interruption and VAD telemetry report."""

    total_events: int
    total_vad_segments: int
    false_trigger_count: int
    vad_false_trigger_rate: float
    bargein_count: int
    p50_cancel_ms: float
    p95_cancel_ms: float
    max_cancel_ms: float
    total_overlap_ms: float
    sla_p95_ms: float
    sla_compliant: bool
    bargeins: Tuple[BargeInInstance, ...]

    def to_dict(self) -> Dict[str, object]:
        return {
            "total_events": self.total_events,
            "total_vad_segments": self.total_vad_segments,
            "false_trigger_count": self.false_trigger_count,
            "vad_false_trigger_rate": round(self.vad_false_trigger_rate, 4),
            "bargein_count": self.bargein_count,
            "p50_cancel_ms": round(self.p50_cancel_ms, 2),
            "p95_cancel_ms": round(self.p95_cancel_ms, 2),
            "max_cancel_ms": round(self.max_cancel_ms, 2),
            "total_overlap_ms": round(self.total_overlap_ms, 2),
            "sla_p95_ms": self.sla_p95_ms,
            "sla_compliant": self.sla_compliant,
            "bargeins": [
                {
                    "bargein_start_ms": b.bargein_start_ms,
                    "cancel_ms": b.cancel_ms,
                    "cancel_latency_ms": round(b.cancel_latency_ms, 2),
                    "overlap_duration_ms": round(b.overlap_duration_ms, 2),
                    "agent_turn_id": b.agent_turn_id,
                    "user_turn_id": b.user_turn_id,
                    "false_trigger": b.false_trigger,
                }
                for b in self.bargeins
            ],
        }


def percentile_linear(values: Sequence[float], pct: float) -> float:
    """Compute linear-interpolated percentile (pct in [0, 100])."""
    if not (0.0 <= pct <= 100.0):
        raise VoiceProfilerError("pct must be in [0.0, 100.0].")
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(ordered) - 1)
    frac = rank - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def profile_voice_timeline(
    events: Sequence[AudioEvent],
    sla_p95_ms: float = 250.0,
    min_speech_ms: float = 180.0,
    min_energy_db: float = -42.0,
) -> VoiceTimelineReport:
    """Analyze full-duplex audio events for barge-in cancel latency, false VAD, and overlap."""
    if not events:
        raise VoiceProfilerError("events sequence cannot be empty.")
    if sla_p95_ms <= 0.0 or min_speech_ms <= 0.0:
        raise VoiceProfilerError("sla_p95_ms and min_speech_ms must be > 0.")

    ordered = sorted(events, key=lambda e: e.timestamp_ms)

    # Collect final transcripts by turn_id to distinguish genuine speech from noise bursts.
    transcript_turns: Set[str] = {
        ev.turn_id for ev in ordered if ev.event_type == "transcript_final" and ev.text.strip()
    }
    transcript_times: List[float] = [
        ev.timestamp_ms for ev in ordered if ev.event_type == "transcript_final" and ev.text.strip()
    ]

    # Pair agent TTS active intervals: (start_ms, end_ms, turn_id, canceled_by_ack)
    agent_intervals: List[Tuple[float, float, str]] = []
    active_tts_start: Optional[float] = None
    active_agent_turn = ""
    for ev in ordered:
        if ev.speaker == "agent" and ev.event_type == "tts_start":
            active_tts_start = ev.timestamp_ms
            active_agent_turn = ev.turn_id
        elif ev.speaker == "agent" and ev.event_type in ("tts_cancel_ack", "tts_stop"):
            if active_tts_start is not None:
                agent_intervals.append((active_tts_start, ev.timestamp_ms, active_agent_turn))
                active_tts_start = None
                active_agent_turn = ""
    if active_tts_start is not None:
        agent_intervals.append((active_tts_start, ordered[-1].timestamp_ms, active_agent_turn))

    # Pair user VAD intervals: (start_ms, end_ms, turn_id, energy_db)
    vad_segments: List[Tuple[float, float, str, float]] = []
    active_vad_start: Optional[float] = None
    active_vad_turn = ""
    active_vad_energy = -30.0
    for ev in ordered:
        if ev.speaker == "user" and ev.event_type == "vad_start":
            active_vad_start = ev.timestamp_ms
            active_vad_turn = ev.turn_id
            active_vad_energy = ev.energy_db
        elif ev.speaker == "user" and ev.event_type == "vad_end":
            if active_vad_start is not None:
                vad_segments.append((active_vad_start, ev.timestamp_ms, active_vad_turn, active_vad_energy))
                active_vad_start = None
                active_vad_turn = ""
    if active_vad_start is not None:
        vad_segments.append((active_vad_start, ordered[-1].timestamp_ms, active_vad_turn, active_vad_energy))

    def is_false_trigger(start_ms: float, end_ms: float, turn_id: str, energy_db: float) -> bool:
        dur = end_ms - start_ms
        has_transcript = (turn_id in transcript_turns) or any(
            start_ms <= ts <= end_ms + 300.0 for ts in transcript_times
        )
        if not has_transcript and (dur < min_speech_ms or energy_db < min_energy_db):
            return True
        if not has_transcript and dur < min_speech_ms * 1.5:
            return True
        return False

    false_triggers = 0
    bargeins: List[BargeInInstance] = []
    total_overlap_ms = 0.0

    for u_start, u_end, u_turn, u_energy in vad_segments:
        ft = is_false_trigger(u_start, u_end, u_turn, u_energy)
        if ft:
            false_triggers += 1

        # Find agent TTS intervals overlapping this user speech segment
        for a_start, a_end, a_turn in agent_intervals:
            ov_start = max(u_start, a_start)
            ov_end = min(u_end, a_end)
            if ov_end > ov_start:
                overlap = ov_end - ov_start
                total_overlap_ms += overlap
                # Barge-in if genuine user speech started during ongoing agent TTS
                if not ft and u_start >= a_start and u_start < a_end:
                    cancel_latency = max(0.0, a_end - u_start)
                    bargeins.append(
                        BargeInInstance(
                            bargein_start_ms=u_start,
                            cancel_ms=a_end,
                            cancel_latency_ms=cancel_latency,
                            overlap_duration_ms=overlap,
                            agent_turn_id=a_turn,
                            user_turn_id=u_turn,
                            false_trigger=ft,
                        )
                    )

    latencies = [b.cancel_latency_ms for b in bargeins]
    p50 = percentile_linear(latencies, 50.0)
    p95 = percentile_linear(latencies, 95.0)
    max_lat = max(latencies) if latencies else 0.0
    ft_rate = (false_triggers / len(vad_segments)) if vad_segments else 0.0

    return VoiceTimelineReport(
        total_events=len(ordered),
        total_vad_segments=len(vad_segments),
        false_trigger_count=false_triggers,
        vad_false_trigger_rate=ft_rate,
        bargein_count=len(bargeins),
        p50_cancel_ms=p50,
        p95_cancel_ms=p95,
        max_cancel_ms=max_lat,
        total_overlap_ms=total_overlap_ms,
        sla_p95_ms=sla_p95_ms,
        sla_compliant=(p95 <= sla_p95_ms),
        bargeins=tuple(bargeins),
    )
