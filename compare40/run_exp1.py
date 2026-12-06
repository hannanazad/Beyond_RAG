"""compare40/run_exp1.py -- Experiment 1 (same knowledge, different presentations): the writer.

    $RETR_ENV/bin/python -I -u compare40/run_exp1.py check                    # no API call
    $RETR_ENV/bin/python -I -u compare40/run_exp1.py price                    # free token counts only
    $RETR_ENV/bin/python -I -u compare40/run_exp1.py run --forms K2,K3,K4,K5,K6 --budget-usd 100
    $RETR_ENV/bin/python -I -u compare40/run_exp1.py batch --forms K2,K3,K4,K5,K6 --budget-usd 70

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
  batch   The same answers through Anthropic's Message Batches API, at half the price (input and
          output). Nothing about the request changes: GEMS-RAG's own answer code builds every
          request and reads every reply. A stand-in client hands it the batch's reply to its exact
          request (checked by a hash of the request); a request it has no reply for yet is collected,
          sent in a batch, and the code is run again when the batch has ended. So GEMS-RAG's retry
          (a reply cut off at 16,000 tokens is asked again with 32,000) and the runner's 3 tries
          work as in `run`, in later rounds. --budget-usd counts every batch reply at half price;
          a round is not sent if it would pass the budget. The state and every reply are saved
          (exp1/batch/), so a stopped job, started again, goes on waiting and sends nothing twice.
          The batch way also takes K1 (the page pictures again, so that all forms are sent the same
          way; its tokens are those the 814-point run was billed). Not measured this way: the time
          of each answer (latency_s is null).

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
from types import SimpleNamespace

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
BATCH_DISCOUNT = 0.5                                   # the Message Batches API: half price, input and output
BATCH_CHUNK_BYTES, BATCH_CHUNK_REQUESTS = 150_000_000, 5000      # under the API's 256 MB / 100,000 a batch
POLL_S = 60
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


def repair_jsonl(path: Path) -> None:
    """A job stopped while writing can leave half a line at the end of a .jsonl file: drop it."""
    if not path.is_file():
        return
    raw = path.read_bytes()
    lines = raw.split(b"\n")
    if lines and lines[-1] == b"":
        lines = lines[:-1]
    if not lines:
        return
    try:
        json.loads(lines[-1])
    except ValueError:
        print(f"NOTE: dropped an unfinished last line of {path.name}")
        path.write_bytes(b"\n".join(lines[:-1]) + (b"\n" if len(lines) > 1 else b""))
        return
    if not raw.endswith(b"\n"):                      # complete, but the next line would join it
        with open(path, "ab") as f:
            f.write(b"\n")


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
    ap.add_argument("step", choices=("check", "price", "run", "batch"))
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
    want = list(dict.fromkeys(f.strip() for f in a.forms.split(",") if f.strip()))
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

    # ---------------------------------------------------------------- run / batch: checks first
    assert a.budget_usd > 0, f"{a.step} needs --budget-usd"
    allowed = RUN_FORMS if a.step == "run" else ("K1",) + RUN_FORMS
    assert all(f in allowed for f in want), f"{a.step} takes only {allowed}" + (
        " (K1 is the 814-point run; the batch step may send it again)" if a.step == "run" else "")
    price = json.loads((exp1 / "price.json").read_text()) if (exp1 / "price.json").is_file() else {}
    assert price.get("forms_sha256") == sha256_file(forms_file), "price.json is not for this forms.jsonl: run price again"
    counted = dict(price["input_tokens"])
    for q, r in ref.items():                           # K1: the tokens the 814-point run was billed
        counted.setdefault(f"K1|{q}", r["api_debug"]["usage"]["input_tokens"])
    for f in want:                                     # all checks before the first (paid) call
        ks = [q for ff, q in recs if ff == f]
        if not ks:
            raise SystemExit(f"STOPPED: {f} is not in {forms_file.name} (K4 needs the rank step)")
        lost = [q for q in ks if f"{f}|{q}" not in counted]
        if lost:
            raise SystemExit(f"STOPPED: price.json has no count for {f} {lost[:3]}: run price again")
    spent_before = 0.0
    for f in ("K1",) + RUN_FORMS:
        p = exp1 / f"answers_{f}_questions_150.jsonl"
        repair_jsonl(p)
        if p.is_file():
            spent_before += sum(r["cost_usd"] if "cost_usd" in r else cost((r.get("api_debug") or {}).get("usage") or {})
                                for r in jsonl(p))
    print(f"already spent on Experiment 1 before this {a.step}: ${spent_before:.2f} | its budget ${a.budget_usd:.2f}")

    def done_of(f):
        out_file = exp1 / f"answers_{f}_questions_150.jsonl"
        done = {}
        if out_file.is_file():
            for x in jsonl(out_file):
                done[x["question_id"]] = x.get("request_sha256") if x.get("status") == "ok" else None
        return done

    def request_of(f, q):
        r = recs[(f, q)]
        prompt, imgs = prompt_of(vlm, r)
        p_sha = hashlib.sha256(prompt.encode()).hexdigest()
        req = hashlib.sha256((p_sha + "".join(sha256_file(Path(p)) for p in imgs)).encode()).hexdigest()
        rec = {"system": f"exp1_{f}", "experiment": "exp1", "form": f, "form_name": r["form_name"],
               "model_id": resolved, "question_id": q, "question": r["question"],
               "evidence_sha256": r["evidence_sha256"], "counts": r["counts"],
               "images": [i["image_path"] for i in vlm.sent],
               "images_sent": [{k: i.get(k) for k in ("kind", "figure_id", "page_pdf", "page_printed",
                                                      "sent_form", "why_copy", "source_image")} for i in vlm.sent],
               "prompt_sha256": p_sha, "request_sha256": req, "prompt_chars": len(prompt),
               "prompt_style": CFG.prompt_style_answer, "max_new_tokens": CFG.max_new_tokens, "started_at": now()}
        return r, rec

    def answer_with_tries(r, sleep: bool):
        """GEMS-RAG's runner: 3 tries (8 s back-off). Returns (answer, error, tries)."""
        answer, err = "", None
        vlm.billed = []
        for attempt in range(1, 4):
            try:
                vlm.last_api_debug = {}
                answer = vlm.answer(r["question"], [], [], [], max_new_tokens=CFG.max_new_tokens)
                if not answer or not answer.strip() or answer.strip().startswith("(VLM error"):
                    raise RuntimeError(f"no usable answer: {answer[:200]!r}")
                return answer, None, attempt
            except Exception as e:                      # noqa: BLE001  (NeedBatch is not an Exception)
                err = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
                if attempt < 3 and sleep:
                    time.sleep(8.0 * 2 ** (attempt - 1))
        return "", err, 3

    def finish(rec, answer, err, attempts, discount, extra):
        debug = json.loads(json.dumps(vlm.last_api_debug or {}, default=str))
        billed = json.loads(json.dumps(vlm.billed, default=str))
        c = sum(cost(u or {}) for u in billed) * discount     # every billed reply, retries too
        rec.update({"status": "ok" if err is None else "error", "attempts": attempts,
                    "answer": answer if err is None else "", "error": err, "api_debug": debug,
                    "billed_replies": billed, "cost_usd": round(c, 4), **extra, "completed_at": now()})
        return c

    st_file = exp1 / "batch" / "state.json"
    if a.step == "run" and st_file.is_file():
        st = json.loads(st_file.read_text())
        if st.get("submitting") or any(not b.get("collected") for b in st.get("batches", [])):
            raise SystemExit("STOPPED: batches of the batch way are still open (exp1/batch/state.json); "
                             "`run` would pay again for the same questions. Finish the batch step first.")
    if a.step == "batch":
        return run_batch(a, exp1, want, recs, counted, out_mean, spent_before, vlm, client, resolved,
                         done_of, request_of, answer_with_tries, finish)

    # ---------------------------------------------------------------- run
    spent, n_err = 0.0, 0
    for f in want:
        out_file = exp1 / f"answers_{f}_questions_150.jsonl"
        done = done_of(f)
        ks = sorted(q for ff, q in recs if ff == f)
        print(f"\n=== {f} ({recs[(f, ks[0])]['form_name']}) | {len(ks)} questions | {resolved} ===")
        with out_file.open("a", encoding="utf-8") as w:
            for i, q in enumerate(ks, 1):
                r, rec = request_of(f, q)
                if done.get(q) == rec["request_sha256"]:
                    print(f"[{i}/{len(ks)}] SKIP {q} (already answered from this prompt and these pictures)")
                    continue
                expected = counted[f"{f}|{q}"] * PRICE_IN + out_mean * PRICE_OUT
                if spent + expected > a.budget_usd:
                    print(f"STOPPED before {f} {q}: this run spent ${spent:.2f}; this call (~${expected:.2f}) "
                          f"would pass the budget ${a.budget_usd:.2f}")
                    return 3
                t0 = time.time()
                answer, err, attempts = answer_with_tries(r, sleep=True)
                c = finish(rec, answer, err, attempts, 1.0, {"sent_via": "messages",
                                                            "latency_s": round(time.time() - t0, 1)})
                spent += c
                w.write(json.dumps(rec, ensure_ascii=False) + "\n")
                w.flush()
                n_err += err is not None
                print(f"[{i}/{len(ks)}] {'OK ' if err is None else 'ERR'} {f} {q} | {len(vlm.sent)} pictures | "
                      f"{rec['latency_s']}s | {len(answer)} chars | ${c:.3f} | this run ${spent:.2f} | "
                      f"Experiment 1 ${spent_before + spent:.2f}", flush=True)
                time.sleep(2.0)                             # GEMS-RAG's runner: 2 s between calls
    print(f"\ndone | errors {n_err} | this run ${spent:.2f} | Experiment 1 in all ${spent_before + spent:.2f}")
    return 0 if n_err == 0 else 1


