"""changes_128 (8 Dec 2026): Experiment 2. Made-up plans, API, checkers and Kq only.

One cell = fixed plans, executed with a chosen checker and writer, the checker's context (local,
as before, or global: the question and all of Kq for every check) and the writer's view (the
reasons of FALSE results only, as before, or of every result). Builds on changes_127 (and so
126 and 125): their checks run first, on this code, so every earlier behaviour is kept.

  1. the client: a shared, cached prefix; without one, the very request of before
  2. prices: Opus 5.5; an unknown model is refused, not priced at $0
  3. the checker: global context is sent as the prefix, and its ids may be cited
  4. the writer: every reason, or (default) as before
  5. Run: the cell's folder, plans copy, refusals; V1f reads V1's replies
  6. the execute stage of a cell: models, context, writer view, costs, manifest, limit
  7. main(): a cell runs the execute stage only
  8. hprc/run.sh exp2 CELL PLANS
  9. hprc/exp2_plan_api.py (V7): plans made through the API, budget stop, settings kept"""
import hashlib
import importlib
import importlib.util
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
BEFORE = "3f4e188"                               # changes_127, the code before this change
print("0. changes_127's own checks first (and 126's, 125's)")
T127 = runpy.run_path(str(REPO / "tests" / "test_changes_127.py"))
T125 = T127["T125"]
V, CFG, _Patched, World = T125["V"], T125["CFG"], T125["_Patched"], T125["World"]
PLAN, FakeLookups, ex = T125["PLAN"], T125["FakeLookups"], T125["ex"]
lookup_mod, table_data, run_mod, answer_mod = (T125[k] for k in ("lookup_mod", "table_data", "run_mod", "answer_mod"))
from mrag.vine import anthropic_client as ac  # noqa: E402
from mrag.vine.certificate import Certificate, Status  # noqa: E402
from mrag.vine.compile import NetworkSpec, instantiate  # noqa: E402

ok = 0
QUESTIONS = {"VQ901": "Made-up question one?", "VQ902": "Made-up question two?"}
CLEAR = {**T127["CLEAR"], "VINE_EXP2": None, "VINE_EXP2_PLANS": None, "VINE_EXP2_CACHE_FROM": None,
         "VINE_EXP2_PLANS_KIND": None,
         "VINE_CHECKER_MODEL": None, "VINE_WRITER_MODEL": None, "VINE_CONTEXT": None, "VINE_WRITER_REASONS": None}
CELL = {"VINE_CHECKER_MODEL": "claude-sonnet-5-5", "VINE_WRITER_MODEL": "claude-sonnet-5-5",
        "VINE_WRITER_REASONS": "all", "VINE_EXP2_PLANS_KIND": "qwen"}      # as every real cell (hprc/run.sh)
OPUS_CELL = {**CELL, "VINE_CHECKER_MODEL": "claude-opus-5-5"}          # a checker apart from the writer
QWEN = "Qwen/Qwen3.8-27B-FP8"


def check(c, what):
    global ok
    assert c, what
    ok += 1
    print("  ok ", what)


