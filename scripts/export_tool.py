#!/usr/bin/env python3
"""export_tool.py -- render editable SVG to PNG/PDF and check export compliance.

Subcommands
-----------
render <file.svg> --out DIR [--dpi 300] [--formats png,pdf]
    Convert an SVG to PNG and/or PDF using the first available backend:
    cairosvg -> svglib+reportlab -> LibreOffice (soffice) -> Inkscape ->
    headless Chromium. Writes the backend used and per-file status.

check <file> [--manifest fig.json] [--target WxH] [--dpi 300] [--json]
    Read-only compliance check. It verifies REAL evidence, not just that a
    file exists:

      SVG : contains real, non-empty <text> (not text-as-path); no leftover
            template placeholders; entity boxes do not overlap, stay inside
            the viewBox, and are not crossed by relation lines; with
            --manifest it also checks entity/relation counts and that every
            entity label actually appears as text in the drawing.
      PNG : pixel dimensions, DPI, and a blank-image test (fraction of
            non-white pixels > 0).
      PDF : page count, embedded fonts, and presence of drawing/text content
            operators (a blank page fails).

The tool never fabricates results: a missing backend or an undecodable file is
reported as an issue, not silently skipped.
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys


def run(cmd, timeout=180):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", "command not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


# ----------------------------------------------------------------------------
# rendering
# ----------------------------------------------------------------------------

def render_svg(svg_path, out_dir, dpi, formats):
    os.makedirs(out_dir, exist_ok=True)
    results = {}
    log_lines = []

    try:
        import cairosvg  # noqa
        if "png" in formats:
            out = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".png")
            cairosvg.svg2png(url=svg_path, write_to=out, dpi=dpi)
            results["png"] = out
        if "pdf" in formats:
            out = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".pdf")
            cairosvg.svg2pdf(url=svg_path, write_to=out)
            results["pdf"] = out
        log_lines.append("backend=cairosvg")
        return results, "\n".join(log_lines)
    except Exception as e:  # noqa
        log_lines.append(f"cairosvg unavailable: {e}")

    try:
        from svglib.svglib import svg2rlg
        from reportlab.graphics import renderPDF, renderPM
        drawing = svg2rlg(svg_path)
        if "pdf" in formats:
            out = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".pdf")
            renderPDF.drawToFile(drawing, out)
            results["pdf"] = out
        if "png" in formats:
            out = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".png")
            renderPM.drawToFile(drawing, out, fmt="PNG", dpi=dpi)
            results["png"] = out
        log_lines.append("backend=svglib")
        return results, "\n".join(log_lines)
    except Exception as e:  # noqa
        log_lines.append(f"svglib unavailable: {e}")

    rc, _, err = run(["soffice", "--headless", "--convert-to",
                      ",".join(formats), "--outdir", out_dir, svg_path])
    if rc == 0:
        base = os.path.splitext(os.path.basename(svg_path))[0]
        for fmt in formats:
            out = os.path.join(out_dir, base + "." + fmt)
            if os.path.exists(out):
                results[fmt] = out
        log_lines.append("backend=soffice")
        return results, "\n".join(log_lines)
    log_lines.append(f"soffice unavailable (rc={rc}): {err.strip()}")

    rc, _, err = run(["inkscape", "--without-gui", svg_path,
                      "--export-type", ",".join(formats),
                      "--export-filename",
                      os.path.join(out_dir, os.path.splitext(
                          os.path.basename(svg_path))[0])])
    if rc == 0:
        base = os.path.splitext(os.path.basename(svg_path))[0]
        for fmt in formats:
            out = os.path.join(out_dir, base + "." + fmt)
            if os.path.exists(out):
                results[fmt] = out
        log_lines.append("backend=inkscape")
        return results, "\n".join(log_lines)
    log_lines.append(f"inkscape unavailable (rc={rc}): {err.strip()}")

    candidates = ["chromium", "chromium-browser", "google-chrome",
                  "chrome", "msedge"]
    chrome = next((c for c in candidates if run(
        ["which", c] if os.name != "nt" else ["where", c])[0] == 0), None)
    if chrome:
        out = os.path.join(out_dir, os.path.splitext(os.path.basename(svg_path))[0] + ".png")
        rc, _, err = run([chrome, "--headless", "--disable-gpu",
                          f"--screenshot={out}",
                          "--window-size=1200,1200",
                          f"file://{os.path.abspath(svg_path)}"])
        if rc == 0 and os.path.exists(out):
            results["png"] = out
            log_lines.append("backend=chromium (png only)")
            return results, "\n".join(log_lines)
        log_lines.append(f"chromium failed (rc={rc}): {err.strip()}")

    return results, "\n".join(log_lines)


# ----------------------------------------------------------------------------
# checks
# ----------------------------------------------------------------------------

PLACEHOLDER_RE = re.compile(
    r"\{\{|\}\}|TODO|FIXME|XXX|Lorem|lorem|placeholder|PLACEHOLDER|\bLabel\b"
    r"|\bEntity\b|\bText here\b|example_|^\s*$")


def segment_intersects_box(x1, y1, x2, y2, bx, by, bw, bh):
    """AABB vs line segment intersection (Liang-Barsky)."""
    xmin, ymin = bx, by
    xmax, ymax = bx + bw, by + bh
    dx = x2 - x1
    dy = y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - xmin), (dx, xmax - x1),
                 (-dy, y1 - ymin), (dy, ymax - y1)):
        if abs(p) < 1e-9:
            if q < 0:
                return False
        else:
            r = q / p
            if p < 0:
                t0 = max(t0, r)
            else:
                t1 = min(t1, r)
            if t0 > t1:
                return False
    return True


def svg_geometry(svg_text):
    vb = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg_text)
    W = float(vb.group(1)) if vb else None
    H = float(vb.group(2)) if vb else None

    # entity boxes: the white-filled rect inside each entity-<id> group
    entities = {}
    for m in re.finditer(
            r'<g id="entity-([^"]+)">(.*?)</g>', svg_text, re.S):
        eid = m.group(1)
        inner = m.group(2)
        rects = re.findall(
            r'<rect x="([-\d.]+)" y="([-\d.]+)" width="([-\d.]+)" '
            r'height="([-\d.]+)"[^>]*fill="#ffffff"', inner)
        if rects:
            x, y, w, h = (float(v) for v in rects[0])
            entities[eid] = (x, y, w, h)

    # relation segments: <line> and <path d="M..L..L..">
    segments = []
    for m in re.finditer(r'<line x1="([-\d.]+)" y1="([-\d.]+)" '
                         r'x2="([-\d.]+)" y2="([-\d.]+)"', svg_text):
        segments.append(tuple(float(v) for v in m.groups()))
    for m in re.finditer(r'<path d="([^"]+)"', svg_text):
        d = m.group(1)
        pts = re.findall(r'[ML]\s*(-?[\d.]+)\s+(-?[\d.]+)', d)
        for i in range(len(pts) - 1):
            segments.append((float(pts[i][0]), float(pts[i][1]),
                             float(pts[i + 1][0]), float(pts[i + 1][1])))

    texts = re.findall(r'<text[^>]*>([^<]*)</text>', svg_text)
    non_empty = [t.strip() for t in texts if t.strip()]
    return W, H, entities, segments, texts, non_empty


def check_svg(path, manifest):
    svg_text = open(path, encoding="utf-8").read()
    out = {"format": "svg", "ok": True, "issues": [],
           "has_text": "<text" in svg_text,
           "raster_only": ("<image" in svg_text and "<text" not in svg_text)}
    W, H, entities, segments, texts, non_empty = svg_geometry(svg_text)
    out["entity_count"] = len(entities)
    out["relation_segments"] = len(segments)
    out["non_empty_texts"] = len(non_empty)
    kind = (manifest or {}).get("figure", {}).get("kind", "")
    # a matplotlib chart has axes/clipPath structure, not entity-<id> groups
    is_chart = bool(re.search(r'clipPath|<g id="axes|xtick|ytick', svg_text))

    if not out["has_text"]:
        out["ok"] = False
        out["issues"].append("SVG has no <text> elements (labels not editable)")
    if out["raster_only"]:
        out["issues"].append("SVG is raster-only (no vector text)")

    # placeholder / empty text evidence (applies to both schematic and chart)
    for t in non_empty:
        if PLACEHOLDER_RE.search(t):
            out["issues"].append(f"placeholder-like text remains: {t!r}")
    if any(not t.strip() for t in texts):
        out["issues"].append("empty <text> element present")

    if not is_chart:
        # schematic-specific real geometry evidence
        if not entities:
            out["ok"] = False
            out["issues"].append("no entity boxes found (empty figure)")
        if not segments and manifest and manifest.get("relations"):
            out["issues"].append("manifest declares relations but none are drawn")
        ids = list(entities)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                ax, ay, aw, ah = entities[ids[i]]
                bx, by, bw, bh = entities[ids[j]]
                if ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah:
                    out["issues"].append(
                        f"entity boxes {ids[i]} and {ids[j]} overlap")
        if W and H:
            for eid, (x, y, w, h) in entities.items():
                if x < 0 or y < 0 or x + w > W or y + h > H:
                    out["issues"].append(f"entity {eid} is outside the viewBox")
        for (x1, y1, x2, y2) in segments:
            attached = set()
            m = 3.0
            for eid, (bx, by, bw, bh) in entities.items():
                if bx - m <= x1 <= bx + bw + m and by - m <= y1 <= by + bh + m:
                    attached.add(eid)
                if bx - m <= x2 <= bx + bw + m and by - m <= y2 <= by + bh + m:
                    attached.add(eid)
            for eid, (bx, by, bw, bh) in entities.items():
                if eid in attached:
                    continue
                pad = 2.0
                if segment_intersects_box(x1, y1, x2, y2, bx - pad, by - pad,
                                          bw + 2 * pad, bh + 2 * pad):
                    out["issues"].append(
                        f"relation line crosses entity box {eid}")

    # manifest round-trip (schematic only)
    if manifest and kind != "chart":
        ment = manifest.get("entities", [])
        if len(ment) != len(entities):
            out["issues"].append(
                f"entity count mismatch: manifest {len(ment)} vs svg {len(entities)}")
        labels_in_svg = " ".join(non_empty)
        for e in ment:
            lab = e.get("label", "")
            if lab and lab not in labels_in_svg:
                out["issues"].append(
                    f"entity label {lab!r} not present in the drawing")

    if out["issues"]:
        out["ok"] = False
    return out


def png_check(path, target, dpi):
    out = {"format": "png", "ok": True, "issues": []}
    with open(path, "rb") as f:
        sig = f.read(8)
        if sig != b"\x89PNG\r\n\x1a\n":
            out["ok"] = False
            out["issues"].append("not a PNG")
            return out
        width = height = None
        ppm = None
        while True:
            ln = f.read(4)
            if len(ln) != 4:
                break
            length = struct.unpack(">I", ln)[0]
            ctype = f.read(4)
            data = f.read(length)
            f.read(4)
            if ctype == b"IHDR":
                width, height = struct.unpack(">II", data[:8])
            elif ctype == b"pHYs":
                px, py, unit = struct.unpack(">IIB", data)
                if unit == 1:
                    ppm = px
    out["width"] = width
    out["height"] = height
    out["dpi"] = round(ppm / 39.3701, 1) if ppm else None

    if target:
        wcm, hcm = target
        exp_w = round(wcm / 2.54 * (out["dpi"] or dpi))
        exp_h = round(hcm / 2.54 * (out["dpi"] or dpi))
        if abs((width or 0) - exp_w) > max(20, exp_w * 0.1):
            out["issues"].append(
                f"width {width}px vs expected ~{exp_w}px for {wcm}cm")
        if abs((height or 0) - exp_h) > max(20, exp_h * 0.1):
            out["issues"].append(
                f"height {height}px vs expected ~{exp_h}px for {hcm}cm")

    # blank-image test (real evidence, not file-size)
    try:
        _cfg = os.path.join(os.path.dirname(os.path.abspath(path)), ".mplcache")
        os.makedirs(_cfg, exist_ok=True)
        os.environ["MPLCONFIGDIR"] = _cfg
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.image as mpimg
        img = mpimg.imread(path)
        if img.ndim >= 3:
            gray = img[..., :3].mean(axis=2)
        else:
            gray = img
        non_white = float((gray < 0.95).mean())
        out["non_white_fraction"] = round(non_white, 4)
        if non_white < 0.001:
            out["ok"] = False
            out["issues"].append("PNG is blank (non-white fraction < 0.001)")
    except Exception as e:  # noqa
        out["issues"].append(f"could not decode PNG for blank test: {e}")

    if out["issues"]:
        out["ok"] = False
    return out


def pdf_check(path):
    out = {"format": "pdf", "ok": True, "issues": []}
    data = open(path, "rb").read()
    out["bytes"] = len(data)
    out["embedded_fonts"] = any(tok in data for tok in
        (b"/FontFile", b"/FontFile2", b"/FontFile3", b"/TrueType",
         b"/Type0", b"/CIDFontType0", b"/Type1C"))
    out["pages"] = max(len(re.findall(rb"/Type\s*/Page[^s]", data)), 1) \
        if data.startswith(b"%PDF") else 0
    if not out["embedded_fonts"]:
        out["ok"] = False
        out["issues"].append("no embedded fonts detected in PDF")
    # content evidence: text or drawing operators must exist
    if not re.search(rb"\b(BT|Tj|TJ|re|m\s|S\s|f\s|Do\s)", data):
        out["ok"] = False
        out["issues"].append("no drawing/text content operators found "
                            "(blank page)")
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render")
    r.add_argument("svg")
    r.add_argument("--out", required=True)
    r.add_argument("--dpi", type=int, default=300)
    r.add_argument("--formats", default="png,pdf")

    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--manifest", default=None)
    c.add_argument("--target", default=None,
                   help="target physical size as WxH in cm, e.g. 8.6x6.0")
    c.add_argument("--dpi", type=int, default=300)
    c.add_argument("--json", action="store_true")

    args = ap.parse_args()

    if args.cmd == "render":
        formats = [x for x in args.formats.split(",") if x]
        results, log = render_svg(args.svg, args.out, args.dpi, formats)
        missing = [f for f in formats if f not in results]
        status = "ok" if not missing else "partial"
        report = {"status": status, "outputs": results,
                  "missing": missing, "log": log}
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if status == "ok" else 1

    if args.cmd == "check":
        manifest = None
        if args.manifest:
            with open(args.manifest, encoding="utf-8") as f:
                manifest = json.load(f)
        target = None
        if args.target:
            try:
                w, h = args.target.lower().replace("cm", "").split("x")
                target = (float(w), float(h))
            except ValueError:
                print("invalid --target (use WxH, e.g. 8.6x6.0)")
                return 2
        ext = os.path.splitext(args.file)[1].lower().lstrip(".")
        if ext == "svg":
            result = check_svg(args.file, manifest)
        elif ext == "png":
            result = png_check(args.file, target, args.dpi)
        elif ext == "pdf":
            result = pdf_check(args.file)
        else:
            result = {"format": ext, "ok": False,
                      "issues": [f"unsupported format: {ext}"]}
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            for k, v in result.items():
                print(f"{k}: {v}")
        return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
