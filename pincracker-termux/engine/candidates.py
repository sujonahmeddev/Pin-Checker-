"""Deterministic, duplicate-free candidate generation for all three phases.

Enumeration proof for Phase B
-----------------------------
``candidate_at(i, n) = f"{i:0{n}d}"`` maps every integer ``i`` in
``[0, 10**n)`` to a unique zero-padded ``n``-digit string (leading zeros
included). The map is injective because integer-to-decimal representation is
unique for fixed width, and surjective onto all ``10**n`` strings because every
``n``-digit string parses to exactly one integer in that range. Iterating
``range(start, 10**n)`` therefore visits every combination exactly once with
O(1) random access for resume, and zero memory growth.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator

from config import (
    ALLOWED_LENGTHS,
    DEFAULT_DICTIONARY,
    DEFAULT_PHASE_C_LIMIT,
    PHASE_BRUTEFORCE,
    PHASE_DICTIONARY,
    PHASE_WEIGHTED,
)


@dataclass(frozen=True)
class CandidatePlan:
    """Immutable, ordered candidate sets derived from length and hints."""

    length: int
    weighted: tuple[str, ...]
    dictionary: tuple[str, ...]
    bruteforce_total: int

    @property
    def total(self) -> int:
        """Total number of candidates across all phases."""
        return len(self.weighted) + len(self.dictionary) + self.bruteforce_total

    @property
    def fingerprint(self) -> str:
        """Short hash of generation inputs; guards resume consistency."""
        payload = f"{self.length}|{','.join(self.weighted)}|{','.join(self.dictionary)}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

    def phase_list(self, phase: str) -> tuple[str, ...] | range:
        """Return the ordered candidate container for ``phase``."""
        if phase == PHASE_WEIGHTED:
            return self.weighted
        if phase == PHASE_DICTIONARY:
            return self.dictionary
        if phase == PHASE_BRUTEFORCE:
            return range(self.bruteforce_total)
        raise ValueError(f"Unknown phase: {phase}")

    def candidate_at(self, phase: str, index: int) -> str:
        """Return the candidate at ``index`` within ``phase`` in O(1)."""
        if phase == PHASE_BRUTEFORCE:
            return candidate_at(index, self.length)
        items = self.phase_list(phase)
        if not isinstance(items, tuple) or index >= len(items):
            raise IndexError(f"{phase}[{index}] out of range")
        return items[index]


def candidate_at(index: int, length: int) -> str:
    """Map brute-force index ``index`` to its zero-padded ``length``-digit PIN."""
    if length not in ALLOWED_LENGTHS:
        raise ValueError(f"Unsupported PIN length: {length}")
    if not 0 <= index < 10 ** length:
        raise IndexError(f"Index {index} out of range for {length} digits")
    return f"{index:0{length}d}"


def iter_bruteforce(length: int, start_index: int = 0) -> Iterator[str]:
    """Lazily yield every ``length``-digit PIN from ``start_index`` onward."""
    total = 10 ** length
    for index in range(start_index, total):
        yield candidate_at(index, length)


def load_dictionary(
    path: Path | str = DEFAULT_DICTIONARY, length: int = 4
) -> list[str]:
    """Load, filter, and deduplicate Phase A PINs for ``length``.

    Accepts the v2 category-keyed JSON format as well as a flat list or a
    length-keyed list of strings. Order is preserved for deterministic resume.
    """
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    raw: list[str] = []
    if isinstance(data, dict) and isinstance(data.get(str(length)), dict):
        for pins in data[str(length)].values():
            if isinstance(pins, list):
                raw.extend(str(p) for p in pins)
    elif isinstance(data, dict) and isinstance(data.get(str(length)), list):
        raw.extend(str(p) for p in data[str(length)])
    elif isinstance(data, list):
        raw.extend(str(p) for p in data)
    else:
        raise ValueError(f"Unsupported dictionary format in {path} for length {length}")

    seen: set[str] = set()
    result: list[str] = []
    for pin in raw:
        pin = pin.strip()
        if len(pin) == length and pin.isdigit() and pin not in seen:
            seen.add(pin)
            result.append(pin)
    return result


def _numeric_hints(hints: Iterable[str]) -> list[str]:
    """Normalize free-form hints into digit strings (e.g. '1990-05-19' -> tokens)."""
    tokens: list[str] = []
    for hint in hints:
        for piece in hint.replace("/", "-").replace(".", "-").split("-"):
            piece = piece.strip()
            if piece.isdigit():
                tokens.append(piece.lstrip("0") or "0")
    return list(dict.fromkeys(tokens))


def _year_hints(tokens: list[str]) -> list[str]:
    """Return plausible 4-digit birth years from the hint tokens."""
    years: list[str] = []
    for token in tokens:
        if len(token) == 4 and 1900 <= int(token) <= 2099:
            years.append(token)
    return list(dict.fromkeys(years))


def build_weighted_candidates(
    length: int,
    hints: Iterable[str] = (),
    limit: int = DEFAULT_PHASE_C_LIMIT,
    exclude: Iterable[str] = (),
) -> list[str]:
    """Generate a probability-ranked, deduplicated Phase C candidate list.

    Uses only deterministic transforms of the owner's hints (years, lucky
    digits, important dates) so resume Index positions stay stable.

    Args:
        length: Selected PIN length.
        hints: Free-form strings such as ``1998``, ``7``, ``1990-05-19``.
        limit: Maximum number of weighted candidates to return.
        exclude: PINs already covered by Phase A (skipped here).

    Returns:
        Highest-scored candidates first, with no duplicates.
    """
    if length not in ALLOWED_LENGTHS:
        raise ValueError(f"Unsupported PIN length: {length}")
    excluded = set(exclude)
    tokens = _numeric_hints(hints)
    years = _year_hints(tokens)
    scored: Counter[str] = Counter()

    def add(pin: str, weight: int) -> None:
        if len(pin) == length and pin.isdigit() and pin not in excluded:
            scored[pin] += weight

    for token in tokens:
        # Lucky number repeated to fill the length ("7" -> 7777 / 777777 / ...).
        repeat = (token[-1] * length)
        add(repeat, 30)
        # Exact hint padded with a leading zero, plus common padding suffixes.
        padded = token.zfill(length)
        if len(token) <= length:
            add(padded, 25)
            for prefix in ("0", "1", "2", "9"):
                add((prefix * (length - len(token))) + token, 10)
                add(token + (prefix * (length - len(token))), 10)
        # Sliding window / substring placements for longer hints.
        for start in range(max(1, length - len(token) + 1)):
            if len(token) <= length:
                add(("0" * start) + token + ("0" * (length - len(token) - start)), 8)

    # Year-anchored patterns: YYYY + MMDD, MMDD + YYYY, YYYY repeated, etc.
    for year in years:
        if length == 4:
            add(year, 60)
            add(year[::-1], 12)
            for month in range(1, 13):
                mm = f"{month:02d}"
                add(mm + year[2:], 6)
                add(year[2:] + mm, 6)
        elif length == 6:
            for suffix in ("00", "01", "12", "25", "31", "10", "99"):
                add(year + suffix, 35)
                add(suffix + year, 20)
            for month in range(1, 13):
                mm = f"{month:02d}"
                add(year[2:] + mm + "00", 8)
                add("00" + year[2:] + mm, 8)
        elif length == 8:
            add(year * 2, 45)
            for month in range(1, 13):
                for day in (1, 5, 10, 15, 20, 25, 28, 31):
                    mmdd = f"{month:02d}{day:02d}"
                    ddmm = f"{day:02d}{month:02d}"
                    add(year + mmdd, 18)
                    add(year + ddmm, 14)
                    add(mmdd + year, 12)
                    add(ddmm + year, 10)

    # Date-only patterns when no explicit year was supplied.
    if not years:
        for month in range(1, 13):
            mm = f"{month:02d}"
            for day in (1, 2, 5, 10, 12, 15, 20, 24, 25, 28, 31):
                dd = f"{day:02d}"
                add(mm + dd, 16)
                add(dd + mm, 14)
                if length == 6:
                    add("00" + mm + dd, 9)
                    add(mm + dd + "00", 9)
                if length == 8:
                    add(mm + dd + mm + dd, 7)
                    add(mm + dd + "00" + "00", 6)

    # Stable descending score, then lexical order for reproducibility.
    ordered = sorted(scored, key=lambda pin: (-scored[pin], pin))
    return ordered[:max(0, limit)]


def build_plan(
    length: int,
    dictionary_path: Path | str = DEFAULT_DICTIONARY,
    hints: Iterable[str] = (),
    phase_c_limit: int = DEFAULT_PHASE_C_LIMIT,
) -> CandidatePlan:
    """Assemble the full deterministic plan: weighted -> dictionary -> brute."""
    if length not in ALLOWED_LENGTHS:
        raise ValueError(f"PIN length must be one of {ALLOWED_LENGTHS}")
    dictionary = tuple(load_dictionary(dictionary_path, length))
    weighted = tuple(
        build_weighted_candidates(
            length, hints=hints, limit=phase_c_limit, exclude=dictionary
        )
    ) if hints else ()
    return CandidatePlan(
        length=length,
        weighted=weighted,
        dictionary=dictionary,
        bruteforce_total=10 ** length,
    )
