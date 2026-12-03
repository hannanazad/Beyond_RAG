"""changes_127 (2 Dec 2026): the re-plan (run 4.3). Made-up plans, servers and checkers only.

The given questions only (no DEV) are planned again with more room for the
parser's output, in a folder of their own (parser_runs_faster/replan_NAME/), from
the shared Kq file; then the plain execute stage runs those plans there. Builds on
changes_126 (and so changes_125): their checks run first.

  1. Run: the re-plan's folder, questions and refusals
  2. the parse stage: the larger window, the output limit, the reply time limit,
     the same window when resumed, its own cache and plans
  3. the execute stage: plain mode, its own files and cache, the checks limit
  4. main(): only the parse and execute stages
  5. hprc/run.sh: `replan NAME ID:ID [parse|execute]`"""
import hashlib
import importlib
import json
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
print("0. changes_126's own checks first (and changes_125's)")
T126 = runpy.run_path(str(REPO / "tests" / "test_changes_126.py"))
T125 = T126["T125"]
V, CFG, _Patched, World = T125["V"], T125["CFG"], T125["_Patched"], T125["World"]
PLAN, FakeLookups, ex = T125["PLAN"], T125["FakeLookups"], T125["ex"]
lookup_mod, table_data, run_mod, answer_mod = (T125[k] for k in ("lookup_mod", "table_data", "run_mod", "answer_mod"))
from mrag.vine.compile import NetworkSpec  # noqa: E402

ok = 0
IDS = ["VQ903", "VQ901"]                       # out of order on purpose: the order given is kept
QUESTIONS = {"VQ901": "Made-up question one?", "VQ902": "Made-up question two?",
             "VQ903": "Made-up question three?"}
CLEAR = {"VINE_REPEAT": None, "VINE_PROBE": None, "VINE_PAGES_FILE": None, "VINE_PAGES": None,
         "VINE_EXEC_MODE": None, "VINE_REPLAN": None, "VINE_REPLAN_IDS": None, "VINE_MAX_CHECKS": None}


def check(c, what):
    global ok
    assert c, what
    ok += 1
    print("  ok ", what)


def make_run(base, qfile=None, name=None, ids=None, **env):
    e = {**CLEAR, "VINE_QUESTIONS": str(qfile) if qfile else None, "VINE_REPLAN": name,
         "VINE_REPLAN_IDS": ids, **env}
    with _Patched([(CFG, "base_dir", Path(base)), (V, "say", lambda *a: None)], e):
        return V.Run()


def refused(what, base, qfile=None, name=None, ids=None, needle="", **env):
    try:
        make_run(base, qfile, name, ids, **env)
    except AssertionError as e:
        check(needle in str(e), f"refused: {what}")
    else:
        raise AssertionError(f"accepted: {what}")


