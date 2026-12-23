import unittest
from unittest.mock import patch

from benchmarks import benchmark_radio as radio


class RadioReplayTests(unittest.TestCase):
    def test_cutover_and_clean_rebuild(self):
        report = radio.replay()
        self.assertEqual(report, radio.replay())
        self.assertTrue(report["passed"])
        self.assertTrue(report["clean_parity"])
        for phase, count, subscriber in (
            ("before", 4, "python:archive/tape.py.record"),
            ("after", 2, "python:metrics/count.py.tally"),
            ("fresh", 4, "python:metrics/count.py.tally"),
        ):
            result = report[phase]
            self.assertEqual(result["reindexed"], count)
            self.assertEqual(result["scored_callers"], 3)
            self.assertEqual(set(result["unsupported"]), {radio.RELAY})
            self.assertEqual(result["unsupported"][radio.RELAY]["observed"], [])
            self.assertCountEqual(result["recovered"], [
                (radio.LIVE, subscriber),
                (radio.LIVE, "python:display/sign.py.announce"),
                (radio.TEST, "python:archive/tape.py.preview"),
            ])

    def test_misrouted_display_fails_even_with_clean_parity(self):
        wrong = radio.CUTOVER["display/sign.py"].replace("radio.live.v2", "radio.offline")
        with patch.dict(radio.CUTOVER, {"display/sign.py": wrong}):
            report = radio.replay()
        self.assertFalse(report["passed"])
        self.assertTrue(report["clean_parity"])
        self.assertEqual(report["before"]["missing"], [])
        handler = "python:display/sign.py.announce"
        self.assertEqual(report["after"]["missing"], [(radio.LIVE, handler)])
        self.assertEqual(report["after"]["unexpected"], [(radio.OFF, handler)])

    def test_missing_negative_publisher_is_not_a_pass(self):
        with patch.dict(radio.INITIAL, {"studio/live.py": radio.INITIAL["studio/live.py"].replace(
            "def silence()", "def renamed()"
        )}):
            with self.assertRaisesRegex(ValueError, "Missing publisher evidence.*silence"):
                radio.replay()
