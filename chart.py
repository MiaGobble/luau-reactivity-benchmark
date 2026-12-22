#!/usr/bin/env python3
"""Render `bench/results.json` and `bench/memory.json` to `chart.svg` and `chart-small.svg`.

Called automatically by `benchmark.py`, or run standalone (`python3 chart.py [--flag FLAG]`) to re-render
from existing JSON results.
"""

from __future__ import annotations

import argparse
import copy
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
import html
import json
import math
import os
from pathlib import Path
from typing import Any

import assemble

ROOT = assemble.ROOT
RESULTS = ROOT / "bench" / "results.json"
MEMORY = ROOT / "bench" / "memory.json"
OUT = ROOT / "chart.svg"
OUT_SMALL = ROOT / "chart-small.svg"

DNF_REASON: dict[str, str] = {
    "overflow": "stack overflow",
    "table-overflow": "table overflow",
    "oom": "out of memory",
    "timeout": "timeout",
    "wrong": "wrong value",
    "error": "unexpected error",
}

SUITE_TITLES: dict[str, tuple[str, str]] = {
    "kairo": ("kairo", "propagation patterns"),
    "cellx": ("cellx", "interlinked layer lattice"),
    "dynamic": ("Dynamic graph", "static + runtime-varying dependencies"),
    "sbench": ("sbench", "create / update throughput"),
    "gc": ("Teardown & GC", "dispose cost, reclaim time, and live-graph tracing time"),
}
SUITE_UNITS: dict[str, int] = {
    "kairo": 50,
}

# ---- geometry ------------------------------------------------------------------
W = 960
GUTTER = 188  # row-label gutter width
MAX_REL = 10.0  # x-axis cap (bars beyond this fade out and show their true value)
TICKS = (1, 2, 4, 6, 8, 10)

BAR_H = 14
BAR_GAP = 4
GROUP_PAD = 9
PANEL_X = 8
PANEL_HEAD = 84
PANEL_GAP = 16
PANEL_PAD = 8
TIME_AXIS = "relative time (lower is faster)"
SIZE_AXIS = "relative size (lower is leaner)"
HERO_BAR_H = 22
HERO_GAP = 7

RowKey = tuple[str, str]
GroupedRows = dict[RowKey, dict[str, dict[str, Any]]]


# Palette of https://seam.igottic.com, which is dark only.
SEAM_FILL = "#dbdbdb"
SEAM_INK = "#000000"
LIBRARY_FILL = "#636363"
LIBRARY_INK = "#ffffff"


@dataclass(frozen=True)
class Layout:
    m_t: int = 24
    m_l: int = 24
    x0: int = 24 + GUTTER
    x1: int = W - 24

    @property
    def plot_w(self) -> int:
        return self.x1 - self.x0

    def xrel(self, v: float) -> float:
        return self.x0 + min(v, MAX_REL) / MAX_REL * self.plot_w


@dataclass
class Canvas:
    panels: list[str] = field(default_factory=list)
    behind: list[str] = field(default_factory=list)
    grid: list[str] = field(default_factory=list)
    front: list[str] = field(default_factory=list)
    group_index: int = 0

    def svg(self) -> str:
        return "".join(self.panels + self.behind + self.grid + self.front)


