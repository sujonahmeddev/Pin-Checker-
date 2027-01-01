"""pytest tests for deterministic PIN generation and Phase C weighting."""

from __future__ import annotations

import json

import pytest

from engine.candidates import (
    build_plan,
    build_weighted_candidates,
    candidate_at,
    iter_bruteforce,
    load_dictionary,
)

DICT = "data/common_pins.json"


@pytest.mark.parametrize("length", [4, 6, 8])
def test_bruteforce_enumeration_is_bijective(length: int) -> None:
    """Index i <-> zero-padded i is a bijection; check 4-digit exhaustively."""
    total = 10 ** length
    assert candidate_at(0, length) == "0" * length
    assert candidate_at(total - 1, length) == "9" * length
    # Algebraic check of injectivity for any i != j via int parsing.
    indices = sorted(set(range(0, total, max(1, total // 500))) | {0, total - 1})
    seen = set()
    for i in indices:
        pin = candidate_at(i, length)
        assert len(pin) == length and pin.isdigit()
        assert int(pin) == i  # unique inverse proves injectivity
        assert pin not in seen
        seen.add(pin)
    # Count equals 10**length by construction of range().
    sample = list(iter_bruteforce(length, total - 3))
    assert sample == [candidate_at(total - 3, length),
                      candidate_at(total - 2, length),
                      candidate_at(total - 1, length)]


def test_exhaustive_4_digit_has_exactly_10000_unique_pins() -> None:
    pins = list(iter_bruteforce(4))
    assert len(pins) == 10000
    assert len(set(pins)) == 10000
    assert pins[0] == "0000" and pins[9999] == "9999"


def test_out_of_range_index_raises() -> None:
    with pytest.raises(IndexError):
        candidate_at(10000, 4)
    with pytest.raises(ValueError):
        candidate_at(0, 5)


@pytest.mark.parametrize("length,required", [
    (4, ["1234", "0000", "1111", "2222", "3333", "4444", "5555", "6666",
         "7777", "8888", "9999", "1212", "1112", "4321", "1004", "2580",
         "8520", "1998", "2000", "2024", "1231", "0101", "1010", "2323",
         "1987", "1990", "1995", "1999"]),
    (6, ["123456", "000000", "654321", "111111", "696969", "121212",
         "258080", "111222", "222333", "101010", "202020", "191919",
         "123123", "456456", "112358", "161718", "232323"]),
    (8, ["12345678", "00000000", "87654321", "11111111", "12341234",
         "11122233", "20202020", "19981998", "12121212", "12344321",
         "11223344", "19051905", "25802580"]),
])
def test_dictionary_seeds_present_deduped_and_length_filtered(
    length: int, required: list[str]
) -> None:
    pins = load_dictionary(DICT, length)
    assert len(pins) == len(set(pins))
    assert all(len(p) == length and p.isdigit() for p in pins)
    assert set(required).issubset(set(pins))


def test_reference_only_9_digit_sequences_exist_and_are_ignored() -> None:
    data = json.loads(open(DICT, encoding="utf-8").read())
    assert "123456789" in data["reference_only"]
    assert "123456789" not in load_dictionary(DICT, 8)


def test_weighted_hints_dedupe_exclude_and_limit() -> None:
    weighted = build_weighted_candidates(
        8, hints=["1998-05-19", "7"], limit=200, exclude=["19981998"]
    )
    assert len(weighted) <= 200
    assert len(weighted) == len(set(weighted))
    assert all(len(p) == 8 and p.isdigit() for p in weighted)
    assert "19981998" not in weighted
    assert "77777777" in weighted  # lucky digit repeated


def test_plan_deterministic_and_fingerprint_stable() -> None:
    a = build_plan(4, DICT, hints=["1998", "25"])
    b = build_plan(4, DICT, hints=["1998", "25"])
    assert a == b
    assert a.fingerprint == b.fingerprint
    assert not set(a.weighted) & set(a.dictionary)
    assert a.total == len(a.weighted) + len(a.dictionary) + 10000
    assert a.candidate_at("bruteforce", 0) == "0000"
