#!/usr/bin/env python3
"""Phase 1 experimental benchmarks for the Campuslink backend (report Chapter 5).

Run from backend/:
    python tests/benchmark_metrics.py                 # writes ../test_reports/phase1_metrics.json
    python tests/benchmark_metrics.py --quick         # smaller/faster smoke run

Every number written to the JSON is measured by this script on the machine
that runs it; nothing is estimated or hard-coded. Each section carries a
`methodology` and `caveats` block so the figures can be quoted accurately:

1. matchmaking        - server.find_match() / POST /api/match/find with N simulated
                        users (N = 100, 500, 1000, 2000), for the in-memory queue
                        fallback and for a real local Redis (when redis-server exists).
2. domain_filter      - is_valid_college_email() accuracy + throughput, and
                        get_college_from_email() throughput / known-name coverage.
3. moderation         - content_is_disallowed() precision / recall / F1 on the
                        synthetic labelled corpus in tests/data/moderation_corpus.json.
4. stun_turn          - RFC 5389/5766 message encode/decode cost, and loopback
                        round-trip time of the real check_stun_url / check_turn_url probes.
5. block_cache        - in-memory block_pair_cache hit latency.
"""

import argparse
import asyncio
import gc
import hashlib
import json
import logging
import math
import os
import platform
import random
import struct
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _env import REPO_ROOT, load_server, reset_in_memory_state, start_local_redis  # noqa: E402

server = load_server()

import httpx  # noqa: E402
from mongomock_motor import AsyncMongoMockClient  # noqa: E402
from redis.asyncio import Redis  # noqa: E402

from _stun_loopback import start_loopback_server  # noqa: E402

logging.getLogger("server").setLevel(logging.ERROR)
logging.getLogger("httpx").setLevel(logging.WARNING)

OUTPUT_PATH = REPO_ROOT / "test_reports" / "phase1_metrics.json"
CORPUS_PATH = Path(__file__).resolve().parent / "data" / "moderation_corpus.json"

# --------------------------------------------------------------------------- #
# Statistics helpers
# --------------------------------------------------------------------------- #


