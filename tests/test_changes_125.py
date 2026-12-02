"""changes_125 (25 Nov 2026): the network / one-by-one test (S4.4). Made-up
plans and checkers only.

  1. execute(mode=None) runs as before; mode="network" lets every operation of
     a wave see the store as the wave began; mode="sequential" is
     Sequential-Verify with the real executor pieces (one fixed line, no
     gating, no guards). Every mode measures the seconds of each operation.
  2. hprc/vine_hprc.py, the execute stage: VINE_EXEC_MODE gives each mode its
     own empty reply cache, exec file and result files, and the time fields;
     with it unset nothing changes.
  3. hprc/run.sh: `execute network|sequential` submits one execute job with its
     own name and log; a value left in the shell changes no other run."""
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

ex = importlib.import_module("mrag.vine.execute")  # the module, not the function
from mrag.vine.certificate import Authority, Certificate, Status  # noqa: E402
from mrag.vine.compile import NetworkSpec, instantiate  # noqa: E402
from mrag.vine.experiments import Scenario, make_scenario_verifier, run_sequential  # noqa: E402
from mrag.vine.faults import _sequential_trace  # noqa: E402
from mrag.vine.network import MergeType, Network, Operation  # noqa: E402

T, F, U, NA = Status.TRUE, Status.FALSE, Status.UNKNOWN, Status.NOT_APPLICABLE
ALL = ("llm", "vlm", "calculator", "symbolic", "cross_reference_resolver")
ok = 0


def check(c, what):
    global ok
    assert c, what
    ok += 1
    print("  ok ", what)


class Clock:
    """A clock the made-up checkers move on, so the seconds are exact."""

    def __init__(self):
        self.now = 100.0

    def perf_counter(self):
        return self.now


def ob(i, requires=(), guard=None, auth="STANDARD"):
    d = {"id": i, "claim": f"Made-up check {i} holds.", "type": "applicability", "authority": auth,
         "requires": list(requires), "evidence_hint": [], "source_chunk": "made_up"}
    if guard:
        d["guard"] = guard
    return d


def ids(n):
    return [f"o{i}" for i in range(1, n + 1)]


def compiled(spec):
    net, problems = instantiate(NetworkSpec.from_dict(spec))
    assert problems == [], problems
    return net


# o1 -> {o2, o3, o4} -> m (all three) ; o5 is guarded on o1 being FALSE
FORK = {"query": "q", "terminal": "m",
        "obligations": [ob("o1"), ob("o2", ["o1"]), ob("o3", ["o1"]), ob("o4", ["o1"]),
                        ob("o5", ["o1"], guard={"state": "o1", "status": "FALSE"})],
        "merges": [{"id": "m", "claim": "Made-up rule holds.", "kind": "conjunction",
                    "inputs": ["o2", "o3", "o4"], "authority": "STANDARD"}]}


def watching(table, seen, clock=None, seconds=None, called=None):
    """A checker that records which results it could see, and takes the
    given seconds on the made-up clock."""
    def verify(op, store):
        seen[op.id] = sorted(c.obligation_id for c in store.all() if c.obligation_id)
        if called is not None:
            called.append(op.id)
        if clock is not None:
            clock.now += (seconds or {}).get(op.id, 0.0)
        return Certificate(claim=op.claim, status=table.get(op.id, T), normative_authority=op.normative_authority,
                           verifier=op.verifier, obligation_id=op.id, confidence=0.9)
    return {v: verify for v in ALL}


def statuses(trace):
    return {c.obligation_id: c.status for c in trace.store.all() if c.obligation_id}


def order(trace):
    return [c.obligation_id for c in trace.store.all()]


