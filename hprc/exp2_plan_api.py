"""hprc/exp2_plan_api.py -- Experiment 2, cell V7: VINE's plans made by an API model (changes_128).

    $RETR_ENV/bin/python -u hprc/exp2_plan_api.py --kq KQ_FILE --questions FILE --name NAME --budget USD
        [--model claude-opus-5-5] [--workers 4] [--max-tokens 64000] [--effort high]

Exactly the parse stage of hprc/vine_hprc.py (the same parser prompt, the same three attempts with
repair, the same checks against the graph and the tables, no fallback to the printed structure,
the same plan record), with one change: the plan-maker is the API model instead of Qwen on our
own servers. Nothing else of VINE is touched. The plans go to
$MRAG_BASE_DIR/parser_runs_faster/exp2plan_NAME/plans.json, in the format the execute stage reads,
so the cell is then run with:  bash hprc/run.sh ACCOUNT 1 exp2 V7 <that plans.json>

The evidence is the shared Kq file (read only). Each question's replies are kept in a reply cache
in that folder, so a second run with the same settings calls the API only for what is missing.
The run starts a question only if the money spent (all runs, from spend.jsonl, which is only
added to) plus a reserve for every question in progress and for this one stays within --budget
(dollars). The reserve is the mean cost of the questions planned so far (at first $1).
API calls only: no GPU is needed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evaluation"))
sys.dont_write_bytecode = True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kq", required=True, help="the shared Kq file (parser_runs_faster/kq_r..._s....json)")
    ap.add_argument("--questions", required=True, help="{id: question text}, the questions of the cell")
    ap.add_argument("--name", required=True, help="the folder name: parser_runs_faster/exp2plan_NAME")
    ap.add_argument("--budget", type=float, required=True, help="stop starting questions once this many dollars are spent")
    ap.add_argument("--model", default="claude-opus-5-5")     # V7 (9 Dec): Sonnet is the checker, so not the planner
    ap.add_argument("--effort", default="high")
    ap.add_argument("--max-tokens", type=int, default=64000)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    import re
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", args.name), "--name: letters, digits, - and _ only"
    assert args.budget > 0 and 1 <= args.workers <= 8

    from mrag.config import CFG
    from mrag.kg_vine import VineKG
    from mrag.vine import anthropic_client as ac, table_data
    from mrag.vine.parser import PARSER_TASK, PARSER_CONTRACT, exceptions_from_graph, make_semantic_parser
    from mrag.vine.compile import instantiate
    import parser_check as pc
    import vine_run as vr
    assert args.model in ac.PRICES_PER_MTOK, f"no price for {args.model}"
    from vine_hprc import EXP2_CHECKER_MODEL, norm_model
    assert norm_model(args.model) != norm_model(EXP2_CHECKER_MODEL), \
        f"--model {args.model} is the checker of every cell, so it cannot make V7's plans (use claude-opus-5-5)"

    questions = json.loads(Path(args.questions).read_text())
    kq = vr.load_json(Path(args.kq), {})
    bad = [q for q in questions if q not in kq or kq[q].get("question") != questions[q]]
    assert not bad, f"no Kq (or Kq for another text) for {bad[:5]} in {args.kq}"
    folder = Path(CFG.base_dir) / "parser_runs_faster" / f"exp2plan_{args.name}"
    folder.mkdir(parents=True, exist_ok=True)
    plans_file = folder / "plans.json"
    settings = {"planner": args.model, "effort": args.effort, "max_tokens": args.max_tokens,
                "attempts": 3, "fall_back_to_baseline": False, "kq_file": Path(args.kq).name,
                "questions_sha256": hashlib.sha256(Path(args.questions).read_bytes()).hexdigest(),
                "instructions_sha256": hashlib.sha256((PARSER_TASK + PARSER_CONTRACT).encode()).hexdigest()}
    mfile = folder / "plan_manifest.json"
    if mfile.exists():
        old = json.loads(mfile.read_text())
        assert all(old.get(k) == v for k, v in settings.items()), \
            f"{folder} was started with other settings: {old} -- use a new --name"
    commit = os.popen(f"git -C {REPO} rev-parse --short HEAD").read().strip()
    if not mfile.exists():
        vr.save_json(mfile, {**settings, "first_commit": commit, "first_slurm_job": os.environ.get("SLURM_JOB_ID", "nojob")})

    kg = VineKG(CFG.vine_graph, figures_path=CFG.figures_jsonl, sign_codes_path=CFG.sign_codes_json,
                items_path=CFG.vine_items, tables_path=CFG.tables_jsonl,
                table_rows_in_closure=getattr(CFG, "closure_table_rows", 15))
    tables = {}
    for t in table_data.load(Path(CFG.tables_jsonl)):
        tables.setdefault(t.table_id, []).append(t)

    records = vr.load_json(plans_file, {})
    todo = [q for q in questions if vr.plan_needs_retry(records.get(q), questions[q])]
    print(f"planner {args.model} (effort {args.effort}, output limit {args.max_tokens:,}) | {len(questions)} questions, "
          f"{len(todo)} to plan | budget ${args.budget:.2f} | {plans_file}", flush=True)
    lock = threading.Lock()
    spend_file = folder / "spend.jsonl"
    costs = [json.loads(x)["cost_usd"] for x in spend_file.read_text().splitlines() if x.strip()] \
        if spend_file.exists() else []
    spent = [sum(costs)]
    in_flight = [0]
    work = list(todo)

    def reserve() -> float:
        return (sum(costs) / len(costs)) if costs else 1.0

    def worker(i: int) -> None:
        ask = ac.make_ask_anthropic(args.model, effort=args.effort, max_tokens=args.max_tokens,
                                    cache_dir=str(folder / "model_cache"), timeout=1800)
        parse = make_semantic_parser(ask, max_attempts=3, fall_back_to_baseline=False,
                                     check_ref=kg.is_known_citation, tables=tables,
                                     exceptions_of=exceptions_from_graph(kg))
        while True:
            with lock:
                if not work:
                    return
                if spent[0] + (in_flight[0] + 1) * reserve() > args.budget:
                    print(f"[w{i}] budget: ${spent[0]:.2f} spent + {in_flight[0] + 1} x ${reserve():.2f} reserved "
                          f"would pass ${args.budget:.2f}: no new question started", flush=True)
                    return
                qid = work.pop(0)
                in_flight[0] += 1
            v = kq[qid]
            n0, t0 = len(ask.calls), time.time()
            try:
                spec, rep = parse(v["question"], v["chunks"], "", v["figures"])
                net = instantiate(spec)[0] if spec is not None else None
                rec = pc.make_record(qid, v["question"], v, spec, rep, net, time.time() - t0)
            except Exception as e:                               # noqa: BLE001
                rec = vr.failed_plan_record(qid, v["question"], f"the parse stopped: {e!r}", kq=v)
            rec["cost_usd"] = round(ac.cost_usd(ask.calls[n0:], args.model), 4)
            rec["planner"], rec["commit"] = args.model, commit
            with lock:
                records[qid] = rec
                in_flight[0] -= 1
                spent[0] += rec["cost_usd"]
                costs.append(rec["cost_usd"])
                with spend_file.open("a") as fh:
                    fh.write(json.dumps({"question_id": qid, "cost_usd": rec["cost_usd"], "outcome": rec["outcome"],
                                         "at": time.strftime("%Y-%m-%d %H:%M:%S")}) + "\n")
                vr.save_json(plans_file, records)
                s = rec.get("stats") or {}
                print(f"  [w{i}] {qid:10s} {rec['outcome']:19s} attempts {rec['attempts']} checks {s.get('obligations', 0):2d} "
                      f"| {rec['seconds']:5.0f}s | ${rec['cost_usd']:.3f} (total ${spent[0]:.2f}) "
                      f"| finish {[c.get('finish_reason') for c in ask.calls[n0:]]}", flush=True)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    left = [q for q in questions if vr.plan_needs_retry(records.get(q), questions[q])]
    print(f"\ndone: {len(questions) - len(left)} of {len(questions)} planned | spent ${spent[0]:.2f} | "
          + ", ".join(f"{k} {sum(1 for r in records.values() if r['outcome'] == k)}"
                      for k in ("valid first time", "valid after repair", "valid, open problems", "failed")), flush=True)
    if left:
        print(f"not planned yet: {left} -- the same command again plans only these", flush=True)
        return 1
    print(f"PLANS READY: {plans_file}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
