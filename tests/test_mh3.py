"""Must-have 3 (verification against first-answer quality): offline tests, made-up data only.

Covers: the "no code guard" reading of a checker reply, the "additions only" answer, the
--self-check rule for drafts, and Opus prices. No GPU, no API, no data files.
"""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("t_vine2", ROOT / "tests" / "test_vine2.py")
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)                        # reuses its made-up evidence and reply (and runs its checks)
from vine2 import check, core                     # noqa: E402
from mrag.vine import anthropic_client as ac      # noqa: E402

n_ok = 0
def ok(cond, what):
    global n_ok
    assert cond, what
    n_ok += 1

st, IDX, REPLY, DRAFT, Q = T.st, T.IDX, T.REPLY, T.DRAFT, T.QUESTION
guard = core.read_reply(REPLY, st, IDX, Q)
ng = core.read_reply_noguard(REPLY, st, IDX)
g_out = {r["n"]: r["outcome"] for r in guard["statements"]}
n_out = {r["n"]: r["outcome"] for r in ng["statements"]}

# 1. no guard: corrections taken at the checker's word
ok(g_out[5] == "disputed" and n_out[5] == "corrected", "a correction the guard refuses is applied without the guard")
ok(n_out[3] == "checked" and g_out[3] == "unconfirmed", "SUPPORTED with a quote not in the text: checked without the guard")
ok(n_out[9] == "corrected", "the first verdict of a statement is used when the checker repeats it")
ok(set(n_out) == set(g_out), "the same statements in both readings")
ok(len(ng["additions"]) == core.MAX_ADDITIONS, "every addition with text is used, up to the same cap")
ok(any("green on Sundays" in json.dumps(a) or "invented rule" in a["text"] for a in ng["additions"]),
   "an addition the guard rejects (no real quote) is kept without the guard")
ok(len(guard["additions"]) < len(ng["additions"]), "the guard keeps fewer additions")
ok(core.read_reply_noguard(None, st, IDX)["additions"] == [] and
   all(r["outcome"] == "unconfirmed" for r in core.read_reply_noguard(None, st, IDX)["statements"]),
   "no reply: nothing changes")

# 2. additions only: the draft unchanged, the additions before the citation list
ao = core.additions_only(DRAFT, st, guard, IDX)
head = DRAFT[:DRAFT.index("Citations:")].rstrip()
ok(ao.startswith(head), "additions only keeps the draft text as written (no corrections)")
ok("Additional points from the evidence:" in ao and ao.index("Additional points") < ao.index("Citations:"),
   "the additions go just before the citation list")
ok(ao.endswith(DRAFT[DRAFT.index("Citations:"):].rstrip()), "the citation list follows, unchanged")
ok(core.additions_only(DRAFT, st, {"additions": []}, IDX) == DRAFT.rstrip(), "no additions: the draft itself")
nocite = "Direct Answer: No.\n\n- Zorb markers shall be yellow."
st2 = core.split_statements(nocite)
ok(core.additions_only(nocite, st2, guard, IDX).startswith(nocite + "\n\nAdditional points"), "no citation list: at the end")
crlf = DRAFT.replace("\n", "\r\n")
ok("\r\n" in core.additions_only(crlf, core.split_statements(crlf), guard, IDX), "Windows line ends kept")

# 3. the guard's full answer = the clean answer; corrections only has no additions block
cit = core.citation_checks(st, IDX)
_, clean, _, corr = core.assemble(DRAFT, st, guard, cit, IDX, "checker")
_, ng_clean, _, ng_corr = core.assemble(DRAFT, st, ng, cit, IDX, "checker")
ok("Additional points" in clean and "Additional points" not in corr, "full has the additions, corrections only does not")
ok("shall stand at least 6 feet" in ng_clean and "shall stand at least 6 feet" not in clean,
   "the refused correction shows only without the guard")

# 4. --self-check
d = tempfile.mkdtemp()
p = Path(d) / "drafts.jsonl"
p.write_text(json.dumps({"status": "ok", "kq_file": "kq.json", "question_id": "VQ1", "question": "Q?",
                         "answer": "Direct Answer: Yes.", "model_id": "claude-sonnet-5-5"}) + "\n")
try:
    check.latest_drafts(p, "", "kq.json", "claude-sonnet-5-5", {"VQ1": "Q?"})
    ok(False, "a checker checking its own drafts must stop without --self-check")
except SystemExit as e:
    ok("--self-check" in str(e), "without --self-check: stopped, and the message names the option")
dr, name = check.latest_drafts(p, "", "kq.json", "claude-sonnet-5-5", {"VQ1": "Q?"}, self_check=True)
ok(name == "claude-sonnet-5-5" and "VQ1" in dr, "with --self-check: the drafts are read")
try:
    check.latest_drafts(p, "", "kq.json", "claude-opus-5-5", {"VQ1": "Q?"}, self_check=True)
    ok(False, "--self-check with another checker must stop")
except SystemExit as e:
    ok("not the checker" in str(e), "--self-check with drafts by another model: stopped")
dr, name = check.latest_drafts(p, "", "kq.json", "claude-opus-5-5", {"VQ1": "Q?"})
ok(name == "claude-sonnet-5-5", "Opus may check Sonnet's drafts")

# 5. Opus prices
ok(ac.PRICES_PER_MTOK["claude-opus-5-5"] == (4.0, 20.0), "Opus prices are known")
u = {"input_tokens": 1_000_000, "output_tokens": 1_000_000}
ok(abs(ac.cost_usd([{"usage": u}], "claude-opus-5-5") - 24.0) < 1e-6, "Opus cost of 1M in + 1M out = 24 dollars")
ok(abs(ac.cost_usd([{"usage": u}], "claude-sonnet-5-5") - 12.0) < 1e-6, "Sonnet cost unchanged")

print(f"ALL {n_ok} MUST-HAVE 3 CHECKS PASSED")