# =========================================================================== #
print("1. the executor's three modes")
# =========================================================================== #
net = compiled(FORK)
seen_d, seen_n = {}, {}
tr_d = ex.execute(net, watching({}, seen_d))
tr_n = ex.execute(compiled(FORK), watching({}, seen_n), mode="network")
check(tr_d.mode == "default" and tr_n.mode == "network", "the trace says how it was run")
check(tr_d.waves == tr_n.waves == [["o1"], ["o2", "o3", "o4"], ["m"]], "network: the same waves as before")
# (o5's guard is closed, so it is settled as not applying before wave 2)
check(seen_d["o3"] == ["o1", "o2", "o5"] and seen_d["o4"] == ["o1", "o2", "o3", "o5"],
      "default (as before): a later check of a wave sees the earlier ones of the same wave")
check(seen_n["o2"] == seen_n["o3"] == seen_n["o4"] == ["o1", "o5"],
      "network: every check of a wave sees only what was there when the wave began")
check(statuses(tr_d) == statuses(tr_n) and order(tr_d) == order(tr_n),
      "network: the same results, added in the plan's order")
check(statuses(tr_n)["o5"] is NA and "o5" not in seen_n and tr_n.not_applicable.get("o5"),
      "network: a closed guard still settles its check as not applying, with no checker call")
check(tr_d.terminal.status is tr_n.terminal.status is T, "both reach the same decision")

seen_s, called_s = {}, []
tr_s = ex.execute(compiled(FORK), watching({}, seen_s, called=called_s), mode="sequential")
check(tr_s.mode == "sequential" and tr_s.waves == [[i] for i in ids(5)] + [["m"]],
      "sequential: every check in the plan's order, then the merge, one at a time")
check(called_s == ids(5), "sequential: no guard is read -- the guarded check runs too")
check(seen_s["o4"] == ["o1", "o2", "o3"] and seen_s["o5"] == ["o1", "o2", "o3", "o4"],
      "sequential: each step sees every result added before it")
check(not tr_s.skipped and not tr_s.not_applicable and not tr_s.undecided,
      "sequential: nothing is found not to apply and nothing is skipped")
check(tr_s.synchronization_depth == 6 and tr_s.operations_run == 6, "sequential: the depth is the number of steps")

# no gating: a check whose prerequisite failed or is open still runs
called = []
tr = ex.execute(compiled(FORK), watching({"o1": F}, {}, called=called), mode="sequential")
check(called == ids(5) and statuses(tr)["o2"] is T,
      "sequential: a check runs even when what it depends on is FALSE")

# a check that needs a merge's result, and a merge that reads a merge placed after it
nest = {"query": "q", "terminal": "outer",
        "obligations": [ob("a"), ob("b"), ob("c"), ob("d", ["inner"])],
        "merges": [{"id": "outer", "claim": "Outer rule.", "kind": "conjunction", "inputs": ["inner", "c", "d"],
                    "authority": "STANDARD"},
                   {"id": "inner", "claim": "Inner rule.", "kind": "conjunction", "inputs": ["a", "b"],
                    "authority": "STANDARD"}]}
seen = {}
tr = ex.execute(compiled(nest), watching({}, seen), mode="sequential")
outer = tr.store.latest("s_outer")
check(seen["d"] == ["a", "b", "c"], "sequential: a check that needs a merge runs before that merge, without its result")
check(outer.status is U and outer.provenance.get("missing") == ["s_inner"] and tr.terminal is outer,
      "sequential: a merge whose input has no result yet comes out UNKNOWN (the plan's order is kept)")
seen = {}
tr = ex.execute(compiled(nest), watching({}, seen), mode="network")
check(seen["d"] == ["a", "b", "c", "inner"] and tr.terminal.status is T,
      "network: the same plan waits for the inner merge, then runs the check, and decides")

# the same line as experiments.run_sequential (the simulation), check by check
net = Network(query="q", terminal="s_m")
net.states = {"s_g", "s_a", "s_b", "s_m"}
net.operations = [
    Operation("g", "applies", "s_g", [], "llm"),
    Operation("a", "A holds", "s_a", ["s_g"], "calculator"),
    Operation("b", "B holds", "s_b", ["s_g"], "symbolic"),
    Operation("m", "met", "s_m", ["s_a", "s_b"], "merge", merge=MergeType.CONJUNCTION,
              merge_inputs=["s_a", "s_b"])]