# =============================================================================== the batch way
class NeedBatch(BaseException):
    """GEMS-RAG asked for a reply the batches have not given yet. A BaseException, so that no
    `except Exception` (in GEMS-RAG or here) can take it for a failed call."""

    def __init__(self, params):
        super().__init__("needs a batch reply")
        self.params = params


def params_sha(params: dict) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()


class BatchClient:
    """Stands in for the Anthropic client inside GEMS-RAG's own _answer_anthropic. messages.create
    returns the batch's reply to that exact request (the replies of one (form, question), in the
    order they were asked); a request not answered yet raises NeedBatch with its exact parameters.
    So GEMS-RAG's own code builds every request and reads every reply, its retry included."""

    def __init__(self, replies: list, real=None):
        self.replies, self.used, self.real = replies, 0, real
        self.messages = self

    def create(self, **params):
        sdk_rule(self.real, params)                     # what the real client would refuse, refused here too
        if self.used < len(self.replies):
            rep = self.replies[self.used]
            if rep["params_sha256"] != params_sha(params):
                raise SystemExit(f"STOPPED: replay asked for another request than batch reply {rep['custom_id']}")
            self.used += 1
            if rep["kind"] != "succeeded":            # as a failed call: GEMS-RAG's runner tries again
                raise RuntimeError(f"batch result {rep['kind']}: {rep.get('error')}")
            m = rep["message"]
            return SimpleNamespace(**{k: v for k, v in m.items()})
        raise NeedBatch(params)