print("1. Run: the re-plan's folder, questions and refusals")
with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    first = make_run(base, qfile)
    rp = make_run(base, qfile, "t43", ":".join(IDS))
    check(first.replan == "" and first.runs == base / "parser_runs_faster" and len(first.dev_ids) == 11
          and first.set_name == "sealed", "unset: a normal run, as before (11 DEV + the questions file)")
    check(rp.runs == base / "parser_runs_faster" / "replan_t43" and rp.model_cache == rp.runs / "model_cache"
          and rp.run_dir.parent == rp.runs and rp.run_dir.is_dir(), "replan: its own folder and model cache")
    check(rp.run_dir.name == first.run_dir.name and rp.plans_file != first.plans_file,
          "replan: the same run-folder name (code, store, instructions), its own plans file")
    check(rp.kq_file == first.kq_file, "replan: the shared Kq file (read only)")
    check(rp.dev == [] and rp.dev_ids == [] and list(rp.questions) == IDS and rp.answer_set == {q: QUESTIONS[q] for q in IDS}
          and rp.set_name == "replanned", "replan: the given questions only, in the order given, no DEV")
    check(list(make_run(base, qfile, "t43", "VQ903,VQ901").questions) == IDS, "replan: ids joined by ',' too")
    check(list(make_run(base, qfile, "t43", " VQ901 ").questions) == ["VQ901"], "replan: one id, spaces ignored")
    refused("a bad name", base, qfile, "../x", "VQ901", "VINE_REPLAN")
    refused("a name with a space", base, qfile, "a b", "VQ901", "VINE_REPLAN")
    refused("no questions file", base, None, "t43", "VQ901", "VINE_QUESTIONS")
    refused("no ids", base, qfile, "t43", "", "VINE_REPLAN_IDS")
    refused("an id not in the file", base, qfile, "t43", "VQ901:VQ999", "VQ999")
    refused("an id twice", base, qfile, "t43", "VQ901:VQ901", "twice")
    refused("ids without a name", base, qfile, None, "VQ901", "VINE_REPLAN is not")
    refused("with a repeat run", base, qfile, "t43", "VQ901", "repeat", VINE_REPEAT="r1")
    refused("with a pages run", base, qfile, "t43", "VQ901", "pages", VINE_PAGES_FILE=str(qfile), VINE_PAGES="5")
    check(sorted(x.name for x in (base / "parser_runs_faster").glob("replan_*")) == ["replan_t43"],
          "a refused re-plan makes no folder (only the accepted name t43 has one)")
    check(make_run(base, qfile, "  ").runs == first.runs, "an empty name is a normal run")


print("2. the parse stage (servers, model and graph made up)")
from mrag import kg_vine  # noqa: E402
from mrag.vine import vllm_client as vc  # noqa: E402
import mrag.vine.parser as parser_mod  # noqa: E402


