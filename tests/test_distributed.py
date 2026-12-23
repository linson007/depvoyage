import json
import unittest

from benchmarks.benchmark_distributed import diagnose, run, span
from benchmarks.benchmark_incidents import attr, resource
from depvoyage.incidents import convert, normalize
from tests.support import TRACE, WMS


def client(number, start, end, status, count=None, method="POST", parent=1, path="release"):
    attrs = [
        attr("url.full", f"https://warehouse.example/{path}?private=hidden"),
        attr("http.request.method", method),
    ]
    if count is not None:
        attrs.append({"key": "http.request.resend_count", "value": {"intValue": str(count)}})
    if status == 2:
        attrs.append(attr("error.type", "ReadTimeout"))
    item = span(TRACE, number, parent, start, 200, attrs, True)
    item["status"]["code"] = status
    item["endTimeUnixNano"] = str(end)
    return item


def payload(*spans):
    root = span(TRACE, 1, None, 1, 500, [])
    return {"resourceSpans": [{"resource": resource("checkout"), "scopeSpans": [{"spans": [*spans, root]}]}]}


class DistributedTests(unittest.TestCase):
    def test_loopback(self):
        self.assertEqual(len(run()), 5)

    def test_resend_evidence_and_abstention(self):
        first = client(2, 10, 20, 2)
        last = client(3, 30, 40, 1, 1)
        result = diagnose(payload(last, first), TRACE)
        self.assertNotIn("private", json.dumps(result))
        analysis = result["analysis"]
        self.assertEqual(analysis["http_resends"], [{"attempts": [1, 2], "outcome": "subsequent_success"}])
        self.assertEqual(analysis["gaps"], ["later_success"])
        self.assertIsNone(analysis["primary_site"])
        self.assertEqual(analysis["findings"][0]["cause"], "timeout")
        self.assertEqual(result["evidence"][2]["resend"], 1)
        self.assertIn("later attempt", analysis["findings"][0]["next_check"])

    def test_ambiguous_sequences(self):
        for sequence in [
            [client(2, 10, 20, 2, 1)],
            [client(2, 10, 35, 2), client(3, 30, 40, 1, 1)],
            [client(2, 10, 20, 2), client(3, 30, 40, 0, 1)],
            [client(2, 10, 20, 2), client(3, 30, 40, 1, 2)],
            [client(2, 10, 20, 2), client(3, 30, 40, 1, 1), client(4, 50, 60, 1, 1)],
        ]:
            with self.subTest(sequence=sequence):
                result = diagnose(payload(*sequence), TRACE)["analysis"]
                self.assertEqual(result["http_resends"][0]["outcome"], "ambiguous")
                self.assertIn("ambiguous_resends", result["gaps"])
                self.assertIsNone(result["primary_site"])

    def test_unrelated_siblings(self):
        first = client(2, 10, 20, 2)
        other = client(3, 30, 40, 1)
        result = diagnose(payload(first, other), TRACE)["analysis"]
        self.assertEqual(result["http_resends"], [])
        for changes in ({"method": "GET"}, {"path": "other"}, {"parent": 2}):
            other = client(3, 30, 40, 1, 1, **changes)
            result = diagnose(payload(first, other), TRACE)["analysis"]
            self.assertEqual(result["http_resends"][0]["attempts"], [2])
            self.assertEqual(result["status"], "likely")

    def test_nested_failure_tree(self):
        items = [
            client(2, 10, 90, 2),
            client(3, 15, 80, 2, parent=2),
            client(4, 16, 50, 2, parent=2),
            client(5, 17, 60, 2, parent=1),
        ]
        result = diagnose(payload(*items), TRACE)["analysis"]
        self.assertEqual(
            result["failure_branches"], [{"parent": 0, "children": [1, 4]}, {"parent": 1, "children": [2, 3]}]
        )
        self.assertIsNone(result["primary_site"])

    def test_bounded_fields(self):
        for extra in [
            {"method": "SECRETVALUE"},
            {"resend": 1},
            {"method": "POST", "resend": True},
            {"method": "POST", "end": 1},
            {"method": "POST", "ok": True},
        ]:
            with self.assertRaises(ValueError):
                normalize({**WMS, **extra})
        rows = list(convert(payload(client(2, 10, 20, 2, 99999, method="SECRETVALUE")), "test"))
        self.assertNotIn("SECRETVALUE", str(rows))
        self.assertNotIn("resend", rows[0])