def percentile(values, q):
    """Linear-interpolation percentile (same definition as numpy's default)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize_ns(values_ns, unit="us"):
    """Summarise nanosecond samples in microseconds (or ms)."""
    if not values_ns:
        return {"count": 0}
    scale = {"us": 1_000, "ms": 1_000_000, "ns": 1}[unit]

    def fmt(value):
        return round(value / scale, 3)

    return {
        "count": len(values_ns),
        "unit": unit,
        "mean": fmt(sum(values_ns) / len(values_ns)),
        "p50": fmt(percentile(values_ns, 50)),
        "p95": fmt(percentile(values_ns, 95)),
        "p99": fmt(percentile(values_ns, 99)),
        "min": fmt(min(values_ns)),
        "max": fmt(max(values_ns)),
    }


def median(values):
    return percentile(values, 50)


def batch_timing(fn, *, batch_size, batches):
    """Time `fn` in batches; return per-operation ns for each batch.

    Per-call timer overhead (~tens of ns) would dominate sub-microsecond
    operations, so we time `batch_size` calls at once and divide.
    """
    per_op = []
    for _ in range(batches):
        started = time.perf_counter_ns()
        for _ in range(batch_size):
            fn()
        per_op.append((time.perf_counter_ns() - started) / batch_size)
    return per_op


def ns_stats(per_op_ns):
    return {
        "unit": "ns_per_op",
        "p50": round(percentile(per_op_ns, 50), 1),
        "p95": round(percentile(per_op_ns, 95), 1),
        "mean": round(sum(per_op_ns) / len(per_op_ns), 1),
        "ops_per_second_at_p50": round(1e9 / percentile(per_op_ns, 50)),
    }


# --------------------------------------------------------------------------- #
# Environment / provenance
# --------------------------------------------------------------------------- #


def git(*args, strip=True):
    try:
        out = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout
        return out.strip() if strip else out
    except Exception:  # pragma: no cover - git missing
        return None


def environment_metadata(redis_version):
    cpu_model = None
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        cpu_model = platform.processor() or None

    status = git("status", "--porcelain", strip=False) or ""
    dirty_files = [
        line[3:] for line in status.splitlines()
        if line[3:] != "test_reports/phase1_metrics.json"
    ]
    import bcrypt as _bcrypt
    import fastapi as _fastapi
    import mongomock as _mongomock
    import redis as _redis

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": git("rev-parse", "HEAD"),
        "git_branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "working_tree_dirty": bool(dirty_files),
        "dirty_files": dirty_files,
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "cpu_model": cpu_model,
        "logical_cpus": os.cpu_count(),
        "libraries": {
            "fastapi": _fastapi.__version__,
            "redis_py": _redis.__version__,
            "mongomock": _mongomock.__version__,
            "bcrypt": getattr(_bcrypt, "__version__", None),
        },
        "redis_server_version": redis_version,
        "server_config": {
            "APP_ENV": server.APP_ENV,
            "MATCH_QUEUE_TTL_SECONDS": server.MATCH_QUEUE_TTL_SECONDS,
            "MATCH_PENDING_TTL_SECONDS": server.MATCH_PENDING_TTL_SECONDS,
            "BLOCK_CACHE_TTL_SECONDS": server.BLOCK_CACHE_TTL_SECONDS,
        },
    }


# --------------------------------------------------------------------------- #
# 1. Matchmaking
# --------------------------------------------------------------------------- #

SCENARIOS = {
    "cross_college_uniform": {
        "mode": "cross_college",
        "description": "cross_college mode; each user's college drawn uniformly from 25 colleges",
    },
    "cross_college_skewed": {
        "mode": "cross_college",
        "description": "cross_college mode; 50% of users from one college, rest uniform over 24 others "
                       "(stresses the same-college exclusion / re-enqueue path)",
    },
    "same_college_uniform": {
        "mode": "same_college",
        "description": "same_college mode; colleges uniform over 25 -> 25 independent queues",
    },
}


def college_pool():
    names = []
    for name in server.KNOWN_COLLEGE_NAMES.values():
        if name not in names:
            names.append(name)
    return names[:25]


def build_population(n, scenario, seed):
    rng = random.Random(seed)
    colleges = college_pool()
    users = []
    for index in range(n):
        if scenario == "cross_college_skewed":
            college = colleges[0] if rng.random() < 0.5 else rng.choice(colleges[1:])
        else:
            college = rng.choice(colleges)
        users.append({"user_id": f"bench_{seed}_{index:05d}", "college": college})
    rng.shuffle(users)  # random arrival order
    return users


class MatchRecorder:
    """Collects per-request latency by outcome and validates pair invariants."""

    def __init__(self, users, mode):
        self.mode = mode
        self.college_of = {user["user_id"]: user["college"] for user in users}
        self.latency = {"paired": [], "waiting": [], "pickup": []}
        self.pairs = {}  # call_id -> (initiator, responder)
        self.partner = {}
        self.pickups = {}
        self.errors = 0
        self.duplicate_call_ids = 0
        self.max_queue_depth = 0

    def record(self, user_id, outcome, elapsed_ns, call_id=None, partner_id=None, is_initiator=None):
        self.latency[outcome].append(elapsed_ns)
        if outcome == "paired":
            assert is_initiator is True
            assert user_id not in self.partner and partner_id not in self.partner, "user paired twice"
            self.duplicate_call_ids += int(call_id in self.pairs)
            self.pairs[call_id] = (user_id, partner_id)
            self.partner[user_id] = partner_id
            self.partner[partner_id] = user_id
        elif outcome == "pickup":
            assert is_initiator is False
            assert self.pairs[call_id] == (partner_id, user_id), "pickup disagrees with pairing"
            self.pickups[user_id] = call_id

    def invariants(self):
        same_college_pairs = sum(
            1 for a, b in self.pairs.values() if self.college_of[a] == self.college_of[b]
        )
        unmatched = [user for user in self.college_of if user not in self.partner]
        unmatched_colleges = {self.college_of[user] for user in unmatched}
        result = {
            "pairs_formed": len(self.pairs),
            "users_matched": len(self.partner),
            "users_unmatched": len(unmatched),
            "unmatched_distinct_colleges": len(unmatched_colleges),
            "every_initiator_partner_picked_up": len(self.pickups) == len(self.pairs),
            "duplicate_call_ids": self.duplicate_call_ids,
            "request_errors": self.errors,
        }
        if self.mode == "cross_college":
            result["same_college_pairs"] = same_college_pairs  # must be 0
            # With FIFO + re-enqueue, the leftover queue is always single-college.
            result["leftover_queue_is_single_college"] = len(unmatched_colleges) <= 1
        else:
            result["cross_college_pairs"] = len(self.pairs) - same_college_pairs  # must be 0
            result["leftover_at_most_one_per_college"] = len(unmatched) == len(unmatched_colleges)
        return result


async def engine_poll(user):
    """Mirror of POST /api/match/find's queue logic (no HTTP, no JWT)."""
    pending = await server.get_pending_match(user["user_id"])
    if pending:
        return "pickup", pending
    match = await server.find_match(user["user_id"], user["mode"], user["college"], "")
    if match:
        return "paired", match
    return "waiting", None


async def queue_depth():
    if server.redis_client is None:
        return sum(len(queue) for queue in server.matching_queues.values())
    total = 0
    async for key in server.redis_client.scan_iter(match=f"{server.REDIS_NAMESPACE}:queue:*"):
        total += await server.redis_client.llen(key)
    return total


