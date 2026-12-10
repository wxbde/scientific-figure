#!/usr/bin/env python3
"""manifest_check.py -- validate a figure manifest against the source text.

Purpose: catch the failure modes that make scientific figures wrong BEFORE
drawing anything:

  * entity labels that cannot be traced to the source (hallucinated gene
    names, concentrations, time points, units);
  * relations whose cited evidence sentence does not actually mention both
    endpoint entities;
  * legend entries that do not match the data categories one-to-one;
  * color/marker counts that disagree with the number of categories;
  * arrows whose endpoints do not exist, or relation types outside the
    allowed vocabulary;
  * numeric values without a unit or an explicit source.

Grounding rules (the anti-hallucination core):
  * every entity carries a verbatim `source_term` (or a `label` that is itself
    verbatim). Every content word of that term must occur in the extracted
    text (or in the data table, or be marked `from_figure` for figure OCR).
  * every relation's `source` sentence must mention BOTH endpoint entities by
    at least one content word each. This is a real evidence check, not a
    "field is non-empty" check.

Usage:
  python manifest_check.py --manifest fig.json [--text extracted.txt]
                            [--strict] [--json]

Exit code: 0 pass, 1 error, 2 error(s) only under --strict (warnings).

The check is mechanical: it verifies structure and traceability, not
scientific correctness. Scientific judgement remains with the model/author.
"""
import argparse
import json
import re
import sys

ALLOWED_KINDS = {"schematic", "mechanism", "flowchart", "chart"}
ALLOWED_RELATIONS = {
    "activation", "inhibition", "binding", "transformation", "transport",
    "causal", "temporal", "part_of", "contains", "sequence",
}
ALLOWED_DIRECTIONS = {"->", "-|", "<->", "--", "<-"}
ALLOWED_ENTITY_TYPES = {
    "gene", "protein", "complex", "molecule", "metabolite", "cell", "tissue",
    "organ", "organism", "process", "state", "treatment", "condition",
    "phenotype", "pathway", "subunit", "site", "sample", "reagent",
}
STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "via", "to", "in", "on", "for",
    "with", "into", "by", "from", "as", "at", "between", "that", "which",
    "its", "their", "this", "these", "those", "are", "was", "were", "be",
    "been", "is", "has", "have", "had", "not", "but", "while", "when",
    "also", "then", "thus", "due", "upon", "after", "before", "within",
}

# Controlled display verbs for relation labels. A label drawn from this set is
# considered a canonical annotation and does not need to be verbatim in the
# source (the source sentence still must mention both endpoints).
ALLOWED_VERBS = {
    "activates", "inhibits", "binds", "transports", "forms", "releases",
    "opens", "closes", "promotes", "suppresses", "phosphorylates",
    "dephosphorylates", "cleaves", "converts", "degrades", "translocates",
    "recruits", "blocks", "causes", "induces", "drives", "stimulates",
    "mediates", "ubiquitinates", "sequesters", "competes",
}

issues = []
errors = []


def add(kind, msg, path):
    rec = {"severity": kind, "path": path, "message": msg}
    (errors if kind == "error" else issues).append(rec)


def norm(s):
    s = re.sub(r"[^0-9a-z]+", " ", str(s).lower())
    return re.sub(r"\s+", " ", s).strip()


def content_words(s):
    return [w for w in norm(s).split() if len(w) >= 3 and w not in STOPWORDS]


def loose_in(word, text_norm):
    """word is present in text either verbatim or as a shared >=5-char stem."""
    if not word:
        return False
    if word in text_norm:
        return True
    if len(word) >= 5:
        for tw in text_norm.split():
            if len(tw) >= 5 and (word in tw or tw in word):
                return True
    return False


def term_matches(term, text_norm):
    ws = content_words(term)
    if not ws:
        return True  # nothing checkable (e.g. a single-letter symbol)
    return all(loose_in(w, text_norm) for w in ws)


