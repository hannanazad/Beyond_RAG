"""hprc/vine_hprc.py -- the VINE run on FASTER (TAMU HPRC), in three stages.

    retrieval : the retrieval check on the 154 DEV cases (with the gate),
                then Kq for every question                          (1 GPU)
    parse     : the parser (Qwen3.8-27B-FP8, xhigh) writes every plan, with
                one vLLM server per GPU, one question at a time each (N GPUs)
    execute   : the checkers (Claude Sonnet 5.5) execute every plan, and the
                answers are written                                  (1 GPU)

Each stage is one Slurm job (hprc/run.sh submits them). The steps and helpers
are the ones in notebooks/VINE_Run.ipynb. Every stage saves as it goes and,
run again, carries on where it stopped.

Results go to $SCRATCH/Beyond_RAG/parser_runs_faster/ and
$SCRATCH/Beyond_RAG/retrieval_dev_results_faster/, apart from the Colab runs.

The questions: the 11 DEV cases plus the 20 sample questions (their TEXT only,
read from notebooks/VINE_Run.ipynb so there is one copy). For the sealed
questions later: VINE_QUESTIONS=/path/to/file.json ({id: text}).

The repeat run (VINE_REPEAT=NAME, the parse stage only): the 11 DEV plans made
again from the same Kq, into parser_runs_faster/repeat_NAME/ with its own,
empty model cache, so every reply comes from a new model call. Then
hprc/compare_plans.py NAME compares them with the plans of the first run.

The probe (VINE_PROBE=NAME, the probe stage only, 4 GPUs): why the parser's reply
changes from one server start to the next; see hprc/repeat_probe.py.

The pages run (VINE_PAGES_FILE=retrieval.jsonl, VINE_PAGES=N, with VINE_QUESTIONS):
the evidence is everything VINE's store holds on the N pages another retriever
chose for each question (VisRAG, compare40/visrag_retrieve.py), instead of Kq.
Nothing else changes: the same parser, checkers and answer writer. Only the
questions of VINE_QUESTIONS (the pages file has no DEV cases), in a run folder
of its own (e2e_pagesN_...). See mrag/vine/page_evidence.py.

The network / one-by-one test (VINE_EXEC_MODE=network or sequential, the
execute stage only; S4.4, 25 Nov 2026): the same plans, checkers and answer
writer, run as a network (`execute(mode="network")`) or as one fixed line
(`mode="sequential"`). Each mode starts with its own empty reply cache
(checker_cache_MODE_COMMIT), so every reply is a new call and every time is
measured, and keeps its own exec file and result files (MODE in the names).
Every record gets the seconds of each operation, their sum, and the critical
path (the slowest operation of each wave, added up).

The re-plan (VINE_REPLAN=NAME with VINE_REPLAN_IDS=id:id:..., 2 Dec 2026): the
given questions of VINE_QUESTIONS only (no DEV), planned again with more room for
the parser's output, in a folder of its own (parser_runs_faster/replan_NAME/, so
its own model cache, plans.json and checker cache), from the shared Kq file. The
parser servers ask for a window of REPLAN_SERVER["max_model_len"] tokens (at least
"min_model_len") and the output limit is the same rule as before without the cap of
49,152: the window minus 21,504 (and, as always, cut for a longer prompt so prompt +
output fit: BudgetedAsk). A reply may take up to REPLAN_HTTP_TIMEOUT seconds (not
3,600). A resumed re-plan asks for exactly the window its first job got (from the
folder's parse_manifest.json), so the output limit, and the reply cache's keys, stay
the same. Everything else as in a normal parse. Then the plain
execute stage runs those plans in that folder; it stops before any checker call if
the new plans hold more than VINE_MAX_CHECKS checks (default 600 here, about $16).

The re-run (VINE_EXEC_MODE=rerun, the execute stage only; 2 Dec 2026): the same
plans run exactly as the plain execute stage runs them (`execute(mode=None)`),
but with its own empty reply cache (checker_cache_rerun_COMMIT), exec file and
result files (rerun in the names), and the seconds of each operation. Two runs
of the same plans then show how much the result moves by chance alone.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "evaluation"))
os.environ.setdefault("MRAG_ENV", "hprc")

from mrag.config import CFG  # noqa: E402
import parser_check as pc  # noqa: E402
import execution_check as ec  # noqa: E402
import retrieval_check as rc  # noqa: E402
import vine_run as vr  # noqa: E402
from mrag.vine.parser import PARSER_TASK, PARSER_CONTRACT, build_parser_prompt  # noqa: E402

# the parser, as on Colab (docs/PARSER_TEST_2026-10-07.md)
MODEL_ID = "Qwen/Qwen3.8-27B-FP8"
REVISION = "017b9c7af6b5689d5dd426a76e0bc077eb5ca20a"
VLLM_VERSION = "0.31.0"
# Every parser server loads hprc/pin_tuning/sitecustomize.py: each kernel that
# tunes itself keeps its first working option, not the fastest by timing, so
# servers started separately compute the same numbers and give the same reply
# (12 Oct 2026: without it 1 of 11 DEV plans repeated; with it 9 of 9 probe
# replies were the same, at the same speed). Its hash is part of the run folder's
# name and of every model-cache key, so a plan made without it is never reused.
PIN_DIR = REPO / "hprc" / "pin_tuning"
PIN_SHA = hashlib.sha256((PIN_DIR / "sitecustomize.py").read_bytes()).hexdigest()[:8]
ENGINE = f"vllm {VLLM_VERSION} + pin_tuning {PIN_SHA}"
SEED, EFFORT = 42, "xhigh"
GPU_UTIL = 0.90
# the checkers, as in the notebook
CHECKER_MODEL, CHECKER_EFFORT, CHECKER_MAX_TOKENS = "claude-sonnet-5-5", "high", 32000
MAX_IMAGES = 4
FIG_KEYS = ("figure_id", "caption", "n_sheets", "image_paths", "image_path", "page_pdf", "source")
SETTING_NAMES = (
    "top_k_fused", "top_k_after_graph", "top_k_compile_chunks", "expansion_source_chunks",
    "expansion_reserved_slots", "compile_closure_budget", "compile_find_provisions",
    "compile_sentence_queries", "compile_list_depth", "compile_term_queries", "compile_term_candidates",
    "compile_heading_sections", "compile_heading_candidates", "compile_heading_paragraphs",
    "compile_pool_cap", "compile_sentence_terms", "anchor_sections", "anchor_section_chunks")


def say(*a) -> None:
    print(*a, flush=True)


def sample_questions() -> dict:
    """The 20 sample questions (text only), from the notebook's CELL 4."""
    nb = json.loads((REPO / "notebooks" / "VINE_Run.ipynb").read_text())
    for c in nb["cells"]:
        if c["cell_type"] != "code":
            continue
        src = "".join(c["source"])
        if "\nSAMPLE = {" not in "\n" + src:
            continue
        for node in ast.parse(src).body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and getattr(node.targets[0], "id", "") == "SAMPLE"):
                return ast.literal_eval(node.value)
    raise RuntimeError("the SAMPLE questions are not in notebooks/VINE_Run.ipynb")


EXP2_CHECKER_MODEL = "claude-sonnet-5-5"        # the checker of every Experiment 2 cell (hprc/run.sh)


def norm_model(name) -> str:
    """A model name in one form, to compare planners with the checker: lower case, spaces as '-',
    a date ending (claude-sonnet-5-5-20261201) left out."""
    s = re.sub(r"[\s.]+", "-", str(name or "").strip().lower())       # "Claude Sonnet 5.5" too
    return re.sub(r"-\d{8}$", "", s)


def exp2_planner(rec: dict) -> str:
    """Experiment 2: the model that made a plan record, read from the record's own "planner" field.
    Every record must have one (Qwen's: "Qwen/Qwen3.8-27B-FP8"; the oracle's: the model that wrote
    its text; hprc/exp2_plan_api.py's: its model). No field is ever taken to mean a model."""
    p = norm_model((rec or {}).get("planner"))
    assert p, "a plan record names no planner: every Experiment 2 plan record must say which model made it"
    return p


def exp2_plan_kind(rec: dict) -> str:
    """Experiment 2: what kind of plan a record holds. oracle: spec.source is "oracle"; qwen: made by
    VINE's own parse stage (a Qwen planner); api: made by hprc/exp2_plan_api.py (a priced API model)."""
    if ((rec or {}).get("spec") or {}).get("source") == "oracle":
        return "oracle"
    p = norm_model((rec or {}).get("planner"))
    if p.startswith("qwen"):
        return "qwen"
    return "api" if p else "none"