async def run_engine_once(n, scenario, seed, backend, redis_url):
    reset_in_memory_state(server)
    server.db = AsyncMongoMockClient()["campuslink_bench"]
    if backend == "redis":
        server.redis_client = Redis.from_url(redis_url, decode_responses=False)
        await server.redis_client.flushdb()

    mode = SCENARIOS[scenario]["mode"]
    users = build_population(n, scenario, seed)
    for user in users:
        user["mode"] = mode
    recorder = MatchRecorder(users, mode)

    waiting = users
    rounds = 0
    started = time.perf_counter_ns()
    while waiting:
        rounds += 1
        progressed = False
        still_waiting = []
        for user in waiting:
            t0 = time.perf_counter_ns()
            outcome, data = await engine_poll(user)
            elapsed = time.perf_counter_ns() - t0
            if outcome == "waiting":
                recorder.record(user["user_id"], "waiting", elapsed)
                still_waiting.append(user)
            else:
                progressed = True
                recorder.record(user["user_id"], outcome, elapsed, data["call_id"],
                                data["matched_user_id"], data["is_initiator"])
        if rounds == 1:
            recorder.max_queue_depth = await queue_depth()
        if not progressed:
            break
        waiting = still_waiting
    wall_ns = time.perf_counter_ns() - started

    if backend == "redis":
        await server.redis_client.aclose()
        server.redis_client = None
    return recorder, wall_ns, rounds


def apply_projection(doc, projection):
    """Mongo-style projection for the shapes server.py uses on users."""
    result = {key: (list(value) if isinstance(value, list) else value) for key, value in doc.items()}
    if not projection:
        return result
    if any(value for key, value in projection.items() if key != "_id"):
        keep = {key for key, value in projection.items() if value} | ({"_id"} if projection.get("_id", 1) else set())
        return {key: value for key, value in result.items() if key in keep}
    for key, value in projection.items():
        if not value:
            result.pop(key, None)
    return result


class IndexedUsers:
    """Serves users.find_one({"user_id": X}) from a dict, modelling the unique
    user_id index server.py's lifespan creates. mongomock answers find_one
    with an O(N) collection scan, which would make per-request latency grow
    with N purely as a test-double artifact. Every other query is delegated."""

    def __init__(self, collection, docs):
        self._collection = collection
        self._by_id = {doc["user_id"]: doc for doc in docs}

    async def find_one(self, filter=None, projection=None, *args, **kwargs):
        if isinstance(filter, dict) and list(filter) == ["user_id"] and isinstance(filter["user_id"], str):
            doc = self._by_id.get(filter["user_id"])
            if doc is not None:
                return apply_projection(doc, projection)
        return await self._collection.find_one(filter, projection, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._collection, name)


class IndexedUserLookupDB:
    def __init__(self, database, docs):
        self._database = database
        self.users = IndexedUsers(database.users, docs)

    def __getattr__(self, name):
        return getattr(self._database, name)


async def run_http_once(n, scenario, seed, backend, redis_url):
    """Same simulation driven through the real ASGI entrypoint (server.socket_app)
    with httpx.ASGITransport in the same event loop: routing, Pydantic
    validation, JWT decode, user lookup and rate limiting are all included.
    The real FastAPI lifespan runs first (indexes, admin seed, Redis client)."""
    reset_in_memory_state(server)
    mongo = AsyncMongoMockClient()
    original_client_cls, original_redis_url = server.AsyncIOMotorClient, server.REDIS_URL
    server.AsyncIOMotorClient = lambda *args, **kwargs: mongo
    server.REDIS_URL = redis_url if backend == "redis" else ""

    mode = SCENARIOS[scenario]["mode"]
    users = build_population(n, scenario, seed)
    recorder = MatchRecorder(users, mode)
    recorder.baseline_ns = []
    try:
        async with server.lifespan(server.socket_app.other_asgi_app):
            if backend == "redis":
                await server.redis_client.flushdb()
            docs = []
            for user in users:
                email = f"{user['user_id']}@bench.ac.in"
                docs.append({
                    "user_id": user["user_id"], "email": email, "password_hash": "", "name": user["user_id"],
                    "college": user["college"], "email_verified": True, "interests": [], "looking_for": [],
                    "bio": "", "created_at": server.utcnow(),
                })
                user["headers"] = {"Authorization": f"Bearer {server.create_access_token(user['user_id'], email)}"}
            await server.db.users.insert_many(docs)  # adds _id to each doc, as MongoDB would
            server.db = IndexedUserLookupDB(server.db, docs)

            transport = httpx.ASGITransport(app=server.socket_app, client=("10.20.30.40", 50000))
            async with httpx.AsyncClient(transport=transport, base_url="http://campuslink.bench") as client:
                # Harness baseline: a trivial endpoint (GET /api/auth/google returns a constant).
                for _ in range(200):
                    t0 = time.perf_counter_ns()
                    await client.get("/api/auth/google")
                    recorder.baseline_ns.append(time.perf_counter_ns() - t0)

                waiting = users
                rounds = 0
                started = time.perf_counter_ns()
                while waiting:
                    rounds += 1
                    progressed = False
                    still_waiting = []
                    for user in waiting:
                        t0 = time.perf_counter_ns()
                        response = await client.post("/api/match/find", json={"mode": mode}, headers=user["headers"])
                        elapsed = time.perf_counter_ns() - t0
                        if response.status_code != 200:
                            recorder.errors += 1
                            continue
                        body = response.json()
                        if body["status"] == "waiting":
                            recorder.record(user["user_id"], "waiting", elapsed)
                            still_waiting.append(user)
                            continue
                        progressed = True
                        outcome = "paired" if body["is_initiator"] else "pickup"
                        recorder.record(user["user_id"], outcome, elapsed, body["call_id"],
                                        body["matched_user"]["user_id"], body["is_initiator"])
                    if rounds == 1:
                        recorder.max_queue_depth = await queue_depth()
                    if not progressed:
                        break
                    waiting = still_waiting
                wall_ns = time.perf_counter_ns() - started
    finally:
        server.AsyncIOMotorClient, server.REDIS_URL = original_client_cls, original_redis_url
        reset_in_memory_state(server)
    return recorder, wall_ns, rounds


