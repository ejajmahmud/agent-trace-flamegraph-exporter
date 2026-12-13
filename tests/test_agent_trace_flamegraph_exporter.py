"""Unit tests for agent_trace_flamegraph_exporter."""
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from agent_trace_flamegraph_exporter import (
    TraceSpan,
    build_span_tree,
    compute_critical_path,
    export_svg_flamegraph,
)
from agent_trace_flamegraph_exporter.cli import main


class TestAgentTraceFlamegraphExporter(unittest.TestCase):
    def setUp(self) -> None:
        self.spans = [
            TraceSpan("s0", None, "orchestrator", "planning", 0.0, 100.0, tokens=200, cost_usd=0.01),
            TraceSpan("s1", "s0", "llm_reason", "llm", 10.0, 40.0, tokens=800, cost_usd=0.02),
            TraceSpan("s2", "s0", "mcp_fetch", "mcp_tool", 40.0, 95.0, tokens=0, cost_usd=0.0),
            TraceSpan("s3", "s2", "parse_page", "retrieval", 50.0, 75.0, tokens=100, cost_usd=0.002),
        ]

    def test_tree_self_time_and_critical_path(self) -> None:
        roots = build_span_tree(self.spans)
        self.assertEqual(len(roots), 1)
        # s0 duration 100 - (30 + 55) = 15ms self time
        self.assertAlmostEqual(roots[0].self_time_ms, 15.0)
        report = compute_critical_path(self.spans)
        self.assertEqual(report.total_wall_ms, 100.0)
        self.assertEqual(report.total_tokens, 1100)
        self.assertEqual(report.critical_path_ids, ("s0", "s2", "s3"))

    def test_svg_output_is_well_formed_xml(self) -> None:
        svg = export_svg_flamegraph(self.spans, title="Test <Run>")
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertIn("Test &lt;Run&gt;", svg)
        with self.assertRaises(ValueError):
            TraceSpan("bad", None, "x", "llm", 20.0, 10.0)

    def test_cli_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_p = Path(tmp) / "trace.json"
            svg_p = Path(tmp) / "flame.svg"
            trace_p.write_text(
                json.dumps(
                    [
                        {
                            "span_id": "r1",
                            "parent_id": None,
                            "name": "root",
                            "category": "planning",
                            "start_ms": 0.0,
                            "end_ms": 50.0,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["--trace", str(trace_p), "--svg-out", str(svg_p)])
            self.assertEqual(rc, 0)
            self.assertTrue(svg_p.is_file())
            self.assertEqual(json.loads(out.getvalue())["total_wall_ms"], 50.0)

            err = io.StringIO()
            with redirect_stderr(err):
                rc_err = main(["--trace", str(Path(tmp) / "missing.json")])
            self.assertEqual(rc_err, 1)


if __name__ == "__main__":
    unittest.main()
