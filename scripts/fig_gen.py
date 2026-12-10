#!/usr/bin/env python3
"""fig_gen.py -- manifest-driven scientific figure generator.

Reads a figure manifest (JSON) and produces:

  * schematic / mechanism / flowchart : a layered, editable SVG (the primary
    editable source) with real <text> elements, named <g> layers and entity
    groups, plus semantic arrow markers (activation ->, inhibition -|,
    binding --). Layout is computed from the relation graph (topological
    layering), so chains and branches are placed without entities being
    drawn on top of each other.

  * chart                            : an editable SVG (text kept as text),
    a 300-dpi PNG and a PDF with embedded TrueType fonts, all from one
    matplotlib Figure so the exports match the source. Also writes a
    <id>_data.csv next to the chart for data-level editing.

The manifest is the single source of truth: every label, arrow, number and
color is declared there with a `source` field. This script does not invent any
content -- it only draws what the manifest states.

Usage:
  python fig_gen.py --manifest fig.json --out outdir [--style presets.json]
"""
import argparse
import json
import math
import os
import sys

ARROW_TYPES = {
    "activation": "arrow",
    "inhibition": "bar",
    "binding": "none",
    "transformation": "arrow",
    "transport": "arrow",
    "causal": "arrow",
    "temporal": "arrow",
    "part_of": "none",
    "contains": "none",
    "sequence": "arrow",
}

# relation types that carry a flow direction (used for topological layering)
FLOW_TYPES = {
    "activation", "inhibition", "transport", "transformation", "causal",
    "temporal", "sequence",
}

DEFAULT_TEXT_STYLE = {
    "font_family": "DejaVu Sans, Arial, sans-serif",
    "label_size": 24.0,      # units in the 100-per-cm viewBox
    "badge_size": 16.0,
    "title_size": 28.0,
    "relation_label_size": 17.0,
}

ENTITY_H = 52.0
MIN_ENTITY_W = 110.0