def aggregate_runs(runs):
    latency = {"paired": [], "waiting": [], "pickup": []}
    for recorder, _wall, _rounds in runs:
        for key in latency:
            latency[key].extend(recorder.latency[key])
    all_requests = latency["paired"] + latency["waiting"] + latency["pickup"]
    baseline = [ns for recorder, _w, _r in runs for ns in getattr(recorder, "baseline_ns", [])]
    per_run = []
    for recorder, wall_ns, rounds in runs:
        requests = sum(len(values) for values in recorder.latency.values())
        wall_s = wall_ns / 1e9
        per_run.append({
            "wall_seconds": round(wall_s, 4),
            "poll_rounds": rounds,
            "requests": requests,
            "max_queue_depth_after_arrivals": recorder.max_queue_depth,
            "pairs_per_second": round(len(recorder.pairs) / wall_s, 1),
            "requests_per_second": round(requests / wall_s, 1),
            "pairing_request_p50_us": summarize_ns(recorder.latency["paired"]).get("p50"),
            "pairing_request_p95_us": summarize_ns(recorder.latency["paired"]).get("p95"),
            "invariants": recorder.invariants(),
        })
    return {
        "pairing_request_latency": summarize_ns(latency["paired"]),
        "enqueue_or_wait_request_latency": summarize_ns(latency["waiting"]),
        "pending_pickup_request_latency": summarize_ns(latency["pickup"]),
        "all_requests_latency": summarize_ns(all_requests),
        **({"harness_baseline_trivial_endpoint_latency": summarize_ns(baseline)} if baseline else {}),
        "throughput": {
            "pairs_per_second_median": median([run["pairs_per_second"] for run in per_run]),
            "requests_per_second_median": median([run["requests_per_second"] for run in per_run]),
        },
        "invariants_hold_in_all_runs": all(_invariants_ok(run["invariants"]) for run in per_run),
        "runs": per_run,
    }


def _invariants_ok(inv):
    checks = [inv["every_initiator_partner_picked_up"], inv["request_errors"] == 0, inv["duplicate_call_ids"] == 0]
    if "same_college_pairs" in inv:
        checks += [inv["same_college_pairs"] == 0, inv["leftover_queue_is_single_college"]]
    else:
        checks += [inv["cross_college_pairs"] == 0, inv["leftover_at_most_one_per_college"]]
    return all(checks)


