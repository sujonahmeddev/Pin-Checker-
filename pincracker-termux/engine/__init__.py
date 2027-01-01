"""Search strategy, checkpoint persistence, and runtime mode detection."""

from engine.candidates import (
    CandidatePlan,
    build_plan,
    build_weighted_candidates,
    candidate_at,
    iter_bruteforce,
    load_dictionary,
)
from engine.detector import DetectionReport, build_transports, detect_modes
from engine.search import (
    PHASE_ORDER,
    SearchEngine,
    SearchEvent,
    SearchInterrupted,
    SearchResult,
    adaptive_delay,
    lockout_penalty,
)
from engine.state import SearchState, StructuredLogger, utc_now

__all__ = [
    "PHASE_ORDER",
    "CandidatePlan",
    "DetectionReport",
    "SearchEngine",
    "SearchEvent",
    "SearchInterrupted",
    "SearchResult",
    "SearchState",
    "StructuredLogger",
    "adaptive_delay",
    "build_plan",
    "build_transports",
    "build_weighted_candidates",
    "candidate_at",
    "detect_modes",
    "iter_bruteforce",
    "load_dictionary",
    "lockout_penalty",
    "utc_now",
]
