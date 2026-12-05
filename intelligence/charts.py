"""Chart geometry, computed on the server and drawn as inline SVG by the templates.

Nothing here needs JavaScript to be readable: every chart is a plain SVG with a text summary and a table
view. ``static/js/charts.js`` only adds the hover/focus tooltip. Colours come from CSS (``--viz-*`` tokens in
``static/css/app.css``), so light and dark mode need no code here.

Specs followed: 2px lines, bars at most 24px thick with a 4px rounded data end and a square baseline, hairline
solid grid, one y axis starting at zero, a hit area for every x position that is much bigger than the mark.
"""
from __future__ import annotations

import json
import math

WIDTH = 960  # default drawing width: a full-width card. Pass a smaller width for a narrower card so text keeps its size.
MIN_SCALE = 0.8  # below this the chart scrolls sideways inside its card instead of shrinking its text
MARGIN = {"left": 52, "right": 16, "top": 20, "bottom": 34}
MAX_BAR = 24
BAR_GAP = 2
BAR_RADIUS = 4


def fmt(value) -> str:
    """12345.6 -> "12,346", 4.25 -> "4.25": whole numbers in full (under a million), decimals kept short."""
    if value is None:
        return "–"
    if abs(value - round(value)) < 1e-9 or abs(value) >= 1000:
        return f"{round(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def nice_scale(max_value: float, ticks: int = 4) -> tuple[float, list[float]]:
    """Round axis maximum and tick values from 0, e.g. a maximum of 437 -> (500, [0, 100, ..., 500])."""
    if not max_value or max_value <= 0:
        return 1.0, [0.0, 1.0]
    magnitude = 10 ** math.floor(math.log10(max_value / ticks))
    # The smallest clean step that needs at most ticks + 1 intervals, so the axis hugs the data.
    step = next((m * magnitude for m in (1, 2, 2.5, 5, 10)
                 if math.ceil(max_value / (m * magnitude) - 1e-9) <= ticks + 1), 10 * magnitude)
    count = math.ceil(max_value / step - 1e-9)
    return round(count * step, 10), [round(i * step, 10) for i in range(count + 1)]


def _frame(width: int, height: int, top: float, ticks: list[float]) -> dict:
    plot_w = width - MARGIN["left"] - MARGIN["right"]
    plot_h = height - MARGIN["top"] - MARGIN["bottom"]

    def y_of(value):
        return round(MARGIN["top"] + plot_h * (1 - value / top), 1)

    return {
        "width": width, "min_width": round(width * MIN_SCALE), "height": height, "left": MARGIN["left"],
        "right": width - MARGIN["right"],
        "top": MARGIN["top"], "bottom": height - MARGIN["bottom"], "plot_w": plot_w, "plot_h": plot_h,
        "yticks": [{"y": y_of(t), "label": fmt(t)} for t in ticks], "y_of": y_of,
    }


def _tip(label, rows) -> tuple[str, str]:
    """Tooltip payload (JSON for the data attribute) and the accessible name read on focus."""
    payload = json.dumps({"label": label, "rows": [{"name": n, "value": v, "slot": s} for n, v, s in rows]})
    aria = f"{label}: " + ", ".join(f"{n} {v}" for n, v, _ in rows)
    return payload, aria