def make_defs() -> str:
    style = (
        "<style>"
        "text{font-family:'Roboto',system-ui,-apple-system,'Segoe UI','Helvetica Neue',Arial,sans-serif;"
        "-webkit-font-smoothing:antialiased}"
        ".serif{font-family:Georgia,'Times New Roman',serif}"
        ".mono{font-family:ui-monospace,'SF Mono',Menlo,Consolas,monospace}"
        ".bg{fill:#121212}"
        ".panel{fill:#141414;stroke:#fff;stroke-opacity:.06}"
        ".tt{fill:#e6e6e6}.tl{fill:#c2c2c2}.tm{fill:#8a8a8a}"
        f".seam{{fill:{SEAM_FILL}}}.seam-ink{{fill:{SEAM_INK}}}"
        f".library{{fill:{LIBRARY_FILL}}}.library-ink{{fill:{LIBRARY_INK}}}"
        ".grid{stroke:#fff;stroke-opacity:.06}"
        ".gridkey{stroke:#fff;stroke-opacity:.2}"
        ".zebra{fill:#fff;opacity:.025}"
        ".b{font-weight:700}.b6{font-weight:600}"
        ".e{text-anchor:end}.m{text-anchor:middle}"
        ".o8{opacity:.85}"
        ".lnk{text-decoration:none}"
        ".lnk:hover{fill:#fff}"
        ".s95{font-size:9.5px}.s93{font-size:9.3px}.s85{font-size:8.5px}"
        ".s83{font-size:8.3px}.s11{font-size:11px}"
        ".s125{font-size:12.5px}"
        ".dnfbg{fill:#181818}.dnfln{stroke:#2c2c2c;stroke-width:2}"
        ".dnf{fill:#c2c2c2;font-weight:700;paint-order:stroke;stroke:#181818;"
        "stroke-width:2.6px;stroke-linejoin:round}"
        ".dnfr{fill:url(#dnf);stroke:#2c2c2c;stroke-width:.8px}"
        "</style>"
    )
    return (
        "<defs>"
        + style
        + '<linearGradient id="capgrad" x1="0" y1="0" x2="1" y2="0">'
        '<stop offset="0" stop-color="#fff"/>'
        '<stop offset="0.86" stop-color="#fff"/>'
        '<stop offset="1" stop-color="#fff" stop-opacity="0.18"/>'
        "</linearGradient>"
        '<mask id="capfade" maskContentUnits="objectBoundingBox">'
        '<rect width="1" height="1" fill="url(#capgrad)"/></mask>'
        '<pattern id="dnf" width="6" height="6" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(45)"><rect width="6" height="6" class="dnfbg"/>'
        '<line x1="0" y1="0" x2="0" y2="6" class="dnfln"/>'
        "</pattern></defs>"
    )


# ---- data ------------------------------------------------------------------------


def group_rows(rows: Sequence[dict[str, Any]]) -> tuple[list[RowKey], GroupedRows]:
    """Group flat result rows into `(ordered_keys, {(suite, test): {framework: row}})`."""
    data: GroupedRows = {}
    for row in rows:
        data.setdefault((row["suite"], row["test"]), {})[row["framework"]] = row
    return list(data), data


