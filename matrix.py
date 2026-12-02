#!/usr/bin/env python3
"""matrix.py <ocp-version> [--regions r1,r2,...]

Build the OpenShift-on-AWS ISO region support matrix for one release, as Markdown on stdout.

Inputs (next to this script):
  results/ocp-<version>.tsv   from scan.sh: tag, binary, v2core=<ver>, v1=<ver>
  partitions/                 SDK partition tables, from fetch-partitions.sh
  support-data.yaml           deployments, components, docs support status, bugs, installer gaps

Each cell combines three independent facts:
  - Support: from the docs only (support-data.yaml versions:). Bugs never change it.
  - SDK: whether every component the deployment needs embeds an AWS SDK whose partition table
    knows the region. An unknown region falls back to the standard partition (amazonaws.com).
  - Annotations: bugs in supported configurations, and installer gaps for unsupported regions.

Python rather than jq/awk: it joins the scan TSV, the YAML data and two partition-table formats
(JSON for SDK v2, Go source for v1).
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent


def load_v2(path):
    """[(partition_id, region_regex, explicit_regions)] from an aws-sdk-go-v2 partitions.json."""
    data = json.loads(path.read_text())
    return [(p["id"], p.get("regionRegex", ""), set((p.get("regions") or {}).keys()))
            for p in data["partitions"]]


def load_v1(path):
    """[(partition_id, region_regex, explicit_regions)] from an aws-sdk-go aws/endpoints/defaults.go."""
    out, cur = [], None
    for line in path.read_text().splitlines():
        m = re.match(r'^\tID: +"(aws[^"]*)",', line)
        if m:
            cur = [m.group(1), "", set()]
            out.append(cur)
            continue
        if cur is None:
            continue
        m = re.search(r'regexp\.Compile\("([^"]+)"\)', line)
        if m and not cur[1]:
            cur[1] = m.group(1).replace("\\\\", "\\")
            continue
        # partition-level region list: two tabs, "<region>": endpoints.Region / region{
        m = re.match(r'^\t\t"([a-z0-9-]+)": (region|endpoints\.Region)\{', line)
        if m:
            cur[2].add(m.group(1))
    return [tuple(p) for p in out]


_tables = {}


def table(kind, ver):
    key = (kind, ver)
    if key not in _tables:
        f = HERE / "partitions" / (f"v2-{ver}.json" if kind == "v2" else f"v1-{ver}-defaults.go")
        if not f.exists():
            sys.exit(f"missing partition table {f.name}: run ./fetch-partitions.sh results/*.tsv")
        _tables[key] = load_v2(f) if kind == "v2" else load_v1(f)
    return _tables[key]


def resolve(kind, ver, region):
    """Partition ID the SDK picks for the region, or None when it falls back to 'aws'."""
    for pid, rx, regions in table(kind, ver):
        if region in regions or (rx and re.search(rx, region)):
            return pid
    return None


def expected_partition(region):
    """The region's real partition, from the newest v2 table cached here."""
    newest = sorted((HERE / "partitions").glob("v2-*.json"),
                    key=lambda p: [int(x) for x in re.findall(r"\d+", p.stem)])[-1]
    for pid, rx, regions in load_v2(newest):
        if region in regions or (rx and re.search(rx, region)):
            return pid
    return "?"


def load_scan(version):
    """{tag: [(binary, kind, ver), ...]} for binaries that embed an SDK."""
    f = HERE / "results" / f"ocp-{version}.tsv"
    if not f.exists():
        sys.exit(f"no scan results {f}: run ./scan.sh {version}")
    scan = {}
    for line in f.read_text().splitlines():
        cols = line.split("\t")
        if len(cols) < 4:
            scan.setdefault(cols[0], [])
            continue
        tag, binary, v2, v1 = cols[0], cols[1], cols[2], cols[3]
        for kind, field in (("v2", v2), ("v1", v1)):
            ver = field.split("=", 1)[1]
            if ver != "-":
                scan.setdefault(tag, []).append((binary, kind, ver))
    return scan