def line_chart(labels, series, *, width=WIDTH, height=280, x_tick_every=3, x_ticks=None, unit="", top=None) -> dict:
    """Lines over an ordered x axis (e.g. 24 hours).

    ``series`` is ``[{"name": "Actual", "values": [...], "slot": 1}, ...]``; a value of ``None`` leaves a gap.
    ``x_ticks`` (indexes) overrides ``x_tick_every``.
    """
    n = len(labels)
    peak = max((v for s in series for v in s["values"] if v is not None), default=0)
    top, ticks = nice_scale(top or peak)
    frame = _frame(width, height, top, ticks)
    y_of = frame.pop("y_of")
    step = frame["plot_w"] / max(n - 1, 1)

    def x_of(i):
        return round(frame["left"] + step * i, 1)

    drawn = []
    for s in series:
        commands, pen_down = [], False
        for i, v in enumerate(s["values"]):
            if v is None:
                pen_down = False
                continue
            commands.append(f"{'L' if pen_down else 'M'}{x_of(i)},{y_of(v)}")
            pen_down = True
        drawn.append({"name": s["name"], "slot": s["slot"], "path": " ".join(commands)})

    hits = []
    for i, label in enumerate(labels):
        left = max(frame["left"], x_of(i) - step / 2)
        right = min(frame["right"], x_of(i) + step / 2)
        rows = [(s["name"], fmt(s["values"][i]) + (f" {unit}" if unit and s["values"][i] is not None else ""),
                 s["slot"]) for s in series]
        tip, aria = _tip(label, rows)
        hits.append({"x": round(left, 1), "w": round(right - left, 1), "cx": x_of(i), "tip": tip, "aria": aria})

    every = set(x_ticks) if x_ticks is not None else set(range(0, n, x_tick_every)) | {n - 1}
    xticks = [{"x": x_of(i), "label": labels[i]} for i in sorted(every) if i < n]
    if x_ticks is None and len(xticks) > 1 and xticks[-1]["x"] - xticks[-2]["x"] < step * x_tick_every * 0.6:
        del xticks[-2]  # the last tick would sit on top of its neighbour
    frame.update(series=drawn, hits=hits, xticks=xticks, legend=[s for s in drawn] if len(drawn) > 1 else [],
                 table={"columns": ["", *[s["name"] for s in series]],
                        "rows": [[labels[i], *[fmt(s["values"][i]) for s in series]] for i in range(n)]})
    return frame


def column_chart(labels, values, *, name="Value", width=WIDTH, height=240, x_tick_every=1, unit="", label_max=True,
                 table_label="") -> dict:
    """One series as columns grown from a single baseline. The tallest column carries its value."""
    n = len(labels)
    peak = max((v for v in values if v is not None), default=0)
    top, ticks = nice_scale(peak)
    frame = _frame(width, height, top, ticks)
    y_of = frame.pop("y_of")
    slot = frame["plot_w"] / max(n, 1)
    bar_w = max(1.0, min(MAX_BAR, slot - BAR_GAP)) if slot > BAR_GAP + 1 else max(slot - 1, 1.0)
    baseline = frame["bottom"]
    max_index = max(range(n), key=lambda i: values[i] or 0) if n else None

    hits = []
    for i, (label, v) in enumerate(zip(labels, values)):
        centre = frame["left"] + slot * (i + 0.5)
        x = round(centre - bar_w / 2, 1)
        path = ""
        if v:
            y = y_of(v)
            h = round(baseline - y, 1)
            r = min(BAR_RADIUS, bar_w / 2, h)
            path = (f"M{x},{baseline} L{x},{round(y + r, 1)} Q{x},{y} {round(x + r, 1)},{y} "
                    f"L{round(x + bar_w - r, 1)},{y} Q{round(x + bar_w, 1)},{y} {round(x + bar_w, 1)},{round(y + r, 1)} "
                    f"L{round(x + bar_w, 1)},{baseline} Z")
        tip, aria = _tip(label, [(name, fmt(v) + (f" {unit}" if unit else ""), 1)])
        hits.append({"x": round(frame["left"] + slot * i, 1), "w": round(slot, 1), "cx": round(centre, 1),
                     "tip": tip, "aria": aria, "path": path})
    label_at = None
    if label_max and max_index is not None and values[max_index]:
        label_at = {"x": round(frame["left"] + slot * (max_index + 0.5), 1), "y": round(y_of(values[max_index]) - 6, 1),
                    "text": fmt(values[max_index])}
    xticks = [{"x": round(frame["left"] + slot * (i + 0.5), 1), "label": labels[i]}
              for i in range(0, n, x_tick_every)]
    frame.update(hits=hits, xticks=xticks, max_label=label_at, legend=[],
                 table={"columns": [table_label, name], "rows": [[labels[i], fmt(values[i])] for i in range(n)]})
    return frame


def ranked_bars(items, *, unit="") -> list[dict]:
    """``[(name, value), ...]`` -> bars sorted largest first, each with its share of the largest as a percentage."""
    ranked = sorted(items, key=lambda item: item[1], reverse=True)
    top = ranked[0][1] if ranked else 0
    return [{"name": name, "value": fmt(value), "unit": unit, "pct": round(100 * value / top, 1) if top else 0}
            for name, value in ranked]