def benchmark_matchmaking(sizes, engine_reps, http_reps, redis_url):
    backends = ["in_memory"] + (["redis"] if redis_url else [])
    results = {
        "methodology": {
            "population": "N users; arrival order shuffled with a fixed seed; colleges drawn per scenario "
                          "from 25 institutions in KNOWN_COLLEGE_NAMES.",
            "procedure": "Round 1: every user calls find once (enqueue or pair). Later rounds: users still "
                         "waiting poll again (pending-match pickup), mirroring the client's 650 ms polling "
                         "loop without the sleep. Stops when a round makes no progress.",
            "levels": {
                "engine": "Awaits server.get_pending_match()+server.find_match() directly (the exact queue "
                          "logic of POST /api/match/find) in one asyncio loop.",
                "http_api": "POST /api/match/find via httpx.ASGITransport against server.socket_app (the Socket.IO "
                            "ASGI wrapper uvicorn serves) inside the real FastAPI lifespan: ASGI routing, "
                            "Pydantic validation, JWT decode, Mongo user lookup, rate limiting. In-process, "
                            "same event loop, no sockets. harness_baseline_trivial_endpoint_latency is "
                            "GET /api/auth/google (constant response) through the same transport.",
            },
            "latency": "Wall-clock time of each request, time.perf_counter_ns(); percentiles use linear "
                       "interpolation over all requests pooled across repetitions.",
            "throughput": "pairs formed / wall time of the whole simulation (median across repetitions).",
            "backends": {
                "in_memory": "REDIS_URL unset -> server.py's in-process dict/list queue fallback.",
                "redis": "server.redis_client -> real redis-server on 127.0.0.1 (no persistence); "
                         "LPOP/RPUSH/SET EX/GET/DEL round trips over loopback TCP.",
            },
            "repetitions": {"engine": engine_reps, "http_api": http_reps},
            "sizes": sizes,
        },
        "caveats": [
            "MongoDB is mongomock_motor (in-memory); real MongoDB Atlas round-trip latency (user lookup, "
            "call_history insert on each pairing) is NOT included.",
            "http_api level: users.find_one({'user_id': ...}) is answered from a dict to model the unique "
            "user_id index created in lifespan (mongomock would otherwise do an O(N) scan per lookup and "
            "inflate latency with N as a test-double artifact). All other queries go to mongomock.",
            "Redis runs on the same host over loopback; a managed Redis (e.g. Render Key Value) adds network RTT.",
            "Single process, single event loop, sequential requests: this measures per-request server "
            "processing cost and serial throughput, not behaviour under concurrent load or multiple workers.",
            "Client-perceived time-to-match also includes the 650 ms poll interval and queue wait for a peer.",
            "Measured on a shared cloud VM (see environment): absolute numbers vary between runs; each "
            "repetition's own pairing p50/p95 is kept in runs[] so that run-to-run spread is visible.",
        ],
        "scenarios": {},
    }
    for scenario, spec in SCENARIOS.items():
        scenario_result = {"description": spec["description"], "mode": spec["mode"], "results": {}}
        for backend in backends:
            for level, reps in (("engine", engine_reps), ("http_api", http_reps)):
                key = f"{level}/{backend}"
                scenario_result["results"][key] = {}
                for n in sizes:
                    runs = []
                    for rep in range(reps):
                        seed = 1000 * n + rep
                        gc.collect()
                        if level == "engine":
                            runs.append(asyncio.run(run_engine_once(n, scenario, seed, backend, redis_url)))
                        else:
                            runs.append(asyncio.run(run_http_once(n, scenario, seed, backend, redis_url)))
                    agg = aggregate_runs(runs)
                    scenario_result["results"][key][str(n)] = agg
                    pair = agg["pairing_request_latency"]
                    print(f"  [{scenario:24s}] {key:18s} N={n:5d}  pair p50={pair.get('p50')}us "
                          f"p95={pair.get('p95')}us  {agg['throughput']['pairs_per_second_median']} pairs/s  "
                          f"invariants_ok={agg['invariants_hold_in_all_runs']}", flush=True)
        results["scenarios"][scenario] = scenario_result
    return results


# --------------------------------------------------------------------------- #
# 2. Domain filter
# --------------------------------------------------------------------------- #

GENERIC_SUFFIXES = {"ac.in", "edu.in", "ernet.in"}


def build_email_corpus():
    corpus = []
    for index, domain in enumerate(d for d in server.INDIAN_COLLEGE_DOMAINS if d not in GENERIC_SUFFIXES):
        corpus.append((f"student{index}@{domain}", True, True, "whitelisted_domain"))
    for index in range(30):
        suffix = ("ac.in", "edu.in", "ernet.in")[index % 3]
        corpus.append((f"user{index}@college{index}.{suffix}", True, True, "suffix_rule_only"))
    for domain in ("gmail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com",
                   "rediffmail.com", "icloud.com", "protonmail.com", "company.in", "poshithcompany.in"):
        corpus.append((f"someone@{domain}", False, False, "public_or_corporate"))
    for domain in ("student.nitt.edu", "mail.thapar.edu", "cs.lpu.in", "students.amity.edu", "alumni.pes.edu"):
        corpus.append((f"student@{domain}", True, True, "subdomain_of_whitelisted"))
    for domain in ("iiitl.ac.in.evil.com", "ac.in.example.org", "iitb-ac.in", "iiitl.ac.inn", "iitb.ac.in.co",
                   "evilnitt.edu", "nitt.edu.example.com", "xlpu.in"):
        corpus.append((f"spoof@{domain}", False, False, "lookalike_spoof"))
    for domain in ("test.edu.in", "college.ac.in", "cse.test.edu.in", "x.college.ac.in"):
        corpus.append((f"demo@{domain}", True, False, "dev_only_test_domain"))
    return corpus


