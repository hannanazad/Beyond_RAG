"""Experiment 2 (Dec 2026): the variants of compare40/run_vine_rag.py, on a made-up world.

GEMS-RAG's own prompt code runs; only its model call is replaced (it records the prompt and
returns a fixed answer), so nothing is sent anywhere.

  1. the default (rag) gives exactly the prompt the runner gave before changes_128
  2. checklist: the same prompt with the check list inserted before the allowed citations
  3. plan_only: the question and the check list, no evidence and no pictures
  4. closed_book: the question alone
  5. cot: GEMS-RAG's own step-by-step style, same evidence
  6. wrong option combinations are refused; the records name the variant and the list

    python3 -I tests/test_exp2_rag.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RUNNER = REPO / "compare40" / "run_vine_rag.py"
BEFORE = "a29a2f7"                      # the runner before changes_128 (branch exp1_presentations)
ok = 0


def check(c, what):
    global ok
    if not c:
        raise SystemExit(f"FAILED: {what}")
    ok += 1
    print(f"  ok  {what}")


DRIVER = r'''
import sys, json, runpy, os
sys.dont_write_bytecode = True
runner, log = sys.argv[1], sys.argv[2]
sys.argv = [runner] + sys.argv[3:]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(runner)), "gems_rag"))
import mrag.vlm as V
def load(self):
    return self
def answer(self, question, chunks, figs, pages, max_new_tokens=None):
    prompt, imgs = self._build_prompt_and_images(question, chunks, figs, pages)
    with open(log, "a") as f:
        f.write(json.dumps({"prompt": prompt, "images": imgs}) + "\n")
    return "Direct Answer: a stand-in answer."
V.VLM.load, V.VLM.answer = load, answer
try:
    runpy.run_path(runner, run_name="__main__")
except SystemExit as e:
    sys.exit(e.code)
'''


def main() -> int:
    from PIL import Image
    tmp = Path(tempfile.mkdtemp(prefix="exp2rag_"))
    scratch = tmp / "scratch"
    data = scratch / "Beyond_RAG"
    (data / "mmrag_cache_v3").mkdir(parents=True)
    (data / "gems_rag").mkdir()
    pic = tmp / "figure_2B-1.png"
    Image.new("RGB", (20, 30), (200, 0, 0)).save(pic)
    (data / "mmrag_cache_v3" / "figures.jsonl").write_text(json.dumps(
        {"image_path": str(pic), "figure_id": "Figure 2B-1", "caption": "Figure 2B-1. Stop sign",
         "page_printed": "77"}) + "\n")
    questions = {"VQ901": "Can a 24-inch STOP sign be used on this road?",
                 "VQ902": "Does the yield line meet the placement recommendation?"}
    chunk = {"chunk_id": "MUTCD11e_2B03_Standard_01", "section_id": "2B.03", "section_title": "Size of Signs",
             "content_type": "Standard", "ordinal": "1", "page_printed": "70", "text": "Signs shall be sized..."}
    kq = {q: {"question": t, "chunks": [chunk, {**chunk, "chunk_id": "MUTCD11e_2B03_Guidance_02",
                                                  "content_type": "Guidance", "ordinal": "2",
                                                  "text": "Larger signs should be used..."}],
              "figures": [{"figure_id": "Figure 2B-1", "caption": "Stop sign", "image_paths": [str(pic)]}]}
          for q, t in questions.items()}
    lists = {"VQ901": "O1 [STANDARD; applicability] The Section 2B.03 Standard on sign sizes applies to this sign.",
             "VQ902": "O1 [GUIDANCE; numerical] The yield line meets the Section 3B.19 placement recommendation."}
    for name, obj in (("kq.json", kq), ("questions.json", questions), ("lists.json", lists)):
        (tmp / name).write_text(json.dumps(obj))
    old = tmp / "old_runner" / "compare40" / "run_vine_rag.py"
    old.parent.mkdir(parents=True)
    old.write_text(subprocess.run(["git", "-C", str(REPO), "show", f"{BEFORE}:compare40/run_vine_rag.py"],
                                  capture_output=True, text=True, check=True).stdout)
    os.symlink(REPO / "gems_rag", old.parent.parent / "gems_rag")
    env = {**os.environ, "SCRATCH": str(scratch)}

    def run(runner, tag, *extra):
        log = tmp / f"prompts_{tag}.jsonl"
        log.unlink(missing_ok=True)
        p = subprocess.run([sys.executable, "-I", "-c", DRIVER, str(runner), str(log),
                            "--kq", str(tmp / "kq.json"), "--questions", str(tmp / "questions.json"),
                            "--models", "claude-sonnet-5-5", "--out", str(tmp / "out"), "--tag", tag, *extra],
                           capture_output=True, text=True, env=env)
        prompts = [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []
        out = tmp / "out" / f"answers_{tag}.jsonl"
        recs = [json.loads(x) for x in out.read_text().splitlines()] if out.exists() else []
        return p.returncode, p.stdout + p.stderr, prompts, recs

    print("1. the default is unchanged")
    rc0, out0, p_old, _ = run(old, "before")
    check(rc0 == 0 and len(p_old) == 2, f"the runner before changes_128 runs in the made-up world ({out0[-300:]})")
    rc, out, p_rag, r_rag = run(RUNNER, "rag")
    check(rc == 0 and [x["prompt"] for x in p_rag] == [x["prompt"] for x in p_old]
          and [x["images"] for x in p_rag] == [x["images"] for x in p_old],
          "rag (the default): the same prompts and pictures as before")
    check(all("variant" not in r for r in r_rag), "rag records are as before (no variant field)")

    print("2. checklist (V8)")
    rc, out, p_ck, r_ck = run(RUNNER, "x_checklist", "--variant", "checklist", "--checklists", str(tmp / "lists.json"))
    head = ("Plan for this question (the facts, the checks to make with their rule levels and manual pointers, "
            "which checks depend on which, and which checks answer each part of the question; it states no results):\n")
    for x, base, q in zip(p_ck, p_rag, questions):
        ins = head + lists[q] + "\n\n"
        check(rc == 0 and ins in x["prompt"] and x["prompt"].replace(ins, "", 1) == base["prompt"]
              and x["prompt"].index(ins) < x["prompt"].rindex("Allowed citations (use ONLY")
              and x["prompt"].rindex("Text evidence:") < x["prompt"].index(ins),
              f"{q}: the rag prompt with only the check list added, after the evidence, before the citations")
    check(x["images"] == base["images"], "checklist: the same pictures as rag")
    check(all(r.get("variant") == "checklist" and r.get("checklist_sha256") == hashlib.sha256(lists[r["question_id"]].encode()).hexdigest()
              and r.get("checklists_sha256") == hashlib.sha256((tmp / "lists.json").read_bytes()).hexdigest() for r in r_ck),
          "checklist records name the variant, the list and the list file")

    print("3. plan_only and 4. closed_book")
    rc, out, p_po, r_po = run(RUNNER, "x_plan_only", "--variant", "plan_only", "--checklists", str(tmp / "lists.json"))
    check(rc == 0 and all(lists[q] in x["prompt"] and "Signs shall be sized" not in x["prompt"] and not x["images"]
                          and "Figure 2B-1" not in x["prompt"].split("Question:")[-1]
                          for x, q in zip(p_po, questions)),
          "plan_only: the question and its plan text; no pieces, no figures, no pictures")
    rc, out, p_cb, r_cb = run(RUNNER, "x_closed_book", "--variant", "closed_book")
    check(rc == 0 and all("Plan for this question" not in x["prompt"] and "Signs shall be sized" not in x["prompt"]
                          and not x["images"] for x in p_cb), "closed_book: the question alone (no plan, no evidence)")
    check(all("Plan for this question" in x["prompt"] for x in p_po), "plan_only: the plan's header is in its prompts")
    note_cb = "Note for this question: no manual text and no pictures are given. Answer from what you know of the MUTCD 11th Edition; do not stop"
    note_po = "Note for this question: no manual text and no pictures are given. Answer from what you know of the MUTCD 11th Edition and the plan below; do not stop"
    check(all(note_cb in x["prompt"] and x["prompt"].index(note_cb) < x["prompt"].rindex("Question:") for x in p_cb)
          and all(note_po in x["prompt"] for x in p_po) and not any("Note for this question" in x["prompt"] for x in p_rag + p_ck),
          "plan_only and closed_book: the note to answer from knowledge (only there), just before the question")
    strip = lambda x, q: x["prompt"].replace(head + lists[q] + "\n\n", "", 1).replace(" and the plan below", "", 1)
    check(all(strip(a, q) == b["prompt"] for a, b, q in zip(p_po, p_cb, questions)),
          "plan_only and closed_book differ only by the check list")

    print("5. cot (V6)")
    rc, out, p_cot, r_cot = run(RUNNER, "x_cot", "--variant", "cot")
    check(rc == 0 and all("Approach: think carefully BEFORE writing the Direct Answer" in x["prompt"]
                          and "Signs shall be sized" in x["prompt"] and x["images"] == b["images"]
                          for x, b in zip(p_cot, p_rag)), "cot: GEMS-RAG's own step-by-step style, same evidence and pictures")
    check(all(r.get("prompt_style") == "cot" for r in r_cot) and all(r.get("prompt_style") == "fewshot" for r in r_rag),
          "the records say which answer style was used")

    print("6. refusals")
    rc, out, _, _ = run(RUNNER, "bad1_checklist", "--variant", "checklist")
    check(rc != 0 and "--checklists is given" in out, "checklist without --checklists is refused")
    rc, out, _, _ = run(RUNNER, "bad2", "--checklists", str(tmp / "lists.json"))
    check(rc != 0 and "--checklists is given" in out, "--checklists with rag is refused")
    (tmp / "short.json").write_text(json.dumps({"VQ901": "x"}))
    rc, out, _, _ = run(RUNNER, "bad3_plan_only", "--variant", "plan_only", "--checklists", str(tmp / "short.json"))
    check(rc != 0 and "VQ902 has no check list" in out, "a question without a check list is refused")
    rc, out, _, _ = run(RUNNER, "notag", "--variant", "cot")
    check(rc != 0 and "needs a --tag that ends in _cot" in out, "a variant without its own tag is refused")
    (tmp / "empty.json").write_text(json.dumps({"VQ901": "x", "VQ902": "  "}))
    rc, out, _, _ = run(RUNNER, "e_checklist", "--variant", "checklist", "--checklists", str(tmp / "empty.json"))
    check(rc != 0 and "empty check lists" in out and "VQ902" in out, "an empty check list is refused")

    print("7. the Grace launcher, with Slurm made up (needs the change committed: it runs a clone)")
    import shutil
    sc = tmp / "lscratch"
    for sub in ("Beyond_RAG/parser_runs_faster", "Beyond_RAG/gems_rag", "Beyond_RAG/mmrag_cache_v3",
                "vine/envs/retrieval/bin", "q", "bin"):
        (sc / sub).mkdir(parents=True, exist_ok=True)
    (sc / "Beyond_RAG/mmrag_cache_v3/figures.jsonl").write_text((data / "mmrag_cache_v3" / "figures.jsonl").read_text())
    (sc / "Beyond_RAG/parser_runs_faster/kq_r4299665_s0c3805.json").write_text((tmp / "kq.json").read_text())
    (sc / "vine/envs/retrieval/bin/python").symlink_to(sys.executable)
    (sc / "vine/anthropic_key").write_text("not-a-key\n")
    (sc / "q/questions_t.json").write_text((tmp / "questions.json").read_text())
    (sc / "q/lists.json").write_text((tmp / "lists.json").read_text())
    (tmp / "lists_out.json").write_text((tmp / "lists.json").read_text())
    (sc / "bin/squeue").write_text("#!/bin/bash\nexit 0\n")
    (sc / "bin/sbatch").write_text("#!/bin/bash\necho \"$@\" > \"$FAKE_OUT\"\necho 4242\n")
    for b in ("squeue", "sbatch"):
        (sc / "bin" / b).chmod(0o755)
    clone = tmp / "clone"
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(REPO), str(clone)], check=True)
    env2 = dict(os.environ, SCRATCH=str(sc), USER="tester", PATH=f"{sc / 'bin'}:{os.environ['PATH']}",
                FAKE_OUT=str(tmp / "sbatch_args"), RETR_ENV=str(sc / "vine/envs/retrieval"))

    def launch(*extra):
        (tmp / "sbatch_args").unlink(missing_ok=True)
        r = subprocess.run(["bash", str(clone / "compare40/run_vine_rag_grace.sh"), "132692299628",
                            str(sc / "q/questions_t.json"), *extra], capture_output=True, text=True, env=env2, cwd=clone)
        sb = (tmp / "sbatch_args").read_text() if (tmp / "sbatch_args").exists() else ""
        return r.returncode, r.stdout + r.stderr, sb
    code, out, sb = launch()
    check(code == 0 and "--job-name=vine_rag_sonnet_questions_t " in sb and "VR_VARIANT=rag,VR_CHECKLISTS= " in sb + " ",
          f"launcher, no variant: the tag and settings as before, variant rag ({out[-200:]})")
    code, out, sb = launch("4", "checklist", str(sc / "q/lists.json"))
    check(code == 0 and "--job-name=vine_rag_sonnet_questions_t_checklist " in sb
          and f"VR_VARIANT=checklist,VR_CHECKLISTS={sc / 'q/lists.json'}" in sb, "launcher, checklist: its own tag, the list passed")
    code, out, sb = launch("4", "closed_book")
    check(code == 0 and "_closed_book " in sb and "VR_VARIANT=closed_book" in sb, "launcher, closed_book")
    for extra, needle, what in ((("4", "checklist"), "needs CHECKLISTS_FILE", "checklist without a list"),
                                (("4", "rag", str(sc / "q/lists.json")), "no CHECKLISTS_FILE", "rag with a list"),
                                (("4", "plan_only", str(tmp / "lists_out.json")), "under $SCRATCH", "a list outside $SCRATCH"),
                                (("4", "fancy"), "VARIANT must be", "an unknown variant")):
        code, out, sb = launch(*extra)
        check(code != 0 and needle in out and not sb, f"launcher refuses before submitting: {what}")
    J = (REPO / "compare40/vine_rag_job.slurm").read_text()
    check('--variant "$VR_VARIANT" ${VR_CHECKLISTS:+--checklists "$VR_CHECKLISTS"}' in J and 'VR_VARIANT="${VR_VARIANT:-rag}"' in J,
          "the job passes the variant (rag when unset) and the list only when there is one")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nALL {ok} CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
