"""Agent Trace Flamegraph Exporter: hierarchical span critical-path and SVG export."""
from .core import (
    CategorySummary,
    CriticalPathReport,
    SpanNode,
    TraceSpan,
    build_span_tree,
    compute_critical_path,
    export_svg_flamegraph,
    summarize_by_category,
)

__version__ = "0.1.0"
__all__ = [
    "CategorySummary",
    "CriticalPathReport",
    "SpanNode",
    "TraceSpan",
    "build_span_tree",
    "compute_critical_path",
    "export_svg_flamegraph",
    "summarize_by_category",
]