class Run:
    """The questions and where this run keeps its results (the notebook's CELL 4)."""

    def __init__(self) -> None:
        self.commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                                     capture_output=True, text=True).stdout.strip() or "nocommit"
        self.dev_all = rc.load_cases()            # 154 DEV cases: the retrieval check
        self.dev = pc.load_dev_cases()            # the 11 DEV cases answered end to end
        qfile = os.environ.get("VINE_QUESTIONS", "").strip()
        self.repeat = os.environ.get("VINE_REPEAT", "").strip()
        self.probe = os.environ.get("VINE_PROBE", "").strip()
        # the pages run: the evidence is the pages another retriever chose (page_evidence.py)
        self.pages_file = os.environ.get("VINE_PAGES_FILE", "").strip()
        self.pages = None
        # the re-plan: the given questions only, planned again with more room, own folder
        self.replan = os.environ.get("VINE_REPLAN", "").strip()
        replan_ids = [x.strip() for x in re.split(r"[:,]", os.environ.get("VINE_REPLAN_IDS", "")) if x.strip()]
        if self.replan:
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.replan), \
                f"VINE_REPLAN={self.replan!r}: use letters, digits, - and _ only"
            assert qfile, "a re-plan takes its questions from VINE_QUESTIONS -- set it"
            assert not (self.repeat or self.probe or self.pages_file), \
                "a re-plan is not a repeat run, a probe or a pages run -- unset those"
            assert replan_ids, "VINE_REPLAN_IDS is empty: give the question ids to plan again"
            assert len(set(replan_ids)) == len(replan_ids), "VINE_REPLAN_IDS names a question twice"
        else:
            assert not replan_ids, "VINE_REPLAN_IDS is set but VINE_REPLAN is not"
        # Experiment 2 (changes_128): one cell = fixed plans, executed with the chosen checker, writer,
        # checker context and writer view, in its own folder (own plans copy and reply cache)
        self.exp2 = os.environ.get("VINE_EXP2", "").strip()
        self.exp2_plans = os.environ.get("VINE_EXP2_PLANS", "").strip()
        self.exp2_cache_from = os.environ.get("VINE_EXP2_CACHE_FROM", "").strip()
        self.exp2_kind = os.environ.get("VINE_EXP2_PLANS_KIND", "").strip()
        self.checker_model = os.environ.get("VINE_CHECKER_MODEL", "").strip() or CHECKER_MODEL
        self.writer_model = os.environ.get("VINE_WRITER_MODEL", "").strip() or self.checker_model
        self.context = os.environ.get("VINE_CONTEXT", "").strip() or "local"
        self.writer_reasons = os.environ.get("VINE_WRITER_REASONS", "").strip() or "failed"
        assert self.context in ("local", "global"), f"VINE_CONTEXT={self.context!r}: local or global"
        assert self.writer_reasons in ("failed", "all"), f"VINE_WRITER_REASONS={self.writer_reasons!r}: failed or all"
        if self.exp2:
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.exp2), \
                f"VINE_EXP2={self.exp2!r}: use letters, digits, - and _ only"
            assert qfile, "an Experiment 2 cell answers the questions of VINE_QUESTIONS -- set it"
            assert self.exp2_plans and Path(self.exp2_plans).is_file(), \
                f"VINE_EXP2_PLANS={self.exp2_plans!r}: give the plans file of this cell"
            assert not (self.repeat or self.probe or self.pages_file or self.replan), \
                "an Experiment 2 cell is not a repeat run, a probe, a pages run or a re-plan -- unset those"
            assert not self.exp2_cache_from or re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.exp2_cache_from), \
                f"VINE_EXP2_CACHE_FROM={self.exp2_cache_from!r}: a cell name"
            assert self.exp2_kind in ("qwen", "oracle", "api"), \
                f"VINE_EXP2_PLANS_KIND={self.exp2_kind!r}: qwen, oracle or api (hprc/run.sh sets it for each cell)"
            from mrag.vine import anthropic_client as _ac
            for m in (self.checker_model, self.writer_model):
                assert m in _ac.PRICES_PER_MTOK, f"no price for {m}: add it to anthropic_client first"
        else:
            assert not self.exp2_plans, "VINE_EXP2_PLANS is set but VINE_EXP2 is not"
            assert not self.exp2_cache_from, "VINE_EXP2_CACHE_FROM is set but VINE_EXP2 is not"
            assert not self.exp2_kind, "VINE_EXP2_PLANS_KIND is set but VINE_EXP2 is not"
            assert (self.checker_model, self.writer_model, self.context, self.writer_reasons) == \
                (CHECKER_MODEL, CHECKER_MODEL, "local", "failed"), \
                "VINE_CHECKER_MODEL, VINE_WRITER_MODEL, VINE_CONTEXT and VINE_WRITER_REASONS are for VINE_EXP2 cells"
        if self.pages_file:
            k = os.environ.get("VINE_PAGES", "").strip()
            assert re.fullmatch(r"[1-9][0-9]?", k), f"VINE_PAGES={k!r}: give the pages per question, 1 to 99"
            self.pages = int(k)
            assert qfile, "a pages run answers the questions of VINE_QUESTIONS -- set it"
            assert not self.repeat and not self.probe, "a pages run is not a repeat run or a probe -- unset them"
            assert Path(self.pages_file).is_file(), f"VINE_PAGES_FILE={self.pages_file}: no such file"
            self.dev = []                         # the pages file holds the run's questions only
        if self.probe:
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.probe), \
                f"VINE_PROBE={self.probe!r}: use letters, digits, - and _ only"
            assert not self.repeat, "VINE_PROBE and VINE_REPEAT are two different jobs -- set one"
        if self.repeat:
            assert re.fullmatch(r"[A-Za-z0-9_-]{1,40}", self.repeat), \
                f"VINE_REPEAT={self.repeat!r}: use letters, digits, - and _ only"
            assert not qfile, "a repeat run makes the DEV plans only -- unset VINE_QUESTIONS"
            self.answer_set, self.set_name = {}, "no other"
        elif qfile:
            self.answer_set, self.set_name = json.loads(Path(qfile).read_text()), "sealed"
        else:
            self.answer_set, self.set_name = sample_questions(), "sample"
        if self.exp2:
            self.set_name, self.dev = f"exp2_{self.exp2}", []
        if self.replan:
            missing = [q for q in replan_ids if q not in self.answer_set]
            assert not missing, f"VINE_REPLAN_IDS: {missing} are not in {qfile}"
            self.answer_set = {q: self.answer_set[q] for q in replan_ids}
            self.set_name, self.dev = "replanned", []
        self.questions = {**{c["case_id"]: c["text"] for c in self.dev}, **self.answer_set}
        self.dev_ids = [c["case_id"] for c in self.dev]
        self.case = {c["case_id"]: c for c in self.dev}
        assert not set(self.dev_ids) & set(self.answer_set), "a question id is used twice"
        self.retr_commit = vr.retrieval_commit(str(REPO))
        self.store_tag = vr.store_tag(CFG.base_dir)
        self.instructions_sha = hashlib.sha256((PARSER_TASK + PARSER_CONTRACT).encode()).hexdigest()
        base = Path(CFG.base_dir) / "parser_runs_faster"
        # Kq is always the shared one, so a repeat run reads exactly what the first run read
        self.kq_file = base / f"kq_r{self.retr_commit}_s{self.store_tag}.json"
        # a repeat run: its own folder, so its own (empty) model cache
        self.runs = base / f"repeat_{self.repeat}" if self.repeat else base
        if self.replan:                           # its own folder: own model cache, plans and checker cache
            self.runs = base / f"replan_{self.replan}"
        if self.exp2:                             # its own folder: own plans copy and checker cache
            self.runs = base / f"exp2_{self.exp2}"
        self.model_cache = self.runs / "model_cache"
        # the folder of the runs before the tuning pin (11-12 Oct), where the probe's prompts are
        self.unpinned_run_name = f"e2e_r{self.retr_commit}_s{self.store_tag}_p{self.instructions_sha[:8]}"
        self.run_dir = self.runs / f"{self.unpinned_run_name}_k{PIN_SHA}"
        self.settings = {k: getattr(CFG, k) for k in SETTING_NAMES}
        if self.pages:
            from mrag.vine.page_evidence import file_sha256
            sha = file_sha256(self.pages_file)
            manifest = Path(self.pages_file).with_name("retrieval_manifest.json")
            m = vr.load_json(manifest, {}) if manifest.is_file() else {}
            assert not m.get("dry_run"), f"{manifest} says this was a dry run: its pages are not real retrieval"
            code = page_evidence_code()
            # the pages file and the code that turns pages into evidence are part of both
            # names, so other pages, or evidence made by other code, never mix with these
            tag = f"pages{self.pages}_{sha[:12]}_c{code[:8]}"
            self.kq_file = base / f"kq_{tag}_s{self.store_tag}.json"
            self.run_dir = self.runs / f"e2e_{tag}_s{self.store_tag}_p{self.instructions_sha[:8]}_k{PIN_SHA}"
            self.settings = {"evidence": f"the top {self.pages} pages of each question, from {Path(self.pages_file).name}",
                             "pages": self.pages, "pages_file": self.pages_file, "pages_file_sha256": sha,
                             "page_evidence_code_sha256": code,
                             "page_retriever": m.get("method"), "page_retriever_model": m.get("model_id"),
                             "page_retriever_commit": m.get("model_commit_loaded")}
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.plans_file = self.run_dir / "plans.json"
        if self.exp2:
            # the cell's plans are fixed before it runs: checked, then copied in once, never changed after
            src = Path(self.exp2_plans).read_bytes()
            self.exp2_plans_sha = hashlib.sha256(src).hexdigest()
            plans = json.loads(src)
            missing = [q for q in self.answer_set if q not in plans]
            assert not missing, f"VINE_EXP2_PLANS has no record for {missing[:5]}"
            other_text = [q for q in self.answer_set if plans[q].get("question") != self.answer_set[q]]
            assert not other_text, f"VINE_EXP2_PLANS was made for other question texts: {other_text[:5]}"
            kinds = {exp2_plan_kind(plans[q]) for q in self.answer_set}
            assert kinds == {self.exp2_kind}, \
                f"cell {self.exp2} takes {self.exp2_kind} plans, but VINE_EXP2_PLANS holds {sorted(kinds)}"
            # Hannan's rule (9 Dec): the planner and the checker are never the same model, in any cell
            planners = sorted({exp2_planner(plans[q]) for q in self.answer_set})
            if self.exp2_kind in ("api", "oracle"):          # a model we know (Qwen's plans name Qwen)
                unknown = [p for p in planners if p not in _ac.PRICES_PER_MTOK]
                assert not unknown, f"cell {self.exp2}: {self.exp2_kind} plans name planners with no price: {unknown}"
            assert norm_model(self.checker_model) not in planners, \
                f"cell {self.exp2}: its plans were made by {planners}, so {self.checker_model} cannot check them"
            self.exp2_planners = planners
            self.exp2_questions_sha = hashlib.sha256(Path(qfile).read_bytes()).hexdigest()
            self.exp2_failed_plans = sorted(q for q in self.answer_set if not plans[q].get("spec"))
            if self.exp2_cache_from:
                # a cell that reads another cell's replies (V1f reads V1's) must run that cell's plans
                other = base / f"exp2_{self.exp2_cache_from}" / self.run_dir.name
                assert (other / "plans.json").is_file() and (other.parent / "checker_cache").is_dir(), \
                    f"VINE_EXP2_CACHE_FROM={self.exp2_cache_from}: run that cell first ({other} has no plans or cache)"
                assert hashlib.sha256((other / "plans.json").read_bytes()).hexdigest() == self.exp2_plans_sha, \
                    f"cell {self.exp2_cache_from} ran other plans: its replies cannot be reused here"
                done = vr.load_json(other / f"exec_{self.commit}.json", {})
                ok = {r["case_id"] for r in done.get("records", []) if not r.get("error")}
                assert set(self.answer_set) <= ok, \
                    (f"cell {self.exp2_cache_from} has not answered every question without an error "
                     f"(at this code commit): {sorted(set(self.answer_set) - ok)[:5]} -- finish it first")
            if self.plans_file.exists():
                assert hashlib.sha256(self.plans_file.read_bytes()).hexdigest() == self.exp2_plans_sha, \
                    f"{self.plans_file} differs from {self.exp2_plans}: this cell was started with other plans"
            else:
                self.plans_file.write_bytes(src)
        self.job = os.environ.get("SLURM_JOB_ID", "nojob")
        say(f"code commit {self.commit} | retrieval code {self.retr_commit} | store {self.store_tag} "
            f"| parser instructions {self.instructions_sha[:12]}")
        say(f"{len(self.questions)} questions: {len(self.dev)} DEV + {len(self.answer_set)} {self.set_name}")
        if self.repeat:
            say(f"REPEAT RUN '{self.repeat}': the DEV plans again, from {self.kq_file}, "
                f"with their own model cache {self.model_cache}")
        if self.replan:
            say(f"RE-PLAN '{self.replan}': {list(self.answer_set)} planned again with a window of up to "
                f"{REPLAN_SERVER['max_model_len']:,} tokens (at least {REPLAN_SERVER['min_model_len']:,}), "
                f"from {self.kq_file.name}, in {self.runs}")
        if self.pages:
            who = " ".join(x for x in (self.settings["page_retriever_model"] or "retriever not named in a manifest",
                                       str(self.settings["page_retriever_commit"] or "")[:8]) if x)
            say(f"PAGES RUN: {self.settings['evidence']} (sha256 {self.settings['pages_file_sha256'][:12]}, "
                f"{who}), evidence file {self.kq_file.name}")
        if self.exp2:
            say(f"EXPERIMENT 2 CELL '{self.exp2}': plans {Path(self.exp2_plans).name} (sha256 {self.exp2_plans_sha[:12]}), "
                f"checker {self.checker_model}, writer {self.writer_model}, context {self.context}, "
                f"writer sees reasons of {self.writer_reasons} results")
        say(f"run folder: {self.run_dir}")


