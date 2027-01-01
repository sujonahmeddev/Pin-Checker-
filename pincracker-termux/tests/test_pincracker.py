"""Unit tests for the PinCracker-Termux dictionary, engine, and ADB helpers.

Run with: python -m unittest discover -s tests -v
No Android device or ADB binary is needed.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from core import config
from core.adb import ADBClient, UnlockResult, WindowState
from core.engine import (
    ResumeState,
    SearchEngine,
    brute_force_candidates,
    load_dictionary_pins,
)

DICT_PATH = config.DEFAULT_DICTIONARY_PATH


class FakeADB(ADBClient):
    """Deterministic ADB double that records every PIN it is asked to type."""

    def __init__(self, success_pin: Optional[str] = None) -> None:
        super().__init__(dry_run=False)
        self.success_pin = success_pin
        self.tried: list[str] = []

    def attempt_pin(self, pin: str, **kwargs: object) -> UnlockResult:
        self.tried.append(pin)
        unlocked = pin == self.success_pin
        return UnlockResult(
            unlocked=unlocked,
            focus="com.android.launcher3/.Launcher" if unlocked else "Keyguard",
            reason="test simulation",
        )


class DictionaryTests(unittest.TestCase):
    def test_contains_all_required_seed_pins(self) -> None:
        required = {
            4: [
                "1234", "0000", "1111", "2222", "3333", "4444", "5555", "6666",
                "7777", "8888", "9999", "1212", "1112", "4321", "1004", "2580",
                "8520", "1998", "2000", "2024", "1231", "0101", "1010", "2323",
            ],
            6: [
                "123456", "000000", "654321", "111111", "696969", "121212",
                "258080", "111222", "222333", "101010", "202020", "191919",
            ],
            8: [
                "12345678", "00000000", "87654321", "11111111", "123456789",
                "123123123", "11122233", "12341234", "20242024", "19981998",
            ],
        }
        for length, pins in required.items():
            loaded = set(load_dictionary_pins(DICT_PATH, length))
            for pin in pins:
                with self.subTest(length=length, pin=pin):
                    if len(pin) == length:
                        self.assertIn(pin, loaded)

    def test_filters_wrong_length_and_duplicates(self) -> None:
        pins = load_dictionary_pins(DICT_PATH, 8)
        self.assertTrue(all(len(p) == 8 and p.isdigit() for p in pins))
        self.assertEqual(len(pins), len(set(pins)))
        self.assertNotIn("123456789", pins)

    def test_flat_list_dictionary_supported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.json"
            path.write_text(json.dumps(["12", "1234", "12", "abcd", "0000"]))
            self.assertEqual(load_dictionary_pins(path, 4), ["1234", "0000"])


class BruteForceTests(unittest.TestCase):
    def test_starts_at_requested_index(self) -> None:
        values = list(brute_force_candidates(4, start_index=9997))
        self.assertEqual(values, ["9997", "9998", "9999"])

    def test_zero_padding_and_total_count(self) -> None:
        values = list(brute_force_candidates(4, start_index=9998))
        self.assertEqual(values, ["9998", "9999"])
        self.assertEqual(len(list(brute_force_candidates(4))), 10000)


class ResumeStateTests(unittest.TestCase):
    def test_save_and_load_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            state = ResumeState(pin_length=6, bruteforce_index=42, total_attempts=54)
            state.save(path)
            loaded = ResumeState.load(path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.pin_length, 6)
            self.assertEqual(loaded.bruteforce_index, 42)
            self.assertEqual(loaded.total_attempts, 54)


class EngineTests(unittest.TestCase):
    def _run(
        self,
        tmp: Path,
        adb: FakeADB,
        *,
        dictionary: Optional[dict[str, list[str]]] = None,
        resume: bool = False,
        max_attempts: Optional[int] = None,
    ) -> object:
        dict_path = tmp / "dict.json"
        dict_path.write_text(
            json.dumps(dictionary or {"4": ["1234", "0000", "1111"]})
        )
        engine = SearchEngine(
            adb=adb,
            pin_length=4,
            delay=0.0,
            dictionary_path=dict_path,
            log_path=tmp / "run.log",
            state_path=tmp / "run.state.json",
            resume=resume,
            max_attempts=max_attempts,
        )
        return engine.run()

    def test_resume_across_dictionary_and_bruteforce_phases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            first_adb = FakeADB()
            first = self._run(folder, first_adb, max_attempts=4)
            self.assertFalse(first.found)  # type: ignore[attr-defined]
            self.assertEqual(first_adb.tried, ["1234", "0000", "1111", "0000"])  # type: ignore[attr-defined]

            state = ResumeState.load(folder / "run.state.json")
            assert state is not None
            self.assertEqual(state.phase, config.PHASE_BRUTEFORCE)
            self.assertEqual(state.dictionary_index, 3)
            self.assertEqual(state.bruteforce_index, 1)

            second_adb = FakeADB(success_pin="0003")
            second = self._run(folder, second_adb, resume=True)
            self.assertTrue(second.found)  # type: ignore[attr-defined]
            self.assertEqual(second.pin, "0003")  # type: ignore[attr-defined]
            self.assertEqual(second_adb.tried[0], "0001")  # type: ignore[attr-defined]
            self.assertEqual(second_adb.tried[-1], "0003")  # type: ignore[attr-defined]

            done = ResumeState.load(folder / "run.state.json")
            assert done is not None
            self.assertEqual(done.phase, config.PHASE_DONE)
            self.assertEqual(done.success_pin, "0003")

    def test_log_contains_timestamped_results(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self._run(folder, FakeADB(success_pin="0000"))
            lines = (folder / "run.log").read_text(encoding="utf-8").splitlines()
            self.assertIn("SUCCESS", lines[-1])
            self.assertIn("0000", lines[-1])


class ADBHeuristicTests(unittest.TestCase):
    def test_focus_based_unlock_detection(self) -> None:
        locked = WindowState(current_focus="NotificationShade", keyguard_showing=None)
        unlocked = WindowState(
            current_focus="com.android.launcher3/.Launcher",
            resumed_activity="com.android.launcher3/.Launcher",
            keyguard_showing=None,
        )
        self.assertTrue(ADBClient.is_locked(locked)[0])
        self.assertFalse(ADBClient.is_locked(unlocked)[0])

    def test_keyguard_flag_overrides_focus(self) -> None:
        state = WindowState(current_focus="null", keyguard_showing=False)
        self.assertFalse(ADBClient.is_locked(state)[0])

    def test_command_builder_includes_serial(self) -> None:
        client = ADBClient(serial="ABC123", dry_run=True)
        self.assertEqual(
            client._build_command(["shell", "echo ok"]),
            ["adb", "-s", "ABC123", "shell", "echo ok"],
        )


class ADBAttemptSequenceTests(unittest.TestCase):
    def test_attempt_pin_sends_expected_keyevents(self) -> None:
        """Verify wake -> swipe -> clear -> type -> submit -> focus sequence."""
        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            shell = " ".join(cmd[cmd.index("shell") + 1:]) if "shell" in cmd else ""
            if "dumpsys power" in shell:
                stdout = "mWakefulness=Awake\n"
            elif "wm size" in shell:
                stdout = "Physical size: 1080x2400\n"
            elif "dumpsys window policy" in shell:
                stdout = "isStatusBarKeyguard=false\n"
            elif "dumpsys window" in shell:
                stdout = "mCurrentFocus=Window{abc u0 com.android.launcher3/.Launcher}\n"
            else:
                stdout = ""
            return subprocess.CompletedProcess(cmd, 0, stdout, "")

        client = ADBClient(serial="EMU123", dry_run=False)
        with patch("core.adb.subprocess.run", side_effect=fake_run):
            result = client.attempt_pin("2580", settle_delay=0.0)

        self.assertTrue(result.unlocked)
        shell_calls = [" ".join(c[c.index("shell") + 1:]) for c in calls]
        self.assertTrue(any("input swipe" in c for c in shell_calls))
        self.assertTrue(any("input text 2580" in c for c in shell_calls))
        self.assertTrue(any("input keyevent 66" in c for c in shell_calls))
        self.assertTrue(any(c.startswith("input keyevent 67 ") for c in shell_calls))
        self.assertTrue(all(c[:3] == ["adb", "-s", "EMU123"] for c in calls))


if __name__ == "__main__":
    unittest.main()
