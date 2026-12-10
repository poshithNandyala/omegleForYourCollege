#!/usr/bin/env python3
"""Consistency audit for the Rubaru report (run from any directory).

Checks, without needing a TeX installation:
  1. every \\cite key exists in Ref.bib, and every Ref.bib entry is cited;
  2. every \\ref/\\eqref/\\pageref target has a \\label, and no label is defined twice;
  3. \\begin/\\end environments and braces balance in each .tex file;
  4. every \\include/\\input target and every \\includegraphics image exists
     (\\screenshotplaceholder images may be absent: the macro falls back);
  5. every Chapter 5 plot coordinate and benchmark table value equals the
     recorded value in test_reports/phase1_metrics.json (rounded as printed).

Exit status is 0 when all checks pass. Usage:
    python3 BTech_Proj_Report_Format/tools/check_report.py
"""
import json
import re
import sys
from pathlib import Path

REPORT = Path(__file__).resolve().parents[1]
REPO = REPORT.parent
METRICS = REPO / "test_reports" / "phase1_metrics.json"

problems = []


def fail(msg):
    problems.append(msg)


def strip_comments(text):
    # Remove % comments that are not escaped (\%).
    return re.sub(r"(?<!\\)%.*", "", text)


tex_files = sorted(p for p in REPORT.rglob("*.tex"))
sources = {p: strip_comments(p.read_text(encoding="utf-8")) for p in tex_files}
alltex = "\n".join(sources.values())

# 1. Citations ------------------------------------------------------------
bib_text = (REPORT / "Ref.bib").read_text(encoding="utf-8")
bib_keys = re.findall(r"^@\w+\{([^,\s]+),", bib_text, flags=re.M)
dupe_bib = {k for k in bib_keys if bib_keys.count(k) > 1}
if dupe_bib:
    fail(f"duplicate Ref.bib keys: {sorted(dupe_bib)}")
cited = set()
for group in re.findall(r"\\(?:no)?cite[tp]?\*?(?:\[[^\]]*\])*\{([^}]*)\}", alltex):
    cited.update(k.strip() for k in group.split(",") if k.strip())
missing = sorted(cited - set(bib_keys))
unused = sorted(set(bib_keys) - cited)
if missing:
    fail(f"cited but not in Ref.bib: {missing}")
if unused:
    fail(f"in Ref.bib but never cited: {unused}")

# 2. Labels and references --------------------------------------------------
labels = re.findall(r"\\label\{([^}]*)\}", alltex)
# \screenshotplaceholder{file}{caption}{label} creates a label through the macro.
labels += re.findall(r"\\screenshotplaceholder\{[^}]*\}\{(?:[^{}]|\{[^{}]*\})*\}\{([^}]*)\}", alltex)
legend_names = re.findall(r"legend to name=([^,\]\s]+)", alltex)
labels = [l for l in labels if not l.startswith("#")]  # skip macro parameters (\label{#3})
dupe_labels = sorted({l for l in labels if labels.count(l) > 1})
if dupe_labels:
    fail(f"labels defined more than once: {dupe_labels}")
refs = set()
for group in re.findall(r"\\(?:eq|page|auto)?ref\*?\{([^}]*)\}", alltex):
    refs.update(r.strip() for r in group.split(","))
undefined = sorted(r for r in refs if r not in labels and r not in legend_names)
if undefined:
    fail(f"\\ref targets without a \\label: {undefined}")
unreferenced = sorted(set(labels) - refs)

# 3. Environment and brace balance -----------------------------------------
for path, text in sources.items():
    body = re.sub(r"\\begin\{lstlisting\}.*?\\end\{lstlisting\}", "", text, flags=re.S)
    stack = []
    for kind, name in re.findall(r"\\(begin|end)\{([^}]*)\}", body):
        if kind == "begin":
            stack.append(name)
        elif not stack or stack.pop() != name:
            fail(f"{path.relative_to(REPO)}: \\end{{{name}}} does not match")
            break
    else:
        if stack:
            fail(f"{path.relative_to(REPO)}: unclosed environments {stack}")
    plain = re.sub(r"\\[{}]", "", body)
    if plain.count("{") != plain.count("}"):
        fail(f"{path.relative_to(REPO)}: {plain.count('{')} '{{' vs {plain.count('}')} '}}'")

# 4. Included files and images ---------------------------------------------
main = sources[REPORT / "main.tex"]
for target in re.findall(r"\\(?:include|input)\{([^}]*)\}", main):
    candidate = REPORT / (target if target.endswith(".tex") else target + ".tex")
    if not candidate.exists():
        fail(f"main.tex includes missing file {target}")
for image in re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}#]*)\}", alltex):
    if not (REPORT / image).exists() and not list(REPORT.glob(image + ".*")):
        fail(f"image not found: {image}")