def old_module(rel, name):
    """The file as it was before this change, loaded on its own."""
    tmp = Path(tempfile.mkdtemp())
    src = subprocess.run(["git", "-C", str(REPO), "show", f"{BEFORE}:{rel}"], capture_output=True, text=True,
                         check=True).stdout
    (tmp / f"{name}.py").write_text(src)
    full = f"mrag.vine.{name}"                   # inside the package, so its relative imports resolve
    spec = importlib.util.spec_from_file_location(full, tmp / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


print("1. the client: a shared, cached prefix")
import requests  # noqa: E402

bodies = []


def fake_post(sess, url, headers=None, json=None, timeout=None):
    import copy
    bodies.append(copy.deepcopy(json))
    r = SimpleNamespace(status_code=200, headers={"request-id": "req_t"}, text="")
    r.json = lambda: {"model": json["model"], "stop_reason": "end_turn",
                      "content": [{"type": "text", "text": '{"status": "TRUE", "evidence": []}'}],
                      "usage": {"input_tokens": 1000, "cache_creation_input_tokens": 2000,
                                "cache_read_input_tokens": 3000, "output_tokens": 100}}
    return r


saved_post = requests.Session.post
requests.Session.post = fake_post
os.environ.setdefault("ANTHROPIC_API_KEY", "test")
TMP = Path(tempfile.mkdtemp())
pic = TMP / "p.png"
from PIL import Image  # noqa: E402
Image.new("RGB", (8, 8), (1, 2, 3)).save(pic)
pic2 = TMP / "q.png"
Image.new("RGB", (8, 8), (9, 9, 9)).save(pic2)
tools = [{"name": "open_section", "description": "d", "input_schema": {"type": "object"}}]
OLD_AC = old_module("mrag/vine/anthropic_client.py", "anthropic_client_before")
for mod, cache in ((OLD_AC, "c_old"), (ac, "c_new")):
    ask = mod.make_ask_anthropic("claude-sonnet-5-5", cache_dir=str(TMP / cache), say=lambda *_: None)
    ask.converse("PROMPT", [str(pic)], tools, lambda n, a: ("r", False), max_lookups=3)
check(bodies[0] == bodies[1], "no prefix: the very request the code sent before")
check(sorted(p.name for p in (TMP / "c_old").glob("*.json")) == sorted(p.name for p in (TMP / "c_new").glob("*.json")),
      "no prefix: the same reply-cache key as before (earlier replies are still found)")
ask = ac.make_ask_anthropic("claude-opus-5-5", cache_dir=str(TMP / "c_pre"), say=lambda *_: None)
ask.converse("CHECK ONE", [str(pic2)], tools, lambda n, a: ("r", False), max_lookups=3,
             prefix="QUESTION AND ALL EVIDENCE", prefix_images=[str(pic)])
ask.converse("CHECK TWO", [], tools, lambda n, a: ("r", False), max_lookups=3,
             prefix="QUESTION AND ALL EVIDENCE", prefix_images=[str(pic)])
c1, c2 = bodies[-2]["messages"][0]["content"], bodies[-1]["messages"][0]["content"]
check([b["type"] for b in c1] == ["image", "text", "image", "text"]
      and c1[1] == {"type": "text", "text": "QUESTION AND ALL EVIDENCE", "cache_control": {"type": "ephemeral"}}
      and c1[3] == {"type": "text", "text": "CHECK ONE", "cache_control": {"type": "ephemeral"}},
      "prefix: its pictures, then its text (cache mark), then the check's pictures and prompt (cache mark)")
check(c1[:2] == c2[:2] and c2[2]["text"] == "CHECK TWO", "two checks of one question share the same first blocks")
check(len(list((TMP / "c_pre").glob("*.json"))) == 2 and bodies[-1]["model"] == "claude-opus-5-5",
      "prefix: its own reply-cache keys")
try:
    ask.converse("CHECK", [], tools, lambda n, a: ("r", False), max_lookups=3, prefix_images=[str(pic)])
except AssertionError as e:
    check("need a prefix text" in str(e), "prefix pictures without a prefix text are refused")
else:
    raise AssertionError("prefix pictures without a prefix were accepted")
requests.Session.post = saved_post

print("2. prices")
calls = [{"usage": {"input_tokens": 1000, "cache_creation_input_tokens": 2000, "cache_read_input_tokens": 3000,
                    "output_tokens": 100}, "cached": False}]
check(abs(ac.cost_usd(calls, "claude-opus-5-5") - (1000 * 4 + 2000 * 5 + 3000 * 0.20 + 100 * 20) / 1e6) < 1e-9,
      "Opus 5.5: $4 in, $5 cache write, $0.20 cache read, $20 out (a million tokens)")
check(abs(ac.cost_usd(calls) - (1000 * 2 + 2000 * 2.5 + 3000 * 0.10 + 100 * 10) / 1e6) < 1e-9, "Sonnet 5.5 as before")
try:
    ac.cost_usd(calls, "made-up-model")
except KeyError as e:
    check("no price" in str(e), "an unknown model is refused (it used to cost $0, so a budget passed blindly)")
else:
    raise AssertionError("an unknown model was priced")

print("3. the checker: global context")
TL = runpy.run_path(str(REPO / "tests" / "test_checker_lookups.py"))
from mrag.vine.model_verifiers import make_llm_verifier  # noqa: E402
from mrag.vine.certificate import CertificateStore  # noqa: E402


class KwAsk(TL["ScriptAsk"]):
    def converse(self, prompt, images, tools, call_tool, max_lookups=12, after_answer=None, **kw):
        self.kw = kw
        return super().converse(prompt, images, tools, call_tool, max_lookups, after_answer)


reply = {"status": "TRUE", "evidence": ["Q_EXTRA_1", "Z01_Standard_02"], "basis": "Z01_Standard_02",
         "confidence": 0.9, "reason": "read the whole evidence"}
KQ_PIECE = {"chunk_id": "Q_EXTRA_1", "section_id": "9Z.01", "section_title": "Blue Panels", "content_type": "Standard",
            "ordinal": "7", "text": "Panels shall be blue."}
GC = {"text": "THE QUESTION ...\nALL THE EVIDENCE ...", "images": [str(pic)], "ids": ["Q_EXTRA_1"],
      "chunks": [KQ_PIECE], "figures": []}
sa = KwAsk({"replies": [reply]})
cert = make_llm_verifier(sa, TL["Retriever"]())(TL["op_of"]("Panel P is allowed here."), CertificateStore())
local_prompt = sa.prompts[0]
check(sa.kw == {} and "Q_EXTRA_1" not in [e.id for e in cert.evidence],
      "local (default): no prefix, and an id that was not shown cannot be cited")
sa = KwAsk({"replies": [reply]})
cert = make_llm_verifier(sa, TL["Retriever"](), global_context=GC)(TL["op_of"]("Panel P is allowed here."),
                                                                   CertificateStore())
check(sa.kw == {"prefix": GC["text"], "prefix_images": GC["images"]}, "global: the question and all of Kq go as the prefix")
check("Q_EXTRA_1" in [e.id for e in cert.evidence] and "Q_EXTRA_1" in cert.provenance["evidence_offered"],
      "global: an id of the whole evidence may be cited")
check({e.id: e.type for e in cert.evidence}["Q_EXTRA_1"] == {e.id: e.type for e in cert.evidence}["Z01_Standard_02"],
      "global: a cited piece of the whole evidence is recorded as a piece, like one the checker opened")
sa = KwAsk({"replies": [{"status": "FALSE", "evidence": ["Q_EXTRA_1"], "basis": "Q_EXTRA_1", "confidence": 0.9,
                         "reason": "the Standard says otherwise"}]})
cert = make_llm_verifier(sa, TL["Retriever"](), global_context=GC)(TL["op_of"]("Panel P is allowed here."),
                                                                   CertificateStore())
check(cert.status is Status.FALSE and cert.normative_authority.value == "STANDARD"
      and cert.provenance.get("authority_from", {}).get("basis") == "Q_EXTRA_1",
      "global: a FALSE resting on a Standard of the whole evidence takes that Standard's heading")
check(sa.prompts[0] == local_prompt, "global: the check's own prompt is exactly the local one")
try:
    make_llm_verifier(sa, TL["Retriever"](), global_context=GC, use_lookups=False)
except AssertionError as e:
    check("lookup conversation" in str(e), "global context without the lookup conversation is refused")
else:
    raise AssertionError("global context without lookups was accepted")

print("4. the writer: every reason, or as before")
from mrag.vine.answer import build_answer_prompt  # noqa: E402
net, _ = instantiate(NetworkSpec.from_dict(PLAN))


def verify(op, store):
    return Certificate(claim=op.claim, status=Status.FALSE if op.id == "o3" else Status.TRUE,
                       normative_authority=op.normative_authority, verifier=op.verifier, obligation_id=op.id,
                       confidence=0.9, provenance={"reason": f"REASON-{op.id}"})


trace = ex.execute(net, {v: verify for v in T125["ALL"]})
p0, p1 = build_answer_prompt("q", net, trace), build_answer_prompt("q", net, trace, all_reasons=True)
check("REASON-o3" in p0 and "REASON-o1" not in p0 and "REASON-o2" not in p0,
      "default: only the FALSE result's reason, as before")
check(all(f"REASON-{o}" in p1 for o in ("o1", "o2", "o3")), "all_reasons: every result's reason")
check(p1.count("REASON-o3") == p0.count("REASON-o3"), "all_reasons: a FALSE reason already printed is not repeated")
check("is not one to cite" in p1 and "is not one to cite" not in p0, "all_reasons: ids inside a reason are not to be cited")
check(p1.replace("\n  the checker's reason: REASON-o1", "").replace("\n  the checker's reason: REASON-o2", "")
      .count("REASON-o3") == p1.count("REASON-o3") and len(p1) > len(p0), "all_reasons adds reason lines only")

print("5. Run: the cell's folder, plans copy, refusals")


def plans_file(base, name="plans_a.json", spec=None, drop=(), planner=QWEN):
    spec = spec or NetworkSpec.from_dict(PLAN).as_dict()
    p = base / name
    p.write_text(json.dumps({q: {"question": t, "outcome": "valid first time", "spec": spec,
                                 **({"planner": planner} if planner else {})}
                             for q, t in QUESTIONS.items() if q not in drop}))
    return p


def make_run(base, **env):
    with _Patched([(CFG, "base_dir", Path(base)), (V, "say", lambda *a: None)], {**CLEAR, **env}):
        return V.Run()


def refused(what, base, needle, **env):
    try:
        make_run(base, **env)
    except AssertionError as e:
        check(needle in str(e), f"refused: {what}")
    else:
        raise AssertionError(f"accepted: {what}")


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    pa, pb = plans_file(base), plans_file(base, "plans_b.json", drop=("VQ902",))
    Q = {"VINE_QUESTIONS": str(qfile)}
    normal = make_run(base, **Q)
    check((normal.exp2, normal.checker_model, normal.writer_model, normal.context, normal.writer_reasons)
          == ("", "claude-sonnet-5-5", "claude-sonnet-5-5", "local", "failed"), "unset: a normal run, as before")
    R = make_run(base, **Q, VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa), **CELL)
    check(R.runs == base / "parser_runs_faster" / "exp2_V3" and R.dev == [] and list(R.questions) == list(QUESTIONS)
          and R.set_name == "exp2_V3", "a cell: its own folder, the questions file only (no DEV)")
    check(R.plans_file.read_bytes() == pa.read_bytes() and R.exp2_plans_sha == hashlib.sha256(pa.read_bytes()).hexdigest(),
          "a cell: the plans are copied in, and their SHA-256 kept")
    check((R.checker_model, R.writer_model, R.writer_reasons, R.context)
          == ("claude-sonnet-5-5", "claude-sonnet-5-5", "all", "local"), "a cell: its checker, writer and views")
    check(R.exp2_planners == ["qwen/qwen3-8-27b-fp8"], "Qwen's plans checked by Sonnet: accepted (V1, V2, V1f)")
    check(make_run(base, **Q, VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa), **CELL).plans_file == R.plans_file,
          "a cell started again with the same plans carries on")
    pa2 = plans_file(base, "plans_c.json", spec={**NetworkSpec.from_dict(PLAN).as_dict(), "terminal": "o1"})
    refused("the same cell with other plans", base, "other plans", **Q, VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa2), **CELL)
    refused("plans without a question", base, "no record for", **Q, VINE_EXP2="V9", VINE_EXP2_PLANS=str(pb), **CELL)
    refused("no plans file", base, "VINE_EXP2_PLANS", **Q, VINE_EXP2="V3", **CELL)
    refused("no questions file", base, "VINE_QUESTIONS", VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa), **CELL)
    refused("a bad cell name", base, "VINE_EXP2", **Q, VINE_EXP2="../x", VINE_EXP2_PLANS=str(pa), **CELL)
    refused("with a re-plan", base, "re-plan", **Q, VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa), VINE_REPLAN="t",
            VINE_REPLAN_IDS="VQ901", **CELL)
    refused("a cell setting without a cell", base, "are for VINE_EXP2 cells", **Q, VINE_CONTEXT="global")
    refused("plans without a cell", base, "VINE_EXP2 is not", **Q, VINE_EXP2_PLANS=str(pa))
    refused("a bad context", base, "local or global", **Q, VINE_EXP2="V3", VINE_EXP2_PLANS=str(pa), VINE_CONTEXT="all")
    refused("oracle cell given Qwen plans", base, "takes oracle plans", **Q, VINE_EXP2="V8x", VINE_EXP2_PLANS=str(pa),
            **{**CELL, "VINE_EXP2_PLANS_KIND": "oracle"})
    po = plans_file(base, "plans_o.json", spec={**NetworkSpec.from_dict(PLAN).as_dict(), "source": "oracle"},
                    planner="claude-opus-5-5")
    refused("the oracle plans checked by the model that wrote them", base, "cannot check them", **Q, VINE_EXP2="V3o",
            VINE_EXP2_PLANS=str(po), **{**OPUS_CELL, "VINE_EXP2_PLANS_KIND": "oracle"})
    ok_o = make_run(base, **Q, VINE_EXP2="V3s", VINE_EXP2_PLANS=str(po), **{**CELL, "VINE_EXP2_PLANS_KIND": "oracle"})
    check(ok_o.exp2_planners == ["claude-opus-5-5"], "the oracle plans (written by Opus, so the record says) checked by Sonnet: accepted")
    po2 = plans_file(base, "plans_o2.json", spec={**NetworkSpec.from_dict(PLAN).as_dict(), "source": "oracle"},
                     planner="claude-sonnet-5-5")
    refused("oracle plans whose record names Sonnet, checked by Sonnet (the planner is read, not assumed)", base,
            "cannot check them", **Q, VINE_EXP2="V3p", VINE_EXP2_PLANS=str(po2), **{**CELL, "VINE_EXP2_PLANS_KIND": "oracle"})
    po3 = plans_file(base, "plans_o3.json", spec={**NetworkSpec.from_dict(PLAN).as_dict(), "source": "oracle"}, planner=None)
    refused("oracle plans that name no planner", base, "names no planner", **Q, VINE_EXP2="V3q",
            VINE_EXP2_PLANS=str(po3), **{**CELL, "VINE_EXP2_PLANS_KIND": "oracle"})
    refused("plans that name no planner are not taken for Qwen's", base, "holds ['none']", **Q, VINE_EXP2="V1n",
            VINE_EXP2_PLANS=str(plans_file(base, "plans_n.json", planner=None)), **CELL)
    pv = plans_file(base, "plans_v.json", planner="claude-sonnet-5-5")
    refused("API plans made by the checker's own model", base, "cannot check them", **Q, VINE_EXP2="V7s",
            VINE_EXP2_PLANS=str(pv), **{**CELL, "VINE_EXP2_PLANS_KIND": "api"})
    refused("API plans naming the checker as \"Claude Sonnet 5.5\"", base, "cannot check them", **Q, VINE_EXP2="V7e",
            VINE_EXP2_PLANS=str(plans_file(base, "plans_e.json", planner="Claude Sonnet 5.5")),
            **{**CELL, "VINE_EXP2_PLANS_KIND": "api"})
    pd = plans_file(base, "plans_d.json", planner="Claude-Sonnet-5-5-20261201")
    refused("API plans naming the checker in another form (case, a date ending)", base, "cannot check them", **Q,
            VINE_EXP2="V7d", VINE_EXP2_PLANS=str(pd), **{**CELL, "VINE_EXP2_PLANS_KIND": "api"})
    refused("API plans naming a planner with no price", base, "no price", **Q, VINE_EXP2="V7g",
            VINE_EXP2_PLANS=str(plans_file(base, "plans_g.json", planner="some-other-model")),
            **{**CELL, "VINE_EXP2_PLANS_KIND": "api"})
    ok_v7 = make_run(base, **Q, VINE_EXP2="V7o", VINE_EXP2_PLANS=str(plans_file(base, "plans_v7.json", planner="claude-opus-5-5")),
                     **{**CELL, "VINE_EXP2_PLANS_KIND": "api"})
    check(ok_v7.exp2_planners == ["claude-opus-5-5"], "API plans made by Opus, checked by Sonnet: accepted (V7)")
    refused("no plans kind", base, "VINE_EXP2_PLANS_KIND", **Q, VINE_EXP2="V8y", VINE_EXP2_PLANS=str(pa),
            **{**CELL, "VINE_EXP2_PLANS_KIND": None})
    pt = base / "plans_t.json"
    pt.write_text(json.dumps({q: {"question": t + " changed", "spec": None} for q, t in QUESTIONS.items()}))
    refused("plans made for other question texts", base, "other question texts", **Q, VINE_EXP2="V8z",
            VINE_EXP2_PLANS=str(pt), **CELL)
    refused("V1f before V1 has run", base, "run that cell first", **Q, VINE_EXP2="V1f", VINE_EXP2_PLANS=str(pa),
            VINE_EXP2_CACHE_FROM="V1", **CELL)
    v1 = make_run(base, **Q, VINE_EXP2="V1", VINE_EXP2_PLANS=str(pa), **CELL)
    (v1.runs / "checker_cache").mkdir()
    refused("V1f before V1 answered every question", base, "has not answered every question", **Q, VINE_EXP2="V1f",
            VINE_EXP2_PLANS=str(pa), VINE_EXP2_CACHE_FROM="V1", **CELL)
    (v1.run_dir / f"exec_{v1.commit}.json").write_text(json.dumps(
        {"records": [{"case_id": q} for q in QUESTIONS]}))
    refused("V1f with plans other than V1's", base, "ran other plans", **Q, VINE_EXP2="V1f", VINE_EXP2_PLANS=str(pa2),
            VINE_EXP2_CACHE_FROM="V1", **CELL)
    f = make_run(base, **Q, VINE_EXP2="V1f", VINE_EXP2_PLANS=str(pa), VINE_EXP2_CACHE_FROM="V1", **CELL)
    check(f.exp2_cache_from == "V1", "V1f after V1, with V1's plans: accepted")
    check(not (base / "parser_runs_faster" / "exp2_V9").exists() or not any((base / "parser_runs_faster" / "exp2_V9").rglob("plans.json")),
          "a refused cell copies no plans")