for table in ({"g": T, "a": T, "b": T}, {"g": U, "a": T, "b": T}, {"g": T, "a": F, "b": U},
              {"g": F, "a": T, "b": T}):
    sc = Scenario(table)
    sim = run_sequential(net, sc)
    sim_trace = _sequential_trace(net, make_scenario_verifier(sc))
    real = ex.execute(net, {v: make_scenario_verifier(sc) for v in ALL}, mode="sequential")
    check(statuses(real) == statuses(sim_trace) and real.terminal.status is sim.terminal
          and real.operations_run == sim.calls and real.synchronization_depth == sim.latency,
          f"sequential = the simulated Sequential-Verify, check by check, for "
          f"{dict((k, v.value) for k, v in table.items())}")
    check(real.waves == sim_trace.waves == [["g"], ["a"], ["b"], ["m"]], "   in the same order")

# the seconds, on a made-up clock
clock = Clock()
secs = {"o1": 2.0, "o2": 3.0, "o3": 5.0, "o4": 1.0, "o5": 4.0}
old_time = ex.time
ex.time = clock
try:
    tr_n = ex.execute(compiled(FORK), watching({}, {}, clock, secs), mode="network")
    tr_s = ex.execute(compiled(FORK), watching({}, {}, clock, secs), mode="sequential")
    tr_d = ex.execute(compiled(FORK), watching({}, {}, clock, secs))
finally:
    ex.time = old_time
check(tr_n.op_seconds == {"o1": 2.0, "o2": 3.0, "o3": 5.0, "o4": 1.0, "m": 0.0},
      "network: the seconds of every operation that ran (o5 did not run)")
check(tr_n.critical_path_seconds() == 7.0 and tr_n.total_op_seconds() == 11.0,
      "network: the critical path is the slowest of each wave, added up (2 + 5 + 0)")
check(tr_s.critical_path_seconds() == tr_s.total_op_seconds() == 15.0,
      "sequential: the time is the sum of every step (o5 runs too)")
check(tr_d.op_seconds == tr_n.op_seconds, "default: the seconds are measured too")

# a bad mode, and a rejected network
try:
    ex.execute(compiled(FORK), watching({}, {}), mode="parallel")
except ValueError:
    check(True, "an unknown mode is refused")
else:
    raise AssertionError("mode 'parallel' was accepted")
bad = Network(query="q", terminal="s_x")
bad.states = {"s_a"}
bad.operations = [Operation("a", "A", "s_a", ["s_missing"], "llm")]
for m in (None, "network", "sequential"):
    tr = ex.execute(bad, watching({}, {}), mode=m)
    check(tr.problems and not tr.waves and not tr.op_seconds, f"mode {m}: a rejected network runs nothing")


# =========================================================================== #
print("2. the execute stage (hprc/vine_hprc.py), with the API, retrieval and answers made up")
# =========================================================================== #
class _Patched:
    def __init__(self, attrs=(), env=None):
        self.attrs, self.env, self.saved, self.saved_env = list(attrs), dict(env or {}), [], {}

    def __enter__(self):
        for obj, name, value in self.attrs:
            self.saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)
        for k, v in self.env.items():
            self.saved_env[k] = os.environ.get(k)
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return self

    def __exit__(self, *exc):
        for obj, name, value in reversed(self.saved):
            setattr(obj, name, value)
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


sys.path.insert(0, str(REPO / "hprc"))
sys.path.insert(0, str(REPO / "evaluation"))
from mrag.config import CFG  # noqa: E402  (before vine_hprc, which sets MRAG_ENV for Grace)
V = importlib.import_module("vine_hprc")
# the modules themselves (mrag.vine also has functions with these names)
lookup_mod, table_data, run_mod, answer_mod = (importlib.import_module(f"mrag.vine.{m}")
                                               for m in ("lookup", "table_data", "run", "answer"))