def svg_escape(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def estimate_text_width(text, size):
    return max(len(str(text)) * size * 0.62, size * 2.0)


def compute_layers(entities, relations, order):
    """Return {id: layer} via topological layering; fall back to order for
    entities with no flow edges."""
    ids = [e["id"] for e in entities]
    emap = {e["id"]: e for e in entities}
    adj = {i: [] for i in ids}
    indeg = {i: 0 for i in ids}
    has_flow = False
    for r in relations:
        a, b = r.get("from"), r.get("to")
        if r.get("type") in FLOW_TYPES and a in adj and b in adj:
            adj[a].append(b)
            indeg[b] += 1
            has_flow = True
    if not has_flow:
        # no directional flow: use the declared order as a single flow row
        return {i: idx for idx, i in enumerate(order) if i in emap}

    from collections import deque
    layer = {i: 0 for i in ids}
    q = deque([i for i in ids if indeg[i] == 0])
    placed = set()
    while q:
        u = q.popleft()
        placed.add(u)
        for v in adj[u]:
            layer[v] = max(layer[v], layer[u] + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)
    # cycle members (should be rare in a properly authored figure): assign
    # them after the deepest placed layer, in declared order.
    rest = [i for i in ids if i not in placed]
    if rest:
        base = max(layer.values(), default=0) + 1
        for k, i in enumerate(rest):
            layer[i] = base + k

    # Cofactor pull: a flow-source node whose outgoing targets are >=2 layers
    # away is a reaction cofactor (e.g. A + B -> C); place it one layer before
    # its nearest target so it sits next to its reaction partner.
    has_in = {i: False for i in ids}
    for a in adj:
        for b in adj[a]:
            has_in[b] = True
    for i in ids:
        if not has_in[i] and adj[i]:
            nearest = min(layer[v] for v in adj[i])
            if nearest >= 2:
                layer[i] = nearest - 1
    return layer


def compute_positions(entities, relations, groups, layout, W, H, text_style):
    emap = {e["id"]: e for e in entities}
    order = layout.get("order") or [e["id"] for e in entities]
    arrangement = layout.get("arrangement", "left_to_right")

    layers = compute_layers(entities, relations, order)
    # group entity ids by layer, ordered by declared order within a layer
    by_layer = {}
    for e in entities:
        by_layer.setdefault(layers[e["id"]], []).append(e["id"])
    layer_keys = sorted(by_layer.keys())
    for k in layer_keys:
        by_layer[k].sort(key=lambda i: order.index(i) if i in order else 1e9)

    # entity box sizes
    box_w = {}
    for e in entities:
        lab = e.get("label", e["id"])
        box_w[e["id"]] = min(
            estimate_text_width(lab, text_style["label_size"]) + 32.0,
            320.0)

    margin = 44.0
    v_gap = 26.0

    if arrangement == "top_down":
        # layers become rows (top -> bottom); entities within a row span left-right
        col_widths = []
        for k in layer_keys:
            col_widths.append(max(box_w[i] for i in by_layer[k]))
        h_gap = 34.0
        total_w = sum(col_widths) + h_gap * (len(layer_keys) - 1) + 2 * margin
        # vertical: one row per layer
        row_h = ENTITY_H + v_gap
        total_h = row_h * len(layer_keys) - v_gap + 2 * margin
        x0 = (W - total_w) / 2.0 + margin
        y0 = (H - total_h) / 2.0 + margin
        pos = {}
        for li, k in enumerate(layer_keys):
            x_cursor = x0
            for i in by_layer[k]:
                w = box_w[i]
                pos[i] = (x_cursor + w / 2.0, y0 + li * row_h)
                x_cursor += w + h_gap
            x0 += col_widths[li] + h_gap
        return pos, box_w, by_layer, layer_keys, layers

    # left_to_right (default): layers become columns; entities stack vertically
    col_widths = [max(box_w[i] for i in by_layer[k]) for k in layer_keys]
    max_rows = max(len(by_layer[k]) for k in layer_keys)
    col_gap = 46.0
    total_w = sum(col_widths) + col_gap * (len(layer_keys) - 1) + 2 * margin
    # shrink column gap if the canvas is too narrow
    if total_w > W and len(layer_keys) > 1:
        col_gap = max(26.0, (W - 2 * margin - sum(col_widths)) / (len(layer_keys) - 1))
        total_w = sum(col_widths) + col_gap * (len(layer_keys) - 1) + 2 * margin
    total_h = max_rows * (ENTITY_H + v_gap) - v_gap + 2 * margin

    pos = {}
    x_cursor = margin + max(0.0, (W - total_w) / 2.0)
    for k in layer_keys:
        col_w = col_widths[layer_keys.index(k)]
        col_ids = by_layer[k]
        col_h = len(col_ids) * (ENTITY_H + v_gap) - v_gap
        y_cursor = (H - col_h) / 2.0
        for i in col_ids:
            pos[i] = (x_cursor + col_w / 2.0, y_cursor)
            y_cursor += ENTITY_H + v_gap
        x_cursor += col_w + col_gap
    return pos, box_w, by_layer, layer_keys, layers


def build_svg(fig, entities, relations, groups, layout, style):
    w_cm = float(fig.get("width_cm", 8.6))
    h_cm = float(fig.get("height_cm", 6.0))
    W = int(round(w_cm * 100.0))
    H = int(round(h_cm * 100.0))
    text_style = dict(DEFAULT_TEXT_STYLE)
    text_style.update(style.get("text", {}))
    entity_style = {"fill": "#ffffff", "stroke": "#2b2b2b",
                    "stroke_width": 1.5, "label_fill": "#1a1a1a"}
    entity_style.update(style.get("entity", {}))

    emap = {e["id"]: e for e in entities}
    pos, box_w, by_layer, layer_keys, layers = compute_positions(
        entities, relations, groups, layout, W, H, text_style)

    def box_contains(px, py, rect):
        gx, gy, gxe, gye = rect[:4]
        return gx <= px <= gxe and gy <= py <= gye

    # group rectangles (containment) behind their members
    group_rects = []      # (x, y, w, h, group) to draw as a single boundary
    group_accents = []    # member ids to accent individually (distributed group)
    warnings = []
    for g in groups:
        members = [eid for eid in g.get("contains", []) if eid in pos]
        if not members:
            continue
        xs = [pos[m][0] - box_w[m] / 2.0 for m in members]
        xe = [pos[m][0] + box_w[m] / 2.0 for m in members]
        ys = [pos[m][1] - ENTITY_H / 2.0 for m in members]
        ye = [pos[m][1] + ENTITY_H / 2.0 for m in members]
        pad = 34.0
        rect = (min(xs) - pad, min(ys) - pad, max(xe) + pad, max(ye) + pad)
        member_layers = {layers[m] for m in members}
        # false-containment guard: a single boundary is drawn only when it does
        # not swallow any non-member entity center and members are contiguous.
        non_members_inside = [
            eid for eid in pos if eid not in members
            and box_contains(pos[eid][0], pos[eid][1], rect)
        ]
        if len(member_layers) == 1 and not non_members_inside:
            group_rects.append(rect + (g,))
        else:
            group_accents.extend(members)
            warnings.append(
                f"group '{g.get('label', g.get('id'))}' spans non-contiguous "
                f"layers or would enclose unrelated entities; members are "
                f"accented individually instead of one boundary")

    svg = []
    svg.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w_cm}cm" '
               f'height="{h_cm}cm" viewBox="0 0 {W} {H}" '
               f'font-family="{svg_escape(text_style["font_family"])}">')
    svg.append("  <defs>")
    svg.append('    <marker id="arrowhead" markerWidth="10" markerHeight="7" '
               'refX="9" refY="3.5" orient="auto">')
    svg.append('      <polygon points="0 0, 10 3.5, 0 7" fill="#2b2b2b"/>')
    svg.append("    </marker>")
    svg.append('    <marker id="barhead" markerWidth="10" markerHeight="10" '
               'refX="9" refY="5" orient="auto">')
    svg.append('      <line x1="1" y1="0" x2="1" y2="10" stroke="#2b2b2b" stroke-width="2"/>')
    svg.append("    </marker>")
    svg.append("  </defs>")

    svg.append('  <g id="layer-background">')
    svg.append(f'    <rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>')
    svg.append('  </g>')

    svg.append('  <g id="layer-title">')
    title = fig.get("title")
    if title:
        svg.append(f'    <text x="{W/2.0}" y="{text_style["title_size"]*0.9}" '
                   f'font-size="{text_style["title_size"]}" text-anchor="middle" '
                   f'font-weight="bold" fill="#111111">{svg_escape(title)}</text>')
    panel = fig.get("panel")
    if panel:
        svg.append(f'    <text x="{text_style["title_size"]*0.5}" '
                   f'y="{text_style["title_size"]*1.3}" '
                   f'font-size="{text_style["title_size"]*1.15}" '
                   f'font-weight="bold" fill="#111111">{svg_escape(panel)}</text>')
    svg.append('  </g>')

    svg.append('  <g id="layer-groups">')
    for (gx, gy, gxe, gye, g) in group_rects:
        svg.append(f'    <rect x="{gx:.1f}" y="{gy:.1f}" width="{gxe-gx:.1f}" '
                   f'height="{gye-gy:.1f}" rx="12" ry="12" fill="none" '
                   f'stroke="#777777" stroke-width="1.2" stroke-dasharray="6,4"/>')
        svg.append(f'    <text x="{gx+8:.1f}" y="{gy+text_style["badge_size"]+6:.1f}" '
                   f'font-size="{text_style["badge_size"]}" fill="#555555">'
                   f'{svg_escape(g.get("label", g.get("id", "")))}</text>')
    svg.append('  </g>')

    svg.append('  <g id="layer-relations">')
    for r in relations:
        a = emap.get(r.get("from"))
        b = emap.get(r.get("to"))
        if not a or not b or a["id"] not in pos or b["id"] not in pos:
            continue
        ax, ay = pos[a["id"]]
        bx, by = pos[b["id"]]
        marker_type = ARROW_TYPES.get(r.get("type"), "arrow")
        marker = "" if marker_type == "none" else f' marker-end="url(#{marker_type}head)"'
        if abs(bx - ax) >= abs(by - ay):
            # horizontal-dominant: elbow routing (out right -> vertical -> in left)
            x1 = ax + box_w[a["id"]] / 2.0
            x2 = bx - box_w[b["id"]] / 2.0
            midx = (x1 + x2) / 2.0
            d = (f'M {x1:.1f} {ay:.1f} L {midx:.1f} {ay:.1f} '
                 f'L {midx:.1f} {by:.1f} L {x2:.1f} {by:.1f}')
            svg.append(f'    <path d="{d}" fill="none" stroke="#2b2b2b" '
                       f'stroke-width="1.6"{marker}/>')
            rlabel = r.get("label")
            if rlabel:
                svg.append(f'    <text x="{midx:.1f}" y="{(ay+by)/2.0-5:.1f}" '
                           f'font-size="{text_style["relation_label_size"]}" '
                           f'text-anchor="middle" fill="#444444">{svg_escape(rlabel)}</text>')
        else:
            x1, x2 = ax, bx
            y1 = ay + ENTITY_H / 2.0
            y2 = by - ENTITY_H / 2.0
            svg.append(f'    <line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                       f'stroke="#2b2b2b" stroke-width="1.6"{marker}/>')
            rlabel = r.get("label")
            if rlabel:
                svg.append(f'    <text x="{(x1+x2)/2.0+8:.1f}" y="{(y1+y2)/2.0:.1f}" '
                           f'font-size="{text_style["relation_label_size"]}" '
                           f'text-anchor="middle" fill="#444444">{svg_escape(rlabel)}</text>')
    svg.append('  </g>')

    svg.append('  <g id="layer-entities">')
    accent_set = set(group_accents)
    for e in entities:
        eid = e["id"]
        if eid not in pos:
            continue
        x, y = pos[eid]
        w = box_w[eid]
        label = e.get("label", eid)
        etype = e.get("type", "")
        svg.append(f'    <g id="entity-{svg_escape(eid)}">')
        if eid in accent_set:
            svg.append(f'      <rect x="{x-w/2.0-5:.1f}" y="{y-ENTITY_H/2.0-5:.1f}" '
                       f'width="{w+10:.1f}" height="{ENTITY_H+10:.1f}" rx="10" ry="10" '
                       f'fill="none" stroke="#d0782a" stroke-width="1.2" '
                       f'stroke-dasharray="4,3"/>')
        svg.append(f'      <rect x="{x-w/2.0:.1f}" y="{y-ENTITY_H/2.0:.1f}" '
                   f'width="{w:.1f}" height="{ENTITY_H:.1f}" rx="8" ry="8" '
                   f'fill="{entity_style["fill"]}" stroke="{entity_style["stroke"]}" '
                   f'stroke-width="{entity_style["stroke_width"]}"/>')
        ls = text_style["label_size"]
        y_label = y + ls * 0.36
        if etype:
            svg.append(f'      <text x="{x:.1f}" y="{y-ls*0.30:.1f}" '
                       f'font-size="{text_style["badge_size"]}" text-anchor="middle" '
                       f'fill="#777777" font-style="italic">{svg_escape(etype)}</text>')
            y_label = y + ls * 0.72
        svg.append(f'      <text x="{x:.1f}" y="{y_label:.1f}" '
                   f'font-size="{ls}" text-anchor="middle" '
                   f'fill="{entity_style["label_fill"]}">{svg_escape(label)}</text>')
        svg.append('    </g>')
    svg.append('  </g>')

    svg.append('  <g id="layer-legend">')
    svg.append('  </g>')
    svg.append('</svg>')
    return "\n".join(svg), warnings


# ----------------------------------------------------------------------------
# Chart mode (matplotlib)
# ----------------------------------------------------------------------------

def build_chart(fig, data, out_dir, style):
    import os as _os
    # Keep matplotlib's font/config cache in the (already writable) output
    # directory so chart generation works in sandboxed or read-only-home
    # environments without permission errors.
    _cfg = _os.path.join(out_dir, ".mplcache")
    _os.makedirs(_cfg, exist_ok=True)
    _os.environ["MPLCONFIGDIR"] = _cfg
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches
    from matplotlib.ticker import MaxNLocator

    matplotlib.rcParams["svg.fonttype"] = "none"
    matplotlib.rcParams["pdf.fonttype"] = 42

    fig_id = fig.get("id", "chart")
    chart_type = data.get("chart_type", "bar")
    columns = data.get("columns", [])
    rows = data.get("rows", [])
    unit = data.get("unit", "")
    legend = data.get("legend", [])

    if len(columns) < 2 or not rows:
        raise ValueError("chart data requires >=2 columns and >=1 row")

    width_cm = float(fig.get("width_cm", 8.6))
    height_cm = float(fig.get("height_cm", 5.5))
    fig_obj, ax = plt.subplots(figsize=(width_cm / 2.54, height_cm / 2.54))

    cats = [str(r[0]) for r in rows]
    n_series = len(columns) - 1
    series_palette = ["#4477AA", "#EE6677", "#228833", "#CCBB44",
                      "#66CCEE", "#AA3377", "#BBBBBB"]

    legend_by_cat = {str(l.get("category")): l for l in legend}
    if legend:
        missing = [c for c in cats if c not in legend_by_cat]
        extra = [c for c in legend_by_cat if c not in cats]
        if missing or extra:
            raise ValueError(
                f"legend/data mismatch: missing={missing} extra={extra}")

    if chart_type == "bar":
        import numpy as np
        n = len(cats)
        x = np.arange(n)
        width = 0.8 / max(n_series, 1)
        offsets = np.linspace(-0.8 / 2 + width / 2, 0.8 / 2 - width / 2, n_series)
        for s in range(n_series):
            vals = [r[1 + s] for r in rows]
            if n_series == 1 and legend:
                color = [legend_by_cat[c].get("color", "#4477AA") for c in cats]
            else:
                color = series_palette[s % len(series_palette)]
            ax.bar(x + offsets[s], vals, width, color=color,
                   label=columns[1 + s])
        ax.set_xticks(x)
        ax.set_xticklabels(cats, rotation=0)
    elif chart_type == "line":
        for s in range(n_series):
            vals = [r[1 + s] for r in rows]
            ax.plot(cats, vals, marker="o", markersize=4, linewidth=1.6,
                    color=series_palette[s % len(series_palette)],
                    label=columns[1 + s])
    elif chart_type == "scatter":
        # scatter needs numeric x: use the category index, label with categories
        import numpy as np
        x = np.arange(len(cats))
        for s in range(n_series):
            vals = [r[1 + s] for r in rows]
            ax.scatter(x, vals, s=60,
                       color=series_palette[s % len(series_palette)],
                       label=columns[1 + s])
        ax.set_xticks(x)
        ax.set_xticklabels(cats)
    else:
        raise ValueError(f"unsupported chart_type: {chart_type}")

    title = fig.get("title")
    if title:
        ax.set_title(title, fontsize=10)
    ylabel = data.get("ylabel")
    if not ylabel:
        if n_series == 1:
            ylabel = f"{columns[1]} ({unit})" if unit else columns[1]
        else:
            ylabel = unit or "value"
    ax.set_ylabel(ylabel, fontsize=9)
    ax.set_xlabel(columns[0], fontsize=9)
    ax.tick_params(labelsize=8)
    ax.yaxis.set_major_locator(MaxNLocator(integer=False))
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    # legend: category->color for single series; series names for multi-series
    if n_series == 1 and legend:
        handles = [mpatches.Patch(color=legend_by_cat[c].get("color", "#4477AA"),
                                  label=c) for c in cats]
        ax.legend(handles=handles, fontsize=8, frameon=False)
    elif n_series > 1:
        ax.legend(fontsize=8, frameon=False)

    fig_obj.tight_layout()

    out = {}
    for ext in ("svg", "png", "pdf"):
        path = os.path.join(out_dir, f"{fig_id}.{ext}")
        kwargs = {}
        if ext == "png":
            kwargs["dpi"] = int(data.get("dpi", 300))
        fig_obj.savefig(path, **kwargs)
        out[ext] = path
    plt.close(fig_obj)

    csv_path = os.path.join(out_dir, f"{fig_id}_data.csv")
    with open(csv_path, "w", encoding="utf-8") as f:
        f.write(",".join(str(c) for c in columns) + "\n")
        for r in rows:
            f.write(",".join(str(c) for c in r) + "\n")
    out["csv"] = csv_path
    return out


# ----------------------------------------------------------------------------
# entry
# ----------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Manifest-driven figure generator")
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--style", default=None)
    args = ap.parse_args()

    with open(args.manifest, encoding="utf-8") as f:
        m = json.load(f)
    os.makedirs(args.out, exist_ok=True)

    style = {}
    if args.style and os.path.exists(args.style):
        with open(args.style, encoding="utf-8") as f:
            style = json.load(f)

    fig = m.get("figure", {})
    kind = fig.get("kind", "schematic")

    produced = {}
    warnings = []
    if kind == "chart":
        produced = build_chart(fig, m.get("data", {}), args.out, style)
    else:
        svg_text, warnings = build_svg(
            fig, m.get("entities", []), m.get("relations", []),
            m.get("groups", []), m.get("layout", {}), style)
        svg_path = os.path.join(args.out, f"{fig.get('id', 'figure')}.svg")
        with open(svg_path, "w", encoding="utf-8") as f:
            f.write(svg_text)
        produced["svg"] = svg_path

    print(json.dumps({"status": "ok", "kind": kind, "outputs": produced,
                      "warnings": warnings}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
