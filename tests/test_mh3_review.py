"""Reviewer's extra checks for must-have 3 (made-up data only; no GPU, no API).

Some of these FAIL on f4ac8ca on purpose: they show findings of the review.
Run: python3 tests/test_mh3_review.py   (prints every check, exits 1 if any failed)
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("t_vine2", ROOT / "tests" / "test_vine2.py")
T = importlib.util.module_from_spec(spec)
with contextlib.redirect_stdout(io.StringIO()):
    spec.loader.exec_module(T)
from vine2 import check, core  # noqa: E402

failed = []


def ok(cond, what):
    print(("ok    " if cond else "FAIL  ") + what)
    if not cond:
        failed.append(what)


st, IDX, DRAFT, Q, S1, S3 = T.st, T.IDX, T.DRAFT, T.QUESTION, T.S1, T.S3

# ---- 1. one question: six policies from ONE call; the guard's two equal the main answers
fc = T.FakeChecker([json.dumps(T.REPLY)])
rec = check.check_one("Z1", Q, T.ENTRY, dict(T.draft), fc, True)
pol = rec.get("policies") or {}
ok(len(fc.a.prompts) == 1, "one checker call per question (the policies cost nothing more)")
ok(set(pol) == {"guard_full", "guard_corrections_only", "guard_additions_only", "noguard_full",
                "noguard_corrections_only", "noguard_additions_only"}, "six policies in the record")
ok(pol.get("guard_full") == rec["final_answer_clean"], "guard_full == final_answer_clean")
ok(pol.get("guard_corrections_only") == rec["final_answer_corrections_only"],
   "guard_corrections_only == final_answer_corrections_only")
ok(pol["noguard_additions_only"].startswith(DRAFT[:DRAFT.index("Citations:")].rstrip()),
   "noguard additions only keeps the draft text")

# ---- 2. additions only under the guard is judged against the DRAFT (no corrections are applied in it)
row = T.src("vine:trow:Table 9Z-1#s1r2", "Lane type: Wide blip lane | Minimum zorb")
flip = {"statements": [{"n": 1, "verdict": "CONTRADICTED", "sources": [S1, row],
                        "correction": "Yes. The zorb marker must be at least 30 inches wide."}],
        "additions": [{"text": "Yes, zorb markers shall be at least 30 inches wide on blip lanes.", "sources": [S1]}]}
fc = T.FakeChecker([json.dumps(flip)])
rec = check.check_one("Z1", Q, T.ENTRY, dict(T.draft), fc, True)
ao = rec["policies"]["guard_additions_only"]
ok(not (ao.startswith("Direct Answer: No.") and "Yes, zorb markers" in ao),
   "guard additions only does not add a 'Yes, ...' point to a draft that answers 'No.' (vetted against the draft)")
rep = {"statements": [{"n": 2, "verdict": "CONTRADICTED", "sources": [S3],
                       "correction": "Zorb markers shall be yellow unless Paragraph 5 says otherwise."}],
       "additions": [{"text": "Zorb markers shall be yellow unless Paragraph 5 says otherwise.", "sources": [S3]}]}
fc = T.FakeChecker([json.dumps(rep)])
rec = check.check_one("Z1", Q, T.ENTRY, dict(T.draft), fc, True)
ok("shall be yellow unless Paragraph 5" in rec["policies"]["guard_additions_only"],
   "guard additions only keeps an addition that only repeats a correction (the correction is not in it)")

# ---- 3. the whole stage: policy files in the same format as answers_final_clean.md; statuses without policies
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    kq = {"Z1": dict(T.ENTRY, question="First?"), "Z2": dict(T.ENTRY, question="Second?"),
          "Z3": dict(T.ENTRY, question="Third?")}
    (d / "kq.json").write_text(json.dumps(kq))
    qs = {k: v["question"] for k, v in kq.items()}
    (d / "q.json").write_text(json.dumps(qs))
    rows = [dict(T.draft, question_id=k, question=qs[k], status="ok", kq_file="kq.json", model_id="writer-y")
            for k in ("Z1", "Z2")]
    (d / "drafts.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    replies = [json.dumps(T.REPLY), "not json", "still not json", "A fallback answer."]
    real, argv = check.Checker, sys.argv
    check.Checker = lambda *a, **k: T.FakeChecker(replies)
    try:
        sys.argv = ["check.py", "--kq", str(d / "kq.json"), "--questions", str(d / "q.json"), "--drafts",
                    str(d / "drafts.jsonl"), "--tag", "t", "--out", str(d / "out"), "--workers", "1",
                    "--min-drafts", "0.5"]
        with contextlib.redirect_stdout(io.StringIO()):
            check.main()
        out = d / "out"
        recs = {json.loads(x)["question_id"]: json.loads(x) for x in (out / "final.jsonl").read_text().splitlines()}
        ok(sorted(r["status"] for r in recs.values()) == ["checked", "fallback", "unchecked"],
           "statuses: checked, unchecked (reply unreadable twice), fallback (no draft)")
        clean = (out / "answers_final_clean.md").read_text()
        for p in ("guard_additions_only", "noguard_full", "noguard_corrections_only", "noguard_additions_only"):
            f = out / f"answers_policy_{p}.md"
            ok(f.exists(), f"{f.name} written")
            t = f.read_text()
            ok(t.count("### Z") == 3 and "\n## Z" not in ("\n" + t),
               f"{f.name}: '### ID' sections, as answers_final_clean.md (a grader that splits on '### ' reads both)")
        ng = (out / "answers_policy_noguard_full.md").read_text()
        ok("A fallback answer." in ng, "fallback question: the policy files hold the fallback answer (as the clean file)")
        ok(DRAFT.strip()[:40] in ng.split("Z2")[1], "unchecked question: the policy files hold the draft")
        man = json.loads((out / "manifest.json").read_text())
        ok(man.get("self_check") is False, "manifest: self_check false by default")
    finally:
        check.Checker, sys.argv = real, argv

# ---- 4. the jobs: with none of the new variables, the same command as before; the variables pass through
H = Path(tempfile.mkdtemp())
(H / "bin").mkdir()
for name, body in {"module": "exit 0", "squeue": 'echo "7 vine2_check_STEMX"', "nvidia-smi": "exit 0"}.items():
    (H / "bin" / name).write_text(f"#!/bin/bash\n{body}\n")
    (H / "bin" / name).chmod(0o755)
py = H / "scratch" / "vine" / "envs" / "retrieval" / "bin" / "python"
py.parent.mkdir(parents=True)
py.write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$ARGS_OUT"\n')
py.chmod(0o755)
(H / "scratch" / "vine" / "anthropic_key").write_text("k")
drafts = H / "scratch" / "Beyond_RAG" / "compare40_runs" / "vine_rag" / "answers_qwen_STEMX.jsonl"
drafts.parent.mkdir(parents=True)
drafts.write_text("{}\n")
for f in ("q.json", "kq.json"):
    (H / f).write_text("{}")


def job(name, **extra):
    env = {"PATH": f"{H}/bin:/usr/bin:/bin", "HOME": str(H), "USER": "me", "SCRATCH": str(H / "scratch"),
           "SLURM_JOB_ID": "7", "VINE_REPO": str(ROOT), "V2_QUESTIONS": str(H / "q.json"), "V2_STEM": "STEMX",
           "V2_KQ": str(H / "kq.json"), "V2_IMAGES": "4", "ARGS_OUT": str(H / "args"), **extra}
    if (H / "args").exists():
        (H / "args").unlink()
    r = subprocess.run(["bash", str(ROOT / "vine2" / f"{name}_job.slurm")], env=env, capture_output=True, text=True)
    return r.returncode, ((H / "args").read_text().split("\n")[:-1] if (H / "args").exists() else None)


clean_tree = not subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no", "--",
                                 "vine2", "mrag/vine/anthropic_client.py"], capture_output=True, text=True).stdout
if clean_tree:
    rc, a = job("check")
    ok(rc == 0 and a == ["-u", "vine2/check.py", "--kq", str(H / "kq.json"), "--questions", str(H / "q.json"),
                         "--drafts", str(drafts), "--tag", "STEMX", "--max-images", "4"],
       "check job, no new variables: the same command as before")
    rc, a = job("check", V2_DRAFTS="", V2_CHECKER="", V2_SELF="", V2_TAG="")
    ok(rc == 0 and a[a.index("--tag") + 1] == "STEMX" and "--checker" not in a, "check job: empty variables = defaults")
    rc, a = job("check", V2_DRAFTS=str(H / "q.json"), V2_CHECKER="claude-opus-5-5", V2_SELF="1", V2_TAG="mh3_x")
    ok(rc == 0 and a[a.index("--checker") + 1] == "claude-opus-5-5" and "--self-check" in a
       and a[a.index("--tag") + 1] == "mh3_x" and a[a.index("--drafts") + 1] == str(H / "q.json"),
       "check job: V2_DRAFTS, V2_CHECKER, V2_SELF, V2_TAG passed")
    rc, a = job("answer")
    ok(rc == 0 and a == ["-u", "compare40/run_qwen_rag.py", "--kq", str(H / "kq.json"), "--questions",
                         str(H / "q.json"), "--tag", "qwen_STEMX", "--max-images", "4"],
       "answer job, no new variables: the same command as before")
    rc, a = job("answer", WRITER_MODEL_ID="Qwen/Qwen3.5-9B", WRITER_REVISION="r")
    ok(rc != 0 and a is None, "answer job: another writer without V2_WRITER_TAG stops before the writer runs")
    rc, a = job("answer", WRITER_MODEL_ID="Qwen/Qwen3.5-9B", WRITER_REVISION="r", V2_WRITER_TAG="qwen")
    ok(rc != 0, "answer job: another writer may not write the 27B's answers_qwen_* file (tag 'qwen')")
else:
    print("skip  job checks: the working tree is changed (the jobs refuse a changed tree)")

print(f"\n{'ALL REVIEW CHECKS PASSED' if not failed else f'{len(failed)} REVIEW CHECKS FAILED'}")
sys.exit(1 if failed else 0)
