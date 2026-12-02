"""changes_126 (2 Dec 2026): the re-run mode (VINE_EXEC_MODE=rerun). Made-up plans only.

The same plans run exactly as the plain execute stage runs them (execute with no
mode), but with their own empty reply cache, exec file and result files, and the
seconds of each operation. Builds on changes_125: its 71 checks run first.

  1. the execute stage with VINE_EXEC_MODE=rerun
  2. hprc/run.sh: `execute rerun`"""
import json
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
print("0. changes_125's own checks first")
T125 = runpy.run_path(str(REPO / "tests" / "test_changes_125.py"))
stage = T125["stage"]
ok = 0


def check(c, what):
    global ok
    assert c, what
    ok += 1
    print("  ok ", what)


print("1. the execute stage, VINE_EXEC_MODE=rerun")
with tempfile.TemporaryDirectory() as d:
    base = Path(d)
    qfile = base / "questions.json"
    qfile.write_text(json.dumps({"VQ901": "Made-up question one?", "VQ902": "Made-up question two?"}))

    code, R, w = stage(base, qfile, None)                       # the plain stage first
    plain = R.run_dir / f"exec_{R.commit}.json"
    plain_before = plain.read_bytes()
    plain_results = sorted(p.name for p in R.run_dir.glob("vine_run_2*.json"))

    code, R, w = stage(base, qfile, "rerun")
    check(code == 0 and w.caches == [str(R.runs / f"checker_cache_rerun_{R.commit}")],
          "rerun: its own empty reply cache, named rerun and commit")
    check(w.modes and set(w.modes) == {None}, "rerun: execute() runs exactly as the plain stage (no mode)")
    ef = R.run_dir / f"exec_{R.commit}_rerun.json"
    recs = {r["case_id"]: r for r in json.loads(ef.read_text())["records"]}
    r1 = recs["VQ901"]
    check(r1["exec_mode"] == "rerun" and r1["waves"] == [["o1"], ["o2", "o3"], ["m"]],
          "rerun: the record says rerun, with the same waves")
    check(r1["op_seconds"] == {"o1": 2.0, "o2": 3.0, "o3": 5.0, "m": 0.0} and r1["ops_seconds_sum"] == 10.0,
          "rerun: the seconds of each operation are kept")
    check(r1["calls_from_cache"] == 0 and len(r1["calls"]) == 4,
          "rerun: every call is new, nothing comes from the plain run's cache (3 checks + the answer)")
    check(recs["VQ902"]["exec_mode"] == "rerun" and recs["VQ902"]["answer"] is None,
          "rerun: a failed plan is recorded, and nothing is run for it")
    man = json.loads((R.run_dir / f"exec_manifest_{R.commit}_rerun.json").read_text())
    check(man["exec_mode"] == "rerun" and man["checker_cache"] == f"checker_cache_rerun_{R.commit}"
          and len(man["plans_fingerprint"]) == 12, "rerun: its own manifest, with the plans' fingerprint")
    check(len(list(R.run_dir.glob("vine_run_rerun_*.json"))) == 1
          and len(list(R.run_dir.glob("answers_sealed_rerun_*.txt"))) == 1, "rerun: its own result and answer files")
    check(plain.read_bytes() == plain_before
          and sorted(p.name for p in R.run_dir.glob("vine_run_2*.json")) == plain_results,
          "rerun: the plain run's exec file and result files are untouched")
    check(any("MODE rerun: plans fingerprint" in x for x in w.lines), "rerun: the plans' fingerprint is logged")

    # the same mode again: kept, nothing asked again
    code, R, w = stage(base, qfile, "rerun")
    check(code == 0 and w.api_calls == 3, "rerun again: only the 3 start-up probes call the API")

    for bad in ("re-run", "Rerun"):
        try:
            stage(base, qfile, bad)
        except AssertionError as e:
            check("VINE_EXEC_MODE" in str(e), f"VINE_EXEC_MODE={bad!r} is refused before any API call")
        else:
            raise AssertionError(f"{bad!r} was accepted")


print("2. hprc/run.sh, with sbatch made up")
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    scratch, stubs = d / "scratch", d / "stubs"
    (scratch / "vine").mkdir(parents=True)
    (scratch / "vine" / ".done_models").write_text("")
    (scratch / "vine" / "anthropic_key").write_text("k")
    stubs.mkdir()
    (stubs / "sbatch").write_text('#!/bin/bash\necho "$@" >> "$SIM_LOG"\necho $((RANDOM + 1000))\n')
    (stubs / "sbatch").chmod(0o755)
    (stubs / "squeue").write_text('#!/bin/bash\nprintf "%b" "${SIM_QUEUE:-}"\n')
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

    code, out, calls = sh("123", "1", "execute", "rerun", extra={"VINE_QUESTIONS": str(qf)})
    check(code == 0 and len(calls) == 1, "execute rerun: one job")
    c = calls[0]
    check("--job-name=vine_execute_rerun " in c and "vine_execute_rerun_%j.log" in c and "STAGE=execute" in c
          and "VINE_EXEC_MODE=rerun," in c and f"VINE_QUESTIONS={qf}," in c and "--gres=gpu:a100:1" in c,
          "execute rerun: its own job name and log, the mode and questions passed, 1 GPU")
    code, out, calls = sh("123", "1", "execute", "rerun", extra={"VINE_QUESTIONS": str(qf),
                                                                  "SIM_QUEUE": "777 vine_execute\n778 vine_parse\n"})
    check(code == 0 and "--dependency=afterany:777 " in calls[0], "execute rerun: waits for a VINE execute job already queued")
    code, out, calls = sh("123", "1", "execute", "rerun")
    check(code == 1 and calls == [], "execute rerun with no questions file: refused, nothing submitted")
    code, out, calls = sh("123", "1", "execute", "rerunx", extra={"VINE_QUESTIONS": str(qf)})
    check(code == 1 and calls == [] and "network, sequential or rerun" in out, "execute rerunx: refused, nothing submitted")

print(f"\nALL CHANGES_126 CHECKS PASSED ({ok}), after changes_125's {T125['ok']}")