def parse_world(base, server_len, fits=None):
    w = {"launched": [], "caches": [], "budgets": [], "prompts": [], "timeouts": [], "lines": []}

    def fake_launch(vllm_bin, model, log_path, port, env, say, **kw):
        w["launched"].append(dict(kw))
        if fits is not None and kw["min_model_len"] > fits:
            raise vc.ServerFailed(f"made up: the working memory holds {fits} tokens")
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        Path(log_path).write_text("[vine-pin pid 9] Triton tuning pinned (...)\n")
        return {"base_url": f"http://127.0.0.1:{port}", "max_model_len": server_len, "cmd": ["vllm"]}

    def fake_make_ask_vllm(url, name, **k):
        w["caches"].append(k.get("cache_dir"))
        w["timeouts"].append((k.get("cache_dir"), k.get("timeout", "default")))

        def ask(prompt, images=None):
            w["prompts"].append(prompt)
            ask.last = {"cache_key": "k", "cached": False, "finish_reason": "stop", "prompt_sha256": "p"}
            return '{"ok": true}'
        ask.last = None
        return ask

    class FakeBudgetedAsk:
        def __init__(self, make_ask, base_url, served_name, max_len, max_tokens, **k):
            w["budgets"].append((max_len, max_tokens))
            self.ask = make_ask(max_tokens)

        def __call__(self, prompt, images=None):
            return self.ask(prompt, images)

    def fake_parser(ask, **k):
        def parse(question, chunks, section, figures):
            ask("PLAN FOR " + question)
            return None, {"made": True}
        return parse

    def fake_record(qid, q, v, spec, rep, net, secs, case=None):
        return {"case_id": qid, "question": q, "outcome": "valid first time", "attempts": 1, "stats": {},
                "seconds": secs, "calls": [], "spec": None, "raw_replies": [], "problems": []}

    patches = [
        (CFG, "base_dir", base), (V, "say", lambda *a: w["lines"].append(" ".join(str(x) for x in a))),
        (kg_vine, "VineKG", lambda *a, **k: type("KG", (), {"is_known_citation": staticmethod(lambda r: True)})()),
        (table_data, "load", lambda p: []),
        (vc, "launch", fake_launch), (vc, "make_ask_vllm", fake_make_ask_vllm), (vc, "stop_server", lambda s: None),
        (V.vr, "BudgetedAsk", FakeBudgetedAsk), (parser_mod, "make_semantic_parser", fake_parser),
        (V.pc, "make_record", fake_record), (V.pc, "print_summary", lambda *a: None),
        (V.pc, "summarize", lambda *a: {}), (V.pc, "print_plan", lambda *a: None)]
    env = {"CUDA_VISIBLE_DEVICES": "0,1", "VLLM_ENV": str(base / "venv"), "HF_HUB_CACHE": str(base / "hf"),
           "TMPDIR": str(base / "tmp")}
    return w, patches, env


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    hub = base / "hf" / ("models--" + V.MODEL_ID.replace("/", "--")) / "snapshots" / V.REVISION
    hub.mkdir(parents=True)
    (hub / "config.json").write_text("{}")
    first = make_run(base, qfile)
    kq = {q: {"question": t, "chunks": [], "figures": []} for q, t in first.questions.items()}
    first.kq_file.write_text(json.dumps(kq))
    kq_before = first.kq_file.read_bytes()
    first.plans_file.write_text(json.dumps({"VQ901": {"question": QUESTIONS["VQ901"], "outcome": "failed"}}))
    plans_before = first.plans_file.read_bytes()

    for server_len, want in ((102400, 102400 - 21504), (131072, 131072 - 21504)):
        rp = make_run(base, qfile, f"t{server_len}", ":".join(IDS))
        w, patches, env = parse_world(base, server_len)
        with _Patched(patches, {**CLEAR, **env, "VINE_QUESTIONS": str(qfile), "VINE_REPLAN": rp.replan,
                                "VINE_REPLAN_IDS": ":".join(IDS)}):
            code = V.stage_parse(rp)
        check(code == 0 and sorted(json.loads(rp.plans_file.read_text())) == sorted(IDS),
              f"parse ({server_len:,}): only the given questions are planned, into the re-plan's plans file")
        check(len(w["launched"]) == 2 and all(k == {**V.PARSER_SERVER, "max_model_len": 131072, "min_model_len": 98304,
                                                    "gpu_memory_utilization": 0.95} for k in w["launched"]),
              f"parse ({server_len:,}): the servers ask for 131,072 (at least 98,304) at 0.95; the rest as before")
        check(sorted(w["timeouts"], key=str) == sorted([(None, "default"), (str(rp.model_cache), 4 * 3600)] * 2, key=str),
              f"parse ({server_len:,}): the parser's client waits up to 4 h for a reply; the start-up probe as before")
        check(w["budgets"] and all(b == (server_len, want) for b in w["budgets"]),
              f"parse ({server_len:,}): the output limit is the window minus 21,504 = {want:,}, no 49,152 cap")
        check(set(w["caches"]) == {None, str(rp.model_cache)},
              f"parse ({server_len:,}): the parser's client uses the re-plan's own model cache")
        check(sorted(p for p in w["prompts"] if p.startswith("PLAN FOR ")) == sorted("PLAN FOR " + QUESTIONS[q] for q in IDS),
              f"parse ({server_len:,}): the questions' own text from the shared Kq")
        man = json.loads((rp.run_dir / "parse_manifest.json").read_text())
        check(man["max_tokens"] == want and man["replan"]["name"] == rp.replan and man["replan"]["questions"] == IDS
              and man["replan"]["server"] == V.REPLAN_SERVER and man["kq_file"] == first.kq_file.name
              and man["max_model_len"] == server_len and man["replan"]["http_timeout_s"] == 4 * 3600
              and man["replan"]["server_asked"] == {"max_model_len": 131072, "min_model_len": 98304},
              f"parse ({server_len:,}): the manifest records the re-plan, its settings and the Kq file")

    # resumed (e.g. after the time limit): the window the first job got, so the same output limit
    rp = make_run(base, qfile, "t102400", ":".join(IDS))
    plans = json.loads(rp.plans_file.read_text())
    rp.plans_file.write_text(json.dumps({"VQ903": plans["VQ903"]}))      # VQ901 still to make
    w, patches, env = parse_world(base, 102400)
    with _Patched(patches, {**CLEAR, **env, "VINE_QUESTIONS": str(qfile), "VINE_REPLAN": "t102400",
                            "VINE_REPLAN_IDS": ":".join(IDS)}):
        code = V.stage_parse(rp)
    check(code == 0 and len(w["launched"]) == 1 and w["launched"][0]["max_model_len"] == 102400
          and w["launched"][0]["min_model_len"] == 102400 and w["budgets"] == [(102400, 102400 - 21504)]
          and w["prompts"][-1] == "PLAN FOR " + QUESTIONS["VQ901"],
          "parse resumed: asks for exactly the first job's window (102,400), so the same output limit; only VQ901 made")
    man = json.loads((rp.run_dir / "parse_manifest.json").read_text())
    check(man["replan"]["server_asked"] == {"max_model_len": 102400, "min_model_len": 102400},
          "parse resumed: the manifest records the window asked for")
    # resumed, but that window no longer fits: stopped, saying how to go on
    rp.plans_file.write_text(json.dumps({"VQ903": plans["VQ903"]}))
    w, patches, env = parse_world(base, 101376, fits=101376)
    with _Patched(patches, {**CLEAR, **env, "VINE_QUESTIONS": str(qfile), "VINE_REPLAN": "t102400",
                            "VINE_REPLAN_IDS": ":".join(IDS)}):
        code = V.stage_parse(rp)
    check(code == 1 and not w["prompts"] and any("parse_manifest_first.json" in x for x in w["lines"]),
          "parse resumed, the first job's window no longer fits: stopped before any question, saying how to go on")
    # the questions file's text differs from the one the shared Kq was made with
    q2 = base / "questions_other.json"
    q2.write_text(json.dumps({**QUESTIONS, "VQ903": "Made-up question three, worded otherwise?"}))
    rp = make_run(base, q2, "tq2", "VQ903")
    w, patches, env = parse_world(base, 131072)
    try:
        with _Patched(patches, {**CLEAR, **env, "VINE_QUESTIONS": str(q2), "VINE_REPLAN": "tq2", "VINE_REPLAN_IDS": "VQ903"}):
            V.stage_parse(rp)
    except AssertionError as e:
        check("never makes it" in str(e) and not w["launched"],
              "parse: a question whose text differs from the shared Kq's: stopped before any server, saying why")
    else:
        raise AssertionError("a re-plan with other question text was accepted")
    check(first.kq_file.read_bytes() == kq_before and first.plans_file.read_bytes() == plans_before,
          "parse: the shared Kq and the first run's plans are untouched")

    # a normal parse: the same as before
    w, patches, env = parse_world(base, 73728)
    with _Patched(patches, {**CLEAR, **env, "VINE_QUESTIONS": str(qfile)}):
        normal = V.Run()
        normal.plans_file.unlink()
        code = V.stage_parse(normal)
    check(code == 0 and all(k == V.PARSER_SERVER for k in w["launched"]) and w["budgets"]
          and all(b == (73728, 49152) for b in w["budgets"]) and {t for _, t in w["timeouts"]} == {"default"},
          "unset: the servers, the output limit (49,152) and the reply time limit as before")
    man = json.loads((normal.run_dir / "parse_manifest.json").read_text())
    check(man["replan"] is None and man["max_tokens"] == 49152, "unset: the manifest says no re-plan")


