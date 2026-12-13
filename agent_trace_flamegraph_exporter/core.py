"""Hierarchical span tree builder, critical-path analyzer, and interactive SVG flamegraph generator."""
from collections import defaultdict
from dataclasses import asdict, dataclass
from html import escape as xml_escape
from typing import Any, Dict, List, Optional, Sequence, Tuple


CATEGORY_COLORS: Dict[str, str] = {
    "planning": "#38bdf8",
    "llm": "#818cf8",
    "mcp_tool": "#34d399",
    "subagent": "#f472b6",
    "retrieval": "#fbbf24",
    "error": "#f87171",
}


@dataclass(frozen=True)
class TraceSpan:
    """Single hierarchical execution span."""

    span_id: str
    parent_id: Optional[str]
    name: str
    category: str
    start_ms: float
    end_ms: float
    tokens: int = 0
    cost_usd: float = 0.0
    status: str = "ok"

    def __post_init__(self) -> None:
        if self.end_ms < self.start_ms:
            raise ValueError(f"Span {self.span_id!r} has end_ms < start_ms")

    @property
    def duration_ms(self) -> float:
        return self.end_ms - self.start_ms


@dataclass
class SpanNode:
    """Tree node wrapping a TraceSpan with depth and self-time calculations."""

    span: TraceSpan
    depth: int
    children: List["SpanNode"]
    self_time_ms: float = 0.0


@dataclass(frozen=True)
class CategorySummary:
    """Aggregated self-time, total-time, tokens, and cost per category."""

    category: str
    span_count: int
    total_ms: float
    self_ms: float
    tokens: int
    cost_usd: float


