import json
import unittest

from depvoyage.extractors import extract
from depvoyage.import_traces import observations


class TraceImport(unittest.TestCase):
    def test_only_matching_outbound_calls(self):
        def attr(key, value):
            return {"key": key, "value": {"stringValue": value}}

        def span(kind, stamp, url):
            return {
                "kind": kind,
                "startTimeUnixNano": str(stamp * 10**9),
                "attributes": [attr("url.full", url), attr("auth", "secret")],
            }

        export = {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            attr("service.name", "shipping"),
                            attr("deployment.environment.name", "prod"),
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                span(3, 1, "https://api.example/test?key=secret"),
                                span("SPAN_KIND_CLIENT", 2, "https://api.example/test#fragment"),
                                span(2, 3, "https://other.example"),
                                span(3, 4, "https://user:pwd@example.com"),
                            ]
                        }
                    ],
                }
            ]
        }
        self.assertEqual(list(observations(export, "dev")), [])
        rows = list(observations(export, "prod"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["observed_at"], "1970-01-01T00:00:02+00:00")
        self.assertEqual(
            extract("trace.depvoyage.jsonl", json.dumps(rows[0])),
            [("service:shipping", "observed_call", "url:https://api.example/test", 1)],
        )

        spans = export["resourceSpans"][0]["scopeSpans"][0]["spans"]
        spans[0]["attributes"].append(attr("http.request.method", "GET"))
        spans[1]["attributes"].append(attr("http.method", "post"))
        self.assertEqual({r["method"] for r in observations(export, "prod")}, {"GET", "POST"})