print("3. the execute stage")


def stage_replan(base, qfile, name, ids, mode=None, failed=(), expect_error=False, **env):
    """The execute stage of a re-plan once; return (exit code, run, world), or
    (the AssertionError, run, world) when expect_error."""
    w = World(base)
    w.real_execute = ex.execute
    w.answer_fails = set()
    e = {**CLEAR, "VINE_QUESTIONS": str(qfile), "VINE_EXEC_MODE": mode, "VINE_REPLAN": name,
         "VINE_REPLAN_IDS": ids, "ANTHROPIC_API_KEY": "made-up", **env}
    patches = [(CFG, "base_dir", base), (V, "load_retrieval", lambda: w.pipeline),
               (V, "say", lambda *a: w.lines.append(" ".join(str(x) for x in a))),
               (importlib.import_module("mrag.vine.anthropic_client"), "make_ask_anthropic", w.make_ask),
               (lookup_mod, "ManualView", type("MV", (), {"from_retriever": staticmethod(lambda r: object())})),
               (lookup_mod, "Lookups", FakeLookups), (table_data, "load", lambda p: []),
               (run_mod, "build_verifiers", w.build_verifiers), (answer_mod, "answer", w.answer),
               (ex, "execute", w.execute), (ex, "time", w.clock),
               (V.ec, "print_exec_summary", lambda *a: None), (V.ec, "summarize_execution", lambda *a: {}),
               (V.ec, "print_execution", lambda *a: None), (V.vr, "print_answers", lambda *a: None)]
    with _Patched(patches, e):
        R = V.Run()
        if not R.plans_file.exists():
            spec = NetworkSpec.from_dict(PLAN).as_dict()
            plans = {q: {"question": t, "outcome": "valid first time", "spec": spec} for q, t in R.questions.items()}
            for q in failed:
                plans[q]["spec"] = None
            R.plans_file.write_text(json.dumps(plans))
        try:
            code = V.stage_execute(R)
        except AssertionError as e:
            if not expect_error:
                raise
            return e, R, w
    return code, R, w


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    first = make_run(base, qfile)
    main_files = sorted(p.name for p in first.run_dir.iterdir())

    code, R, w = stage_replan(base, qfile, "t43", ":".join(IDS), failed=("VQ901",))
    check(code == 0 and w.caches == [str(R.runs / "checker_cache")] and R.runs.name == "replan_t43",
          "execute: the re-plan's own (new) reply cache, in its own folder")
    check(w.modes and set(w.modes) == {None}, "execute: execute() runs exactly as the plain stage (no mode)")
    ef = R.run_dir / f"exec_{R.commit}.json"
    recs = {r["case_id"]: r for r in json.loads(ef.read_text())["records"]}
    check(sorted(recs) == sorted(IDS) and recs["VQ903"].get("answer") and recs["VQ901"]["answer"] is None
          and not any("exec_mode" in r for r in recs.values()),
          "execute: the given questions only; a failed plan is recorded and nothing is run for it")
    man = json.loads((R.run_dir / f"exec_manifest_{R.commit}.json").read_text())
    specs = json.dumps({q: json.loads(R.plans_file.read_text())[q].get("spec") for q in sorted(R.questions)},
                       sort_keys=True)
    fp = hashlib.sha256(specs.encode()).hexdigest()[:12]
    check(man["replan"] == "t43" and man["checker_cache"] == "checker_cache" and man["plans_fingerprint"] == fp
          and "exec_mode" not in man, "execute: the manifest records the re-plan and its plans' fingerprint")
    check(any(f"RE-PLAN t43: plans fingerprint {fp}" in x for x in w.lines), "execute: the fingerprint is logged")
    check(any("plans: 3 checks in all; limit 600" in x for x in w.lines), "execute: the checks limit is 600 by default")
    check(len(list(R.run_dir.glob("answers_replanned_2*.txt"))) == 1 and len(list(R.run_dir.glob("vine_run_2*.json"))) == 1,
          "execute: its own answer and result files, in the re-plan's folder")
    check(sorted(p.name for p in first.run_dir.iterdir()) == main_files, "execute: nothing new in the first run's folder")

    code, R, w = stage_replan(base, qfile, "t43", ":".join(IDS))
    check(code == 0 and w.api_calls == 3, "execute again: only the 3 start-up probes call the API")

    with tempfile.TemporaryDirectory() as d2:
        code, R2, w2 = stage_replan(Path(d2), qfile, "t43", ":".join(IDS), VINE_MAX_CHECKS="5")
        check(code == 1 and w2.api_calls == 0 and any("STOPPED before any checker call: 6 checks" in x for x in w2.lines)
              and not (R2.run_dir / f"exec_{R2.commit}.json").exists(),
              "execute: more checks than VINE_MAX_CHECKS: stopped before any API call")
        code, R2, w2 = stage_replan(Path(d2), qfile, "t43", ":".join(IDS), VINE_MAX_CHECKS="6")
        check(code == 0, "execute: with VINE_MAX_CHECKS raised, it goes ahead")
    err, R, w = stage_replan(base, qfile, "t43", ":".join(IDS), mode="rerun", expect_error=True)
    check(isinstance(err, AssertionError) and "plain execute" in str(err) and w.api_calls == 0 and w.caches == [],
          "execute: a re-plan with VINE_EXEC_MODE is refused before any API call")