print("6. the execute stage of a cell")


def stage_cell(base, qfile, cell, plans, expect_error=False, kq=None, cached_checker=False, **env):
    w = World(base)
    w.real_execute = ex.execute
    w.answer_fails, w.answer_kw, w.options, w.models, w.cache_only = set(), [], [], [], []
    real_make_ask, real_bv = w.make_ask, w.build_verifiers

    def make_ask(model, **k):
        # stage_execute makes the checker's client first, then (in a cell) the writer's own
        w.models.append(model)
        w.cache_only.append(bool(k.get("cache_only")))
        a = real_make_ask(model, **k)
        if len(w.models) == 1 and (cached_checker or k.get("cache_only")):
            def checker(prompt, images=None, _a=a):
                if k.get("cache_only") and not cached_checker and prompt.startswith("check "):
                    raise ac.NotInCache("no cached reply for this prompt (made up)")
                out = _a(prompt, images)
                _a.last["cached"] = True               # read back from the reply cache
                checker.last = _a.last
                return out
            checker.calls, checker.converse = a.calls, a.converse
            checker.last = None
            return checker
        return a

    def build_verifiers(**k):
        w.options.append(k.get("model_options"))
        return real_bv(**k)

    def answer(q, net, trace, verbalize=None, **k):
        w.answer_kw.append(k)
        verbalize("write the answer")
        return SimpleNamespace(as_dict=lambda: {"text": "Made-up answer.", "citations": []})
    if kq is not None:
        (base / "parser_runs_faster").mkdir(parents=True, exist_ok=True)
    e = {**CLEAR, "VINE_QUESTIONS": str(qfile), "VINE_EXP2": cell, "VINE_EXP2_PLANS": str(plans),
         "ANTHROPIC_API_KEY": "made-up", **env}
    patches = [(CFG, "base_dir", base), (V, "load_retrieval", lambda: w.pipeline),
               (V, "say", lambda *a: w.lines.append(" ".join(str(x) for x in a))),
               (ac, "make_ask_anthropic", make_ask),
               (lookup_mod, "ManualView", type("MV", (), {"from_retriever": staticmethod(lambda r: object())})),
               (lookup_mod, "Lookups", FakeLookups), (table_data, "load", lambda p: []),
               (run_mod, "build_verifiers", lambda **k: build_verifiers(**k)), (answer_mod, "answer", answer),
               (ex, "execute", w.execute), (ex, "time", w.clock),
               (V.ec, "print_exec_summary", lambda *a: None), (V.ec, "summarize_execution", lambda *a: {}),
               (V.ec, "print_execution", lambda *a: None), (V.vr, "print_answers", lambda *a: None)]
    with _Patched(patches, e):
        R = V.Run()
        if kq is not None:
            R.kq_file.write_text(json.dumps(kq))
        try:
            code = V.stage_execute(R)
        except AssertionError as err:
            if not expect_error:
                raise
            return err, R, w
    return code, R, w


