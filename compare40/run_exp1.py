"""compare40/run_exp1.py -- Experiment 1 (same knowledge, different presentations): the writer.

    $RETR_ENV/bin/python -I -u compare40/run_exp1.py check                    # no API call
    $RETR_ENV/bin/python -I -u compare40/run_exp1.py price                    # free token counts only
    $RETR_ENV/bin/python -I -u compare40/run_exp1.py run --forms K2,K3,K4,K5,K6 --budget-usd 100

Reads the evidence that compare40/exp1_build.py wrote (exp1/forms.jsonl) and gives it to the writer of
the 814-point VisRAG run: Sonnet 5.5, GEMS-RAG's few-shot answer prompt from the untouched copy in
gems_rag/ (its fingerprint must equal commit 6b61de1's), the same API settings (GEMS-RAG's own
_answer_api: max_tokens 16,000, the same retry), one call per question, GEMS-RAG's runner rules (3
tries, 8 s back-off, 2 s between calls). Only the evidence block of the prompt changes: the
evidence text, the picture lines and the allowed citations of the form. GEMS-RAG's grouping of
pieces by type and its 1,400-character cut are not used (nothing is cut).

  check   K1 (page pictures) is rebuilt through this same path and must give, for every question,
          exactly the prompt (prompt_sha256) and the pictures (request_sha256) of the 814-point run.
          This shows that the path changes nothing but the evidence. No API call.
  price   The exact input tokens of every (form, question), from Anthropic's token-counting endpoint
          (free: it makes no answer). K1 is counted for 3 questions and compared with the tokens the
          814-point run was billed. Output tokens are estimated from the 814-point run (its mean;
          "high" = twice that). Writes exp1/price.json and prints the cost of each form.
  run     Answers. --budget-usd is required: before each call the run stops if this run's spending
          plus that call's expected cost (its counted input + the expected output) would pass it.
          The spending is added up from the tokens of every billed reply (a reply that GEMS-RAG
          retried, e.g. cut off, counts too), and printed as it goes. Every form asked for must be in
          forms.jsonl and counted in price.json before the first call.

A picture over 3.7 MB, or every picture when together they pass 24 MB, is sent as a JPEG copy
(quality 92), the rule of the 814-point run; with more than 20 pictures, a picture with a side over
2,000 px is sent as a smaller JPEG copy (the API's rule for requests with more than 20 pictures).
Copies go to exp1/image_copies/; the source files are never touched. Each record lists the pictures
as sent.

Output: exp1/answers_<FORM>_questions_150.jsonl, one line per answer, in the format of the VisRAG
answer file (plus form, evidence_sha256, cost_usd). Run again, it skips an answer already made from
the same prompt and pictures (the last line of a (form, question) counts).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import statistics
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True          # write nothing into gems_rag/
HERE = Path(__file__).resolve().parent
REPO = HERE.parent
GEMS = REPO / "gems_rag"
MODEL = "claude-sonnet-5-5"
PRICE_IN, PRICE_OUT = 2.0 / 1e6, 10.0 / 1e6            # Sonnet 5.5, $ per token
MAX_IMAGE_BYTES = 3_700_000                            # as run_visrag.py
MAX_REQUEST_IMAGE_BYTES = 24_000_000                   # as run_visrag.py
MANY_IMAGES, MANY_IMAGES_SIDE = 20, 2000               # the API's rule above 20 pictures
RUN_FORMS = ("K2", "K3", "K4", "K5", "K6")
REFERENCE = "compare40_runs/visrag/answers_p20_questions_150.jsonl"   # the 814-point run


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def jsonl(path: Path) -> list:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def cost(usage: dict) -> float:
    return usage.get("input_tokens", 0) * PRICE_IN + usage.get("output_tokens", 0) * PRICE_OUT


def fit_images(images: list, copies: Path) -> list:
    """The file to send for each picture, and in which form (rules in the docstring)."""
    out = [dict(i) for i in images]
    for i in out:
        if not Path(i["image_path"]).is_file():
            raise FileNotFoundError(f"picture not found: {i['image_path']}")
    total = sum(Path(i["image_path"]).stat().st_size for i in out)
    all_jpeg = total > MAX_REQUEST_IMAGE_BYTES
    many = len(out) > MANY_IMAGES
    for i in out:
        src = Path(i["image_path"])
        big = src.stat().st_size > MAX_IMAGE_BYTES
        side = 0
        if many:
            from PIL import Image
            with Image.open(src) as im:
                side = max(im.size)
        shrink = many and side > MANY_IMAGES_SIDE
        i["sent_form"] = src.suffix.lstrip(".").lower()
        if not (all_jpeg or big or shrink):
            continue
        key = hashlib.sha256(str(src.resolve()).encode()).hexdigest()[:16]
        dst = copies / f"{src.stem}_{key}{'_s2000' if shrink else ''}.jpg"
        if not dst.exists():
            from PIL import Image
            copies.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".jpg.part")
            with Image.open(src) as im:
                im = im.convert("RGB")
                if shrink:
                    im.thumbnail((MANY_IMAGES_SIDE, MANY_IMAGES_SIDE))
                im.save(tmp, format="JPEG", quality=92)
            tmp.replace(dst)
        i.update({"source_image": str(src), "image_path": str(dst), "sent_form": "jpeg",
                  "why_copy": "; ".join(w for w, on in (("over 3.7 MB", big), ("the request would pass 24 MB", all_jpeg),
                                                        (f"over 20 pictures and a side over {MANY_IMAGES_SIDE} px", shrink)) if on)})
    return out


def load_gems(base: Path):
    """GEMS-RAG's answer step, from the untouched copy, set up as run_visrag.py sets it up."""
    sys.path.insert(0, str(HERE))
    from run_gems_rag import GEMS_COMMIT, GEMS_FINGERPRINT, fingerprint  # noqa: E402
    n_files, fp = fingerprint(GEMS)
    assert fp == GEMS_FINGERPRINT, f"gems_rag/ differs from gemsrag commit {GEMS_COMMIT[:7]} ({n_files} files): stopping"
    os.environ["MRAG_ENV"] = "hprc"
    os.environ["MRAG_BASE_DIR"] = str(base / "gems_rag")
    sys.path.insert(0, str(GEMS))
    import mrag  # noqa: E402
    assert Path(mrag.__file__).resolve().is_relative_to(GEMS.resolve()), \
        f"imported the wrong mrag: {mrag.__file__} (must be the GEMS-RAG copy in {GEMS})"
    from mrag.config import CFG  # noqa: E402
    from mrag.vlm import VLM  # noqa: E402

    class FormVLM(VLM):
        """GEMS-RAG's VLM. The evidence block is the form's (text, picture lines, allowed citations);
        the rest of the prompt is GEMS-RAG's own few-shot prompt."""
        form_rec: dict = {}
        sent: list = []
        billed: list = []

        def _record_api_debug(self, **kw):
            """GEMS-RAG's own record, and the usage of EVERY reply kept, so a reply that was billed and
            then retried (cut off, refused, empty) is counted too."""
            self.billed.append(self._usage_dict(kw.get("response")))
            return super()._record_api_debug(**kw)

        def _build_prompt_and_images(self, question, chunks, figures, pages):
            r = self.form_rec
            assert r and question == r["question"] and not (chunks or figures or pages)
            assert getattr(CFG, "prompt_style_answer", "") == "fewshot"
            prompt = self._assemble_fewshot(question, r["evidence_text"], r["visual_lines"], r["allowed_cites"])
            return prompt, [i["image_path"] for i in self.sent]

    CFG.set_answer_style("fewshot")
    return CFG, FormVLM


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=("check", "price", "run"))
    scratch = os.environ.get("SCRATCH", "")
    ap.add_argument("--base", default=os.environ.get("MRAG_BASE_DIR") or f"{scratch}/Beyond_RAG")
    ap.add_argument("--exp1", default="", help="default BASE/compare40_runs/exp1")
    ap.add_argument("--forms", default=",".join(RUN_FORMS))
    ap.add_argument("--only", default="", help="comma-separated question ids (a smoke test)")
    ap.add_argument("--budget-usd", type=float, default=0.0, help="run: stop before passing this ($)")
    a = ap.parse_args()
    base = Path(a.base)
    exp1 = Path(a.exp1) if a.exp1 else base / "compare40_runs" / "exp1"
    forms_file = exp1 / "forms.jsonl"
    if not forms_file.is_file():
        raise SystemExit(f"STOPPED: {forms_file} not found: run compare40/exp1_build.py forms first")
    want = [f.strip() for f in a.forms.split(",") if f.strip()]
    only = {q.strip() for q in a.only.split(",") if q.strip()}
    recs = {}
    for r in jsonl(forms_file):
        if not only or r["question_id"] in only:
            recs[(r["form"], r["question_id"])] = r
    ref = {r["question_id"]: r for r in jsonl(base / REFERENCE)}     # last line of a question counts
    print(f"forms file {forms_file} | sha256 {sha256_file(forms_file)[:12]} | {len(recs)} records")

    CFG, FormVLM = load_gems(base)
    resolved = str(CFG.set_vlm_model(MODEL))
    copies = exp1 / "image_copies"

    def prompt_of(vlm, r):
        vlm.form_rec, vlm.sent = r, fit_images(r["images"], copies)
        prompt, imgs = vlm._build_prompt_and_images(r["question"], [], [], [])
        return prompt, imgs

    # ---------------------------------------------------------------- check
    if a.step == "check":
        vlm = FormVLM(CFG.vlm_model, CFG.vlm_model_fallback)
        k1 = [(q, r) for (f, q), r in recs.items() if f == "K1"]
        same_prompt = same_request = 0
        for q, r in k1:
            prompt, imgs = prompt_of(vlm, r)
            p_sha = hashlib.sha256(prompt.encode()).hexdigest()
            req = hashlib.sha256((p_sha + "".join(sha256_file(Path(p)) for p in imgs)).encode()).hexdigest()
            same_prompt += p_sha == ref[q]["prompt_sha256"]
            same_request += req == ref[q]["request_sha256"]
            if p_sha != ref[q]["prompt_sha256"] or req != ref[q]["request_sha256"]:
                print(f"DIFFERS {q}: prompt {p_sha == ref[q]['prompt_sha256']} pictures {req == ref[q]['request_sha256']}")
        print(f"K1 through this path: same prompt {same_prompt}/{len(k1)} | same prompt + pictures "
              f"{same_request}/{len(k1)} (the 814-point run)")
        r0 = ref[k1[0][0]]
        assert resolved == r0["model_id"], f"model {resolved} is not the 814-point run's"
        limit = vlm._provider_token_limit(resolved, CFG.max_new_tokens)
        assert CFG.max_new_tokens == r0["max_new_tokens"] and limit == r0["api_debug"]["requested_max_tokens"], \
            f"output limit {CFG.max_new_tokens}/{limit} is not the 814-point run's"
        print(f"model {resolved} | output limit {limit} tokens: as the 814-point run")
        ok = same_prompt == same_request == len(k1) > 0
        print("CHECK PASSED" if ok else "CHECK FAILED")
        return 0 if ok else 1

    vlm = FormVLM(CFG.vlm_model, CFG.vlm_model_fallback).load()
    assert vlm.provider == "api", f"the writer must be called over the API (provider {vlm.provider!r})"
    client = vlm._anthropic_client_for(resolved)
    ref_out = [r["api_debug"]["usage"]["output_tokens"] for r in ref.values()]
    out_mean = statistics.mean(ref_out)
    lat_mean = statistics.mean(r["latency_s"] for r in ref.values())

    # ---------------------------------------------------------------- price
    if a.step == "price":
        def count(prompt, imgs):
            msg = [{"role": "user", "content": vlm._anthropic_content(prompt, imgs)}]
            for attempt in range(4):
                try:
                    return int(client.messages.count_tokens(model=resolved, messages=msg).input_tokens)
                except Exception as e:                       # noqa: BLE001
                    if attempt == 3:
                        raise
                    print(f"  count retry ({type(e).__name__})")
                    time.sleep(5 * (attempt + 1))
        cal = []
        for q in sorted(q for f, q in recs if f == "K1")[:3]:
            prompt, imgs = prompt_of(vlm, recs[("K1", q)])
            cal.append((q, count(prompt, imgs), ref[q]["api_debug"]["usage"]["input_tokens"]))
        for q, c, b in cal:
            print(f"K1 {q}: counted {c:,} | billed in the 814-point run {b:,} | difference {c - b:+,}")
        tokens = {}
        for f in want:
            ks = sorted(q for ff, q in recs if ff == f)
            for i, q in enumerate(ks, 1):
                prompt, imgs = prompt_of(vlm, recs[(f, q)])
                tokens[f"{f}|{q}"] = count(prompt, imgs)
                if i % 25 == 0:
                    print(f"  {f}: {i}/{len(ks)} counted", flush=True)
        rows, total_e, total_h = [], 0.0, 0.0
        print(f"\noutput estimate: the 814-point run's mean {out_mean:,.0f} tokens an answer ('high' = twice)")
        print(f"{'form':4s} {'questions':>9s} {'input tokens':>13s} {'median':>8s} {'max':>8s} {'input $':>8s} "
              f"{'output $':>9s} {'total $':>8s} {'high $':>7s} {'hours':>6s}")
        for f in want:
            v = [t for k, t in tokens.items() if k.startswith(f + "|")]
            if not v:
                continue
            cin, cout = sum(v) * PRICE_IN, len(v) * out_mean * PRICE_OUT
            total_e += cin + cout
            total_h += cin + 2 * cout
            hours = len(v) * (lat_mean + 2.0) / 3600
            rows.append({"form": f, "questions": len(v), "input_tokens": sum(v), "input_usd": round(cin, 2),
                         "output_usd_expected": round(cout, 2), "total_usd_expected": round(cin + cout, 2),
                         "total_usd_high": round(cin + 2 * cout, 2), "hours_expected": round(hours, 1)})
            print(f"{f:4s} {len(v):9d} {sum(v):13,} {int(statistics.median(v)):8,} {max(v):8,} {cin:8.2f} "
                  f"{cout:9.2f} {cin + cout:8.2f} {cin + 2 * cout:7.2f} {hours:6.1f}")
        print(f"ALL  expected ${total_e:.2f} | high ${total_h:.2f}")
        (exp1 / "price.json").write_text(json.dumps({
            "made_utc": now(), "model": resolved, "price_per_million": {"input": 2.0, "output": 10.0},
            "forms_sha256": sha256_file(forms_file), "k1_calibration": cal, "output_mean_814": out_mean,
            "forms": rows, "total_usd_expected": round(total_e, 2), "total_usd_high": round(total_h, 2),
            "input_tokens": tokens}, indent=1))
        print(f"price -> {exp1 / 'price.json'}")
        return 0

    # ---------------------------------------------------------------- run
    assert a.budget_usd > 0, "run needs --budget-usd"
    assert all(f in RUN_FORMS for f in want), f"run takes only {RUN_FORMS} (K1 is the 814-point run)"
    price = json.loads((exp1 / "price.json").read_text()) if (exp1 / "price.json").is_file() else {}
    assert price.get("forms_sha256") == sha256_file(forms_file), "price.json is not for this forms.jsonl: run price again"
    counted = price["input_tokens"]
    for f in want:                                     # all checks before the first (paid) call
        ks = [q for ff, q in recs if ff == f]
        if not ks:
            raise SystemExit(f"STOPPED: {f} is not in {forms_file.name} (K4 needs the rank step)")
        lost = [q for q in ks if f"{f}|{q}" not in counted]
        if lost:
            raise SystemExit(f"STOPPED: price.json has no count for {f} {lost[:3]}: run price again")
    spent_before = 0.0
    for f in RUN_FORMS:
        p = exp1 / f"answers_{f}_questions_150.jsonl"
        if p.is_file():
            spent_before += sum(r["cost_usd"] if "cost_usd" in r else cost((r.get("api_debug") or {}).get("usage") or {})
                                for r in jsonl(p))
    print(f"already spent on Experiment 1 before this run: ${spent_before:.2f} | this run's budget ${a.budget_usd:.2f}")
    spent, n_err = 0.0, 0
    for f in want:
        out_file = exp1 / f"answers_{f}_questions_150.jsonl"
        done = {}
        if out_file.is_file():
            for r in jsonl(out_file):
                done[r["question_id"]] = r.get("request_sha256") if r.get("status") == "ok" else None
        ks = sorted(q for ff, q in recs if ff == f)
        print(f"\n=== {f} ({recs[(f, ks[0])]['form_name']}) | {len(ks)} questions | {resolved} ===")
        with out_file.open("a", encoding="utf-8") as w:
            for i, q in enumerate(ks, 1):
                r = recs[(f, q)]
                prompt, imgs = prompt_of(vlm, r)
                p_sha = hashlib.sha256(prompt.encode()).hexdigest()
                req = hashlib.sha256((p_sha + "".join(sha256_file(Path(p)) for p in imgs)).encode()).hexdigest()
                if done.get(q) == req:
                    print(f"[{i}/{len(ks)}] SKIP {q} (already answered from this prompt and these pictures)")
                    continue
                expected = counted[f"{f}|{q}"] * PRICE_IN + out_mean * PRICE_OUT
                if spent + expected > a.budget_usd:
                    print(f"STOPPED before {f} {q}: this run spent ${spent:.2f}; this call (~${expected:.2f}) "
                          f"would pass the budget ${a.budget_usd:.2f}")
                    return 3
                rec = {"system": f"exp1_{f}", "experiment": "exp1", "form": f, "form_name": r["form_name"],
                       "model_id": resolved, "question_id": q, "question": r["question"],
                       "evidence_sha256": r["evidence_sha256"], "counts": r["counts"],
                       "images": [i["image_path"] for i in vlm.sent],
                       "images_sent": [{k: i.get(k) for k in ("kind", "figure_id", "page_pdf", "page_printed",
                                                              "sent_form", "why_copy", "source_image")}
                                       for i in vlm.sent],
                       "prompt_sha256": p_sha, "request_sha256": req, "prompt_chars": len(prompt),
                       "prompt_style": CFG.prompt_style_answer, "max_new_tokens": CFG.max_new_tokens,
                       "started_at": now()}
                answer, err, t0 = "", None, time.time()
                vlm.billed = []
                for attempt in range(1, 4):                 # GEMS-RAG's runner: 3 tries, 8 s back-off
                    try:
                        vlm.last_api_debug = {}
                        answer = vlm.answer(r["question"], [], [], [], max_new_tokens=CFG.max_new_tokens)
                        if not answer or not answer.strip() or answer.strip().startswith("(VLM error"):
                            raise RuntimeError(f"no usable answer: {answer[:200]!r}")
                        err = None
                        break
                    except Exception as e:                  # noqa: BLE001
                        err = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
                        if attempt < 3:
                            time.sleep(8.0 * 2 ** (attempt - 1))
                debug = json.loads(json.dumps(vlm.last_api_debug or {}, default=str))
                billed = json.loads(json.dumps(vlm.billed, default=str))
                c = sum(cost(u or {}) for u in billed)       # every billed reply, retries too
                spent += c
                rec.update({"status": "ok" if err is None else "error", "attempts": attempt,
                            "answer": answer if err is None else "", "error": err, "api_debug": debug,
                            "billed_replies": billed, "cost_usd": round(c, 4), "latency_s": round(time.time() - t0, 1),
                            "completed_at": now()})
                w.write(json.dumps(rec, ensure_ascii=False) + "\n")
                w.flush()
                n_err += err is not None
                print(f"[{i}/{len(ks)}] {'OK ' if err is None else 'ERR'} {f} {q} | {len(vlm.sent)} pictures | "
                      f"{rec['latency_s']}s | {len(answer)} chars | ${c:.3f} | this run ${spent:.2f} | "
                      f"Experiment 1 ${spent_before + spent:.2f}", flush=True)
                time.sleep(2.0)                             # GEMS-RAG's runner: 2 s between calls
    print(f"\ndone | errors {n_err} | this run ${spent:.2f} | Experiment 1 in all ${spent_before + spent:.2f}")
    return 0 if n_err == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