def benchmark_domain_filter(repeats, loops):
    corpus = build_email_corpus()
    emails = [email for email, *_ in corpus]
    out = {
        "methodology": {
            "corpus": "Every non-generic domain in INDIAN_COLLEGE_DOMAINS, 30 suffix-only college domains, "
                      "5 sub-domains of whitelisted non-.ac.in domains, 10 public/corporate providers, "
                      "8 look-alike spoofs, 4 dev-only test domains.",
            "timing": f"Whole corpus evaluated {loops}x per repeat, {repeats} repeats; per-call ns = repeat "
                      "time / calls; p50/p95 over repeats.",
        },
        "corpus_size": len(corpus),
        "corpus_groups": {},
        "accuracy": {},
        "throughput": {},
    }
    for group in sorted({g for *_, g in corpus}):
        out["corpus_groups"][group] = sum(1 for *_, g in corpus if g == group)

    original_env = server.APP_ENV
    try:
        for env, column in (("development", 1), ("production", 2)):
            server.APP_ENV = env
            wrong = [email for email, *expected, _g in corpus
                     if server.is_valid_college_email(email) != expected[column - 1]]
            out["accuracy"][env] = {
                "correct": len(corpus) - len(wrong),
                "total": len(corpus),
                "accuracy": round((len(corpus) - len(wrong)) / len(corpus), 4),
                "misclassified": wrong,
            }
            per_call = []
            for _ in range(repeats):
                t0 = time.perf_counter_ns()
                for _ in range(loops):
                    for email in emails:
                        server.is_valid_college_email(email)
                per_call.append((time.perf_counter_ns() - t0) / (loops * len(emails)))
            out["throughput"][f"is_valid_college_email[{env}]"] = ns_stats(per_call)
    finally:
        server.APP_ENV = original_env

    valid_emails = [email for email, dev_ok, *_ in corpus if dev_ok]
    per_call = []
    for _ in range(repeats):
        t0 = time.perf_counter_ns()
        for _ in range(loops):
            for email in valid_emails:
                server.get_college_from_email(email)
        per_call.append((time.perf_counter_ns() - t0) / (loops * len(valid_emails)))
    out["throughput"]["get_college_from_email"] = ns_stats(per_call)

    whitelisted = [d for d in server.INDIAN_COLLEGE_DOMAINS if d not in GENERIC_SUFFIXES]
    named = [d for d in whitelisted if server.lookup_known_college(d)]
    out["college_name_lookup_coverage"] = {
        "whitelisted_domains": len(whitelisted),
        "resolved_to_curated_name": len(named),
        "fallback_to_formatted_domain": sorted(set(whitelisted) - set(named)),
        "known_college_names_entries": len(server.KNOWN_COLLEGE_NAMES),
    }
    return out


# --------------------------------------------------------------------------- #
# 3. Moderation accuracy
# --------------------------------------------------------------------------- #


def benchmark_moderation(repeats):
    corpus = json.loads(CORPUS_PATH.read_text())
    policy, items = corpus["policy"], corpus["items"]
    contexts = {"chat": False, "bio": True}  # forbid_contact flag per context
    out = {
        "methodology": {
            "corpus_file": str(CORPUS_PATH.relative_to(REPO_ROOT)),
            "corpus_note": corpus["description"],
            "contexts": {
                "chat": "content_is_disallowed(text, forbid_contact=False) - in-call chat, friend DMs, names",
                "bio": "content_is_disallowed(text, forbid_contact=True) - profile bio",
            },
            "positive_class": "block",
        },
        "corpus_size": len(items),
        "category_counts": {},
        "contexts": {},
    }
    for item in items:
        out["category_counts"][item["category"]] = out["category_counts"].get(item["category"], 0) + 1

    for context, forbid_contact in contexts.items():
        tp = fp = tn = fn = 0
        per_category = {}
        false_positives, false_negatives = [], []
        for item in items:
            expected_block = policy[item["category"]][context] == "block"
            predicted_block = server.content_is_disallowed(
                item["text"], field_name="Message", forbid_contact=forbid_contact) is not None
            stats = per_category.setdefault(item["category"], {"n": 0, "correct": 0, "expected": policy[item["category"]][context]})
            stats["n"] += 1
            stats["correct"] += int(expected_block == predicted_block)
            if expected_block and predicted_block:
                tp += 1
            elif expected_block:
                fn += 1
                false_negatives.append(item["text"])
            elif predicted_block:
                fp += 1
                false_positives.append(item["text"])
            else:
                tn += 1
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
        for stats in per_category.values():
            stats["accuracy"] = round(stats["correct"] / stats["n"], 4)

        texts = [item["text"] for item in items]
        per_msg = []
        for _ in range(repeats):
            t0 = time.perf_counter_ns()
            for text in texts:
                server.content_is_disallowed(text, field_name="Message", forbid_contact=forbid_contact)
            per_msg.append((time.perf_counter_ns() - t0) / len(texts))

        out["contexts"][context] = {
            "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
            "accuracy": round((tp + tn) / len(items), 4),
            "precision": round(precision, 4) if precision is not None else None,
            "recall": round(recall, 4) if recall is not None else None,
            "f1": round(f1, 4) if f1 is not None else None,
            "per_category": per_category,
            "false_positives": false_positives,
            "false_negatives": false_negatives,
            "latency_per_message": ns_stats(per_msg),
        }
    return out