with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    pa = plans_file(base)
    err, R, w = stage_cell(base, qfile, "V1", pa, expect_error=True, **CELL)
    check(isinstance(err, AssertionError) and "VINE_MAX_CHECKS" in str(err) and w.api_calls == 0,
          "a cell without VINE_MAX_CHECKS stops before any API call (no default)")
    code, R, w = stage_cell(base, qfile, "V1", pa, VINE_MAX_CHECKS="100", **CELL)
    check(code == 0 and w.models == ["claude-sonnet-5-5", "claude-sonnet-5-5"] and w.cache_only == [False, False],
          "checker and writer are both Sonnet, each with its own client (so their calls are counted apart)")
    check(any(x.startswith("writer probe:") for x in w.lines) and w.caches == [str(R.runs / "checker_cache")] * 2,
          "the writer is probed at the start; both use the cell's own reply cache")
    check(w.answer_kw == [{"all_reasons": True}] * 2, "the writer is asked to show every reason")
    check(all("global_context" not in o for o in w.options), "local context: the checkers' options as before")
    man = json.loads((R.run_dir / f"exec_manifest_{R.commit}.json").read_text())
    check(man["checker_model"] == "claude-sonnet-5-5" and man["answer_writer"] == "claude-sonnet-5-5"
          and man["checker_context"] == "local" and man["writer_sees_reasons_of"] == "all"
          and man["exp2_cell"] == "V1" and man["exp2_plans_sha256"] == R.exp2_plans_sha
          and man["exp2_cache_from"] is None, "the manifest records the cell, its plans and its settings")
    recs = json.loads((R.run_dir / f"exec_{R.commit}.json").read_text())["records"]
    per_check = per_write = (100 * 2 + 10 * 10) / 1e6
    check(all(abs(r["cost_usd"] - (3 * per_check + per_write)) < 1e-9 for r in recs),
          "each answer's cost: its 3 checker calls and its writer call, at Sonnet prices")
    check(any("plans: 6 checks in all; limit 100 (about $3)" in x for x in w.lines),
          "the checks limit, with the estimate at Sonnet's price")
    check(all(abs(r["cost_usd_all_calls"] - r["cost_usd"]) < 1e-12 and r["new_checker_calls"] == 3
              and r["checker_cache_misses"] == 0 for r in recs),
          "each record keeps the cost of all its calls and how many checker replies were new: 3, the writer's "
          "call not counted with them although it is the same model")
    check(man["exp2_cache_seed"] is None, "the manifest says no replies were copied in before the cell started")
    check(man["exp2_plans_kind"] == "qwen" and man["exp2_questions_sha256"] == hashlib.sha256(qfile.read_bytes()).hexdigest()
          and man["exp2_failed_plans"] == [] and man["exp2_planners"] == ["qwen/qwen3-8-27b-fp8"],
          "the manifest: the plans' kind and planner, the questions' SHA-256, the failed plans")
    err, Rr, wr = stage_cell(base, qfile, "V1", pa, expect_error=True, VINE_MAX_CHECKS="100",
                             **{**CELL, "VINE_WRITER_REASONS": "failed"})
    check(isinstance(err, AssertionError) and "other settings (writer_sees_reasons_of)" in str(err),
          "a cell started again with other settings is refused (old and new answers never mix)")

    kq = {q: {"question": t, "chunks": [{"chunk_id": f"C_{q}", "section_id": "9Z.01", "content_type": "Standard",
                                         "text": f"evidence of {q}"}],
              "figures": [{"figure_id": "Figure 9Z-1", "caption": "a figure", "image_paths": [str(base / "fig.png")]},
                          {"figure_id": "Figure 9Z-2", "caption": "no picture", "image_paths": []}]}
          for q, t in QUESTIONS.items()}
    code, R2, w2 = stage_cell(base, qfile, "V2", pa, kq=kq, VINE_MAX_CHECKS="100", VINE_CONTEXT="global", **CELL)
    g = [o["global_context"] for o in w2.options]
    check(code == 0 and len(g) == 2 and all(QUESTIONS[q] in x["text"] and f"evidence of {q}" in x["text"]
                                             and f"C_{q}" in x["ids"] and "Figure 9Z-1" in x["ids"]
                                             for x, q in zip(g, QUESTIONS)),
          "global context: each question's checks get its question and all of its Kq, with the ids")
    check(all(x["images"] == [str(base / "fig.png")] for x in g), "global context: Kq's pictures (at most 4)")
    check(all("Pictures above, in order: picture 1: Figure 9Z-1." in x["text"]
              and "No picture is shown of: Figure 9Z-2" in x["text"] for x in g),
          "global context: each picture is named, and a figure with no picture is said to have none")
    check(all(x["chunks"] == kq[q]["chunks"] and x["figures"] == kq[q]["figures"] for x, q in zip(g, QUESTIONS)),
          "global context: Kq's records go with it (for the evidence and heading rules)")
    err, R3, w3 = stage_cell(base, qfile, "V4", pa, kq={"VQ901": kq["VQ901"]}, expect_error=True,
                             VINE_MAX_CHECKS="100", VINE_CONTEXT="global", **CELL)
    check(isinstance(err, AssertionError) and "needs Kq for every question" in str(err) and w3.api_calls == 0,
          "global context with a question missing from Kq stops before any checker call")

    (R.runs / "checker_cache").mkdir(exist_ok=True)     # the real client makes it; the made-up one does not
    code, R4, w4 = stage_cell(base, qfile, "V1f", pa, VINE_MAX_CHECKS="100", VINE_EXP2_CACHE_FROM="V1",
                              cached_checker=True, **{**CELL, "VINE_WRITER_REASONS": "failed"})
    check(code == 0 and w4.caches == [str(R.runs / "checker_cache")] * 2 and w4.answer_kw == [{}] * 2,
          "V1f: V1's reply cache, and the writer as before (no all_reasons)")
    recs4 = json.loads((R4.run_dir / f"exec_{R4.commit}.json").read_text())["records"]
    check(w4.cache_only == [True, False] and all(r["new_checker_calls"] == 0 and r["checker_cache_misses"] == 0
                                                 for r in recs4),
          "V1f: the checker only reads V1's replies (never asks the API); the writer, the same model, writes anew "
          "and its call is not counted as a checker call, so V1f finishes")
    man4 = json.loads((R4.run_dir / f"exec_manifest_{R4.commit}.json").read_text())
    check(man4["exp2_cache_from"] == "V1" and man4["writer_sees_reasons_of"] == "failed", "V1f's manifest says so")
    import shutil as _sh
    _sh.rmtree(R4.runs)
    code, R6, w6 = stage_cell(base, qfile, "V1f", pa, VINE_MAX_CHECKS="100", VINE_EXP2_CACHE_FROM="V1",
                              **{**CELL, "VINE_WRITER_REASONS": "failed"})
    check(code == 1 and any("STOPPED: 6 checker replies were not in cell V1's cache" in x and "nothing was paid" in x
                            for x in w6.lines),
          "V1f: a checker reply that is not in V1's cache is never bought; the cell stops (it would not be V1's checks)")
    recs6 = json.loads((R6.run_dir / f"exec_{R6.commit}.json").read_text())["records"]
    check(all(r["new_checker_calls"] == 0 and r["checker_cache_misses"] == 3 for r in recs6),
          "V1f: each record says how many checks were left open for want of V1's reply")
    code, R6b, w6b = stage_cell(base, qfile, "V1f", pa, VINE_MAX_CHECKS="100", VINE_EXP2_CACHE_FROM="V1",
                                **{**CELL, "VINE_WRITER_REASONS": "failed"})
    check(code == 1 and any("STOPPED: 6 checker replies were not in cell V1's cache" in x for x in w6b.lines),
          "V1f: the same job run again still stops (the stop reads every answer of the cell, not only this job's)")

    # replies copied into a cell's cache before it starts (hprc/exp2_seed_cache.py): recorded, and kept apart
    seeder = runpy.run_path(str(REPO / "hprc" / "exp2_seed_cache.py"), run_name="seed")
    old = base / "old_cache"
    old.mkdir()
    for i in range(3):
        (old / f"k{i}.json").write_text("{}")
    with _Patched([(CFG, "base_dir", base)]):
        try:
            seeder["main"](["V1f", str(old)])
        except AssertionError as e:
            check("seed V1 instead" in str(e), "seeding refused: V1f (it reads V1's cache)")
        else:
            raise AssertionError("V1f seeded")
        try:
            seeder["main"](["V1", str(old)])
        except AssertionError as e:
            check("already started" in str(e), "seeding refused: a cell that has already started")
        else:
            raise AssertionError("a started cell seeded")
        code_s = seeder["main"](["V1s", str(old)])
    seed = json.loads((base / "parser_runs_faster" / "exp2_V1s" / "checker_cache_seed.json").read_text())
    check(code_s == 0 and seed["files_copied"] == 3 and seed["sources"] == [{"folder": str(old.resolve()), "files_copied": 3}]
          and sorted(p.name for p in (base / "parser_runs_faster" / "exp2_V1s" / "checker_cache").glob("*.json"))
          == ["k0.json", "k1.json", "k2.json"] and sorted(p.name for p in old.glob("*")) == ["k0.json", "k1.json", "k2.json"],
          "seeding: copies the old replies (never moves or changes them) and records what it copied")
    code, R7, w7 = stage_cell(base, qfile, "V1s", pa, VINE_MAX_CHECKS="100", **CELL)
    man7 = json.loads((R7.run_dir / f"exec_manifest_{R7.commit}.json").read_text())
    check(code == 0 and man7["exp2_cache_seed"] == seed, "a seeded cell's manifest records the seed")
    (base / "parser_runs_faster" / "exp2_V1s" / "checker_cache_seed.json").write_text(json.dumps({**seed, "files_copied": 9}))
    err, R8, w8 = stage_cell(base, qfile, "V1s", pa, expect_error=True, VINE_MAX_CHECKS="100", **CELL)
    check(isinstance(err, AssertionError) and "exp2_cache_seed" in str(err),
          "a cell started again after its seed changed is refused (old and new answers never mix)")
    err, R5, w5 = stage_cell(base, qfile, "V1", pa, expect_error=True, VINE_MAX_CHECKS="100",
                             VINE_EXEC_MODE="network", **CELL)
    check(isinstance(err, AssertionError) and "plain execute stage" in str(err), "a cell with VINE_EXEC_MODE is refused")