print("4. main(): the re-plan runs the parse and execute stages only")
with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    called = []
    fake = {s: (lambda R, s=s: called.append((s, R.replan)) or 0) for s in ("retrieval", "parse", "execute", "probe")}
    with _Patched([(CFG, "base_dir", base), (V, "say", lambda *a: None)]
                  + [(V, f"stage_{s}", f) for s, f in fake.items()],
                  {**CLEAR, "VINE_QUESTIONS": str(qfile), "VINE_REPLAN": "t43", "VINE_REPLAN_IDS": "VQ901"}):
        for st in ("retrieval", "probe"):
            with _Patched([(sys, "argv", ["vine_hprc.py", st])]):
                check(V.main() == 2, f"replan with the {st} stage: stopped")
        for st in ("parse", "execute"):
            with _Patched([(sys, "argv", ["vine_hprc.py", st])]):
                V.main()
    check(called == [("parse", "t43"), ("execute", "t43")], "replan: the parse and execute stages run, nothing else")


print("5. hprc/run.sh, with sbatch made up")
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    scratch, stubs = d / "scratch", d / "stubs"
    (scratch / "vine").mkdir(parents=True)
    (scratch / "vine" / ".done_models").write_text("")
    (scratch / "vine" / "anthropic_key").write_text("k")
    stubs.mkdir()
    (stubs / "sbatch").write_text('#!/bin/bash\necho "$@" >> "$SIM_LOG"\nn=$(( $(wc -l < "$SIM_LOG") + 500 )); echo $n\n')
    (stubs / "sbatch").chmod(0o755)
    (stubs / "squeue").write_text('#!/bin/bash\nprintf "%b" "${SIM_QUEUE:-}"\n')
    (stubs / "squeue").chmod(0o755)
    log = d / "sbatch.log"
    qf = d / "q.json"
    qf.write_text("{}")
    bash = shutil.which("bash")

    def ids_of(c):
        return re.search(r"VINE_REPLAN_IDS=([^, ]*)", c).group(1)

    def sh(*args, extra=None):
        if log.exists():
            log.unlink()
        env = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(d / "home"), "SCRATCH": str(scratch),
               "USER": "u", "SIM_LOG": str(log), **(extra or {})}
        p = subprocess.run([bash, str(REPO / "hprc" / "run.sh"), *args], env=env,
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, (log.read_text().splitlines() if log.exists() else [])

    Q = {"VINE_QUESTIONS": str(qf)}
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025:VQ026", extra=Q)
    check(code == 0 and len(calls) == 2 and "more than 600 checks" in out, "replan: two jobs, parse then execute; the checks limit shown")
    p, e = calls
    check("--job-name=vine_parse_replan " in p and "vine_parse_replan_%j.log" in p and "STAGE=parse" in p
          and "--gres=gpu:a100:2" in p and "--dependency" not in p, "replan: the parse job, its own name and log, 2 GPUs")
    check("VINE_REPLAN=t43," in p and ids_of(p) == "VQ025:VQ026"
          and f"VINE_QUESTIONS={qf}," in p and "VINE_EXEC_MODE=," in p, "replan: the name, ids and questions passed")
    check("--job-name=vine_execute_replan " in e and "STAGE=execute" in e and "--gres=gpu:a100:1" in e
          and "--dependency=afterok:501 " in e and "--kill-on-invalid-dep=yes" in e,
          "replan: the execute job, 1 GPU, after the parse job ends well")
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025,VQ026", extra=Q)
    check(code == 0 and ids_of(calls[0]) == "VQ025:VQ026",
          "replan: ids given with ',' are passed with ':' (sbatch --export splits at commas)")
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025", extra={**Q, "SIM_QUEUE": "777 vine_execute_rerun\n778 vine_parse\n779 vine_retrieval\n"})
    check(code == 0 and "--dependency" not in calls[0] and "--dependency=afterok:501,afterany:777:779 " in calls[1],
          "replan: the execute job also waits for VINE retrieval / execute jobs already queued; the parse job does not")
    code, out, calls = sh("123", "1", "replan", "t43", "VQ025", "execute", extra={**Q, "SIM_QUEUE": "777 vine_execute\n"})
    check(code == 0 and len(calls) == 1 and "STAGE=execute" in calls[0] and "--dependency=afterany:777 " in calls[0],
          "replan from execute: one execute job, waiting for the queued execute job")
    code, out, calls = sh("123", "1", "replan", "t43", "VQ025", "execute", extra=Q)
    check(code == 0 and len(calls) == 1 and "--dependency" not in calls[0], "replan from execute, empty queue: no wait")
    for args, what in ((("replan", "t43", "VQ025", "retrieval"), "from retrieval"),
                       (("replan", "t43", "VQ025", "parse", "x"), "too many arguments"),
                       (("replan", "a b", "VQ025"), "a bad name"),
                       (("replan", "t43", ""), "no ids"),
                       (("replan", "t43", "VQ025;rm"), "bad ids"),
                       (("replan", "t43"), "no ids at all")):
        code, out, calls = sh("123", "2", *args, extra=Q)
        check(code == 1 and calls == [], f"replan {what}: refused, nothing submitted")
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025")
    check(code == 1 and calls == [] and "VINE_QUESTIONS" in out, "replan with no questions file: refused, nothing submitted")
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025", extra={**Q, "VINE_MAX_CHECKS": "900"})
    check(code == 0 and "more than 900 checks" in out and all("VINE_MAX_CHECKS=900," in c for c in calls),
          "replan with VINE_MAX_CHECKS set: the limit in effect is shown and passed")
    code, out, calls = sh("123", "2", "replan", "t43", "VQ025", extra={**Q, "VINE_MAX_CHECKS": "lots"})
    check(code == 1 and calls == [], "replan with a bad VINE_MAX_CHECKS: refused, nothing submitted")
    # a value left in the shell never turns another run into a re-plan
    code, out, calls = sh("123", "2", "parse", extra={**Q, "VINE_REPLAN": "t43", "VINE_REPLAN_IDS": "VQ025"})
    check(code == 0 and len(calls) == 2 and all("VINE_REPLAN=," in c and ids_of(c) == "" for c in calls)
          and "--job-name=vine_parse " in calls[0], "a normal run: VINE_REPLAN and VINE_REPLAN_IDS passed empty")
    code, out, calls = sh("123", "1", "execute", "rerun", extra={**Q, "SIM_QUEUE": "777 vine_execute\n"})
    check(code == 0 and len(calls) == 1 and "--dependency=afterany:777 " in calls[0]
          and "--job-name=vine_execute_rerun " in calls[0], "execute rerun: as before")

print(f"\nALL CHANGES_127 CHECKS PASSED ({ok}), after changes_126's {T126['ok']} and changes_125's {T125['ok']}")