@dataclass(frozen=True)
class CriticalPathReport:
    """Critical-path bottleneck chain and category breakdown."""

    total_wall_ms: float
    total_tokens: int
    total_cost_usd: float
    critical_path_ids: Tuple[str, ...]
    critical_path_names: Tuple[str, ...]
    critical_path_ms: float
    categories: Tuple[CategorySummary, ...]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _merged_child_interval_ms(children: Sequence[SpanNode], parent_start: float, parent_end: float) -> float:
    intervals: List[Tuple[float, float]] = []
    for ch in children:
        s = max(parent_start, ch.span.start_ms)
        e = min(parent_end, ch.span.end_ms)
        if e > s:
            intervals.append((s, e))
    if not intervals:
        return 0.0
    intervals.sort()
    merged: List[Tuple[float, float]] = [intervals[0]]
    for s, e in intervals[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return sum(e - s for s, e in merged)


def build_span_tree(spans: Sequence[TraceSpan]) -> List[SpanNode]:
    """Build forest of SpanNodes from flat spans, computing depth and non-overlapping self-time."""
    if not spans:
        return []
    by_id: Dict[str, TraceSpan] = {}
    for sp in spans:
        if sp.span_id in by_id:
            raise ValueError(f"Duplicate span_id: {sp.span_id!r}")
        by_id[sp.span_id] = sp

    children_map: Dict[Optional[str], List[TraceSpan]] = defaultdict(list)
    for sp in spans:
        pid = sp.parent_id if sp.parent_id in by_id else None
        children_map[pid].append(sp)

    def make_node(sp: TraceSpan, depth: int) -> SpanNode:
        child_spans = sorted(children_map.get(sp.span_id, []), key=lambda c: (c.start_ms, c.end_ms))
        child_nodes = [make_node(c, depth + 1) for c in child_spans]
        covered = _merged_child_interval_ms(child_nodes, sp.start_ms, sp.end_ms)
        self_ms = max(0.0, sp.duration_ms - covered)
        return SpanNode(span=sp, depth=depth, children=child_nodes, self_time_ms=self_ms)

    roots = sorted(children_map.get(None, []), key=lambda s: (s.start_ms, s.end_ms))
    return [make_node(r, 0) for r in roots]


def summarize_by_category(spans: Sequence[TraceSpan]) -> Tuple[CategorySummary, ...]:
    """Summarize span counts, total/self duration, tokens, and USD cost by category."""
    roots = build_span_tree(spans)
    acc: Dict[str, List[float]] = {}  # [count, total_ms, self_ms, tokens, cost_usd]

    def walk(node: SpanNode) -> None:
        cat = node.span.category
        if cat not in acc:
            acc[cat] = [0.0, 0.0, 0.0, 0.0, 0.0]
        acc[cat][0] += 1
        acc[cat][1] += node.span.duration_ms
        acc[cat][2] += node.self_time_ms
        acc[cat][3] += node.span.tokens
        acc[cat][4] += node.span.cost_usd
        for ch in node.children:
            walk(ch)

    for root in roots:
        walk(root)

    summaries = [
        CategorySummary(
            category=cat,
            span_count=int(vals[0]),
            total_ms=round(vals[1], 3),
            self_ms=round(vals[2], 3),
            tokens=int(vals[3]),
            cost_usd=round(vals[4], 6),
        )
        for cat, vals in acc.items()
    ]
    summaries.sort(key=lambda s: s.self_ms, reverse=True)
    return tuple(summaries)


def compute_critical_path(spans: Sequence[TraceSpan]) -> CriticalPathReport:
    """Identify the longest root-to-leaf weighted execution chain and category summary."""
    if not spans:
        raise ValueError("spans must not be empty")
    roots = build_span_tree(spans)
    min_start = min(s.start_ms for s in spans)
    max_end = max(s.end_ms for s in spans)

    def heaviest_chain(node: SpanNode) -> Tuple[float, List[TraceSpan]]:
        if not node.children:
            return node.span.duration_ms, [node.span]
        best_child_dur = -1.0
        best_child_path: List[TraceSpan] = []
        for ch in node.children:
            dur, path = heaviest_chain(ch)
            if dur > best_child_dur:
                best_child_dur = dur
                best_child_path = path
        return node.span.duration_ms + best_child_dur, [node.span] + best_child_path

    best_root_score = -1.0
    best_chain: List[TraceSpan] = []
    for root in roots:
        _, chain = heaviest_chain(root)
        chain_span_ms = sum(s.duration_ms for s in chain)
        if chain_span_ms > best_root_score:
            best_root_score = chain_span_ms
            best_chain = chain

    leaf_or_root_ms = best_chain[0].duration_ms if best_chain else 0.0
    return CriticalPathReport(
        total_wall_ms=round(max_end - min_start, 3),
        total_tokens=sum(s.tokens for s in spans),
        total_cost_usd=round(sum(s.cost_usd for s in spans), 6),
        critical_path_ids=tuple(s.span_id for s in best_chain),
        critical_path_names=tuple(s.name for s in best_chain),
        critical_path_ms=round(leaf_or_root_ms, 3),
        categories=summarize_by_category(spans),
    )


def export_svg_flamegraph(
    spans: Sequence[TraceSpan],
    title: str = "Agent Execution Flamegraph",
    width: int = 1000,
    row_height: int = 24,
) -> str:
    """Render a self-contained interactive SVG flamegraph with tooltips and click-to-zoom."""
    if not spans:
        raise ValueError("spans must not be empty")
    roots = build_span_tree(spans)
    min_start = min(s.start_ms for s in spans)
    max_end = max(s.end_ms for s in spans)
    total_ms = max(1e-6, max_end - min_start)

    flat_nodes: List[SpanNode] = []

    def flatten(node: SpanNode) -> None:
        flat_nodes.append(node)
        for ch in node.children:
            flatten(ch)

    for r in roots:
        flatten(r)

    max_depth = max(n.depth for n in flat_nodes)
    header_h = 46
    padding = 16
    usable_w = max(200, width - 2 * padding)
    height = header_h + (max_depth + 2) * (row_height + 4) + 28

    rects: List[str] = []
    for node in flat_nodes:
        sp = node.span
        rel_x = ((sp.start_ms - min_start) / total_ms) * usable_w + padding
        rect_w = max(2.0, (sp.duration_ms / total_ms) * usable_w)
        rect_y = header_h + node.depth * (row_height + 4)
        color = CATEGORY_COLORS.get("error" if sp.status != "ok" else sp.category, "#94a3b8")
        tooltip = (
            f"{sp.name} [{sp.category}] | {sp.duration_ms:.1f}ms "
            f"(self {node.self_time_ms:.1f}ms) | tokens={sp.tokens} | ${sp.cost_usd:.4f}"
        )
        label = sp.name if rect_w >= 48 else ""
        max_chars = max(0, int((rect_w - 8) / 7))
        if label and len(label) > max_chars:
            label = label[: max(0, max_chars - 1)] + "~" if max_chars >= 2 else ""

        rects.append(
            f'<g class="span" data-start="{sp.start_ms}" data-end="{sp.end_ms}" onclick="zoomSpan(this)">'
            f'<title>{xml_escape(tooltip)}</title>'
            f'<rect x="{rel_x:.2f}" y="{rect_y}" width="{rect_w:.2f}" height="{row_height}" rx="4" '
            f'fill="{color}" fill-opacity="0.88" stroke="#0f172a" stroke-width="1"/>'
            + (
                f'<text x="{rel_x + 5:.2f}" y="{rect_y + 16}" fill="#0f172a" font-size="11" '
                f'font-weight="600" font-family="ui-monospace, SFMono-Regular, Menlo, monospace">'
                f"{xml_escape(label)}</text>"
                if label
                else ""
            )
            + "</g>"
        )

    body = "\n  ".join(rects)
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">
  <rect width="{width}" height="{height}" fill="#0f172a" rx="10"/>
  <text x="{padding}" y="26" fill="#f8fafc" font-size="16" font-weight="700" font-family="system-ui, sans-serif">{xml_escape(title)} ({total_ms:.1f}ms total)</text>
  <text x="{width - padding}" y="26" text-anchor="end" fill="#94a3b8" font-size="11" font-family="system-ui, sans-serif">Click span to highlight</text>
  {body}
  <script type="application/ecmascript"><![CDATA[
    function zoomSpan(el) {{
      var all = document.querySelectorAll('.span rect');
      for (var i = 0; i < all.length; i++) {{ all[i].setAttribute('stroke', '#0f172a'); all[i].setAttribute('stroke-width', '1'); }}
      var r = el.querySelector('rect');
      if (r) {{ r.setAttribute('stroke', '#ffffff'); r.setAttribute('stroke-width', '2'); }}
    }}
  ]]></script>
</svg>"""