print("7. main(): a cell runs the execute stage only")
with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps(QUESTIONS))
    pa = plans_file(base)
    called = []
    fake = {s: (lambda R, s=s: called.append(s) or 0) for s in ("retrieval", "parse", "execute", "probe")}
    with _Patched([(CFG, "base_dir", base), (V, "say", lambda *a: None)]
                  + [(V, f"stage_{s}", f) for s, f in fake.items()],
                  {**CLEAR, "VINE_QUESTIONS": str(qfile), "VINE_EXP2": "V3", "VINE_EXP2_PLANS": str(pa), **CELL}):
        codes = {}
        for st in ("retrieval", "parse", "probe", "execute"):
            with _Patched([(sys, "argv", ["vine_hprc.py", st])]):
                codes[st] = V.main()
    check(called == ["execute"] and codes["execute"] == 0 and all(codes[s] == 2 for s in ("retrieval", "parse", "probe")),
          "only the execute stage runs for a cell")

print("8. hprc/run.sh exp2, with sbatch made up")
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
    log, qf, pf = d / "sbatch.log", d / "q.json", d / "plans.json"
    qf.write_text("{}")
    pf.write_text("{}")
    bash = shutil.which("bash")

    def sh(*args, extra=None):
        if log.exists():
            log.unlink()
        env = {"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(d / "home"), "SCRATCH": str(scratch),
               "USER": "u", "SIM_LOG": str(log), **(extra or {})}
        p = subprocess.run([bash, str(REPO / "hprc" / "run.sh"), *args], env=env, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr, (log.read_text().splitlines() if log.exists() else [])

    Q = {"VINE_QUESTIONS": str(qf), "VINE_MAX_CHECKS": "900"}
    code, out, calls = sh("123", "1", "exp2", "V3", str(pf), extra=Q)
    check(code == 0 and len(calls) == 1 and "--job-name=vine_execute_exp2_V3" in calls[0] and "--gres=gpu:a100:1" in calls[0]
          and "vine_execute_exp2_V3_%j.log" in calls[0], "exp2 V3: one execute job, its own name and log, 1 GPU")
    c = calls[0]
    check(f"VINE_EXP2=V3,VINE_EXP2_PLANS={pf}," in c and "VINE_CHECKER_MODEL=claude-sonnet-5-5," in c
          and "VINE_WRITER_MODEL=claude-sonnet-5-5," in c and "VINE_CONTEXT=local," in c
          and "VINE_WRITER_REASONS=all," in c and "VINE_MAX_CHECKS=900," in c and "VINE_EXP2_CACHE_FROM=," in c
          and "VINE_EXP2_PLANS_KIND=oracle" in c,
          "exp2 V3: the cell's settings and plans are passed (checker and writer Sonnet, oracle plans)")
    code, out, calls = sh("123", "1", "exp2", "V4", str(pf), extra=Q)
    check(code == 0 and "VINE_CONTEXT=global," in calls[0], "exp2 V4: global context")
    kinds = {"V1": "qwen", "V2": "qwen", "V3": "oracle", "V4": "oracle", "V7": "api", "V1f": "qwen"}
    for cell_, kind_ in kinds.items():
        code, out, calls = sh("123", "1", "exp2", cell_, str(pf), extra=Q)
        check(code == 0 and "VINE_CHECKER_MODEL=claude-sonnet-5-5," in calls[0]
              and "VINE_WRITER_MODEL=claude-sonnet-5-5," in calls[0] and f"VINE_EXP2_PLANS_KIND={kind_}" in calls[0],
              f"exp2 {cell_}: checker and writer Sonnet, {kind_} plans")
    code, out, calls = sh("123", "1", "exp2", "V1f", str(pf), extra=Q)
    check(code == 0 and "VINE_WRITER_REASONS=failed," in calls[0] and "VINE_EXP2_CACHE_FROM=V1" in calls[0],
          "exp2 V1f: the writer as before, V1's reply cache")
    code, out, calls = sh("123", "1", "exp2", "V3", str(pf), extra={**Q, "SIM_QUEUE": "777 vine_execute\n"})
    check(code == 0 and "--dependency=afterany:777" in calls[0], "exp2: waits for a VINE execute job already queued")
    code, out, calls = sh("123", "1", extra={})
    check(code == 0 and all("VINE_EXP2=," in x and "VINE_CONTEXT=," in x and "VINE_CHECKER_MODEL=," in x for x in calls),
          "a normal run passes the cell settings empty (none can leak in from the shell)")
    for args_, extra, needle, what in (
            (("V3", str(pf)), {"VINE_QUESTIONS": str(qf)}, "VINE_MAX_CHECKS", "no VINE_MAX_CHECKS"),
            (("V9", str(pf)), Q, "CELL must be", "an unknown cell"),
            (("V3", str(d / "none.json")), Q, "no such file", "a missing plans file"),
            (("V3",), Q, "no such file", "no plans file"),
            (("V3", str(pf)), {"VINE_MAX_CHECKS": "9"}, "VINE_QUESTIONS", "no questions file")):
        code, out, calls = sh("123", "1", "exp2", *args_, extra=extra)
        check(code != 0 and needle in out and not calls, f"exp2 refused before submitting: {what}")
    code, out, calls = sh("123", "2", "exp2", "V3", str(pf), extra=Q)
    check(code != 0 and "GPUS must be 1" in out and not calls, "exp2 refused before submitting: 2 GPUs")

print("9. hprc/exp2_plan_api.py (V7)")
sys.path.insert(0, str(REPO / "evaluation"))
P = runpy.run_path(str(REPO / "hprc" / "exp2_plan_api.py"), run_name="exp2_plan_api")
import mrag.kg_vine as kg_vine  # noqa: E402
import mrag.vine.parser as parser_mod  # noqa: E402
import parser_check as pc  # noqa: E402
with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile, kqf = base / "q.json", base / "kq.json"
    qfile.write_text(json.dumps(QUESTIONS))
    kqf.write_text(json.dumps({q: {"question": t, "chunks": [], "figures": []} for q, t in QUESTIONS.items()}))
    made = []

    def fake_ask_factory(model, **k):
        made.append((model, k.get("max_tokens"), k.get("timeout")))

        def ask(prompt, images=None):
            ask.calls.append({"usage": {"input_tokens": 1_000_000, "output_tokens": 0}, "cached": False})
            return "{}"
        ask.calls = []
        return ask

    def fake_parser(ask, **k):
        def parse(q, chunks, section, figures):
            ask("plan " + q)
            return NetworkSpec.from_dict({**PLAN, "query": q}), SimpleNamespace()
        return parse

    def fake_record(qid, q, v, spec, rep, net, secs, case=None):
        return {"case_id": qid, "question": q, "outcome": "valid first time", "attempts": 1, "spec": spec.as_dict(),
                "stats": {"obligations": 3}, "seconds": secs, "calls": []}

    def run(*extra):
        argv = ["x", "--kq", str(kqf), "--questions", str(qfile), "--name", "t7", *extra]
        with _Patched([(CFG, "base_dir", base), (sys, "argv", argv), (ac, "make_ask_anthropic", fake_ask_factory),
                       (kg_vine, "VineKG", lambda *a, **k: SimpleNamespace(is_known_citation=lambda *x: True)),
                       (table_data, "load", lambda p: []), (parser_mod, "make_semantic_parser", fake_parser),
                       (parser_mod, "exceptions_from_graph", lambda kg: None), (pc, "make_record", fake_record)]):
            try:
                return P["main"]()
            except AssertionError as e:
                return e
    code = run("--budget", "3", "--workers", "1")
    out = base / "parser_runs_faster" / "exp2plan_t7"
    plans = json.loads((out / "plans.json").read_text())
    check(code == 1 and list(plans) == ["VQ901"] and plans["VQ901"]["cost_usd"] == 4.0
          and plans["VQ901"]["planner"] == "claude-opus-5-5",
          "the budget is reached after the first question ($4 a made-up plan with Opus): no new question is started")
    check(made[0] == ("claude-opus-5-5", 64000, 1800), "the planner: Opus 5.5 (Sonnet is the checker), 64,000 output tokens, a long reply time")
    m = json.loads((out / "plan_manifest.json").read_text())
    check(m["planner"] == "claude-opus-5-5" and m["attempts"] == 3 and m["fall_back_to_baseline"] is False
          and m["instructions_sha256"] == hashlib.sha256((parser_mod.PARSER_TASK + parser_mod.PARSER_CONTRACT).encode()).hexdigest(),
          "the manifest: the planner, three attempts, no fallback, the parser instructions' hash")
    code = run("--budget", "20", "--workers", "2")
    plans = json.loads((out / "plans.json").read_text())
    spend = [json.loads(x) for x in (out / "spend.jsonl").read_text().splitlines()]
    check([s["question_id"] for s in spend] == ["VQ901", "VQ902"] and sum(s["cost_usd"] for s in spend) == 8.0
          and all(r["commit"] for r in plans.values()), "an add-only spend log across runs; each record names its commit")
    check(code == 0 and sorted(plans) == sorted(QUESTIONS) and len(made) == 3,
          "the same command again plans only what is missing")
    err = run("--budget", "20", "--model", "claude-sonnet-5-5")
    check(isinstance(err, AssertionError) and "is the checker of every cell" in str(err) and len(made) == 3,
          "V7's planner cannot be Sonnet, the checker of every cell (refused before any call)")
    err = run("--budget", "20", "--effort", "low")
    check(isinstance(err, AssertionError) and "other settings" in str(err), "the same folder with other settings is refused")

print(f"\nALL {ok} changes_128 CHECKS PASSED (after those of changes_127, 126 and 125)")
