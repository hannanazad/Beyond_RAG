"""hprc/exp2_seed_cache.py -- Experiment 2: copy old checker replies into a cell's reply cache (changes_128c).

    source hprc/env.sh && $RETR_ENV/bin/python hprc/exp2_seed_cache.py CELL OLD_CACHE_FOLDER [OLD_CACHE_FOLDER ...]

For cell V1 (old VINE's Qwen plans, Sonnet checker, local context): its checks are the very requests
of the 18 Nov run (and of the 2 Dec re-plan for VQ025, VQ044, VQ045, VQ051), so their replies can be
read back instead of bought again. Only the writer is new. Run it on the login node, BEFORE the cell's
first job:

    cd $SCRATCH/Beyond_RAG_repo && source hprc/env.sh
    $RETR_ENV/bin/python hprc/exp2_seed_cache.py V1 $MRAG_BASE_DIR/parser_runs_faster/checker_cache \\
        $MRAG_BASE_DIR/parser_runs_faster/replan_run43/checker_cache

What it does, and nothing else:
  - copies every reply file (*.json) of the old folders that is not already in
    parser_runs_faster/exp2_CELL/checker_cache (it never overwrites, never deletes, and never writes
    into the old folders);
  - writes parser_runs_faster/exp2_CELL/checker_cache_seed.json: the folders, the files copied from
    each, and a SHA-256 of the sorted file names. The cell's manifest records it, and a cell started
    with another seed (or none) is refused.
It refuses a cell that has already started (an exec file exists) and V1f (it reads V1's cache).
Each answer record still says how many checker replies were new (new_checker_calls).
"""
import hashlib
import json
import os
import re
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
os.environ.setdefault("MRAG_ENV", "hprc")              # as hprc/vine_hprc.py: the same data folder as the jobs


def main(argv) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cell, olds = argv[0], [Path(x).resolve() for x in argv[1:]]
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", cell), "CELL: letters, digits, - and _ only"
    assert cell != "V1f", "V1f reads V1's reply cache; seed V1 instead"
    from mrag.config import CFG
    runs = Path(CFG.base_dir) / "parser_runs_faster" / f"exp2_{cell}"
    cache = runs / "checker_cache"
    started = list(runs.rglob("exec_*.json")) if runs.exists() else []
    assert not started, f"cell {cell} has already started ({started[0]}): seed it only before its first job"
    seed_file = runs / "checker_cache_seed.json"
    assert not seed_file.exists(), f"{seed_file} exists: this cell was seeded already"
    for d in olds:
        assert d.is_dir(), f"no such folder: {d}"
        assert cache.resolve() != d, "the old folder is the cell's own cache"
    cache.mkdir(parents=True, exist_ok=True)
    have = {p.name for p in cache.glob("*.json")}
    record = {"made_by": "hprc/exp2_seed_cache.py", "cell": cell, "sources": []}
    names = []
    for d in olds:
        n = 0
        for f in sorted(d.glob("*.json")):
            if f.name in have:
                continue
            shutil.copy2(f, cache / f.name)
            have.add(f.name)
            names.append(f.name)
            n += 1
        record["sources"].append({"folder": str(d), "files_copied": n})
        print(f"{d}: {n} replies copied")
    record["files_copied"] = len(names)
    record["names_sha256"] = hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()
    seed_file.write_text(json.dumps(record, indent=1) + "\n")
    print(f"{len(names)} replies copied into {cache}; record: {seed_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