def load_retrieval():
    """The retrieval stack on the GPU (the notebook's CELL 3), with a check that
    neither model fell back to a substitute."""
    from mrag.ask import init_pipeline
    p = init_pipeline(load_image_embedder=False, load_vlm=False)
    assert type(p.kg).__name__ == "VineKG", "retrieval is not on the VINE graph -- check CFG.graph_backend"
    mode = getattr(p.text, "_mode", "?")
    reranker = type(getattr(p.rerank, "_model", None)).__name__
    say(f"text encoder : {CFG.bge_m3_model} ({mode}) | reranker: {CFG.reranker_model} ({reranker})")
    assert mode in ("bge-m3", "bge-m3-direct"), f"the encoder fell back to {mode} (no sparse half)"
    assert reranker == "MxbaiRerankV2", f"the reranker fell back to {reranker}"
    return p


def gpu_names() -> list:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


# --------------------------------------------------------------------------- #
# The parser's server: one place, so every stage starts it the same way
# --------------------------------------------------------------------------- #
# ready_timeout: on 12 Oct (evening) the shared disk was so slow that 6 servers were
# still starting after 40 minutes (the old limit); 90 minutes leaves room.
PARSER_SERVER = {"served_name": "parser", "max_model_len": 73728, "min_model_len": 65536,
                 "gpu_memory_utilization": GPU_UTIL, "seed": SEED, "stop_others": False,
                 "ready_timeout": 5400}
# the re-plan (2 Dec 2026): a larger window, so the output can be longer than 49,152
# tokens (9 of the 18 Nov plans ran out of room on all 3 attempts)
REPLAN_SERVER = {"max_model_len": 131072, "min_model_len": 98304, "gpu_memory_utilization": 0.95}
# a reply of up to ~110,000 tokens at ~30-38 tokens a second takes about an hour: more
# than the client's usual limit of 3,600 s
REPLAN_HTTP_TIMEOUT = 4 * 3600


def parser_model_path() -> Path:
    path = (Path(os.environ["HF_HUB_CACHE"]) / ("models--" + MODEL_ID.replace("/", "--"))
            / "snapshots" / REVISION)
    assert (path / "config.json").exists(), f"the parser's model is not at {path} -- run hprc/setup.sh"
    return path


def local_model_copy(src: Path, tmp: Path, say=say, workers: int = 8) -> Path:
    """The parser's model, copied once to this node's own disk (tmp), so that
    every server reads it from there and not from the shared disk: on 12 Oct
    (evening) six servers reading the same 29 GB from scratch at once were
    still loading after 40 minutes. The files are the same bytes (the copy is
    checked by size), so nothing the model computes changes. If the node's disk
    has no room, or the copy fails, the shared copy is used as before."""
    from concurrent.futures import ThreadPoolExecutor
    files = sorted(p for p in Path(src).rglob("*") if p.is_file())       # follows the snapshot's links
    size = sum(p.stat().st_size for p in files)
    dst = Path(tmp) / "model" / Path(src).name
    try:
        Path(tmp).mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(tmp).free
        if free < size * 1.2:
            say(f"the node's own disk has {free / 1e9:.0f} GB free, the model needs {size / 1e9:.0f} GB: "
                f"the servers read it from {src}")
            return Path(src)
        say(f"copying the parser's model to this node's own disk: {len(files)} files, {size / 1e9:.1f} GB ...")
        t0 = time.time()

        def copy_one(p: Path) -> None:
            out = dst / p.relative_to(src)
            out.parent.mkdir(parents=True, exist_ok=True)
            if not out.exists() or out.stat().st_size != p.stat().st_size:
                shutil.copyfile(p, out)                                    # the bytes, not the link

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(copy_one, files))
        bad = [p.name for p in files if (dst / p.relative_to(src)).stat().st_size != p.stat().st_size]
        assert not bad, f"copied with the wrong size: {bad[:5]}"
        say(f"  copied in {time.time() - t0:.0f}s -> {dst}")
        return dst
    except Exception as e:                                                  # noqa: BLE001
        say(f"the copy to the node's own disk failed ({e!r}): the servers read the model from {src}")
        return Path(src)


def parser_server_env(gpu: str, own: Path) -> dict:
    """The environment of one parser server: its GPU, its compile caches in its
    own folder `own` (on the node's own disk), and the tuning pin (PIN_DIR)."""
    return {"CUDA_VISIBLE_DEVICES": gpu, "HF_HUB_OFFLINE": "1",
            "PYTHONPATH": str(PIN_DIR), "VINE_PIN_TUNING": "1",
            # FlashInfer's sampler failed to build on Colab; seeded requests never use it
            "VLLM_USE_FLASHINFER_SAMPLER": "0",
            "VLLM_CACHE_ROOT": str(own / "vllm"), "TRITON_CACHE_DIR": str(own / "triton"),
            "TORCHINDUCTOR_CACHE_DIR": str(own / "inductor"), "FLASHINFER_WORKSPACE_BASE": str(own)}


def pin_loaded(log: Path) -> bool:
    """Whether a parser server's log shows the tuning pin loaded (sitecustomize.py says so)."""
    try:
        return "Triton tuning pinned" in Path(log).read_text(errors="replace")
    except OSError:
        return False


def first_port(job: str) -> int:
    return 20000 + (int(job) % 400) * 10 if job.isdigit() else 20000