# --------------------------------------------------------------------------- #
# 4. STUN / TURN encode, decode and loopback probes
# --------------------------------------------------------------------------- #


def benchmark_stun(batch_size, batches, probe_iterations):
    txid = bytes(range(12))
    username, password, realm, nonce = b"1717171717:campuslink", "s3cret-credential", b"campuslink.test", b"a" * 32
    integrity_key = hashlib.md5(username + b":" + realm + b":" + password.encode()).digest()
    requested_transport = server._stun_attr(server.STUN_ATTR_REQUESTED_TRANSPORT, struct.pack("!B3x", 17))
    auth_attrs = (server._stun_attr(server.STUN_ATTR_USERNAME, username)
                  + server._stun_attr(server.STUN_ATTR_REALM, realm)
                  + server._stun_attr(server.STUN_ATTR_NONCE, nonce))
    challenge = server._stun_message(
        0x0113, txid,
        server._stun_attr(server.STUN_ATTR_ERROR_CODE, struct.pack("!HBB", 0, 4, 1) + b"Unauthorized")
        + server._stun_attr(server.STUN_ATTR_REALM, realm)
        + server._stun_attr(server.STUN_ATTR_NONCE, nonce)
        + server._stun_attr(0x8022, b"Campuslink loopback responder"),
    )

    def encode_binding():
        server._stun_message(server.STUN_BINDING_REQUEST, txid, b"")

    def encode_allocate_with_integrity():
        server._stun_message(server.TURN_ALLOCATE_REQUEST, txid, requested_transport + auth_attrs,
                             integrity_key=integrity_key)

    def derive_key_and_encode_allocate():
        key = hashlib.md5(username + b":" + realm + b":" + password.encode()).digest()
        server._stun_message(server.TURN_ALLOCATE_REQUEST, txid, requested_transport + auth_attrs, integrity_key=key)

    def decode_challenge():
        message_type = struct.unpack_from("!H", challenge, 0)[0]
        attrs = server._parse_stun_attributes(challenge[20:])
        return message_type, server._stun_error_detail(attrs)

    def parse_url():
        server._parse_ice_server_url("turn:global.relay.metered.ca:443?transport=tcp")

    encode_decode = {
        "binding_request_encode": {"bytes": 20, **ns_stats(batch_timing(encode_binding, batch_size=batch_size, batches=batches))},
        "allocate_request_encode_with_message_integrity": {
            "bytes": len(server._stun_message(server.TURN_ALLOCATE_REQUEST, txid, requested_transport + auth_attrs,
                                              integrity_key=integrity_key)),
            **ns_stats(batch_timing(encode_allocate_with_integrity, batch_size=batch_size, batches=batches)),
        },
        "md5_key_derivation_plus_allocate_encode": ns_stats(
            batch_timing(derive_key_and_encode_allocate, batch_size=batch_size, batches=batches)),
        "error_response_decode_401_challenge": {
            "bytes": len(challenge),
            **ns_stats(batch_timing(decode_challenge, batch_size=batch_size, batches=batches)),
        },
        "ice_server_url_parse": ns_stats(batch_timing(parse_url, batch_size=batch_size, batches=batches)),
    }

    async def probes():
        transport, protocol, port = await start_loopback_server(username=username.decode(), password=password)
        stun_ns, turn_ns, stun_ok, turn_ok = [], [], 0, 0
        try:
            for _ in range(10):  # warm-up
                await server.check_stun_url(f"stun:127.0.0.1:{port}")
            for _ in range(probe_iterations):
                t0 = time.perf_counter_ns()
                result = await server.check_stun_url(f"stun:127.0.0.1:{port}")
                stun_ns.append(time.perf_counter_ns() - t0)
                stun_ok += int(result["ok"])
            for _ in range(probe_iterations):
                t0 = time.perf_counter_ns()
                result = await server.check_turn_url(f"turn:127.0.0.1:{port}", username.decode(), password)
                turn_ns.append(time.perf_counter_ns() - t0)
                turn_ok += int(result["ok"])
        finally:
            transport.close()
        return stun_ns, turn_ns, stun_ok, turn_ok

    stun_ns, turn_ns, stun_ok, turn_ok = asyncio.run(probes())
    return {
        "methodology": {
            "encode_decode": f"{batches} batches x {batch_size} calls each; per-op ns = batch time / {batch_size}; "
                             "p50/p95 across batches.",
            "loopback_probes": f"{probe_iterations} sequential calls of the real server.check_stun_url / "
                               "check_turn_url against tests/_stun_loopback.py on 127.0.0.1 (UDP). TURN = "
                               "Allocate -> 401 challenge -> authenticated Allocate (HMAC-SHA1 "
                               "MESSAGE-INTEGRITY) -> Refresh(lifetime=0).",
        },
        "caveats": [
            "Loopback RTT measures client-side protocol + asyncio socket overhead only; real STUN/TURN RTT "
            "over the internet (e.g. Metered relays) needs the deployment's TURN credentials and is not "
            "measured here.",
        ],
        "encode_decode": encode_decode,
        "loopback_probe_round_trip": {
            "stun_binding": {"success": f"{stun_ok}/{probe_iterations}", **summarize_ns(stun_ns, unit="ms")},
            "turn_allocate_handshake_3_messages": {"success": f"{turn_ok}/{probe_iterations}",
                                                    **summarize_ns(turn_ns, unit="ms")},
        },
    }


