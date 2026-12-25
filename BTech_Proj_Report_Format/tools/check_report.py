#!/usr/bin/env python3
"""Consistency audit for the Campuslink report (run from any directory).

Checks, without needing a TeX installation:
  1. every \\cite key exists in Ref.bib, and every Ref.bib entry is cited;
  2. every \\ref/\\eqref/\\pageref target has a \\label, and no label is defined twice;
  3. \\begin/\\end environments and braces balance in each .tex file;
  4. every \\include/\\input target and every \\includegraphics image exists
     (\\screenshotplaceholder images may be absent: the macro falls back);
  5. every Chapter 5 plot coordinate, table value and quoted range equals the
     recorded value in test_reports/phase1_metrics.json or
     test_reports/e2e_browser_call.json (rounded as printed).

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
E2E = REPO / "test_reports" / "e2e_browser_call.json"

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

# 5. Chapter 5 numbers against the recorded runs ---------------------------
ch5 = sources[REPORT / "Chapters" / "Chapter5.tex"]
d = json.loads(METRICS.read_text(encoding="utf-8"))
mm = d["matchmaking"]["scenarios"]
SC = ["cross_college_uniform", "cross_college_skewed", "same_college_uniform"]
PANELS = ["engine/in_memory", "engine/redis", "http_api/in_memory", "http_api/redis"]
NS = ["100", "500", "1000", "2000"]
r1 = lambda x: f"{x:.1f}"
checked = 0


def expect(fragment, where, text=None):
    global checked
    checked += 1
    if fragment not in (ch5 if text is None else text):
        fail(f"Chapter 5 is missing measured value {fragment!r} ({where})")


def cell(p, sc, n):
    return mm[sc]["results"][p][n]


# Figure 5.2: median and p95 pairing latency for every panel and scenario.
for p in PANELS:
    for sc in SC:
        lat = [cell(p, sc, n)["pairing_request_latency"] for n in NS]
        coords = " ".join(
            f"({n},{r1(round(l['p50'], 1))}) +- (0,{r1(round(l['p95'], 1) - round(l['p50'], 1))})"
            for n, l in zip(NS, lat))
        expect(coords, f"latency plot {p} {sc}")


def p50_range(p, scs=SC, scale=1.0, fmt="{:.1f}"):
    vals = [cell(p, sc, n)["pairing_request_latency"]["p50"] / scale for sc in scs for n in NS]
    return f"{fmt.format(min(vals))}--{fmt.format(max(vals))}"


def thr_range(p, scs=SC):
    vals = [cell(p, sc, n)["throughput"]["pairs_per_second_median"] for sc in scs for n in NS]
    half_up = lambda x: int(x + 0.5)  # as printed; round() would round 10894.5 down
    return f"{half_up(min(vals)):,}--{half_up(max(vals)):,}"


# Latency and throughput ranges quoted in the text.
expect(p50_range("engine/in_memory") + "\\,$\\mu$s", "engine in-process latency range")
expect(p50_range("engine/redis", scale=1000, fmt="{:.2f}") + "\\,ms", "engine Redis latency range")
expect(p50_range("http_api/redis", scale=1000, fmt="{:.2f}") + "\\,ms", "HTTP Redis latency range")
base = [cell(p, sc, n)["harness_baseline_trivial_endpoint_latency"]["p50"] / 1000
        for p in ("http_api/in_memory", "http_api/redis") for sc in SC for n in NS]
expect(f"{min(base):.2f}--{max(base):.2f}\\,ms", "harness baseline range")
for p in PANELS:
    expect(thr_range(p), f"throughput range {p}")
for p in ("engine/redis", "http_api/redis"):
    expect(thr_range(p, ["cross_college_skewed"]), f"skewed throughput range {p}")

# Table 5.3 and the invariant counts.
runs = {sc: [run for p in PANELS for n in NS for run in cell(p, sc, n)["runs"]] for sc in SC}
allruns = [r for sc in SC for r in runs[sc]]
inv = lambda r: r["invariants"]
expect(f"{len(allruns)} runs", "run count")
expect(f"{sum(inv(x)['pairs_formed'] for x in allruns):,}", "pairs formed")
expect(f"{sum(inv(x)['users_matched'] for x in allruns):,}", "users matched")
for key in ("duplicate_call_ids", "request_errors"):
    if sum(inv(x)[key] for x in allruns):
        fail(f"benchmark recorded non-zero {key}; Chapter 5 says 0")
cc = runs["cross_college_uniform"] + runs["cross_college_skewed"]
if sum(inv(x)["same_college_pairs"] for x in cc):
    fail("benchmark recorded same-college pairs in cross-college runs; Chapter 5 says 0")
expect(f"{len(cc)} runs", "cross-college run count")
expect(f"{len(runs['same_college_uniform'])} runs", "same-college run count")
picked = sum(1 for x in allruns if inv(x)["every_initiator_partner_picked_up"])
expect(f"{picked} / {len(allruns)}", "pending matches collected")
single = sum(1 for x in cc if inv(x)["leftover_queue_is_single_college"])
expect(f"{single} / {len(cc)}", "cross-college leftovers from one college")
sc_ok = sum(1 for x in runs["same_college_uniform"]
            if inv(x)["users_unmatched"] == inv(x)["unmatched_distinct_colleges"])
expect(f"{sc_ok} / {len(runs['same_college_uniform'])}", "same-college leftovers, one per college")
if any(inv(x)["users_unmatched"] for x in runs["cross_college_uniform"]):
    fail("uniform cross-college runs left users unmatched; Chapter 5 says every user was paired")
skew = [inv(x)["users_unmatched"] for x in runs["cross_college_skewed"]]
expect(f"{sum(skew)} users were left over in total (at most {max(skew)} per run)", "skewed leftovers")
same = [inv(x)["users_unmatched"] for x in runs["same_college_uniform"]]
expect(f"{min(same)}--{max(same)} per run", "same-college leftovers")

# Table 5.5: moderation.
for ctx in ("chat", "bio"):
    c = d["moderation"]["contexts"][ctx]
    cm = c["confusion_matrix"]
    expect(" & ".join(str(cm[k]) for k in ("tp", "fp", "tn", "fn")) + " & " +
           " & ".join(f"{c[k]:.4f}" for k in ("accuracy", "precision", "recall", "f1")), f"moderation {ctx}")

# Table 5.6: protocol and cache micro-benchmarks.
st = d["stun_turn"]
for key in ("binding_request_encode", "allocate_request_encode_with_message_integrity",
            "error_response_decode_401_challenge"):
    v = st["encode_decode"][key]
    expect(f"{v['p50']:,.1f}\\,ns & {v['p95']:,.1f}\\,ns", key)
for key in ("stun_binding", "turn_allocate_handshake_3_messages"):
    v = st["loopback_probe_round_trip"][key]
    expect(f"{v['p50']:.3f}\\,ms & {v['p95']:.3f}\\,ms", key)
b = d["block_cache"]["cache_hit"]
expect(f"{b['p50']:,.1f}\\,ns & {b['p95']:,.1f}\\,ns", "block cache")

# Table 5.4 and the domain-filter text.
df = d["domain_filter"]
n = df["corpus_size"]
for cfg in ("development", "production"):
    a = df["accuracy"][cfg]
    if a["correct"] != a["total"] or a["total"] != n:
        fail(f"domain filter {cfg}: {a['correct']}/{a['total']} of {n}")
expect(f"{n}/{n} / {n}/{n}", "domain accuracy cell")
g = df["corpus_groups"]
for key in ("whitelisted_domain", "suffix_rule_only", "subdomain_of_whitelisted",
            "public_or_corporate", "lookalike_spoof", "dev_only_test_domain"):
    expect(f"& {g[key]} &", f"domain group {key}")
t = df["throughput"]
lo = min(t["is_valid_college_email[development]"]["p50"], t["is_valid_college_email[production]"]["p50"]) / 1000
hi = max(t["is_valid_college_email[development]"]["p50"], t["is_valid_college_email[production]"]["p50"]) / 1000
expect(f"{lo:.2f}--{hi:.2f}\\,$\\mu$s", "domain check time")
expect(f"{t['get_college_from_email']['p50'] / 1000:.2f}\\,$\\mu$s", "college lookup time")
cov = df["college_name_lookup_coverage"]
expect(f"{cov['resolved_to_curated_name']} of the {cov['whitelisted_domains']} whitelisted", "curated-name coverage")

# Figure 5.1 and Section 5.3 against the two-browser test.
e = json.loads(E2E.read_text(encoding="utf-8"))
if not all(e["functional"][k] for k in ("paired_in_call_view", "remote_video_playing_both_sides",
                                        "chat_delivered", "end_call_returns_peer_to_queue")):
    fail("e2e functional check failed; Chapter 5 reports all of them passing")
expect(f"{e['functional']['first_click_to_both_videos_ms']:,}\\,ms", "first click to both videos")
jitter = (0.88, 1.00, 1.12)
for variant, row in (("push", 1), ("poll_only", 2)):
    trials = e["discovery"][variant]["trials"]
    for field in ("discovery_ms", "click_to_remote_video_ms"):
        coords = " ".join(f"({tr[field]},{row - 1 + j:.2f})" for tr, j in zip(trials, jitter * 5))
        expect(coords, f"e2e plot {variant} {field}")
for key in ("push", "poll_only"):
    s_ = e["discovery"][key]
    expect(f"{s_['min_ms']}--{s_['max_ms']}\\,ms (median {s_['p50_ms']}\\,ms)", f"e2e discovery {key}")
expect(f"from {e['discovery']['poll_only_click_to_remote_video']['p50_ms']}\\,ms to "
       f"{e['discovery']['push_click_to_remote_video']['p50_ms']}\\,ms", "e2e click to remote video medians")

# Report ---------------------------------------------------------------------
placeholders = len(re.findall(r"\\placeholder\{|\\screenshotplaceholder\{", alltex))
print(f"tex files: {len(tex_files)}; Ref.bib entries: {len(bib_keys)}; cited keys: {len(cited)}")
print(f"labels: {len(labels)}; referenced targets: {len(refs)}; labels never referenced: {len(unreferenced)}")
print(f"Chapter 5 values cross-checked against test_reports/*.json: {checked}")
print(f"placeholder blocks (\\placeholder + \\screenshotplaceholder): {placeholders}")
if unreferenced:
    print("info: labels never referenced (allowed):", ", ".join(unreferenced))
if problems:
    print("\nFAILED:")
    for p in problems:
        print("  -", p)
    sys.exit(1)
print("All checks passed.")