# 5. Chapter 5 numbers against the recorded benchmark ----------------------
ch5 = sources[REPORT / "Chapters" / "Chapter5.tex"]
d = json.loads(METRICS.read_text(encoding="utf-8"))
mm = d["matchmaking"]["scenarios"]
SC = ["cross_college_uniform", "cross_college_skewed", "same_college_uniform"]
PANELS = ["engine/in_memory", "engine/redis", "http_api/in_memory", "http_api/redis"]
NS = ["100", "500", "1000", "2000"]
r1 = lambda x: f"{x:.1f}"
checked = 0


def expect(fragment, where):
    global checked
    checked += 1
    if fragment not in ch5:
        fail(f"Chapter 5 is missing measured value {fragment!r} ({where})")


for p in PANELS:
    for sc in SC:
        lat = [mm[sc]["results"][p][n]["pairing_request_latency"] for n in NS]
        thr = [mm[sc]["results"][p][n]["throughput"]["pairs_per_second_median"] for n in NS]
        coords = " ".join(
            f"({n},{r1(round(l['p50'], 1))}) +- (0,{r1(round(l['p95'], 1) - round(l['p50'], 1))})"
            for n, l in zip(NS, lat))
        expect(coords, f"latency plot {p} {sc}")
        expect(" ".join(f"({n},{r1(t)})" for n, t in zip(NS, thr)), f"throughput plot {p} {sc}")
        expect(" & ".join(f"{r1(l['p50'])} / {r1(l['p95'])}" for l in lat) + r" \\", f"latency table {p} {sc}")
        expect(" & ".join(r1(t) for t in thr) + r" \\", f"throughput table {p} {sc}")
    r = mm["cross_college_uniform"]["results"][p]["1000"]
    expect(" & ".join([r1(r["enqueue_or_wait_request_latency"]["p50"]),
                       r1(r["pending_pickup_request_latency"]["p50"]),
                       r1(r["pairing_request_latency"]["p50"]),
                       r1(r["throughput"]["requests_per_second_median"])]) + r" \\", f"breakdown {p}")

runs = [run for sc in SC for p in PANELS for n in NS for run in mm[sc]["results"][p][n]["runs"]]
expect(f"{len(runs)} runs", "run count")
expect(f"{sum(x['invariants']['pairs_formed'] for x in runs):,}", "pairs formed")
expect(f"{sum(x['invariants']['users_matched'] for x in runs):,}", "users matched")
for key in ("duplicate_call_ids", "request_errors"):
    if sum(x["invariants"][key] for x in runs):
        fail(f"benchmark recorded non-zero {key}; Chapter 5 says 0")

for ctx in ("chat", "bio"):
    c = d["moderation"]["contexts"][ctx]
    cm = c["confusion_matrix"]
    expect(" & ".join(str(cm[k]) for k in ("tp", "fp", "tn", "fn")) + " & " +
           " & ".join(f"{c[k]:.4f}" for k in ("accuracy", "precision", "recall", "f1")), f"moderation {ctx}")

st = d["stun_turn"]
for key, label in [("binding_request_encode", "Binding"), ("allocate_request_encode_with_message_integrity", "Allocate encode"),
                   ("md5_key_derivation_plus_allocate_encode", "MD5"), ("error_response_decode_401_challenge", "401"),
                   ("ice_server_url_parse", "URL parse")]:
    v = st["encode_decode"][key]
    expect(f"{v['p50']:.1f}\\,ns & {v['p95']:.1f}\\,ns & {v['ops_per_second_at_p50']:,}", label)
for key in ("stun_binding", "turn_allocate_handshake_3_messages"):
    v = st["loopback_probe_round_trip"][key]
    expect(f"{v['p50']:.3f}\\,ms & {v['p95']:.3f}\\,ms", key)
b = d["block_cache"]["cache_hit"]
expect(f"{b['p50']:.1f}\\,ns & {b['p95']:.1f}\\,ns & {b['ops_per_second_at_p50']:,}", "block cache")
df = d["domain_filter"]
for cfg in ("development", "production"):
    a = df["accuracy"][cfg]
    if a["correct"] != 162 or a["total"] != 162:
        fail(f"domain filter {cfg}: {a['correct']}/{a['total']} but Chapter 5 reports 162/162")

# Report ---------------------------------------------------------------------
placeholders = len(re.findall(r"\\placeholder\{|\\screenshotplaceholder\{", alltex))
print(f"tex files: {len(tex_files)}; Ref.bib entries: {len(bib_keys)}; cited keys: {len(cited)}")
print(f"labels: {len(labels)}; referenced targets: {len(refs)}; labels never referenced: {len(unreferenced)}")
print(f"Chapter 5 values cross-checked against phase1_metrics.json: {checked}")
print(f"placeholder blocks (\\placeholder + \\screenshotplaceholder): {placeholders}")
if unreferenced:
    print("info: labels never referenced (allowed):", ", ".join(unreferenced))
if problems:
    print("\nFAILED:")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("All checks passed.")