PLAN = {"query": "q", "terminal": "m",
        "obligations": [ob("o1"), ob("o2", ["o1"]), ob("o3", ["o1"])],
        "merges": [{"id": "m", "claim": "Made-up rule holds.", "kind": "conjunction",
                    "inputs": ["o2", "o3"], "authority": "STANDARD"}]}
SECS = {"o1": 2.0, "o2": 3.0, "o3": 5.0}


class World:
    """Everything the stage reaches outside itself, made up."""

    def __init__(self, base: Path):
        self.caches, self.modes, self.lines, self.clock = [], [], [], Clock()
        self.api_calls = 0
        img = base / "fig.png"
        img.write_bytes(b"png")
        kg = SimpleNamespace(figure=lambda name: "n1", g=SimpleNamespace(nodes={"n1": {"image_path": str(img)}}))
        self.pipeline = SimpleNamespace(retriever=object(), kg=kg)

    def make_ask(self, model, effort=None, max_tokens=None, cache_dir=None, **k):
        self.caches.append(cache_dir)
        world = self

        def ask(prompt, images=None):
            world.api_calls += 1
            ask.last = {"cache_key": f"k{world.api_calls}", "cached": False, "finish_reason": "end_turn",
                        "model": model, "usage": {"input_tokens": 100, "output_tokens": 10}, "seconds": 1.0}
            ask.calls.append(ask.last)
            return '{"ok": true, "shape": "made-up"}'

        def converse(prompt, images, specs, run, max_lookups=0):
            return ask(prompt) and '{"title": "made-up"}', {"turns": 2}
        ask.calls, ask.last, ask.converse = [], None, converse
        return ask

    def build_verifiers(self, tables=None, kg=None, retriever=None, ask=None, query="", **k):
        world = self

        def verify(op, store):
            ask("check " + op.id)
            world.clock.now += SECS.get(op.id, 0.0)
            return Certificate(claim=op.claim, status=T, normative_authority=op.normative_authority,
                               verifier=op.verifier, obligation_id=op.id, confidence=0.9)
        return {v: verify for v in ALL}

    def answer(self, q, net, trace, verbalize=None):
        if q in self.answer_fails:
            raise RuntimeError("made-up crash")
        verbalize("write the answer")
        return SimpleNamespace(as_dict=lambda: {"text": "Made-up answer.", "citations": []})

    def execute(self, net, verifiers, **k):
        self.modes.append(k.get("mode"))
        return self.real_execute(net, verifiers, **k)


class FakeLookups:
    def __init__(self, view, max_lookups=2):
        self.log = [{"tool": "open_section"}]

    def specs(self):
        return []

    def run(self, *a, **k):
        return ""