# --------------------------------------------------------------------------- #
# Stage 1: the retrieval check on DEV, then Kq for every question
# --------------------------------------------------------------------------- #
def stage_retrieval(R: Run) -> int:
    say("GPU:", gpu_names())
    if R.pages:
        return stage_page_evidence(R, load_retrieval())
    pipeline = load_retrieval()
    n_store = pipeline.store.client.count(CFG.coll_chunks, exact=True).count
    say(f"graph        : {pipeline.kg.g.number_of_nodes():,} nodes, {pipeline.kg.g.number_of_edges():,} edges")
    say(f"vector store : {n_store:,} items")
    _, sp = pipeline.text.encode_both(["minimum mounting height of a sign"])
    say(f"sparse weights in a query: {len(sp[0])}  (0 = the sparse half of search is not working)")
    assert len(sp[0]) > 0, "the sparse half of search is not working"
    say("retrieval    :", R.settings)
    assert CFG.compile_find_provisions, "CFG.compile_find_provisions is off -- this run is for the new retrieval"

    # --- the retrieval check (the notebook's CELL 5) ---
    out_dir = Path(CFG.base_dir) / "retrieval_dev_results_faster"
    check_file = out_dir / f"retrieval_check_r{R.retr_commit}_s{R.store_tag}.json"
    before_file = out_dir / f"retrieval_before_r{R.retr_commit}_s{R.store_tag}.json"
    t0 = time.time()
    now = vr.run_check_resumable(lambda c: rc.run_case(pipeline.retriever, c), R.dev_all, check_file)
    say(f"\nnew retrieval: {len(now)} cases, median {sorted(r['seconds'] for r in now)[len(now) // 2]:.1f}s a case")
    rc.print_summary(rc.summarize(now))

    def run_old(case):
        CFG.compile_find_provisions = False
        try:
            return rc.run_case(pipeline.retriever, case)
        finally:
            CFG.compile_find_provisions = True

    earlier = vr.load_json(Path(CFG.base_dir) / vr.EARLIER_RETRIEVAL_TEST, {})
    if earlier:
        say(f"\nearlier run: {vr.EARLIER_RETRIEVAL_TEST} | store {earlier.get('store_chunks')} items "
            f"(now {n_store}) | commit {earlier.get('commit')}")
        if earlier.get("store_chunks") not in (None, n_store):
            say("WARNING: the vector store has changed since the earlier run; 'before' is run again here for every case")
            earlier = {}
    else:
        say("\nno earlier run; 'before' is run here for every case")
    before = vr.results_before(R.dev_all, earlier.get("results"), run_old, out_path=before_file)
    gate = rc.gate(now, before)
    say("\n=== before -> after (target provisions reach what the parser reads) ===")
    rc.print_gate(gate)
    say("\nper style, before:")
    rc.print_summary(rc.summarize(before))
    # and against the last retrieval accepted on FASTER: no case it found may be lost
    accepted_file = Path(CFG.base_dir) / vr.ACCEPTED_RETRIEVAL_CHECK
    accepted = vr.load_json(accepted_file, {}) if accepted_file.resolve() != check_file.resolve() else {}
    lost_accepted: list = []
    g2 = vr.gate_against_accepted(now, accepted, n_store, rc.gate)
    if g2 is not None:
        say(f"\n=== the last accepted retrieval ({accepted_file.name}) -> now ===")
        rc.print_gate(g2)
        gate["accepted"] = {"file": accepted_file.name, **g2}
        lost_accepted = g2["lost_or_crashed"]
        gate["ok"] = bool(gate["ok"] and g2["ok"])
    else:
        say(f"\nno accepted retrieval check to compare with ({accepted_file.name} is missing, is this run's own "
            "file, or was made on another store)")
    miss_now = {r["case_id"] for r in now if not rc.passes(r)}
    miss_before = {r["case_id"] for r in before if not rc.passes(r)}
    miss_accepted = {r["case_id"] for r in accepted.get("results") or [] if not rc.passes(r)}
    show = [c["case_id"] for c in R.dev_all if c["case_id"] in miss_now | miss_before | miss_accepted]
    say(f"\n=== {len(show)} cases that miss now or missed before: where each target came from ===")
    rc.print_targets(now, show)
    vr.save_json(check_file, {"commit": R.commit, "retrieval_commit": R.retr_commit, "settings": R.settings,
                              "store_items": n_store, "summary": rc.summarize(now), "gate": gate,
                              "results": now, "machine": "FASTER", "gpu": gpu_names()})
    say("\nsaved ->", check_file, f"| {time.time() - t0:.0f}s")
    if not gate["ok"]:
        if lost_accepted:
            say(f"\nSTOPPED: the new retrieval loses DEV cases that the last accepted retrieval found: "
                f"{lost_accepted}. The parser jobs will not start. Send this log.")
        else:
            say(f"\nSTOPPED: the new retrieval finds the target provisions for FEWER DEV cases than before "
                f"({gate['pass_before']} -> {gate['pass_now']}). The parser jobs will not start. Send this log.")
        return 1

    # --- Kq for every question (the notebook's CELL 6) ---
    kq = vr.load_json(R.kq_file, {})
    changed = [q for q in R.questions if q in kq and kq[q].get("question") != R.questions[q]]
    missing = [q for q in R.questions if q not in kq] + changed
    say(f"\n{R.kq_file.name}: {len(kq)} questions already retrieved, {len(missing)} to retrieve")
    for i, qid in enumerate(missing, 1):
        q = R.questions[qid]
        t1 = time.time()
        res = pipeline.retriever.retrieve_for_compile(q)
        find = res.debug.get("find") or {}
        kq[qid] = vr.plain({"question": q, "chunks": res.chunks,
                            "figures": [{k: f.get(k) for k in FIG_KEYS if k in f} for f in res.figures],
                            "closure": res.debug.get("closure", {}),
                            "find": {k: find.get(k) for k in ("sentences", "terms", "headings", "pool")},
                            "seconds": round(time.time() - t1, 1)})
        vr.save_json(R.kq_file, kq)
        say(f"  {i:2d}/{len(missing)} {qid:26s} Kq {len(res.chunks):3d} items, {len(res.figures)} figures, "
            f"{time.time() - t1:4.1f}s")
    for qid in R.dev_ids:
        t = pc.target_check(None, R.case[qid], kq[qid]["chunks"])
        say(f"  DEV {qid:26s} the provision the case was written from reaches the parser: {t['target_chunk_in_kq']}")
    sizes = {qid: len(build_parser_prompt(kq[qid]["question"], kq[qid]["chunks"], "", None, kq[qid]["figures"]))
             for qid in R.questions}
    longest = max(sizes, key=sizes.get)
    say(f"longest parser prompt: {sizes[longest]:,} characters (about {sizes[longest] // 4:,} tokens)")
    say("\nRETRIEVAL STAGE FINISHED")
    return 0


def page_evidence_code() -> str:
    """sha256 of what turns pages into evidence: mrag/vine/page_evidence.py,
    stage_page_evidence below, the parser's order of pieces, the figure payload,
    FIG_KEYS and the figures file (each sheet's page). Part of the pages run's
    file and folder names, so evidence made another way never meets these plans."""
    import inspect
    from mrag.retrieval import _figure_payload_from_graph
    from mrag.vine import page_evidence as pe
    from mrag.vine.parser import _sort_key
    h = hashlib.sha256(Path(pe.__file__).read_bytes())
    for f in (stage_page_evidence, _sort_key, _figure_payload_from_graph):
        h.update(inspect.getsource(f).encode())
    h.update(repr(FIG_KEYS).encode())
    figures = Path(CFG.figures_jsonl)
    h.update(hashlib.sha256(figures.read_bytes()).digest() if figures.is_file() else b"no figures file")
    return h.hexdigest()


def stage_page_evidence(R: Run, pipeline) -> int:
    """The pages run's evidence: for each question, every piece VINE's store holds
    on the pages in R.pages_file, and the figures on those pages. No search, no
    DEV gate: the pages were chosen by the other retriever."""
    from mrag.retrieval import _figure_payload_from_graph
    from mrag.vine import page_evidence as pe
    from mrag.vine.parser import _sort_key
    kg = pipeline.kg
    pages = pe.read_pages_file(R.pages_file, R.questions, R.pages)
    payloads = pe.scroll_payloads(pipeline.retriever.store.client, CFG.coll_chunks)
    # each sheet's page, for table rows, figure descriptions and the figures listed
    sheets = pe.sheet_pages(json.loads(l) for l in Path(CFG.figures_jsonl).read_text().splitlines() if l.strip())
    pieces, no_page = pe.by_page(payloads, sheets)
    figs = pe.figures_by_page(sheets)
    say(f"store: {len(payloads):,} pieces on {len(pieces):,} pages ({no_page} on no page), {pe.counts(payloads)} | "
        f"{len(sheets)} figures and tables on {len(figs)} pages | evidence code {R.settings['page_evidence_code_sha256'][:8]}")
    kq = {}
    for i, (qid, q) in enumerate(R.questions.items(), 1):
        chunks, figures = pe.evidence_for_pages(pages[qid], pieces, figs,
                                                lambda fid: _figure_payload_from_graph(kg, fid), _sort_key)
        n = pe.counts(chunks)
        kq[qid] = vr.plain({"question": q, "chunks": chunks, "figures": [{k: f.get(k) for k in FIG_KEYS if k in f}
                                                                          for f in figures],
                            "pages": pages[qid], "closure": {}, "find": {}, "seconds": 0.0,
                            "evidence_code": R.settings["page_evidence_code_sha256"]})
        say(f"  {i:2d}/{len(R.questions)} {qid:26s} pages {[p['page_pdf'] for p in pages[qid]]} | "
            f"{len(chunks):3d} pieces, {n['normative']:3d} Standards/Guidance/Options, {len(figures):2d} figures")
        if not chunks:
            say(f"STOPPED: no piece of the store is on the pages of {qid}; check the pages file")
            return 1
    vr.save_json(R.kq_file, kq)
    say(f"saved -> {R.kq_file}")
    sizes = {qid: len(build_parser_prompt(kq[qid]["question"], kq[qid]["chunks"], "", None, kq[qid]["figures"]))
             for qid in R.questions}
    longest = max(sizes, key=sizes.get)
    ordered = sorted(sizes.values())
    say(f"parser prompts: median {ordered[len(ordered) // 2]:,} characters, longest {sizes[longest]:,} ({longest}); "
        f"about {ordered[len(ordered) // 2] // 4:,} and {sizes[longest] // 4:,} tokens")
    say("\nRETRIEVAL STAGE FINISHED (pages run)")
    return 0