def sdk_rule(real, params) -> None:
    """The anthropic library refuses, before sending anything, a non-streaming request whose
    max_tokens could take over 10 minutes, when the client has its default timeout (GEMS-RAG's
    client does). In `run` that refusal is a failed try; the batch way must do the same, or a reply
    cut off at 16,000 tokens would be asked again at 32,000 only here. The library's own check is
    used (no check if this library version has none, as `run` would then have none either)."""
    calc = getattr(real, "_calculate_nonstreaming_timeout", None)
    if real is None or calc is None:
        return
    try:
        from anthropic import _constants as k
    except ImportError:
        return
    if getattr(real, "timeout", None) != getattr(k, "DEFAULT_TIMEOUT", object()):
        return
    calc(params["max_tokens"], getattr(k, "MODEL_NONSTREAMING_TOKENS", {}).get(params["model"]))   # raises as in run


def batches_api(client):
    api = getattr(client.messages, "batches", None)
    if api is None:
        api = getattr(getattr(getattr(client, "beta", None), "messages", None), "batches", None)
    if api is None:
        import anthropic
        raise SystemExit(f"STOPPED: this anthropic library ({anthropic.__version__}) has no Message Batches API")
    return api


def dump(x) -> dict:
    if isinstance(x, dict):
        return x
    md = getattr(x, "model_dump", None)
    return md(mode="json") if callable(md) else json.loads(json.dumps(x, default=lambda o: vars(o)))