# --------------------------------------------------------------------------- #
# 5. Block cache
# --------------------------------------------------------------------------- #


def benchmark_block_cache(batch_size, batches):
    reset_in_memory_state(server)
    server.set_block_pair_cache("user_a", "user_b", True)

    async def measure():
        per_op = []
        for _ in range(batches):
            t0 = time.perf_counter_ns()
            for _ in range(batch_size):
                await server.are_users_blocked_cached("user_b", "user_a")
            per_op.append((time.perf_counter_ns() - t0) / batch_size)
        return per_op

    per_op = asyncio.run(measure())
    reset_in_memory_state(server)
    return {
        "methodology": f"await are_users_blocked_cached() on a warm cache entry, {batches} batches x "
                       f"{batch_size} awaits (reversed pair order to exercise the sorted key).",
        "caveats": ["Cache-miss latency depends on a real MongoDB round trip and is not measured "
                    "(MongoDB is mocked here)."],
        "cache_hit": ns_stats(per_op),
    }


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def redis_server_version(url):
    async def info():
        client = Redis.from_url(url)
        try:
            return (await client.info("server")).get("redis_version")
        finally:
            await client.aclose()
    return asyncio.run(info())


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--quick", action="store_true", help="small sizes / few repeats (smoke run)")
    parser.add_argument("--no-redis", action="store_true", help="skip the real-Redis variants")
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()

    if args.quick:
        sizes, engine_reps, http_reps = [100, 500], 1, 1
        dom_repeats, dom_loops, mod_repeats = 5, 20, 20
        batch_size, batches, probe_iterations = 200, 50, 50
    else:
        sizes, engine_reps, http_reps = [100, 500, 1000, 2000], 3, 3
        dom_repeats, dom_loops, mod_repeats = 15, 200, 300
        batch_size, batches, probe_iterations = 1000, 300, 300

    redis_process, redis_url, redis_note, redis_version = None, None, None, None
    if not args.no_redis:
        redis_process, url_or_reason = start_local_redis()
        if redis_process is None:
            redis_note = url_or_reason
        else:
            redis_url = url_or_reason
            redis_version = redis_server_version(redis_url)

    started = time.perf_counter()
    try:
        print("Warm-up...", flush=True)
        asyncio.run(run_engine_once(200, "cross_college_uniform", 7, "in_memory", None))
        print("1/5 matchmaking", flush=True)
        matchmaking = benchmark_matchmaking(sizes, engine_reps, http_reps, redis_url)
        if redis_note:
            matchmaking["redis_variant_skipped"] = redis_note
        print("2/5 domain filter", flush=True)
        domain = benchmark_domain_filter(dom_repeats, dom_loops)
        print("3/5 moderation", flush=True)
        moderation = benchmark_moderation(mod_repeats)
        print("4/5 STUN/TURN", flush=True)
        stun = benchmark_stun(batch_size, batches, probe_iterations)
        print("5/5 block cache", flush=True)
        block_cache = benchmark_block_cache(batch_size, batches)
    finally:
        if redis_process is not None:
            redis_process.terminate()
            redis_process.wait(timeout=10)

    report = {
        "report": "Campuslink Phase 1 measured metrics",
        "generator": "backend/tests/benchmark_metrics.py" + (" --quick" if args.quick else ""),
        "environment": environment_metadata(redis_version),
        "benchmark_runtime_seconds": round(time.perf_counter() - started, 1),
        "matchmaking": matchmaking,
        "domain_filter": domain,
        "moderation": moderation,
        "stun_turn": stun,
        "block_cache": block_cache,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Wrote {args.output} in {report['benchmark_runtime_seconds']} s")


if __name__ == "__main__":
    main()