def stage(base: Path, qfile: Path, mode: str, answer_fails=()):
    """Run the execute stage once; return (exit code, run, world)."""
    w = World(base)
    w.real_execute = ex.execute
    w.answer_fails = set(answer_fails)
    env = {"VINE_QUESTIONS": str(qfile), "VINE_REPEAT": None, "VINE_PROBE": None, "VINE_PAGES_FILE": None,
           "VINE_EXEC_MODE": mode, "ANTHROPIC_API_KEY": "made-up"}
    patches = [(CFG, "base_dir", base), (V, "load_retrieval", lambda: w.pipeline),
               (V, "say", lambda *a: w.lines.append(" ".join(str(x) for x in a))),
               (importlib.import_module("mrag.vine.anthropic_client"), "make_ask_anthropic", w.make_ask),
               (lookup_mod, "ManualView", SimpleNamespace(from_retriever=lambda r: object())),
               (lookup_mod, "Lookups", FakeLookups), (table_data, "load", lambda p: []),
               (run_mod, "build_verifiers", w.build_verifiers), (answer_mod, "answer", w.answer),
               (ex, "execute", w.execute), (ex, "time", w.clock),
               (V.ec, "print_exec_summary", lambda *a: None), (V.ec, "summarize_execution", lambda *a: {}),
               (V.ec, "print_execution", lambda *a: None), (V.vr, "print_answers", lambda *a: None)]
    with _Patched(patches, env):
        R = V.Run()
        if not R.plans_file.exists():
            # stored the way the parse stage stores a plan (NetworkSpec.as_dict)
            spec = NetworkSpec.from_dict(PLAN).as_dict()
            plans = {q: {"question": t, "outcome": "valid first time", "spec": spec} for q, t in R.questions.items()}
            plans["VQ902"]["spec"] = None                    # a plan that failed
            R.plans_file.write_text(json.dumps(plans))
        code = V.stage_execute(R)
    return code, R, w


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps({"VQ901": "Made-up question one?", "VQ902": "Made-up question two?"}))

    # ---- unset: as before
    code, R, w = stage(base, qfile, None)
    runs = R.runs
    check(code == 0 and w.caches == [str(runs / "checker_cache")], "unset: the shared reply cache, as before")
    check(w.modes and set(w.modes) == {None}, "unset: execute() is called as before (no mode)")
    rec = json.loads((R.run_dir / f"exec_{R.commit}.json").read_text())["records"]
    check(len(rec) == len(R.questions) and not any("exec_mode" in r or "op_seconds" in r for r in rec),
          "unset: the exec file and its records are as before")
    check(len(list(R.run_dir.glob("vine_run_2*.json"))) == 1 and len(list(R.run_dir.glob("answers_sealed_2*.txt"))) == 1,
          "unset: the result files are named as before")
    check(not any("MODE" in x for x in w.lines), "unset: no test-mode lines in the log")

    # ---- network
    code, R, w = stage(base, qfile, "network")
    check(code == 0 and w.caches == [str(runs / f"checker_cache_network_{R.commit}")],
          "network: its own reply cache, named by mode and commit")
    check(set(w.modes) == {"network"}, "network: execute() runs in network mode")
    ef = R.run_dir / f"exec_{R.commit}_network.json"
    recs = {r["case_id"]: r for r in json.loads(ef.read_text())["records"]}
    r1 = recs["VQ901"]
    check(r1["exec_mode"] == "network" and r1["waves"] == [["o1"], ["o2", "o3"], ["m"]],
          "network: the record says its mode, with the waves")
    check(r1["op_seconds"] == {"o1": 2.0, "o2": 3.0, "o3": 5.0, "m": 0.0} and r1["ops_seconds_sum"] == 10.0
          and r1["critical_path_seconds"] == 7.0, "network: the seconds of each check, their sum and the critical path")
    check("answer_seconds" in r1 and r1["calls_from_cache"] == 0 and len(r1["calls"]) == 4,
          "network: the answer's seconds, and every call is new (3 checks + the answer)")
    check(recs["VQ902"]["exec_mode"] == "network" and recs["VQ902"]["answer"] is None,
          "network: a failed plan is recorded with the mode, and nothing is run for it")
    man = json.loads((R.run_dir / f"exec_manifest_{R.commit}_network.json").read_text())
    specs = json.dumps({q: json.loads(R.plans_file.read_text())[q].get("spec") for q in sorted(R.questions)},
                       sort_keys=True)
    fp = hashlib.sha256(specs.encode()).hexdigest()[:12]
    check(man["exec_mode"] == "network" and man["checker_cache"] == f"checker_cache_network_{R.commit}"
          and man["plans_fingerprint"] == fp, "network: its own manifest, with the plans' fingerprint")
    vrun = list(R.run_dir.glob("vine_run_network_*.json"))
    check(len(vrun) == 1 and json.loads(vrun[0].read_text())["exec_mode"] == "network"
          and len(list(R.run_dir.glob("answers_sealed_network_*.txt"))) == 1,
          "network: its own result and answer files")
    specs = json.dumps({q: json.loads(R.plans_file.read_text())[q].get("spec") for q in sorted(R.questions)},
                       sort_keys=True)
    fp = hashlib.sha256(specs.encode()).hexdigest()[:12]
    check(any(f"MODE network: plans fingerprint {fp}" in x for x in w.lines), "network: the plans' fingerprint is logged")
    check(any("steps 3 sum 10s path 7s" in x for x in w.lines), "network: the log line shows steps, sum and path")
    before = ef.read_bytes()

    # ---- sequential, in the same folder
    code, R, w = stage(base, qfile, "sequential")
    sf = R.run_dir / f"exec_{R.commit}_sequential.json"
    r1 = {r["case_id"]: r for r in json.loads(sf.read_text())["records"]}["VQ901"]
    check(code == 0 and w.caches == [str(runs / f"checker_cache_sequential_{R.commit}")] and set(w.modes) == {"sequential"},
          "sequential: its own reply cache, and execute() in sequential mode")
    check(r1["waves"] == [["o1"], ["o2"], ["o3"], ["m"]] and r1["critical_path_seconds"] == r1["ops_seconds_sum"] == 10.0,
          "sequential: one step at a time; its time is the sum")
    check(ef.read_bytes() == before, "sequential: the network's exec file is untouched")
    check(len(list(R.run_dir.glob("vine_run_sequential_*.json"))) == 1, "sequential: its own result file")

    # ---- the same mode again: the done records are kept, no question is asked again
    code, R, w = stage(base, qfile, "network")
    check(code == 0 and w.api_calls == 3 and ef.read_bytes() != b"", "network again: only the 3 start-up probes call the API")
    check(any(f"{len(R.questions)} already executed" in x and "), 0 to execute" in x for x in w.lines),
          "network again: every question is already executed")

    # ---- refused before any call
    for bad in ("parallel", "Network"):
        try:
            stage(base, qfile, bad)
        except AssertionError as e:
            check("VINE_EXEC_MODE" in str(e), f"VINE_EXEC_MODE={bad!r} is refused before any API call")
        else:
            raise AssertionError(f"{bad!r} was accepted")
    # a question that stops with an error: recorded with its mode, the stage says so
    with tempfile.TemporaryDirectory() as d2:
        code, R2, w2 = stage(Path(d2), qfile, "sequential", answer_fails={"Made-up question one?"})
        bad_rec = {r["case_id"]: r for r in json.loads(
            (R2.run_dir / f"exec_{R2.commit}_sequential.json").read_text())["records"]}["VQ901"]
        check(code == 1 and bad_rec.get("error") and bad_rec.get("exec_mode") == "sequential",
              "a question that stops with an error keeps its mode in the record; the stage ends with 1")
    with _Patched([(CFG, "base_dir", base), (V, "say", lambda *a: None), (sys, "argv", ["vine_hprc.py", "parse"])],
                  {"VINE_QUESTIONS": str(qfile), "VINE_REPEAT": None, "VINE_PROBE": None,
                   "VINE_PAGES_FILE": None, "VINE_EXEC_MODE": "network"}):
        check(V.main() == 2, "VINE_EXEC_MODE with another stage: stopped")