def entity_term(e):
    return e.get("source_term") or e.get("label") or e.get("alt_label", "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--text", default=None, help="extracted source text file")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    with open(args.manifest, encoding="utf-8") as f:
        m = json.load(f)

    text_norm = None
    if args.text:
        with open(args.text, encoding="utf-8") as f:
            text_norm = norm(f.read())

    fig = m.get("figure", {})
    if not isinstance(fig, dict) or not fig.get("id"):
        add("error", "figure.id missing", "figure.id")
    kind = fig.get("kind", "")
    if kind not in ALLOWED_KINDS:
        add("error", f"figure.kind must be one of {sorted(ALLOWED_KINDS)}",
            "figure.kind")
    if not fig.get("source"):
        add("error", "figure.source (input identifier) missing", "figure.source")
    try:
        if float(fig.get("width_cm", 0)) <= 0 or float(fig.get("height_cm", 0)) <= 0:
            add("error", "width_cm/height_cm must be positive", "figure")
    except (TypeError, ValueError):
        add("error", "width_cm/height_cm must be numbers", "figure")

    entities = m.get("entities", [])
    if kind != "chart" and not entities:
        add("error", "non-chart figure requires >=1 entity", "entities")

    seen_ids = set()
    seen_terms = {}
    for i, e in enumerate(entities):
        p = f"entities[{i}]"
        eid = e.get("id")
        if not eid:
            add("error", "entity id missing", p + ".id")
            continue
        if eid in seen_ids:
            add("error", f"duplicate entity id {eid}", p + ".id")
        seen_ids.add(eid)

        label = e.get("label", "")
        if not label:
            add("error", f"entity {eid} label missing", p + ".label")
        term = entity_term(e)
        term_norm = norm(term)
        if term_norm in seen_terms:
            add("warning", f"entity term {term!r} duplicates {seen_terms[term_norm]}",
                p + ".label")
        seen_terms[term_norm] = eid

        if e.get("type") and e["type"] not in ALLOWED_ENTITY_TYPES:
            add("warning", f"entity type {e['type']!r} not in vocabulary",
                p + ".type")

        src = norm(e.get("source", ""))
        if not src:
            add("error", f"entity {eid} has no source", p + ".source")

        from_fig = e.get("from_figure") is True
        from_data = e.get("from_data") is True
        if text_norm and not from_fig and not from_data:
            if not term_matches(term, text_norm):
                add("error",
                    f"entity label {label!r} (term {term!r}) not traceable to "
                    f"extracted text; set source_term to the verbatim phrase, "
                    f"or mark from_figure=true only for figure-OCR labels",
                    p + ".label")

    relations = m.get("relations", [])
    for i, r in enumerate(relations):
        p = f"relations[{i}]"
        if r.get("from") not in seen_ids:
            add("error", f"relation from={r.get('from')!r} not an entity id",
                p + ".from")
        if r.get("to") not in seen_ids:
            add("error", f"relation to={r.get('to')!r} not an entity id",
                p + ".to")
        rtype = r.get("type", "")
        if rtype not in ALLOWED_RELATIONS:
            add("error", f"relation type {rtype!r} not in vocabulary", p + ".type")
        if r.get("direction") and r["direction"] not in ALLOWED_DIRECTIONS:
            add("error", f"direction {r['direction']!r} invalid", p + ".direction")

        src = norm(r.get("source", ""))
        if not src:
            add("error", "relation has no source", p + ".source")

        # Real evidence check: the cited sentence must mention both endpoints.
        if text_norm and src:
            emap = {e["id"]: e for e in entities}
            for endpoint in ("from", "to"):
                eid = r.get(endpoint)
                e = emap.get(eid)
                if not e:
                    continue
                term = entity_term(e)
                ws = content_words(term)
                if ws and not any(loose_in(w, src) for w in ws):
                    add("error",
                        f"relation source does not mention {endpoint} entity "
                        f"term {term!r}", p + ".source")

        rlabel = r.get("label", "")
        rlabel_norm = norm(rlabel)
        if (rlabel and rlabel_norm not in ALLOWED_VERBS
                and text_norm and not term_matches(rlabel, text_norm)):
            add("warning",
                f"relation label {rlabel!r} is neither a controlled verb nor "
                f"verbatim in the text; prefer a canonical verb", p + ".label")

    groups = m.get("groups", [])
    for i, g in enumerate(groups):
        p = f"groups[{i}]"
        for cid in g.get("contains", []):
            if cid not in seen_ids:
                add("error", f"group contains unknown id {cid}", p + ".contains")
        if not norm(g.get("source", "")):
            add("error", "group has no source", p + ".source")

    # --- data / legend consistency -----------------------------------------
    data = m.get("data")
    if data:
        columns = data.get("columns", [])
        rows = data.get("rows", [])
        legend = data.get("legend", [])
        if len(columns) < 2:
            add("error", "data.columns needs >=2 entries", "data.columns")
        if not rows:
            add("error", "data.rows empty", "data.rows")
        if not norm(data.get("source", "")):
            add("error", "data has no source", "data.source")
        if not str(data.get("unit", "")).strip():
            add("error", "data.unit missing (numbers must carry a unit)",
                "data.unit")

        if legend:
            cat_legend = [str(l.get("category", "")) for l in legend]
            cat_data = [str(r[0]) for r in rows] if rows else []
            if sorted(cat_legend) != sorted(cat_data):
                add("error",
                    f"legend categories {cat_legend} != data categories {cat_data}",
                    "data.legend")
            if len(cat_legend) != len(set(cat_legend)):
                add("error", "duplicate legend categories", "data.legend")
            colors = [l.get("color") for l in legend]
            if len(set(colors)) != len(colors):
                add("error", "duplicate legend colors", "data.legend")
        else:
            add("warning", "chart has no explicit legend mapping", "data.legend")

    result = {
        "manifest": args.manifest,
        "errors": errors,
        "warnings": issues,
        "error_count": len(errors),
        "warning_count": len(issues),
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for e in errors:
            print(f"ERROR {e['path']}: {e['message']}")
        for w in issues:
            print(f"WARN  {w['path']}: {w['message']}")
        print(f"{len(errors)} error(s), {len(issues)} warning(s)")

    if errors:
        return 1
    if args.strict and issues:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
