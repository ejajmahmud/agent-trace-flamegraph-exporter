"""CLI entrypoint for agent-trace-flamegraph-exporter."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import TraceSpan, compute_critical_path, export_svg_flamegraph


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-trace-flamegraph-exporter",
        description="Export hierarchical agent trace spans as interactive SVG flamegraphs and critical-path reports.",
    )
    parser.add_argument("--trace", required=True, help="Path to JSON array of TraceSpan objects.")
    parser.add_argument("--svg-out", default=None, help="Optional output path for standalone SVG.")
    parser.add_argument("--title", default="Agent Execution Flamegraph")
    parser.add_argument("--width", type=int, default=1000)
    args = parser.parse_args(argv)

    try:
        raw = json.loads(Path(args.trace).read_text(encoding="utf-8"))
        spans = [TraceSpan(**item) for item in raw]
        report = compute_critical_path(spans)
        if args.svg_out:
            svg = export_svg_flamegraph(spans, title=args.title, width=args.width)
            Path(args.svg_out).write_text(svg, encoding="utf-8")
        print(json.dumps(report.to_dict(), indent=2))
        return 0
    except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