def component_status(scan, tag, region, want):
    """('ok'|'gap'|'not scanned', detail)."""
    if tag not in scan:
        return "not scanned", ""
    bad = sorted({f"{kind} {ver}" for _, kind, ver in scan[tag] if resolve(kind, ver, region) != want})
    if bad:
        return "gap", ", ".join(bad)
    return "ok", ""


def applies(item, dep, region, part, minor=None):
    deps = item.get("deployments", [])
    if "all" not in deps and dep not in deps:
        return False
    if minor and "versions" in item and minor not in item["versions"]:
        return False
    if "regions" in item:
        return region in item["regions"]
    if "partitions" in item:
        return part in item["partitions"]
    return True


STATUS_FILL = {"Supported": "#b7e4c7", "Technology Preview": "#fff3cd", "Works, untested": "#d8f3dc",
               "Works with workaround, untested": "#fff1e5", "Needs fix": "#ffebe9"}


def render_svg(version, footer, regions, rows):
    """The deployment table as a standalone SVG. regions: [(region, second header line)];
    rows: [(deployment name, [(status, sdk, annotations), ...])]."""
    from xml.sax.saxutils import escape

    cw, lh, pad = 7.0, 17, 10  # approximate char width and line height at 12px sans-serif

    def width(lines):
        return int(max(len(s) for s in lines) * cw + 2 * pad)

    first = [width(["Deployment"] + [name for name, _ in rows])]
    cols = first + [width([r, p] + [s for _, cells in rows for s in cells[i]])
                    for i, (r, p) in enumerate(regions)]
    head_h, row_h, top = 2 * lh + 2 * pad, 3 * lh + 2 * pad, 2 * lh + 10
    total_w = max(sum(cols) + 1, int(len(footer) * 6.4))
    total_h = top + head_h + row_h * len(rows) + lh + 10
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" '
           f'font-family="-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="12">',
           f'<rect width="{total_w}" height="{total_h}" fill="#ffffff"/>',
           f'<text x="0" y="{lh}" font-size="15" font-weight="bold">'
           f'OpenShift {escape(version)} on AWS ISO regions</text>',
           f'<text x="0" y="{2 * lh}" fill="#555">Docs status where Red Hat supports the region; elsewhere, what should work today</text>']

    def cell(x, y, w, h, lines, fill="#ffffff", styles=()):
        out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="#d0d7de"/>')
        for i, s in enumerate(lines):
            st = styles[i] if i < len(styles) else ""
            out.append(f'<text x="{x + pad}" y="{y + pad + lh * (i + 1) - 4}" {st}>{escape(s)}</text>')

    y = top
    x = 0
    cell(x, y, cols[0], head_h, ["Deployment"], "#f6f8fa", ['font-weight="bold"'])
    x += cols[0]
    for i, (r, p) in enumerate(regions):
        cell(x, y, cols[i + 1], head_h, [r, p], "#f6f8fa", ['font-weight="bold"', 'fill="#555"'])
        x += cols[i + 1]
    for name, cells in rows:
        y += head_h if y == top else row_h
        x = 0
        cell(x, y, cols[0], row_h, [name], "#ffffff", ['font-weight="bold"'])
        x += cols[0]
        for i, (status, sdk, ann) in enumerate(cells):
            sdk_style = ('fill="#b00020"' if sdk.startswith("Fix") else
                         'fill="#9a4b00"' if sdk.startswith("Workaround") else 'fill="#1a7f37"')
            cell(x, y, cols[i + 1], row_h, [status, sdk, ann], STATUS_FILL.get(status, "#ffffff"),
                 ['font-weight="bold"', sdk_style, 'fill="#555"'])
            x += cols[i + 1]
    out.append(f'<text x="0" y="{total_h - 6}" fill="#555" font-size="11">'
               f'{escape(footer)}</text>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("version", help="OCP release, for example 4.22.22")
    ap.add_argument("--regions", help="comma-separated regions (default: support-data.yaml)")
    ap.add_argument("--svg", metavar="FILE",
                    help="also write the deployment table as an SVG image (GitHub can't include one "
                         "Markdown file in another, so the README embeds this image)")
    args = ap.parse_args()

    data = yaml.safe_load((HERE / "support-data.yaml").read_text())
    minor = ".".join(args.version.split(".")[:2])
    vinfo = data["versions"].get(minor)
    if vinfo is None:
        sys.exit(f"support-data.yaml has no versions.\"{minor}\" entry; add the docs support statement first")
    regions = args.regions.split(",") if args.regions else data["regions"]
    scan = load_scan(args.version)
    comps = data["components"]
    parts = {r: expected_partition(r) for r in regions}

    # component x region
    cstat = {(t, r): component_status(scan, t, r, parts[r]) for t in comps for r in regions}

    def needed(dep):
        return [t for t, c in comps.items() if "all" in (c.get("needed_for") or []) or dep in (c.get("needed_for") or [])]

    p = print
    supported_regions = vinfo["supported_regions"]
    p(f"# OpenShift {args.version} on AWS ISO regions: what works today\n")
    p(f"Generated by `matrix.py` from `results/ocp-{args.version}.tsv` and `support-data.yaml`.\n")
    p(f"Red Hat's docs support only {', '.join(supported_regions)} ({vinfo['source'].strip()}). "
      "Those cells show the docs status. Every other cell is a technical assessment of what "
      "should work today, from the AWS SDK check plus the known installer gaps and bugs:\n")
    p("- **Works, untested**: no known blocker; not tested by Red Hat.")
    p("- **Works with workaround, untested**: a known gap has a manual workaround (listed).")
    p("- **Needs fix**: install fails until the listed gaps, bugs or SDK updates are fixed.\n")
    p("Third line: notes (N…, documented requirements) and items that don't block install. "
      "Details for every ID under Annotations.\n")

    def head(r):
        return f"{r} ({parts[r]})" + (", docs: supported" if r in supported_regions else "")

    p("| Deployment | " + " | ".join(head(r) for r in regions) + " |")
    p("|---" * (len(regions) + 1) + "|")
    used_bugs, used_gaps, used_notes, unscanned = [], [], [], set()
    svg_rows = []

    def impact(item, dep, default="blocker"):
        imp = item.get("impact", default)
        return imp.get(dep, default) if isinstance(imp, dict) else imp

    for dep, dinfo in data["deployments"].items():
        cells = []
        svg_cells = []
        for r in regions:
            supported = r in supported_regions
            unscanned |= {t for t in needed(dep) if cstat[(t, r)][0] == "not scanned"}
            found = {"blocker": [], "workaround": [], "minor": [], "note": []}
            for t in needed(dep):
                if cstat[(t, r)][0] == "gap":
                    found[impact(comps[t], dep) if "impact" in comps[t] else "blocker"].append(t)
            for n in vinfo.get("notes", []):
                if applies(n, dep, r, parts[r]):
                    found["note"].append(n["id"])
                    used_notes.append(n) if n not in used_notes else None
            for b in data.get("bugs", []):
                if applies(b, dep, r, parts[r], minor):
                    found[impact(b, dep, "note")].append(b["id"])
                    used_bugs.append(b) if b not in used_bugs else None
            if not supported:  # installer gaps are code that names only the supported regions
                for g in data.get("installer_gaps", []):
                    if applies(g, dep, r, parts[r]):
                        found[impact(g, dep)].append(g["id"])
                        used_gaps.append(g) if g not in used_gaps else None
            if supported:
                status = vinfo["deployments"][dep]
            elif found["blocker"]:
                status = "Needs fix"
            elif found["workaround"]:
                status = "Works with workaround, untested"
            else:
                status = "Works, untested"
            if found["blocker"]:
                line2 = "Fix: " + ", ".join(found["blocker"])
            elif found["workaround"]:
                line2 = "Workaround: " + ", ".join(found["workaround"])
            else:
                line2 = "No known blocker"
            line3 = ", ".join(found["note"] + found["minor"]
                              + (found["workaround"] if found["blocker"] else []))
            cells.append(f"**{status}**<br>{line2}" + (f"<br>{line3}" if line3 else ""))
            svg_cells.append((status, line2, line3))
        p(f"| {dinfo['name']} | " + " | ".join(cells) + " |")
        svg_rows.append((dinfo["name"], svg_cells))

    if args.svg:
        footer = (f"Docs support only {', '.join(supported_regions)} ({vinfo['source'].strip()}). "
                  "Other cells are a technical assessment, not a support statement. IDs: see matrix-"
                  f"{args.version}.md")
        Path(args.svg).write_text(render_svg(
            args.version, footer,
            [(r, f"({parts[r]})" + (", docs: supported" if r in supported_regions else "")) for r in regions],
            svg_rows))

    p("\n## Optional features (SDK check only)\n")
    p("| Feature | Component | " + " | ".join(regions) + " | Workaround |")
    p("|---|---" + "|---" * len(regions) + "|---|")
    for t, c in comps.items():
        if not c.get("feature"):
            continue
        row = []
        for r in regions:
            st, det = cstat[(t, r)]
            row.append({"ok": "OK", "gap": f"gap ({det})", "not scanned": "not scanned"}[st])
        p(f"| {c['feature']} | {t} | " + " | ".join(row) + f" | {c.get('workaround', '').strip()} |")

    p("\n## Components and SDK versions\n")
    p("| Component | Function | SDK in binaries | " + " | ".join(regions) + " |")
    p("|---|---|---" + "|---" * len(regions) + "|")
    for t, c in comps.items():
        sdks = ", ".join(sorted({f"{k} {v}" for _, k, v in scan.get(t, [])})) or (
            "not scanned" if t not in scan else "none")
        row = []
        for r in regions:
            st, _ = cstat[(t, r)]
            row.append({"ok": "OK", "gap": "**falls back to amazonaws.com**", "not scanned": "-"}[st])
        p(f"| {t} | {c['function']} | {sdks} | " + " | ".join(row) + " |")

    def deps_of(item):
        d = item.get("deployments", [])
        return list(data["deployments"]) if "all" in d else d

    def effect_on(item, default, deps):
        """'Blocks ipi, ipi-updns. Workaround for upi-nor53.' plus the item's workaround: text."""
        by = {}
        for dep in deps:
            by.setdefault(impact(item, dep, default), []).append(dep)
        words = {"blocker": "Blocks", "workaround": "Workaround for", "minor": "Doesn't block install for",
                 "note": "Doesn't block install for"}
        txt = ". ".join(f"{words[k]} {'; '.join(data['deployments'][d]['name'] for d in v)}"
                          for k, v in by.items()) + "."
        if item.get("workaround"):
            txt += f" Workaround: {item['workaround'].strip()}"
        return txt

    sdk_blockers = sorted({t for dep in data["deployments"] for t in needed(dep) for r in regions
                           if cstat[(t, r)][0] == "gap"})
    if used_notes or used_bugs or used_gaps or sdk_blockers:
        p("\n## Annotations\n")
    for n in used_notes:
        p(f"- **{n['id']}** (docs): {n['text'].strip()}")
    for t in sdk_blockers:
        gap_regions = [r for r in regions if cstat[(t, r)][0] == "gap"]
        p(f"- **{t}** (SDK gap): its AWS SDK ({cstat[(t, gap_regions[0])][1]}) doesn't know "
          f"{', '.join(gap_regions)} and falls back to amazonaws.com. Fix: update the SDK. "
          + effect_on(comps[t], "blocker", [d for d in data["deployments"] if t in needed(d)]))
    for b in used_bugs:
        p(f"- **{b['id']}** (bug): {b['title']}. {b['status'].strip()} {effect_on(b, 'note', deps_of(b))}")
    for g in used_gaps:
        p(f"- **{g['id']}** (installer gap): {g['title']}. `{g['where']}`. {g['effect'].strip()} "
          + effect_on(g, "blocker", deps_of(g)))
    if unscanned:
        p(f"\nNot scanned for this release (excluded from the SDK check): {', '.join(sorted(unscanned))}. "
          f"Run `./scan.sh {args.version} {' '.join(sorted(unscanned))}`.")


if __name__ == "__main__":
    main()