# =========================================================================== #
print("3. hprc/run.sh, with sbatch made up")
# =========================================================================== #
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    scratch, stubs = d / "scratch", d / "stubs"
    (scratch / "vine").mkdir(parents=True)
    (scratch / "vine" / ".done_models").write_text("")
    (scratch / "vine" / "anthropic_key").write_text("k")
    stubs.mkdir()
    (stubs / "sbatch").write_text('#!/bin/bash\necho "$@" >> "$SIM_LOG"\necho $((RANDOM + 1000))\n')
    (stubs / "sbatch").chmod(0o755)
    (stubs / "squeue").write_text('#!/bin/bash\n[ -z "${SIM_QUEUE_FAIL:-}" ] || exit 1\nprintf "%b" "${SIM_QUEUE:-}"\n')
    (stubs / "squeue").chmod(0o755)
    log = d / "sbatch.log"
    qf = d / "q.json"
    qf.write_text("{}")
    bash = shutil.which("bash")

    def sh(*args, extra=None):
        if log.exists():
            log.unlink()
        env = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(d / "home"), "SCRATCH": str(scratch),
               "USER": "u", "SIM_LOG": str(log), **(extra or {})}
        p = subprocess.run([bash, str(REPO / "hprc" / "run.sh"), *args], env=env,
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, (log.read_text().splitlines() if log.exists() else [])

    for m in ("network", "sequential"):
        code, out, calls = sh("123", "1", "execute", m, extra={"VINE_QUESTIONS": str(qf)})
        check(code == 0 and len(calls) == 1, f"execute {m}: one job")
        c = calls[0]
        check(f"--job-name=vine_execute_{m} " in c and f"vine_execute_{m}_%j.log" in c and "STAGE=execute" in c
              and f"VINE_EXEC_MODE={m}," in c and f"VINE_QUESTIONS={qf}," in c and "--time=10:00:00" in c
              and "--gres=gpu:a100:1" in c and "--dependency" not in c,
              f"execute {m}: its own job name and log, the mode and questions passed, 1 GPU, 10 h")
    for args, extra in ((("123", "1", "execute", "netwrk"), {"VINE_QUESTIONS": str(qf)}),
                        (("123", "1", "execute", "network"), {}),
                        (("123", "1", "execute", "network"), {"VINE_QUESTIONS": str(d / "none.json")})):
        code, out, calls = sh(*args, extra=extra)
        what = ("no questions file" if not extra else "a questions file that is not there"
                if not Path(extra["VINE_QUESTIONS"]).exists() else "a questions file")
        check(code == 1 and calls == [], f"refused, nothing submitted: mode {args[3]!r} with {what}")
    code, out, calls = sh("123", "1", "execute", extra={"VINE_QUESTIONS": str(qf), "VINE_EXEC_MODE": "sequential"})
    check(code == 0 and len(calls) == 1 and "--job-name=vine_execute " in calls[0]
          and "VINE_EXEC_MODE=,VINE_MAX_CHECKS=" in calls[0] and "STAGE=execute" in calls[0] and "vine_execute_%j.log" in calls[0],
          "plain execute: as before, and a value left in the shell is overridden with nothing")
    code, out, calls = sh("123", "8", "parse", extra={"VINE_EXEC_MODE": "network"})
    check(code == 0 and len(calls) == 2 and all("VINE_EXEC_MODE=,VINE_MAX_CHECKS=" in c for c in calls)
          and "--job-name=vine_parse " in calls[0] and "--job-name=vine_execute " in calls[1],
          "parse + execute: as before")
    code, out, calls = sh("123", "8", "parse", "network", extra={"VINE_QUESTIONS": str(qf)})
    check(code == 1 and calls == [], "parse with a 4th argument: refused, nothing submitted")
    queue = "777 vine_execute_network\n778 vine_parse\n779 vine_retrieval\n780 vine_answer_q150\n"
    code, out, calls = sh("123", "1", "execute", "sequential", extra={"VINE_QUESTIONS": str(qf), "SIM_QUEUE": queue})
    check(code == 0 and len(calls) == 1 and "--dependency=afterany:777:779 " in calls[0] and "777:779" in out,
          "a mode waits for the VINE execute and retrieval jobs already queued (one vector store)")
    code, out, calls = sh("123", "1", "execute", extra={"VINE_QUESTIONS": str(qf), "SIM_QUEUE": queue})
    check(code == 0 and len(calls) == 1 and "--dependency" not in calls[0], "plain execute: no waiting added (as before)")
    code, out, calls = sh("123", "1", "execute", "network", extra={"VINE_QUESTIONS": str(qf), "SIM_QUEUE_FAIL": "1"})
    check(code == 1 and calls == [] and "could not read the queue" in out,
          "a mode, when the queue cannot be read: refused, nothing submitted")
    code, out, calls = sh("123", "1", "execute", "network", "extra", extra={"VINE_QUESTIONS": str(qf)})
    check(code == 1 and calls == [], "a mode with a 5th argument: refused, nothing submitted")

print(f"\nALL CHANGES_125 CHECKS PASSED ({ok})")