# --------------------------------------------------------------------------- #
# Stage 2: the plans, one vLLM server per GPU
# --------------------------------------------------------------------------- #
def job_running(job: str) -> bool:
    """Whether Slurm still has this job (waiting or running). If squeue cannot
    be asked, say no: never block a run on that."""
    try:
        out = subprocess.run(["squeue", "-h", "-j", str(job), "-o", "%T"], capture_output=True, text=True,
                             timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0 and bool(out.stdout.strip())


def stage_parse(R: Run) -> int:
    """One job at a time per run folder: two would overwrite each other's plans
    (12 Oct: a second job for the same repeat name was queued by mistake)."""
    lock = R.run_dir / ".parse_job"
    other = lock.read_text().strip() if lock.exists() else ""
    if other and other != R.job and job_running(other):
        say(f"STOPPED: job {other} is already making the plans in {R.run_dir}; two jobs in one folder would "
            f"overwrite each other's plans. Cancel one of them (scancel {R.job} or scancel {other}).")
        return 1
    lock.write_text(R.job)
    try:
        return _stage_parse(R)
    finally:
        try:
            if lock.read_text().strip() == R.job:
                lock.unlink()
        except OSError:
            pass


def _stage_parse(R: Run) -> int:
    from mrag.kg_vine import VineKG
    from mrag.vine import table_data, vllm_client as vc
    from mrag.vine.parser import exceptions_from_graph, make_semantic_parser
    from mrag.vine.compile import instantiate

    kq = vr.load_json(R.kq_file, {})
    no_kq = [q for q in R.questions if q not in kq or kq[q].get("question") != R.questions[q]]
    assert not no_kq, f"no Kq yet for {no_kq[:5]} -- " + (
        "a re-plan reads the shared Kq and never makes it: these are not in it, or their text in "
        "VINE_QUESTIONS differs from the text the Kq was made with" if R.replan
        else "the retrieval stage has not finished")
    if R.pages:
        other = [q for q in R.questions if kq[q].get("evidence_code") != R.settings["page_evidence_code_sha256"]]
        assert not other, f"the evidence of {other[:5]} was made by other code -- run the retrieval stage again"
    records = vr.load_json(R.plans_file, {})
    to_parse = [q for q in R.questions if vr.plan_needs_retry(records.get(q), R.questions[q])]
    say(f"plans: {len(R.questions) - len(to_parse)} already made (from {R.plans_file.name}), {len(to_parse)} to make")
    if not to_parse:
        say("PARSE STAGE FINISHED (nothing to do)")
        return 0

    # the GPUs Slurm gave this job; this process itself never uses them
    gpus = [g for g in os.environ.get("CUDA_VISIBLE_DEVICES", "").split(",") if g.strip()]
    assert gpus, "no GPUs in this job"
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    names = gpu_names()
    say(f"GPUs: {len(gpus)} -> {names}")
    n = min(len(gpus), len(to_parse))

    # the parser's checks read the graph and the tables (CPU only, no search models)
    kg = VineKG(CFG.vine_graph, figures_path=CFG.figures_jsonl, sign_codes_path=CFG.sign_codes_json,
                items_path=CFG.vine_items, tables_path=CFG.tables_jsonl,
                table_rows_in_closure=getattr(CFG, "closure_table_rows", 15))
    tables = {}
    for t in table_data.load(Path(CFG.tables_jsonl)):
        tables.setdefault(t.table_id, []).append(t)

    vllm_env = Path(os.environ["VLLM_ENV"])
    tmp = Path(os.environ.get("TMPDIR") or f"/tmp/vine_{R.job}")
    model_path = local_model_copy(parser_model_path(), tmp)
    port0 = first_port(R.job)
    log_dir = R.run_dir / "server_logs"

    servers = [None] * n
    errors = []
    server_kw = {**PARSER_SERVER, **(REPLAN_SERVER if R.replan else {})}
    prev = None
    if R.replan:
        # a resumed re-plan asks for exactly the window its first job got, so the output
        # limit (part of the reply cache's key) stays the same; if that no longer fits, stop
        prev = vr.load_json(R.run_dir / "parse_manifest.json", {}).get("max_model_len")
        if prev:
            server_kw.update(max_model_len=int(prev), min_model_len=int(prev))
            say(f"re-plan resumed: asking for the window of the first job, {int(prev):,} tokens")

    def start(i: int) -> None:
        own = tmp / f"server{i}"          # each server's compile caches on the node's own disk
        try:
            servers[i] = vc.launch(
                str(vllm_env / "bin" / "vllm"), str(model_path),
                log_path=str(log_dir / f"vllm_{R.job}_gpu{i}.log"), port=port0 + i,
                env=parser_server_env(gpus[i], own),
                say=lambda m, i=i: say(f"[gpu{i}] {m}"), **server_kw)
        except Exception as e:                                   # noqa: BLE001
            errors.append((i, e))

    say(f"starting {n} parser servers (usually 10-20 minutes; the limit is "
        f"{PARSER_SERVER['ready_timeout'] // 60} minutes) ...")
    starters = [threading.Thread(target=start, args=(i,)) for i in range(n)]
    for t in starters:
        t.start()
    for t in starters:
        t.join()
    live = [s for s in servers if s]
    if errors:
        for i, e in errors:
            say(f"[gpu{i}] the server did not start: {e}")
    if not live:
        say("STOPPED: no parser server started. Send this log.")
        if prev:
            say(f"(a resumed re-plan asks for the first job's window, {int(prev):,} tokens. If that no longer "
                f"fits, rename {R.run_dir / 'parse_manifest.json'} to parse_manifest_first.json and submit "
                "again: the next job finds its window itself, and the plans already made are kept.)")
        return 1
    max_len = min(s["max_model_len"] for s in live)
    # the re-plan: the same rule without the 49,152 cap (9 plans of 18 Nov ran out of room)
    max_tokens = max_len - 21504 if R.replan else min(49152, max_len - 21504)
    engine = ENGINE
    say(f"{len(live)} servers ready | max_model_len {max_len} | max_tokens {max_tokens}")

    asks = []
    for i, s in enumerate(servers):
        if not s:
            continue
        if not pin_loaded(log_dir / f"vllm_{R.job}_gpu{i}.log"):
            say(f"[gpu{i}] the tuning pin did not load (no 'Triton tuning pinned' in its log): not used")
            vc.stop_server(s)
            continue
        probe = vc.make_ask_vllm(s["base_url"], "parser", model_id=MODEL_ID, revision=REVISION, engine=engine,
                                 seed=SEED, max_tokens=2048, reasoning_effort="low")
        reply = probe('Reply with this JSON object and nothing else: {"ok": true}', [])
        say(f"[gpu{i}] probe reply: {reply[:60]!r} | {probe.last['finish_reason']}")
        if '"ok"' not in reply:
            say(f"[gpu{i}] answered, but not with the JSON asked for: not used")
            continue

        def make_ask(mt, url=s["base_url"]):
            return vc.make_ask_vllm(url, "parser", model_id=MODEL_ID, revision=REVISION, engine=engine,
                                    seed=SEED, max_tokens=mt, reasoning_effort=EFFORT,
                                    cache_dir=str(R.model_cache),
                                    **({"timeout": REPLAN_HTTP_TIMEOUT} if R.replan else {}))
        asks.append((i, vr.BudgetedAsk(make_ask, s["base_url"], "parser", max_len=max_len, max_tokens=max_tokens,
                                       template_kwargs={"enable_thinking": True, "reasoning_effort": EFFORT})))
    if not asks:
        for s in live:
            vc.stop_server(s)
        say("STOPPED: no server can be used (see the lines above). Send this log.")
        return 1

    vr.save_json(R.run_dir / "parse_manifest.json", {
        "commit": R.commit, "model": MODEL_ID, "revision": REVISION, "vllm": VLLM_VERSION,
        "server_command": live[0]["cmd"], "servers": len(asks), "gpu": names, "seed": SEED,
        "sampling": vc.QWEN_THINKING, "reasoning_effort": EFFORT, "max_tokens": max_tokens,
        "max_model_len": max_len, "max_attempts": 3, "fallback": False, "instructions": "changes_104 (12 Nov: every provision accounted for, one case per claim, claims about the case)",
        "instructions_sha256": R.instructions_sha, "kq_file": R.kq_file.name,
        "retrieval_settings": R.settings, "machine": "FASTER", "slurm_job": R.job,
        "one_request_at_a_time": True, "engine": engine, "model_path_used": str(model_path),
        "replan": ({"name": R.replan, "questions": list(R.answer_set), "server": REPLAN_SERVER,
                    "server_asked": {k: server_kw[k] for k in ("max_model_len", "min_model_len")},
                    "http_timeout_s": REPLAN_HTTP_TIMEOUT,
                    "max_tokens": "max_model_len - 21504, no 49152 cap (cut for a longer prompt by BudgetedAsk)"}
                   if R.replan else None),
        "pin_tuning": {"file": "hprc/pin_tuning/sitecustomize.py", "sha256_8": PIN_SHA,
                       "rule": "each self-tuning kernel keeps its first working option, not the fastest"}})

    order = [q for q in R.dev_ids if q in to_parse] + [q for q in to_parse if q not in R.dev_ids]
    work: "queue.Queue[str]" = queue.Queue()
    for q in order:
        work.put(q)
    lock = threading.Lock()
    done = [0]

    def worker(i: int, ask) -> None:
        # each worker reads the named exceptions through its own view of the graph
        parse = make_semantic_parser(ask, max_attempts=3, fall_back_to_baseline=False,
                                     check_ref=kg.is_known_citation, tables=tables,
                                     exceptions_of=exceptions_from_graph(kg))
        while True:
            try:
                qid = work.get_nowait()
            except queue.Empty:
                return
            v = kq[qid]
            t0 = time.time()
            try:
                spec, rep = parse(v["question"], v["chunks"], "", v["figures"])
                net = instantiate(spec)[0] if spec is not None else None
                rec = pc.make_record(qid, v["question"], v, spec, rep, net, time.time() - t0,
                                     case=R.case.get(qid))
            except Exception as e:                               # noqa: BLE001
                rec = vr.failed_plan_record(qid, v["question"], f"the parse stopped: {e!r}", kq=v)
            rec["gpu_slot"] = i
            with lock:
                records[qid] = rec
                vr.save_json(R.plans_file, records)
                done[0] += 1
                s = rec["stats"]
                say(f"  {done[0]:2d}/{len(order)} [gpu{i}] {qid:26s} {rec['outcome']:19s} attempts {rec['attempts']} "
                    f"checks {s.get('obligations', 0):2d} merges {s.get('merges', 0)} | {rec['seconds']:5.0f}s "
                    f"| finish {[c.get('finish_reason') for c in rec['calls']]} "
                    f"| prompt tokens {[c.get('prompt_tokens') for c in rec['calls']]}")

    t_all = time.time()
    workers = [threading.Thread(target=worker, args=(i, a)) for i, a in asks]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    for s in live:
        vc.stop_server(s)
    say(f"all plans in {(time.time() - t_all) / 60:.0f} minutes")

    dev_plans = [records[q] for q in R.dev_ids if q in records]
    if dev_plans:
        say("\n=== DEV plans ===")
        pc.print_summary(pc.summarize(dev_plans))
    others = [records[q] for q in R.questions if q not in R.dev_ids and q in records]
    if R.pages:
        n_checks = sum(len((r.get("spec") or {}).get("obligations") or []) for r in others)
        say(f"{R.set_name} plans: {n_checks} checks in all (changes_104 with VINE's own evidence: 739 for the 40); "
            f"at about $0.026 a check the checkers would cost about ${n_checks * 0.026:.0f}")
    if R.answer_set:
        say(f"{R.set_name} plans: " + ", ".join(f"{k} {sum(1 for r in others if r['outcome'] == k)}"
                                              for k in ("valid first time", "valid after repair", "valid, open problems",
                                                        "failed")))
    for r in dev_plans:
        say()
        pc.print_plan(r)
    broken = [q for q in R.questions if vr.plan_needs_retry(records.get(q), R.questions[q])]
    if broken:
        say(f"\nSTOPPED: {len(broken)} plans broke (the model call or the run, not the plan): {broken}. "
            "Submit the parse stage again; it makes only those.")
        return 1
    say("\nPARSE STAGE FINISHED")
    if R.repeat:
        say(f"compare with the first run: $SCRATCH/vine/envs/retrieval/bin/python hprc/compare_plans.py {R.repeat}")
    return 0


# --------------------------------------------------------------------------- #
# Stage 3: the checkers execute every plan; the answers
# --------------------------------------------------------------------------- #
def stage_execute(R: Run) -> int:
    from mrag.vine import anthropic_client as ac
    from mrag.vine import table_data
    from mrag.vine.lookup import ManualView, Lookups, TOOL_SPECS, tools_digest
    from mrag.vine.compile import NetworkSpec, instantiate
    from mrag.vine.run import build_verifiers
    from mrag.vine.execute import execute
    from mrag.vine.answer import answer as write_answer
    from mrag.vine.model_verifiers import READING_RULES, LOOKUP_RULES, MAX_REASKS, _contract

    # the network / one-by-one test: "" is the execute stage as before
    mode = os.environ.get("VINE_EXEC_MODE", "").strip()
    assert mode in ("", "network", "sequential", "rerun"), \
        f"VINE_EXEC_MODE={mode!r}: use network, sequential or rerun, or leave it empty"
    assert not (mode and R.pages), "the network / one-by-one test runs on VINE's own evidence, not a pages run"
    assert not (mode and R.replan), "a re-plan's plans run with the plain execute stage (no VINE_EXEC_MODE)"
    assert not (mode and R.exp2), "an Experiment 2 cell runs with the plain execute stage (no VINE_EXEC_MODE)"
    tag = f"_{mode}" if mode else ""

    records = vr.load_json(R.plans_file, {})
    no_plan = [q for q in R.questions if q not in records]
    assert not no_plan, f"no plan yet for {no_plan[:5]} -- the parse stage has not finished"
    fingerprint = ""
    if mode or R.replan or R.exp2:
        # the same plans in both modes: the fingerprint of every question's plan
        specs = json.dumps({q: records[q].get("spec") for q in sorted(R.questions)}, sort_keys=True)
        fingerprint = hashlib.sha256(specs.encode()).hexdigest()[:12]
        say(f"{'MODE ' + mode if mode else ('RE-PLAN ' + R.replan if R.replan else 'EXP2 ' + R.exp2)}: plans fingerprint {fingerprint} "
            f"({len(R.questions)} questions)")
    if R.pages or R.replan or R.exp2:
        # the pages run shows the parser far more provisions; stop before the API if the
        # plans grew past what was agreed (VINE_MAX_CHECKS, default 2000: about $52)
        n_checks = sum(len((records[q].get("spec") or {}).get("obligations") or []) for q in R.questions)
        # (the re-plan: 9 big questions, so a lower limit: 600 checks, about $16)
        # (an Experiment 2 cell: no default; the agreed limit is given for each cell)
        cap = os.environ.get("VINE_MAX_CHECKS", "").strip() or ("2000" if R.pages else "600" if R.replan else "")
        assert cap.isdigit(), f"VINE_MAX_CHECKS={cap!r}: give a whole number of checks"
        cap = int(cap)
        # $0.026 a check was measured with Sonnet; scaled by the checker's input price (a rough guide only)
        per = 0.026 * ac.PRICES_PER_MTOK[R.checker_model][0] / ac.PRICES_PER_MTOK[CHECKER_MODEL][0]
        say(f"plans: {n_checks} checks in all; limit {cap} (about ${cap * per:.0f})")
        if n_checks > cap:
            say(f"STOPPED before any checker call: {n_checks} checks would cost about ${n_checks * per:.0f}. "
                f"To go ahead, submit the execute stage again with VINE_MAX_CHECKS={n_checks} set.")
            return 1
    # global context (Experiment 2): every question's Kq is checked before any API call
    kq_all = vr.load_json(R.kq_file, {}) if R.context == "global" else {}
    if R.context == "global":
        no_kq = [q for q in R.questions if q not in kq_all or kq_all[q].get("question") != R.questions[q]]
        assert not no_kq, f"global context needs Kq for every question; none for {no_kq[:5]} in {R.kq_file.name}"
    assert os.environ.get("ANTHROPIC_API_KEY"), "no Anthropic key (see hprc/README.md)"

    say("GPU:", gpu_names())
    pipeline = load_retrieval()
    retriever, kg = pipeline.retriever, pipeline.kg
    table_list = list(table_data.load(Path(CFG.tables_jsonl)))

    # a test mode starts with its own empty cache: no reply from any other run is reused
    cache_dir = R.runs / (f"checker_cache{tag}_{R.commit}" if mode else "checker_cache")
    if R.exp2 and R.exp2_cache_from:              # V1f: V1's replies, so only the writer is new
        cache_dir = R.runs.parent / f"exp2_{R.exp2_cache_from}" / "checker_cache"
        say(f"EXP2 {R.exp2}: reads and adds to the reply cache of cell {R.exp2_cache_from} ({cache_dir})")
    if mode:
        say(f"MODE {mode}: reply cache {cache_dir.name} "
            f"({sum(1 for _ in cache_dir.rglob('*') if _.is_file()) if cache_dir.is_dir() else 0} files in it now)")
    # V1f reads V1's checker replies only: a reply that is not there is never asked for (it costs
    # nothing); the check is left open and the cell stops at the end (checker_cache_misses)
    ask0 = ac.make_ask_anthropic(R.checker_model, effort=CHECKER_EFFORT, max_tokens=CHECKER_MAX_TOKENS,
                                 cache_dir=str(cache_dir),
                                 **({"cache_only": True} if R.exp2 and R.exp2_cache_from else {}))
    # the answer writer (Eq 6): the checker model unless an Experiment 2 cell names another. In a cell
    # the writer always has its own client (the same reply cache), so the checker's calls are counted
    # apart from the writer's even when both are the same model.
    ask_w = ask0 if (R.writer_model == R.checker_model and not R.exp2) else ac.make_ask_anthropic(
        R.writer_model, effort=CHECKER_EFFORT, max_tokens=CHECKER_MAX_TOKENS, cache_dir=str(cache_dir))
    if ask_w is not ask0:
        reply = ask_w('Reply with this JSON object and nothing else: {"ok": true}', [])
        say("writer probe:", repr(reply[:80]), "|", ask_w.last["finish_reason"], "|", ask_w.last["model"])
        assert '"ok"' in reply, "the writer model answered, but not with the JSON asked for"
    reply = ask0('Reply with this JSON object and nothing else: {"ok": true}', [])
    say("text probe  :", repr(reply[:80]), "|", ask0.last["finish_reason"], "|", ask0.last["model"])
    assert '"ok"' in reply, "the API answered, but not with the JSON asked for"
    fig = kg.figure("Figure 2B-1")
    assert fig, "the graph has no Figure 2B-1"
    img = kg.g.nodes[fig].get("image_path") or (kg.g.nodes[fig].get("image_paths") or [""])[0]
    assert os.path.exists(img), f"the figure image is not on disk: {img}"
    say("figure file :", img)
    reply = ask0('Reply with one JSON object and nothing else: {"shape": "<the shape of the first '
                 'sign shown, in one or two words>"}', [img])
    say("image probe :", repr(reply[:120]), "|", ask0.last["finish_reason"])
    view = ManualView.from_retriever(retriever)
    assert view is not None, "the labels and lookups need the VINE graph"
    probe = Lookups(view, max_lookups=2)
    reply, tr = ask0.converse(
        'Use the open_section tool to open Section 1C.01, then reply with one JSON object and nothing '
        'else: {"title": "<the section title>"}', [], probe.specs(), probe.run, max_lookups=2)
    say("lookup probe:", repr(reply[:120]), "| lookups", [e["tool"] for e in probe.log], "| turns", tr["turns"])
    assert probe.log and '"title"' in reply, "the tool-use conversation did not work"

    plans = {}
    for qid in R.questions:
        d = records[qid].get("spec")
        spec = NetworkSpec.from_dict(d) if d else None
        net, problems = instantiate(spec) if spec is not None else (None, ["no plan"])
        plans[qid] = {"spec": spec, "net": net, "problems": problems}
    say(f"{sum(1 for p in plans.values() if p['net'] is not None and not p['problems'])} of {len(plans)} plans can be executed")

    model_options = {"use_pointers": True, "max_pointed_chunks": 8, "max_images": MAX_IMAGES,
                     "labels": True, "use_lookups": True, "max_lookups": 12,
                     "named_exceptions": True, "max_named_exceptions": 6}

    def global_context(qid: str) -> Dict[str, Any]:
        """Experiment 2, global context: the question and ALL of Kq (its pieces and figures, the
        evidence direct RAG is given), the same block for every check of the question."""
        from mrag.vine.model_verifiers import _evidence_block
        k = kq_all[qid]
        text, ids = _evidence_block(k.get("chunks") or [], k.get("figures") or [], view)
        images: List[str] = []
        labels: List[str] = []
        no_picture: List[str] = []
        for f in k.get("figures") or []:                 # Kq's order; at most MAX_IMAGES pictures in all
            paths = [p for p in (f.get("image_paths") or [f.get("image_path")]) if p and os.path.exists(str(p))]
            shown = paths[:max(0, MAX_IMAGES - len(images))]
            for n, path in enumerate(shown, 1):
                images.append(str(path))
                labels.append(f"picture {len(images)}: {f.get('figure_id')}"
                              + (f", sheet {n} of {len(paths)}" if len(paths) > 1 else ""))
            if len(shown) < len(paths) or not paths:
                no_picture.append(f"{f.get('figure_id')}" + (f" (sheets {len(shown) + 1}-{len(paths)})" if shown else ""))
        head = ("THE QUESTION THIS CHECK IS PART OF (for context: you check only the ONE claim given "
                f"further below)\n{R.questions[qid]}\n\n"
                "ALL THE EVIDENCE RETRIEVED FOR THIS QUESTION (any of it may be cited by its id)\n"
                + (("Pictures above, in order: " + "; ".join(labels) + ".\n") if labels else "")
                + (("No picture is shown of: " + "; ".join(no_picture) + " (their captions only).\n")
                   if no_picture else ""))
        return {"text": head + text, "images": images, "ids": ids,
                "chunks": list(k.get("chunks") or []), "figures": list(k.get("figures") or [])}
    exec_file = R.run_dir / f"exec_{R.commit}{tag}.json"
    manifest = {"commit": R.commit, "plans_file": str(R.plans_file), "instructions_sha256": R.instructions_sha,
                "checker_model": R.checker_model, "checker_effort": CHECKER_EFFORT,
                "checker_max_tokens": CHECKER_MAX_TOKENS, "checker_temperature": "not settable (model default)",
                "model_options": model_options, "hand_over": True, "kq_file": R.kq_file.name,
                "checker_tools": tools_digest(TOOL_SPECS),
                "checker_rules_sha256": hashlib.sha256((READING_RULES + LOOKUP_RULES).encode()).hexdigest(),
                # the reply form too (12 Nov 2026: the "case" field, the re-ask of an unreadable reply)
                "checker_contract_sha256": hashlib.sha256(_contract(True).encode()).hexdigest(),
                "unreadable_reply_reasks": MAX_REASKS,
                # Eq 6 (S3.4): the checker model writes the answer from the
                # certificates, after the decision is fixed; the composed text
                # is kept in answer.provenance.template_text
                "answer_writer": R.writer_model,
                "checker_context": R.context, "writer_sees_reasons_of": R.writer_reasons,
                "evidence": R.settings if R.pages else "Kq (VINE's own retrieval)",
                "machine": "FASTER", "slurm_job": R.job}
    if mode:
        manifest.update({"exec_mode": mode, "checker_cache": cache_dir.name, "plans_fingerprint": fingerprint})
    if R.replan:
        manifest.update({"replan": R.replan, "checker_cache": cache_dir.name, "plans_fingerprint": fingerprint})
    if R.exp2:
        manifest.update({"exp2_cell": R.exp2, "exp2_plans": Path(R.exp2_plans).name,
                         "exp2_cache_from": R.exp2_cache_from or None, "exp2_plans_kind": R.exp2_kind,
                         "exp2_questions_sha256": R.exp2_questions_sha, "exp2_failed_plans": R.exp2_failed_plans,
                         "exp2_planners": R.exp2_planners,
                         # replies copied into this cell's cache before it started (hprc/exp2_seed_cache.py)
                         "exp2_cache_seed": vr.load_json(R.runs / "checker_cache_seed.json", None),
                         "exp2_plans_sha256": R.exp2_plans_sha, "checker_cache": cache_dir.name,
                         "plans_fingerprint": fingerprint})
    vr.save_json(R.run_dir / f"exec_manifest_{R.commit}{tag}.json", manifest)

    def run_case(qid: str) -> dict:
        q = R.questions[qid]
        plan = plans[qid]
        n0, nw = len(ask0.calls), len(ask_w.calls)
        t0 = time.time()
        if plan["net"] is None or plan["problems"]:
            rec = ec.make_exec_record(qid, q, plan["spec"], plan["net"], None, None, [], 0.0, None)
            if mode:
                rec["exec_mode"] = mode
            return rec
        opts = ({**model_options, "global_context": global_context(qid)} if R.context == "global"
                else model_options)
        verifiers = build_verifiers(tables=table_list, kg=kg, retriever=retriever, ask=ask0,
                                    query=q, hand_over=True, model_options=opts)
        # rerun: exactly as the plain stage runs a plan (no mode); only the cache and files differ
        trace = execute(plan["net"], verifiers, mode=None if mode in ("", "rerun") else mode)
        t1 = time.time()
        # Eq 6: a = f_LM(q, C*, Pi_q). The decision, citations and confidence
        # come from the certificates; the model only writes the prose, and if
        # it fails the composed text stands.
        answer = write_answer(q, plan["net"], trace, verbalize=ask_w,
                              **({"all_reasons": True} if R.writer_reasons == "all" else {}))
        t2 = time.time()
        writer_calls = ask_w.calls[nw:] if ask_w is not ask0 else []
        rec = ec.make_exec_record(qid, q, plan["spec"], plan["net"], trace, answer,
                                  ask0.calls[n0:] + writer_calls, time.time() - t0, None)
        rec["cost_usd"] = (ac.cost_usd(ask0.calls[n0:], R.checker_model)
                           + (ac.cost_usd(writer_calls, R.writer_model) if writer_calls else 0.0))
        if R.exp2:
            # what the answer cost to make, replies read back from a reply cache included (comparable
            # across cells, and across a restart), and how many checker replies were new
            rec["cost_usd_all_calls"] = (ac.cost_usd(ask0.calls[n0:], R.checker_model, only_new=False)
                                         + (ac.cost_usd(writer_calls, R.writer_model, only_new=False)
                                            if writer_calls else 0.0))
            rec["new_checker_calls"] = sum(1 for c in ask0.calls[n0:] if not c.get("cached"))
            # checks left open because their reply was not in the reply cache read (V1f only)
            rec["checker_cache_misses"] = sum(
                1 for c in trace.store.all() if "NotInCache" in json.dumps(c.provenance or {}, default=str))
        if mode:
            rec.update({"exec_mode": mode, "op_seconds": dict(trace.op_seconds),
                        "ops_seconds_sum": trace.total_op_seconds(),
                        "critical_path_seconds": trace.critical_path_seconds(),
                        "answer_seconds": round(t2 - t1, 3),
                        "calls_from_cache": sum(1 for c in ask0.calls[n0:] if c.get("cached"))})
        return rec

    if R.exp2:
        before = vr.load_json(exec_file, {}).get("manifest") or {}
        keys = ("checker_model", "answer_writer", "checker_context", "writer_sees_reasons_of",
                "exp2_plans_sha256", "exp2_questions_sha256", "exp2_cache_from", "exp2_cache_seed")
        changed = [k for k in keys if before and before.get(k) != manifest.get(k)]
        assert not changed, (f"{exec_file.name} was made with other settings ({', '.join(changed)}): "
                             f"its answers cannot be mixed with these -- use a new cell folder")
    done = {r["case_id"]: r for r in vr.load_json(exec_file, {}).get("records", [])
            if r["case_id"] in R.questions and r.get("question") == R.questions[r["case_id"]]
            and vr.same_json(r.get("spec"), records[r["case_id"]].get("spec")) and not r.get("error")}
    todo = ([q for q in R.dev_ids if q not in done]
            + [q for q in R.questions if q not in R.dev_ids and q not in done])
    say(f"{len(done)} already executed (from {exec_file.name}), {len(todo)} to execute")
    for i, qid in enumerate(todo, 1):
        try:
            r = run_case(qid)
        except Exception as e:                                   # noqa: BLE001
            r = {"case_id": qid, "question": R.questions[qid], "spec": records[qid].get("spec"),
                 "certificates": [], "waves": [], "terminal": None, "answer": None, "calls": [],
                 "seconds": 0.0, "error": repr(e), **({"exec_mode": mode} if mode else {})}
        done[qid] = r
        vr.save_json(exec_file, {"manifest": manifest, "records": [done[q] for q in R.questions if q in done]})
        who = "DEV" if qid in R.case else R.set_name
        say(f"  {i:2d}/{len(todo)} {who:6s} {qid:26s} decision {str(r.get('terminal')):8s} "
            f"checks {sum(1 for x in r['certificates'] if x['kind'] == 'check'):2d} "
            f"lookups {sum(len(x.get('lookups') or []) for x in r['certificates']):3d} "
            f"| {r['seconds']:5.0f}s | ${r.get('cost_usd', 0):.3f}"
            + (f" | steps {len(r.get('waves') or [])} sum {r['ops_seconds_sum']:.0f}s "
               f"path {r['critical_path_seconds']:.0f}s" if "critical_path_seconds" in r else "")
            + (f" | ERROR {r['error']}" if r.get("error") else ""))

    dev_exec = [done[q] for q in R.dev_ids]
    if dev_exec:
        say("\n=== DEV ===")
        ec.print_exec_summary(ec.summarize_execution([r for r in dev_exec if not r.get("error")]))
    say(f"cost of new checker calls in this job: ${ac.cost_usd(ask0.calls, R.checker_model):.3f}"
        + (f" | writer: ${ac.cost_usd(ask_w.calls, R.writer_model):.3f}" if ask_w is not ask0 else "") + "\n")
    for r in dev_exec:
        if r.get("error"):
            say("=" * 110)
            say(r["case_id"], "ERROR:", r["error"])
            continue
        ec.print_execution(r)
        say(f"cost: ${r.get('cost_usd', 0):.4f}\n")

    # the answers to the other questions, for scoring outside the pipeline (the notebook's CELL 14)
    other = [done[q] for q in R.questions if q not in R.dev_ids]
    say(f"=== {R.set_name} questions: {len(other)} ===")
    vr.print_answers(other)
    stamp = time.strftime("%Y%m%d_%H%M")
    answers_file = R.run_dir / f"answers_{R.set_name}{tag}_{stamp}.txt"
    answers_file.write_text("\n".join(vr.answer_line(r) for r in other) + "\n")
    result_file = R.run_dir / f"vine_run{tag}_{stamp}.json"
    check_file = Path(CFG.base_dir) / "retrieval_dev_results_faster" / f"retrieval_check_r{R.retr_commit}_s{R.store_tag}.json"
    vr.save_json(result_file, {
        "commit": R.commit, "retrieval_commit": R.retr_commit, "store": R.store_tag,
        "retrieval_settings": R.settings,
        "retrieval_check": ({"file": check_file.name, "gate": vr.load_json(check_file, {}).get("gate")}
                            if not R.pages else "none: the pages were chosen by the other retriever"),
        "parse_manifest": vr.load_json(R.run_dir / "parse_manifest.json", {}), "exec_manifest": manifest,
        **({"exec_mode": mode} if mode else {}),
        "plans": {q: records[q] for q in R.questions}, "executions": {q: done[q] for q in R.questions}})
    say("\nsaved ->", answers_file)
    say("saved ->", result_file)
    if R.exp2 and R.exp2_cache_from:
        # every answer of the cell, those of earlier jobs too: running the job again must not pass the stop
        missed = {q: done[q].get("checker_cache_misses") for q in R.questions
                  if q in done and done[q].get("checker_cache_misses")}
        if missed:
            say(f"\nSTOPPED: {sum(missed.values())} checker replies were not in cell {R.exp2_cache_from}'s cache "
                f"({sorted(missed)[:5]}): those checks were left open (nothing was paid for them), so this cell "
                f"is not V1's checks with another writer. Do not use it; tell Claude.")
            return 1
        fresh = {q: done[q].get("new_checker_calls") for q in R.questions
                 if q in done and done[q].get("new_checker_calls")}
        if fresh:
            say(f"\nSTOPPED: {sum(fresh.values())} checker replies were not in cell {R.exp2_cache_from}'s cache "
                f"({sorted(fresh)[:5]}): those checks were made again, so this cell is not V1's checks with "
                f"another writer. Do not use it; tell Claude.")
            return 1
    errors = [q for q in R.questions if done[q].get("error")]
    if errors:
        say(f"\n{len(errors)} questions stopped with an error: {errors}. Submit the execute stage again; "
            "it runs only those.")
        return 1
    say("\nEXECUTE STAGE FINISHED")
    return 0


# --------------------------------------------------------------------------- #
# The probe: why the parser's reply changes from one server start to the next
# --------------------------------------------------------------------------- #
def stage_probe(R: Run) -> int:
    from mrag.vine import vllm_client as vc
    import repeat_probe as rp
    gpus = [g for g in os.environ.get("CUDA_VISIBLE_DEVICES", "").split(",") if g.strip()]
    os.environ["CUDA_VISIBLE_DEVICES"] = ""            # this process itself never uses them
    say(f"GPUs: {len(gpus)} -> {gpu_names()}")
    say(f"probe '{R.probe}': the prompts of {', '.join(rp.PROBE_CASES)} from the first run in "
        f"{R.runs / R.unpinned_run_name}")
    report = rp.run_probe(
        R.probe, R.runs, R.unpinned_run_name, gpus, launch=vc.launch, stop=vc.stop_server,
        make_ask=vc.make_ask_vllm, server_env=parser_server_env, server_kwargs=PARSER_SERVER,
        vllm_bin=str(Path(os.environ["VLLM_ENV"]) / "bin" / "vllm"),
        model_path=str(local_model_copy(parser_model_path(), Path(os.environ.get("TMPDIR") or f"/tmp/vine_{R.job}"))),
        tmp=Path(os.environ.get("TMPDIR") or f"/tmp/vine_{R.job}"), port0=first_port(R.job),
        ask_kwargs={"model_id": MODEL_ID, "revision": REVISION, "engine": ENGINE,
                    "seed": SEED, "max_tokens": rp.PROBE_TOKENS, "reasoning_effort": EFFORT},
        say=say)
    if not report["comparisons"][0]["of"]:
        say("\nSTOPPED: server A1 gave no replies, so nothing could be compared. Send this log.")
        return 1
    say("\nPROBE FINISHED")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("stage", choices=("retrieval", "parse", "execute", "probe"))
    args = ap.parse_args()
    say(f"=== VINE on FASTER: {args.stage} | {time.strftime('%Y-%m-%d %H:%M:%S')} | job {os.environ.get('SLURM_JOB_ID', '-')} "
        f"| node {os.uname().nodename} ===")
    R = Run()
    if R.repeat and args.stage != "parse":
        say(f"STOPPED: a repeat run (VINE_REPEAT={R.repeat}) makes plans only -- the parse stage, not {args.stage}")
        return 2
    if bool(R.probe) != (args.stage == "probe"):
        say("STOPPED: the probe stage runs with VINE_PROBE set, and only then -- "
            "submit it with: bash hprc/run.sh ACCOUNT 4 probe NAME")
        return 2
    if R.exp2 and args.stage != "execute":
        say(f"STOPPED: an Experiment 2 cell (VINE_EXP2={R.exp2}) runs the execute stage only, on the plans of "
            f"VINE_EXP2_PLANS, not {args.stage}")
        return 2
    if R.replan and args.stage not in ("parse", "execute"):
        say(f"STOPPED: a re-plan (VINE_REPLAN={R.replan}) runs the parse and execute stages only, not "
            f"{args.stage} (it reads the shared Kq and must never write it)")
        return 2
    if os.environ.get("VINE_EXEC_MODE", "").strip() and args.stage != "execute":
        say(f"STOPPED: VINE_EXEC_MODE is for the execute stage only, not {args.stage}")
        return 2
    return {"retrieval": stage_retrieval, "parse": stage_parse, "execute": stage_execute,
            "probe": stage_probe}[args.stage](R)


if __name__ == "__main__":
    sys.exit(main())