def load_memory(memory_path: Path | str = MEMORY) -> dict[str, dict[str, Any]]:
    """Load `bench/memory.json` if present, returning `{}` when absent or invalid."""
    try:
        return json.loads(Path(memory_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def fastest(group: dict[str, dict[str, Any]]) -> float | None:
    """Return a row's fastest finishing time in seconds, or `None` if no framework finished."""
    return min((float(r["seconds"]) for r in group.values() if r["seconds"] is not None), default=None)


def _safe_ratio(value: float, baseline: float) -> float:
    denom = baseline if baseline > 0 else 1e-9
    num = value if value > 0 else 1e-9
    return num / denom


def geomeans(order: Sequence[RowKey], data: GroupedRows) -> tuple[dict[str, float | None], int]:
    """Compute per-framework geometric mean of relative times, charging every DNF/error its row `cap`."""
    logs: dict[str, list[float]] = {fw: [] for key in order for fw in data[key]}
    counted = 0
    for key in order:
        best = fastest(data[key])
        if best is None:
            continue
        counted += 1
        for fw, row in data[key].items():
            secs = row["seconds"]
            charged = float(secs) if secs is not None else float(row["cap"])
            logs[fw].append(math.log(_safe_ratio(charged, best)))
    return {fw: math.exp(sum(xs) / len(xs)) if xs else None for fw, xs in logs.items()}, counted


def ranked(geo: dict[str, float | None]) -> list[str]:
    """Sort frameworks fastest geomean first, placing any without a geomean last."""
    return sorted(geo, key=lambda fw: (geo[fw] is None, geo[fw] or 0.0, fw))


# ---- formatting ------------------------------------------------------------------


def esc(val: object) -> str:
    return html.escape(str(val))


def fmt_mult(v: float) -> str:
    return f"{v:.1f}×" if v < 10 else f"{v:.0f}×"


def fmt_ms(secs: float) -> str:
    ms = secs * 1000.0
    if ms >= 100:
        return f"{ms:.0f} ms"
    if ms >= 10:
        return f"{ms:.1f} ms"
    if ms >= 1:
        return f"{ms:.2f} ms"
    return f"{ms:.3f} ms"


def fmt_evals(n: float) -> str:
    if n >= 1e6:
        return f"{n / 1e6:.1f}M evals"
    if n >= 1e3:
        return f"{n / 1e3:.1f}k evals"
    return f"{n:.0f} evals"


def fmt_kb(kb: float) -> str:
    if kb >= 1024:
        return f"{kb / 1024:.1f} MB"
    if kb < 10:
        return f"{kb:.1f} KB"
    return f"{kb:.0f} KB"


def document(body: str, h: float) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" '
        f'viewBox="0 0 {W} {h}" role="img" '
        f'aria-label="Luau reactivity benchmark results, lower is faster">'
        + make_defs()
        + f'<rect x="0" y="0" width="{W}" height="{h}" class="bg"/>'
        + body
        + "</svg>\n"
    )


# ---- modular SVG builders --------------------------------------------------------


def _is_seam(fw: str) -> bool:
    meta = assemble.package_meta(fw)
    return meta is not None and meta[0] == "miagobble/seam"


def _bar_class(fw: str) -> str:
    return "seam" if _is_seam(fw) else "library"


def _draw_bar(canvas: Canvas, layout: Layout, by: float, fw: str, rel: float, h: int = BAR_H) -> float:
    w = max(2.5, layout.xrel(rel) - layout.x0)
    mask = ' mask="url(#capfade)"' if rel > MAX_REL else ""
    canvas.front.append(
        f'<rect x="{layout.x0}" y="{by}" width="{w:.1f}" height="{h}" class="{_bar_class(fw)}"{mask}/>'
    )
    return w


def _draw_bar_label(
    canvas: Canvas,
    layout: Layout,
    by: float,
    fw: str,
    mult: str,
    amount: str,
    w: float,
    evals: float | None = None,
) -> None:
    cy = by + BAR_H / 2 + 3.3
    extra = f" · {fmt_evals(evals)}" if evals else ""
    label = _fw_label(fw)
    text = f"{label} {mult} {amount}{extra}" if mult else f"{label} {amount}{extra}"
    inside = w > 18 + 4.6 * len(text)
    if inside:
        mult_svg = f'<tspan class="b" dx="5">{mult}</tspan>' if mult else ""
        canvas.front.append(
            f'<text x="{layout.x0 + 9}" y="{cy:.1f}" class="{_bar_class(fw)}-ink s93">'
            f'<tspan>{esc(label)}</tspan>{mult_svg}'
            f'<tspan class="o8 s83" dx="5">{esc(amount)}{esc(extra)}</tspan></text>'
        )
    else:
        mult_svg = f'<tspan class="tt b" dx="5">{mult}</tspan>' if mult else ""
        canvas.front.append(
            f'<text x="{layout.x0 + w + 7:.1f}" y="{cy:.1f}" class="tl s93">'
            f"<tspan>{esc(label)}</tspan>{mult_svg}"
            f'<tspan class="tm s83" dx="5">{esc(amount)}{esc(extra)}</tspan></text>'
        )


def _draw_group_head(canvas: Canvas, layout: Layout, gy: float, n: int, label: str, baseline: str) -> int:
    gh = n * BAR_H + max(0, n - 1) * BAR_GAP
    if canvas.group_index % 2 == 1:
        canvas.behind.append(
            f'<rect x="{layout.m_l}" y="{gy - 4:.1f}" width="{layout.x1 - layout.m_l}" '
            f'height="{gh + 8:.1f}" class="zebra"/>'
        )
    canvas.group_index += 1
    canvas.front.append(
        f'<text x="{layout.x0 - 14}" y="{gy + gh / 2 + 1:.1f}" class="tl mono e b6 s11">{esc(label)}</text>'
    )
    if baseline:
        canvas.front.append(
            f'<text x="{layout.x0 - 14}" y="{gy + gh / 2 + 13:.1f}" class="tm mono e s85">{esc(baseline)}</text>'
        )
    return gh


def _draw_panel_head(canvas: Canvas, layout: Layout, top: float, title: str, sub: str, axis: str) -> float:
    canvas.front.append(
        f'<text x="{layout.m_l}" y="{top + 32}" class="tt b6 serif" font-size="21">{esc(title)}</text>'
        f'<text x="{layout.m_l}" y="{top + 50}" class="tl s11">{esc(sub)}</text>'
        f'<text x="{layout.x0 - 14}" y="{top + 74}" class="tm e s95">{esc(axis)}</text>'
    )
    for t in TICKS:
        canvas.front.append(f'<text x="{layout.xrel(t):.1f}" y="{top + 74}" class="tm mono m s95">{t}×</text>')
    return top + PANEL_HEAD


def _draw_panel(canvas: Canvas, layout: Layout, top: float, bottom: float, grid_bottom: float) -> None:
    canvas.panels.append(
        f'<rect x="{PANEL_X + 0.5}" y="{top + 0.5}" width="{W - 2 * PANEL_X - 1}" '
        f'height="{bottom - top - 1:.1f}" class="panel"/>'
    )
    canvas.grid.extend(
        f'<line x1="{layout.xrel(t):.1f}" y1="{top + PANEL_HEAD - 4}" x2="{layout.xrel(t):.1f}" '
        f'y2="{grid_bottom:.1f}" class="{"gridkey" if t == 1 else "grid"}"/>'
        for t in TICKS
    )


def _render_header(canvas: Canvas, layout: Layout, flag: str, luau_version: str | None) -> float:
    canvas.front.append(
        f'<text x="{PANEL_X}" y="{16 + layout.m_t}" font-size="30" font-weight="900" class="tt serif">'
        "Luau reactivity benchmark</text>"
    )
    luau_label = f"headless luau {esc(luau_version)} " if luau_version else "headless luau "
    canvas.front.append(
        f'<text x="{PANEL_X}" y="{40 + layout.m_t}" class="tl s125">{luau_label}'
        f'<tspan class="mono">{esc(flag)}</tspan>'
        " · per-bench process isolation · normalized per row to the fastest (shorter = faster)</text>"
    )
    return 60 + layout.m_t


def _fw_label(fw: str) -> str:
    """Bar text. The Seam columns share a package name, so show the version."""
    meta = assemble.package_meta(fw)
    return f"seam {meta[1]}" if meta and _is_seam(fw) else fw


def _format_hero_name(fw: str) -> str:
    label, ver, link = assemble.package_meta(fw) or (fw, None, None)
    scope, sep, name = label.partition("/")
    name_svg = f'<tspan class="tm">{esc(scope)}/</tspan>{esc(name)}' if sep else esc(label)
    if link:
        name_svg = f'<a href="{esc(link)}" class="lnk" target="_blank">{name_svg}</a>'
    ver_svg = f'<tspan class="tm s85" font-weight="500" dx="5">{esc(ver)}</tspan>' if ver else ""
    return f"{name_svg}{ver_svg}"


def _render_hero(
    canvas: Canvas,
    layout: Layout,
    top: float,
    frameworks: Sequence[str],
    geo: dict[str, float | None],
    complete_rows: int,
    total_rows: int,
    charge: float,
) -> float:
    y = _draw_panel_head(
        canvas,
        layout,
        top,
        "Overall",
        f"geometric mean over {complete_rows} of {total_rows} rows · DNF charged the {charge:g}s per-run deadline",
        TIME_AXIS,
    )
    for fw in frameworks:
        g = geo[fw]
        cy = y + HERO_BAR_H / 2 + 4.5
        canvas.front.append(
            f'<text x="{layout.x0 - 12}" y="{cy:.1f}" class="tt b e s125">{_format_hero_name(fw)}</text>'
        )
        if g is None:
            canvas.front.append(
                f'<rect x="{layout.x0}" y="{y}" width="{layout.plot_w}" height="{HERO_BAR_H}" class="dnfr"/>'
                f'<text x="{layout.x0 + 10}" y="{cy:.1f}" class="dnf s125">DNF</text>'
            )
        else:
            w = _draw_bar(canvas, layout, y, fw, g, HERO_BAR_H)
            label = f"{g:.2f}×"
            if w > 18 + 7.2 * len(label):
                canvas.front.append(f'<text x="{layout.x0 + 10}" y="{cy:.1f}" class="{_bar_class(fw)}-ink b s125">{label}</text>')
            else:
                canvas.front.append(f'<text x="{layout.x0 + w + 8:.1f}" y="{cy:.1f}" class="tt b s125">{label}</text>')
        y += HERO_BAR_H + HERO_GAP
    bottom = y + PANEL_PAD
    _draw_panel(canvas, layout, top, bottom, y - 4)
    return bottom


def _render_benchmark_group(
    canvas: Canvas,
    layout: Layout,
    y: float,
    key: RowKey,
    group: dict[str, dict[str, Any]],
    frameworks: Sequence[str],
) -> float:
    present = [fw for fw in frameworks if fw in group]
    if not present:
        return y
    best = fastest(group)
    gh = _draw_group_head(canvas, layout, y, len(present), key[1], fmt_ms(best) if best is not None else "")
    by = y
    for fw in present:
        row = group[fw]
        secs = row["seconds"]
        if secs is None or best is None:
            reason = DNF_REASON.get(row["status"], str(row["status"]))
            canvas.front.append(
                f'<rect x="{layout.x0}" y="{by}" width="{layout.plot_w}" height="{BAR_H}" class="dnfr"/>'
                f'<text x="{layout.x0 + 9}" y="{by + BAR_H - 3.8:.1f}" '
                f'class="dnf s93">{esc(_fw_label(fw))} · DNF ({esc(reason)})</text>'
            )
        else:
            rel = _safe_ratio(float(secs), best)
            w = _draw_bar(canvas, layout, by, fw, rel)
            _draw_bar_label(canvas, layout, by, fw, fmt_mult(rel), fmt_ms(float(secs)), w, row.get("evals"))
        by += BAR_H + BAR_GAP
    return y + gh + GROUP_PAD


def _render_suites(
    canvas: Canvas,
    layout: Layout,
    y: float,
    order: Sequence[RowKey],
    data: GroupedRows,
    frameworks: Sequence[str],
) -> float:
    suites: dict[str, list[RowKey]] = {}
    for key in order:
        suites.setdefault(key[0], []).append(key)

    for suite, keys in suites.items():
        top = y + PANEL_GAP
        y = _draw_panel_head(canvas, layout, top, *SUITE_TITLES.get(suite, (suite, "")), TIME_AXIS)
        for key in keys:
            y = _render_benchmark_group(canvas, layout, y, key, data[key], frameworks)
        bottom = y + PANEL_PAD
        _draw_panel(canvas, layout, top, bottom, y - GROUP_PAD + 4)
        y = bottom
    return y


def _retention_cap_kb(mem: dict[str, dict[str, Any]], present: Sequence[str], units: int) -> float:
    """Return the KB ceiling corresponding to full plot width (leanest `liveKB`, with safe fallbacks)."""
    live_vals = [
        float(live)
        for fw in present
        if (live := mem[fw].get("liveKB")) is not None and float(live) > 0
    ]
    if live_vals:
        return min(live_vals)
    derived = [
        float(bpn) * (3 * max(units, 1)) / 1024.0
        for fw in present
        if (bpn := mem[fw].get("bytesPerNode")) is not None and float(bpn) > 0
    ]
    if derived:
        return min(derived)
    retained = [
        float(v)
        for fw in present
        for key in ("retainedKB", "steadyKB")
        if (v := mem[fw].get(key)) is not None and float(v) > 0
    ]
    return max(retained, default=1024.0)


def _render_memory_row(
    canvas: Canvas,
    layout: Layout,
    y: float,
    rowname: str,
    field_name: str,
    fmt: Callable[[float], str],
    cap_kb: float | None,
    mem: dict[str, dict[str, Any]],
    present: Sequence[str],
) -> float:
    vals = {fw: mem[fw].get(field_name) for fw in present}
    relative = cap_kb is None
    best = (
        min((float(v) for v in vals.values() if v is not None and float(v) > 0), default=None)
        if relative
        else None
    )
    gh = _draw_group_head(canvas, layout, y, len(present), rowname, fmt(best) if best is not None else "")
    by = y
    for fw in present:
        raw = vals[fw]
        v = float(raw) if raw is not None else None
        if relative:
            rel = v / best if (v is not None and v > 0 and best) else 0.0
        else:
            assert cap_kb is not None
            rel = (v / cap_kb) * MAX_REL if (v is not None and v > 0 and cap_kb > 0) else 0.0
        w = _draw_bar(canvas, layout, by, fw, rel)
        _draw_bar_label(
            canvas,
            layout,
            by,
            fw,
            fmt_mult(rel) if best is not None else "",
            fmt(v) if v is not None else "n/a",
            w,
        )
        by += BAR_H + BAR_GAP
    return y + gh + GROUP_PAD


def _render_memory(
    canvas: Canvas,
    layout: Layout,
    y: float,
    mem: dict[str, dict[str, Any]],
    frameworks: Sequence[str],
) -> float:
    present = [fw for fw in frameworks if fw in mem and isinstance(mem[fw], dict)]
    if not present:
        return y
    units = int(mem[present[0]].get("N") or 20000)
    cap_kb = _retention_cap_kb(mem, present, units)
    top = y + PANEL_GAP
    y = _draw_panel_head(
        canvas,
        layout,
        top,
        "Memory",
        f"{3 * units // 1000}k-node graph · footprint ×leanest, "
        f"retention scaled to {fmt_kb(cap_kb)} leanest graph (~0 = fully released) · "
        "excluded from the overall geometric mean",
        SIZE_AXIS,
    )
    grid_bottom = y - 4
    specs: tuple[tuple[str, str, Callable[[float], str], float | None], ...] = (
        ("node footprint", "bytesPerNode", lambda b: f"{b:.0f} B", None),
        ("build retained", "retainedKB", fmt_kb, cap_kb),
        ("steady retained", "steadyKB", fmt_kb, cap_kb),
    )
    for rowname, field_name, fmt, row_cap in specs:
        y = _render_memory_row(canvas, layout, y, rowname, field_name, fmt, row_cap, mem, present)
        if row_cap is None:
            grid_bottom = y - GROUP_PAD + 4
    bottom = y + PANEL_PAD
    _draw_panel(canvas, layout, top, bottom, grid_bottom)
    return bottom


def _render_footer(total_h: float, charge: float, detail: bool) -> str:
    noise = "noise is about ±10% even with fastest-of-N and several passes, so treat smaller gaps as ties."
    last = (
        f"evals = computed + effect bodies run per kairo iteration / cellx propagation / dynamic run · run-to-run {noise}"
        if detail
        else f"Run-to-run {noise}"
    )
    return (
        f'<text x="{PANEL_X}" y="{total_h - 39}" class="tm s95">'
        f'Port of <a href="https://github.com/milomg/js-reactivity-benchmark" class="lnk">'
        "milomg/js-reactivity-benchmark</a> · normalized per row to the fastest "
        "framework (1.0×, shorter = faster) · process-isolated, upstream's warm-ups and fastest-of-N (cellx: mean).</text>"
        f'<text x="{PANEL_X}" y="{total_h - 25}" class="tm s95">'
        f"Faded bars exceed {int(MAX_REL)}× (true multiple labeled) · every non-finishing run (DNF) is charged "
        f"the {charge:g}s per-run deadline in the geomean.</text>"
        f'<text x="{PANEL_X}" y="{total_h - 11}" class="tm s95">{last}</text>'
    )


def render_svg_pair(
    rows: Sequence[dict[str, Any]],
    mem: dict[str, dict[str, Any]],
    flag: str = "-O2",
    luau_version: str | None = None,
) -> tuple[str, str, int]:
    """Render `(full_svg, small_svg, total_height)` in memory from parsed rows and memory stats."""
    layout = Layout()
    version = os.environ.get("LUAU_VERSION") if luau_version is None else luau_version
    order, data = group_rows(rows)
    geo, complete_rows = geomeans(order, data)
    frameworks = ranked(geo)
    charge = max(
        (float(r["cap"]) * SUITE_UNITS.get(r["suite"], 1) for g in data.values() for r in g.values()),
        default=8.0,
    )

    canvas = Canvas()
    hero_top = _render_header(canvas, layout, flag, version)
    hero_bottom = _render_hero(canvas, layout, hero_top, frameworks, geo, complete_rows, len(order), charge)
    full_canvas = copy.deepcopy(canvas)

    small_h = int(hero_bottom + 60)
    small_svg = document(canvas.svg() + _render_footer(small_h, charge, False), small_h)

    suites_bottom = _render_suites(full_canvas, layout, hero_bottom, order, data, frameworks)
    memory_bottom = _render_memory(full_canvas, layout, suites_bottom, mem, frameworks)
    total_h = int(memory_bottom + 60)
    full_svg = document(full_canvas.svg() + _render_footer(total_h, charge, True), total_h)
    return full_svg, small_svg, total_h


def render_from_data(
    rows: Sequence[dict[str, Any]],
    mem: dict[str, dict[str, Any]],
    flag: str = "-O2",
    out_path: Path | str = OUT,
    out_small_path: Path | str = OUT_SMALL,
) -> None:
    """Render and write `chart.svg` and `chart-small.svg` from in-memory rows and memory data."""
    full_svg, small_svg, total_h = render_svg_pair(rows, mem, flag=flag)
    Path(out_small_path).write_text(small_svg, encoding="utf-8")
    Path(out_path).write_text(full_svg, encoding="utf-8")
    bench_count = len({(r["suite"], r["test"]) for r in rows})
    print(f"wrote {out_path} ({W}x{total_h}px, {bench_count} benchmarks)")


def main(flag: str = "-O2") -> None:
    """Load `bench/results.json` + `bench/memory.json` and render both SVG charts."""
    rows = json.loads(Path(RESULTS).read_text(encoding="utf-8"))
    mem = load_memory(MEMORY)
    render_from_data(rows, mem, flag=flag)


def _cli(argv: Sequence[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("positional_flag", nargs="?", help="luau flag label for the subtitle (default -O2)")
    ap.add_argument("--flag", default=None, help="luau flag label for the subtitle (default -O2)")
    args = ap.parse_args(argv)
    main(args.flag or args.positional_flag or "-O2")


if __name__ == "__main__":
    _cli()