def since(started_utc: str, minutes: int = 5) -> str:
    """A time a few minutes before `started_utc`, to compare with the API's created_at (clocks differ)."""
    t = dt.datetime.fromisoformat(started_utc) - dt.timedelta(minutes=minutes)
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(path)


def run_batch(a, exp1, want, recs, counted, out_mean, spent_before, vlm, client, resolved,
              done_of, request_of, answer_with_tries, finish) -> int:
    """Rounds: replay every open (form, question) through GEMS-RAG's own answer code with the replies
    so far; the requests it still needs go out as batches; wait; save the replies; again. An answer
    is written when GEMS-RAG's code ends for it (an answer, or an error after GEMS-RAG's 3 tries).
    The state (exp1/batch/state.json) and every reply (exp1/batch/replies.jsonl) are saved as they
    come, so a job that is stopped and started again goes on waiting and never sends twice."""
    api = batches_api(client)
    no_retry = client.with_options(max_retries=0) if hasattr(client, "with_options") else client
    api_create = batches_api(no_retry).create          # a lost reply must not make a second batch
    bdir = exp1 / "batch"
    bdir.mkdir(exist_ok=True)
    state_file, replies_file = bdir / "state.json", bdir / "replies.jsonl"
    state = json.loads(state_file.read_text()) if state_file.is_file() else {"batches": [], "submitting": None}
    if state.get("submitting"):
        print("STOPPED: a batch was being sent when the last job ended, and its number was not saved.")
        print(f"   it was being sent at {state['submitting']['started_utc']} with "
              f"{len(state['submitting']['custom_ids'])} requests. Batches made since then:")
        import itertools
        for b in itertools.islice(api.list(limit=20), 40):
            b = dump(b)
            if str(b.get("created_at", "")) >= since(state["submitting"]["started_utc"]):
                print(f"   {b.get('id')} | created {b.get('created_at')} | {b.get('processing_status')} | "
                      f"{b.get('request_counts')}")
        print("   Tell Claude these lines; nothing is sent until this is settled.")
        return 4
    replies, seen = {}, set()
    repair_jsonl(replies_file)
    if replies_file.is_file():
        for x in jsonl(replies_file):
            if x["custom_id"] in seen:                 # saved twice (a job stopped while saving): count once
                continue
            seen.add(x["custom_id"])
            replies.setdefault((x["form"], x["question_id"]), []).append(x)
    for v in replies.values():
        v.sort(key=lambda x: x["n"])
    spent = sum(cost((x.get("message") or {}).get("usage") or {}) * BATCH_DISCOUNT for v in replies.values() for x in v)
    print(f"the batch way: {len(state['batches'])} batch(es) so far, {sum(map(len, replies.values()))} replies, "
          f"${spent:.2f} (half price)")

    def wait_and_collect():
        """Wait for every batch that has not ended; save its replies (once)."""
        nonlocal spent
        open_ = [b for b in state["batches"] if not b.get("collected")]
        last_print = 0.0
        while open_:
            for b in open_:
                if not b.get("ended"):
                    info = dump(api.retrieve(b["id"]))
                    b["counts"] = info.get("request_counts")
                    if info.get("processing_status") == "ended":
                        b["ended"] = str(info.get("ended_at") or now())
                        write_json(state_file, state)
                if b.get("ended") and not b.get("collected"):
                    got = 0
                    with replies_file.open("a", encoding="utf-8") as w:
                        for e in api.results(b["id"]):
                            e = dump(e)
                            cid, res = e["custom_id"], e.get("result") or {}
                            meta = b["requests"][cid]
                            got += 1
                            if cid in seen:                # saved before the last job stopped
                                continue
                            seen.add(cid)
                            x = {"form": meta[0], "question_id": meta[1], "n": meta[2], "params_sha256": meta[3],
                                 "custom_id": cid, "batch_id": b["id"], "kind": res.get("type"),
                                 "message": res.get("message") if res.get("type") == "succeeded" else None,
                                 "error": None if res.get("type") == "succeeded" else res.get("error")}
                            w.write(json.dumps(x, ensure_ascii=False) + "\n")
                            replies.setdefault((meta[0], meta[1]), []).append(x)
                            spent += cost((x["message"] or {}).get("usage") or {}) * BATCH_DISCOUNT
                    if got != len(b["requests"]):
                        raise SystemExit(f"STOPPED: batch {b['id']} gave {got} results for {len(b['requests'])} requests")
                    b["collected"] = now()
                    write_json(state_file, state)
                    print(f"batch {b['id']} ended: {got} replies saved | {b.get('counts')} | spent ${spent:.2f}",
                          flush=True)
            open_ = [b for b in state["batches"] if not b.get("collected")]
            if open_:
                if time.time() - last_print > 600:
                    print(f"{now()} waiting for {len(open_)} batch(es): "
                          + "; ".join(f"{b['id']} {b.get('counts')}" for b in open_), flush=True)
                    last_print = time.time()
                time.sleep(POLL_S)
        for v in replies.values():
            v.sort(key=lambda x: x["n"])

    def total_spent():
        """Experiment 1 in all: answers made the normal way + every batch reply."""
        normal = 0.0
        for f in ("K1",) + RUN_FORMS:
            p = exp1 / f"answers_{f}_questions_150.jsonl"
            if p.is_file():
                normal += sum(x.get("cost_usd", 0.0) for x in jsonl(p) if x.get("sent_via") != "batch")
        return normal + spent

    def final_errors(f):
        """(question -> custom ids) of error answers written from batch replies: final, unless the
        replies change (an error can be tried again later with the normal `run` step)."""
        out_file, errs = exp1 / f"answers_{f}_questions_150.jsonl", {}
        if out_file.is_file():
            for x in jsonl(out_file):
                if x.get("sent_via") == "batch" and x.get("status") == "error":
                    errs[x["question_id"]] = [y["custom_id"] for y in x.get("batch_replies") or []]
                elif x.get("status") == "ok":
                    errs.pop(x["question_id"], None)
        return errs

    real_client_for = vlm._anthropic_client_for
    real = real_client_for(resolved)
    try:                                               # the library's rule must allow the normal request
        sdk_rule(real, {"model": resolved, "max_tokens": vlm._provider_token_limit(resolved, 480)})
    except Exception as e:                             # noqa: BLE001
        raise SystemExit(f"STOPPED: the library's check refuses a normal request ({type(e).__name__}: {e}); "
                         "nothing was sent")
    outbox = bdir / "outbox.jsonl"                     # the requests of this round, one a line (not in memory)
    n_err = 0
    for rnd in range(1, 100):
        wait_and_collect()
        # replay every open (form, question) with the replies so far
        need, finished = [], 0
        ob = outbox.open("w", encoding="utf-8")
        for f in want:
            out_file = exp1 / f"answers_{f}_questions_150.jsonl"
            done, errs = done_of(f), final_errors(f)
            with out_file.open("a", encoding="utf-8") as w:
                for q in sorted(q for ff, q in recs if ff == f):
                    r, rec = request_of(f, q)
                    if done.get(q) == rec["request_sha256"]:
                        continue
                    mine = replies.get((f, q), [])
                    if mine and q in errs and errs[q] == [x["custom_id"] for x in mine]:
                        continue                        # failed 3 tries with these replies: final
                    bc = BatchClient(mine, real)
                    vlm._anthropic_client_for = lambda _m, bc=bc: bc
                    try:
                        answer, err, attempts = answer_with_tries(r, sleep=False)
                    except NeedBatch as nb:
                        body = json.dumps({"custom_id": f"{f}_{q}_{len(mine)}", "params": nb.params})
                        ob.write(body + "\n")
                        need.append((f, q, len(mine), params_sha(nb.params), len(body)))
                        continue
                    finally:
                        vlm._anthropic_client_for = real_client_for
                    if bc.used != len(mine):
                        raise SystemExit(f"STOPPED: {f} {q}: {len(mine)} replies but the replay used {bc.used}")
                    finish(rec, answer, err, attempts, BATCH_DISCOUNT, {
                        "sent_via": "batch", "latency_s": None,
                        "batch_replies": [{k: x.get(k) for k in ("custom_id", "batch_id", "kind")} for x in mine]})
                    w.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    w.flush()
                    finished += 1
                    n_err += err is not None
                    print(f"{'OK ' if err is None else 'ERR'} {f} {q} | {len(mine)} repl{'y' if len(mine) == 1 else 'ies'} | "
                          f"{len(answer)} chars | ${rec['cost_usd']:.3f}", flush=True)
        ob.close()
        print(f"\nround {rnd}: {finished} answer(s) written | {len(need)} request(s) still to send | "
              f"the batch way spent ${spent:.2f} | Experiment 1 in all ${total_spent():.2f}", flush=True)
        if not need:
            outbox.unlink(missing_ok=True)
            break
        expected = sum(counted[f"{f}|{q}"] * PRICE_IN + 2 * out_mean * PRICE_OUT for f, q, *_ in need) * BATCH_DISCOUNT
        if spent + expected > a.budget_usd:
            print(f"STOPPED before sending {len(need)} request(s): the batch way spent ${spent:.2f}; these "
                  f"(up to ~${expected:.2f}) could pass the budget ${a.budget_usd:.2f}. Nothing more was sent.")
            return 3
        print(f"sending {len(need)} request(s) as batches (up to ~${expected:.2f} at half price)", flush=True)
        # split into batches of at most BATCH_CHUNK_BYTES and BATCH_CHUNK_REQUESTS
        chunks, cur, size = [], [], 0
        for item in need:
            if cur and (size + item[4] > BATCH_CHUNK_BYTES or len(cur) >= BATCH_CHUNK_REQUESTS):
                chunks.append(cur)
                cur, size = [], 0
            cur.append(item)
            size += item[4]
        if cur:
            chunks.append(cur)
        lines = iter(outbox.open(encoding="utf-8"))
        for ch in chunks:
            reqs = {f"{f}_{q}_{n}": [f, q, n, sha] for f, q, n, sha, _ in ch}
            body = [json.loads(next(lines)) for _ in ch]
            assert [x["custom_id"] for x in body] == list(reqs), "the outbox is out of step"
            state["submitting"] = {"started_utc": now(), "custom_ids": sorted(reqs)}
            write_json(state_file, state)
            try:
                b = dump(api_create(requests=body))
            except Exception as e:                      # noqa: BLE001
                print(f"STOPPED: sending a batch failed ({type(e).__name__}: {e}). The marker stays; "
                      "the next start lists the batches made since, so nothing is sent twice.")
                return 4
            del body
            started = state["submitting"]["started_utc"]
            state["batches"].append({"id": b["id"], "round": rnd, "created": str(b.get("created_at") or now()),
                                     "requests": reqs})
            state["submitting"] = None
            write_json(state_file, state)                # saved before anything else can fail
            print(f"batch {b['id']} sent: {len(reqs)} request(s)", flush=True)
            import itertools
            others = [dump(x) for x in itertools.islice(api.list(limit=20), 40)]
            others = [x for x in others if str(x.get("created_at", "")) >= since(started)
                      and x.get("id") not in {y["id"] for y in state["batches"]}
                      and sum((x.get("request_counts") or {}).values()) == len(reqs)]   # a copy of this batch
            if others:
                print("STOPPED: other batches were made at the same time: "
                      + "; ".join(f"{x.get('id')} {x.get('request_counts')}" for x in others)
                      + ". Tell Claude; nothing more is sent.")
                return 4
    else:
        raise SystemExit("STOPPED: too many rounds")
    print(f"\ndone | errors {n_err} | the batch way spent ${spent:.2f} (half price) | "
          f"Experiment 1 in all ${total_spent():.2f}")
    return 0 if n_err == 0 else 1

if __name__ == "__main__":
    sys.exit(main())
