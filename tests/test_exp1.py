"""Experiment 1 (Dec 2026): compare40/exp1_build.py and compare40/run_exp1.py, on a made-up world.

Made-up pages, pieces, graph, pictures, reranker and API only; nothing is sent anywhere.

  1. the inputs: wrong question text or wrong pages are refused
  2. the forms: K2 page text, K3 pieces in page order, K5 graph (what is kept and left out),
     K6, the same pictures for K2-K6, nothing cut
  3. rank (K4): VINE's ranking code with a stand-in reranker; the BGE fallback is refused; K4
  4. run_exp1 check: K1 through the new path gives GEMS-RAG's own prompt and pictures
  5. run_exp1 price: token counts, the cost sums
  6. run_exp1 run: the budget stop, the records, resuming, only K2-K6
  7. pictures: JPEG copies over 3.7 MB, smaller copies above 20 pictures
  8. compare40/run_exp1_grace.sh with stand-in sbatch and squeue (needs the new files committed)

    python3 -I tests/test_exp1.py
"""
import hashlib
import json
import os
import pickle
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "compare40" / "exp1_build.py"
RUNNER = REPO / "compare40" / "run_exp1.py"
ok = 0


def check(c, what):
    global ok
    if not c:
        raise SystemExit(f"FAILED: {what}")
    ok += 1
    print(f"  ok  {what}")


def sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


def run(args, env, driver=None):
    """One step in its own process (the two steps use two different `mrag` packages)."""
    cmd = [sys.executable, "-I", "-c", driver, *args] if driver else [sys.executable, "-I", *args]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=env["TEST_ROOT"])
    return p.returncode, p.stdout + p.stderr


def jsonl(p):
    return [json.loads(x) for x in Path(p).read_text().splitlines() if x.strip()]


# --------------------------------------------------------------------------- the made-up world
PAGES = list(range(101, 121))
LONG = " ".join(f"word{i}" for i in range(1200))            # about 9,000 characters: never cut
QUESTIONS = {"VQ901": "Which made-up sign rule applies on a made-up road with tapers? "
                      "The second sentence talks about made-up lanes and merging traffic.",
             "VQ902": "Made-up question two?"}
ORDER = {"VQ901": [105, 101] + [p for p in PAGES if p not in (101, 105)], "VQ902": PAGES[::-1]}


def make_world(root: Path):
    from PIL import Image
    sys.path.insert(0, str(REPO))
    from mrag.vine.graph_links import Edge, Node
    base = root / "base"
    vis = base / "compare40_runs" / "visrag"
    (vis / "retrieval_questions_150").mkdir(parents=True)
    (vis / "pages").mkdir()
    (base / "figures").mkdir()
    (base / "vine_data").mkdir()
    (base / "mmrag_cache_v3").mkdir()
    (root / "questions150").mkdir()
    (root / "questions150" / "questions_150.json").write_text(json.dumps(QUESTIONS))
    with open(vis / "retrieval_questions_150" / "retrieval.jsonl", "w") as w:
        for q, order in ORDER.items():
            w.write(json.dumps({"question_id": q, "question_sha256": sha(QUESTIONS[q]),
                                "top_pages": [{"rank": i, "page_pdf": p, "page_printed": str(p - 100), "score": 1 - i / 100}
                                              for i, p in enumerate(order, 1)]}) + "\n")
    (vis / "retrieval_questions_150" / "retrieval_manifest.json").write_text(json.dumps({"save_top": 20, "dry_run": False}))
    (vis / "pages_questions_150_p20.json").write_text(json.dumps({
        q: {"question": QUESTIONS[q], "figures": [],
            "chunks": [{"chunk_id": f"Page {p - 100}", "page_pdf": p, "page_printed": str(p - 100),
                        "text": f"FULL TEXT OF PAGE {p}\nline two of page {p}"} for p in order]}
        for q, order in ORDER.items()}))
    for p in PAGES:
        Image.new("RGB", (30, 40), (p, 0, 0)).save(vis / "pages" / f"page_{p:04d}.png")
    for name, color in (("figure_2B-1_p0105.png", 1), ("table_2B-1_p0101.png", 2), ("figure_9Z-9_p0130.png", 3),
                        ("table_2C-1_p0101.png", 4), ("table_2C-1_p0102.png", 5), ("table_9Z-1_p0130.png", 6),
                        ("table_2C-1_p0130.png", 7)):
        Image.new("RGB", (50, 20), (0, color, 0)).save(base / "figures" / name)
    colab = "/content/drive/MyDrive/Beyond_RAG/figures/"
    figs = [{"figure_id": "Figure 2B-1", "page_pdf": "105", "page_printed": "5", "caption": "Figure 2B-1. Made-up figure",
             "image_path": colab + "figure_2B-1_p0105.png"},
            {"figure_id": "Table 2B-1", "page_pdf": "101", "page_printed": "1", "caption": "Table 2B-1. Made-up table",
             "image_path": colab + "table_2B-1_p0101.png"},
            {"figure_id": "Figure 9Z-9", "page_pdf": "130", "page_printed": "30", "caption": "Figure 9Z-9. Not retrieved",
             "image_path": colab + "figure_9Z-9_p0130.png"},
            {"figure_id": "Table 2C-1", "page_pdf": "101", "page_printed": "1", "sheet": 1, "sheet_of": 2,
             "caption": "Table 2C-1. Two sheets (Sheet 1 of 2)", "image_path": colab + "table_2C-1_p0101.png"},
            {"figure_id": "Table 2C-1", "page_pdf": "102", "page_printed": "2", "sheet": 2, "sheet_of": 2,
             "caption": "Table 2C-1. Two sheets (Sheet 2 of 2)", "image_path": colab + "table_2C-1_p0102.png"},
            {"figure_id": "Table 2C-1", "page_pdf": "130", "page_printed": "30", "sheet": 3, "sheet_of": 3,
             "caption": "Table 2C-1. Two sheets (Sheet 3 of 3)", "image_path": colab + "table_2C-1_p0130.png"},
            {"figure_id": "Table 9Z-1", "page_pdf": "130", "page_printed": "30", "caption": "Table 9Z-1. Far",
             "image_path": colab + "table_9Z-1_p0130.png"}]
    (base / "mmrag_cache_v3" / "figures.jsonl").write_text("".join(json.dumps(f) + "\n" for f in figs))

    def chunk(cid, page, ctype, ordinal, text, source="paragraph", lead=None, sec="2B.01"):
        return {"chunk_id": cid, "part": "Part 2 Signs", "section_id": sec, "section_title": "Made-up Section",
                "content_type": ctype, "ordinal": str(ordinal), "page_pdf": str(page), "page_printed": str(page - 100),
                "text": text, "source": source, "lead_in": lead if lead else "None"}
    chunks = [chunk("C1", 101, "Standard", 1, "First standard sentence. " + LONG),
              chunk("C2", 101, "Guidance", 2, "A guidance sentence that names Paragraph 1."),
              chunk("TN1", 101, "Support", 1, "Table note one.", source="table_note"),
              chunk("C3", 105, "Option", 3, "an item that may be used.", source="list_item", lead="The lead-in says:"),
              chunk("C4", 105, "Support", 4, "* A note on column X.", source="figure_note"),
              chunk("C5", 130, "Standard", 1, "Not on a retrieved page.", sec="2B.09")]
    rows = [{"chunk_id": "vine:trow:Table 2B-1#s1r0", "content_type": "TableRow", "part": "Part 2 Signs",
             "section_id": "2B.01", "section_title": "Made-up Section", "page_pdf": "101", "parent_id": "figure:Table 2B-1",
             "text": "Table 2B-1. Made-up table. Sign: Stop; Size: 30 x 30", "graph_node": "trow:Table 2B-1#s1r0",
             "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:trow:Table 2B-1#s1r1", "content_type": "TableRow", "part": "Part 2 Signs",
             "section_id": "2B.01", "section_title": "Made-up Section", "page_pdf": "None", "parent_id": "figure:Table 2B-1",
             "text": "Table 2B-1. Made-up table. Sign: Yield; Size: 36 x 36", "graph_node": "trow:Table 2B-1#s1r1",
             "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:trow:Table 9Z-1#s1r0", "content_type": "TableRow", "part": "Part 9", "section_id": "9Z.01",
             "section_title": "Far", "page_pdf": "130", "parent_id": "figure:Table 9Z-1", "text": "Far row",
             "graph_node": "trow:Table 9Z-1#s1r0", "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:trow:Table 2C-1#s1r0", "content_type": "TableRow", "part": "Part 2 Signs",
             "section_id": "2C.01", "section_title": "Two-sheet Section", "page_pdf": "101", "parent_id": "figure:Table 2C-1",
             "text": "Table 2C-1. Two sheets. Item: SHEET ONE ROW", "graph_node": "trow:Table 2C-1#s1r0",
             "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:trow:Table 2C-1#s2r0", "content_type": "TableRow", "part": "Part 2 Signs",
             "section_id": "2C.01", "section_title": "Two-sheet Section", "page_pdf": "101", "parent_id": "figure:Table 2C-1",
             "text": "Table 2C-1. Two sheets. Item: SHEET TWO ROW", "graph_node": "trow:Table 2C-1#s2r0",
             "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:trow:Table 2C-1#s3r0", "content_type": "TableRow", "part": "Part 2 Signs",
             "section_id": "2C.01", "section_title": "Two-sheet Section", "page_pdf": "101", "parent_id": "figure:Table 2C-1",
             "text": "Table 2C-1. Two sheets. Item: SHEET THREE ROW", "graph_node": "trow:Table 2C-1#s3r0",
             "authority": "TABLE: printed in the manual"},
            {"chunk_id": "vine:reading:2B-1#0", "content_type": "FigureReading", "page_pdf": "105",
             "text": "VINE READING TEXT: not the manual's words", "graph_node": "reading:2B-1#0"}]
    (base / "vine_data" / "vine_items.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    N = {}

    def node(nid, kind, section="2B.01", text="", authority=None, pieces=(), ordinal=None):
        N[nid] = Node(id=nid, kind=kind, section=section, text=text, authority=authority, pieces=list(pieces), ordinal=ordinal)
    node("sent:C1#0", "SENTENCE", text="First standard sentence.", authority="STANDARD", ordinal=1)
    node("sent:C1#1", "SENTENCE", text=LONG, authority="STANDARD", ordinal=1)
    node("sent:C2#0", "SENTENCE", text="A guidance sentence that names Paragraph 1.", authority="STANDARD (by heading)", ordinal=7)
    node("chunk:TN1", "CHUNK", text="Table note one.", authority="SUPPORT")
    node("lead:C3", "SENTENCE", text="The lead-in says:", authority="OPTION", ordinal=3)
    node("sent:C3#0", "SENTENCE", text="an item that may be used.", authority="OPTION", ordinal=3)
    node("sent:C4#0", "NOTE", text="* A note on column X.", authority=None)
    node("sent:C5#0", "SENTENCE", text="Not on a retrieved page.", authority="STANDARD", ordinal=1)
    node("trow:Table 2B-1#s1r0", "TABLE_ROW", text="Stop", pieces=["table=Table 2B-1", "sheet=1", "Sign=Stop", "Size=30 x 30"])
    node("trow:Table 2B-1#s1r1", "TABLE_ROW", text="Yield", pieces=["table=Table 2B-1", "sheet=1", "Sign=Yield", "Size=36 x 36"])
    node("trow:Table 9Z-1#s1r0", "TABLE_ROW", section="9Z.01", text="Far", pieces=["table=Table 9Z-1", "Sign=Far"])
    node("trow:Table 2C-1#s1r0", "TABLE_ROW", section="2C.01", text="r", pieces=["table=Table 2C-1", "sheet=1", "Item=SHEET ONE ROW"])
    node("trow:Table 2C-1#s2r0", "TABLE_ROW", section="2C.01", text="r", pieces=["table=Table 2C-1", "sheet=2", "Item=SHEET TWO ROW"])
    node("trow:Table 2C-1#s3r0", "TABLE_ROW", section="2C.01", text="r", pieces=["table=Table 2C-1", "sheet=3", "Item=SHEET THREE ROW"])
    node("figure:Table 2C-1", "TABLE", text="two-sheet table", pieces=["pdf_page=101"])
    node("section:2B.09", "SECTION", section="2B.09", text="FAR SECTION TITLE")
    node("figure:Figure 2B-1", "FIGURE", text="noisy figure text", pieces=["pdf_page=105"])
    node("figure:Table 2B-1", "TABLE", text="noisy table text", pieces=["pdf_page=101"])
    node("figure:Table 2B-1#A", "SUBTABLE", text="Part A of the table")
    node("figure:Figure 9Z-9", "FIGURE", text="far figure", pieces=["pdf_page=130"])
    node("section:2B.01", "SECTION", text="Made-up Section")
    node("signcode:R1-1", "SIGNCODE", text="R1-1")
    node("term:stop line", "TERM", text="stop line")
    node("reading:2B-1#0", "FIGURE_READING", text="VINE READING TEXT")
    node("ruling:1", "ENGINEER_RULING", text="ENGINEER RULING TEXT")
    node("quantity:SPEED", "QUANTITY", text="QUANTITY TYPE TEXT")
    node("class:Size", "CLASS", text="COLUMN CLASS TEXT")
    E = [Edge("sent:C1#0", "REFERS_TO", "figure:Figure 2B-1"), Edge("sent:C1#0", "REFERS_TO", "figure:Figure 9Z-9"),
         Edge("sent:C2#0", "EXCEPTS", "sent:C1#1", "names Paragraph 1"),
         Edge("sent:C1#0", "EXCEPTS", "sent:C2#0", "not in the rule's list; ruled by reading: ENGINEER'S RULING"),
         Edge("sent:C1#0", "REFERS_TO", "sent:C5#0", "names Paragraph 1"), Edge("sent:C2#0", "REFERS_TO", "section:2B.09"),
         Edge("trow:Table 2C-1#s2r0", "ROW_OF", "figure:Table 2C-1"), Edge("trow:Table 2C-1#s3r0", "ROW_OF", "figure:Table 2C-1"),
         Edge("sent:C5#0", "REFERS_TO", "figure:Table 2C-1", "names the table"),
         Edge("sent:C3#0", "ITEM_OF", "lead:C3", "ALL: VINE NOTE ON ITEMS"),
         Edge("figure:Table 2B-1", "NOTE_OF", "chunk:TN1"), Edge("trow:Table 2B-1#s1r0", "ROW_OF", "figure:Table 2B-1"),
         Edge("trow:Table 2B-1#s1r1", "ROW_OF", "figure:Table 2B-1"),
         Edge("trow:Table 2B-1#s1r0", "GOVERNED_BY", "chunk:TN1", "table note Note 1: whole table"),
         Edge("trow:Table 2B-1#s1r0", "GOVERNED_BY", "sent:C4#0", "table note *: column 'Size'"),
         Edge("trow:Table 2B-1#s1r0", "APPLIES_UNDER", "class:Size", "30 x 30"),
         Edge("signcode:R1-1", "HAS_ROW", "trow:Table 2B-1#s1r0"), Edge("trow:Table 2B-1#s1r0", "DEFINED_IN", "section:2B.01"),
         Edge("sent:C1#1", "USES_TERM", "term:stop line"), Edge("sent:C2#0", "REFERS_TO", "section:2B.01"),
         Edge("sent:C2#0", "REFERS_TO", "signcode:R1-1"), Edge("figure:Figure 2B-1", "HAS_READING", "reading:2B-1#0"),
         Edge("ruling:1", "CONFIRMED_BY", "figure:Figure 2B-1"), Edge("sent:C1#0", "MEASURES", "quantity:SPEED"),
         Edge("figure:Table 2B-1#A", "PART_OF", "figure:Table 2B-1"), Edge("sent:C5#0", "REFERS_TO", "section:2B.01")]
    with open(base / "vine_data" / "graph_cache.pkl", "wb") as f:
        pickle.dump((N, E, chunks), f)
    return base


root = Path(tempfile.mkdtemp(prefix="exp1_test_"))
try:
    base = make_world(root)
    exp1 = base / "compare40_runs" / "exp1"
    env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY",)}
    env.update({"SCRATCH": str(root), "MRAG_BASE_DIR": str(base), "MRAG_ENV": "local", "TEST_ROOT": str(root),
                "PYTHONDONTWRITEBYTECODE": "1"})

    print("1. the inputs")
    good = json.loads((root / "questions150" / "questions_150.json").read_text())
    (root / "questions150" / "questions_150.json").write_text(json.dumps({**good, "VQ902": "Another text?"}))
    rc, out = run([str(BUILD), "forms"], env)
    check(rc != 0 and "another question text" in out, "a question text that VisRAG did not retrieve for is refused")
    (root / "questions150" / "questions_150.json").write_text(json.dumps(good))
    pt_file = base / "compare40_runs/visrag/pages_questions_150_p20.json"
    pt = json.loads(pt_file.read_text())
    pt_bad = json.loads(pt_file.read_text())
    pt_bad["VQ901"]["chunks"][0], pt_bad["VQ901"]["chunks"][1] = pt_bad["VQ901"]["chunks"][1], pt_bad["VQ901"]["chunks"][0]
    pt_file.write_text(json.dumps(pt_bad))
    rc, out = run([str(BUILD), "forms"], env)
    check(rc != 0 and "differ from VisRAG's top 20" in out, "page text in another order than VisRAG's is refused")
    pt_file.write_text(json.dumps(pt))

    print("2. the forms")
    rc, out = run([str(BUILD), "forms"], env)
    check(rc == 0 and "K4 is left out" in out, f"forms without a ranking: K1-K3, K5, K6 ({rc}: {out[-300:]})")
    F = {(r["form"], r["question_id"]): r for r in jsonl(exp1 / "forms.jsonl")}
    check(sorted({f for f, _ in F}) == ["K1", "K2", "K3", "K5", "K6"] and len(F) == 10, "five forms for each question")
    k2 = F[("K2", "VQ901")]["evidence_text"]
    check(k2.index("FULL TEXT OF PAGE 105") < k2.index("FULL TEXT OF PAGE 101") < k2.index("FULL TEXT OF PAGE 102")
          and k2.count("(full page text)") == 20, "K2: the 20 pages' full text, in VisRAG's order")
    k3 = F[("K3", "VQ901")]["evidence_text"]
    pos = [k3.index(x) for x in ("The lead-in says: an item that may be used.", "* A note on column X.",
                                 "First standard sentence.", "A guidance sentence", "Table note one.",
                                 "Sign: Stop", "Sign: Yield", "SHEET ONE ROW", "SHEET TWO ROW")]
    check(pos == sorted(pos), "K3: pages in VisRAG's order, the manual's order on a page, rows after the text")
    check("table row — Two-sheet Section (p.2)] (TABLE: printed in the manual)\nTable 2C-1. Two sheets. Item: SHEET TWO ROW" in k3
          and "Table 2C-1 (p.2)" in F[("K3", "VQ901")]["allowed_cites"] and "Table 2C-1 (p.1)" in F[("K3", "VQ901")]["allowed_cites"],
          "a row is on its own sheet's page (vine_items gives the table's first page for every sheet)")
    check(LONG in k3 and LONG in F[("K5", "VQ901")]["evidence_text"], "nothing is cut (a 9,000-character piece is whole)")
    check("Not on a retrieved page" not in k3 and "Far row" not in k3, "K3: nothing from pages that were not retrieved")
    check("[Section 2B.01 Option §3 — Made-up Section (p.5)]" in k3 and "(TABLE: printed in the manual)" in k3,
          "K3: each piece says its section, type, paragraph and printed page")
    check(F[("K3", "VQ901")]["counts"]["pieces"] == 5 and F[("K3", "VQ901")]["counts"]["table_rows"] == 4,
          "K3: 5 pieces and 4 rows (a row with no page of its own is on its sheet's crop page)")
    k5 = F[("K5", "VQ901")]["evidence_text"]
    for bad in ("VINE READING TEXT", "ENGINEER RULING TEXT", "QUANTITY TYPE TEXT", "COLUMN CLASS TEXT", "VINE NOTE ON ITEMS",
                "HAS_ROW", "DEFINED_IN", "APPLIES_UNDER", "MEASURES", "HAS_READING", "noisy figure text"):
        check(bad not in k5, f"K5 leaves out: {bad}")
    lines = k5.splitlines()

    def links_of(prefix):
        i = next(i for i, x in enumerate(lines) if x.startswith("[") and prefix in x)
        out_ = []
        for x in lines[i + 1:]:
            if not x.startswith("  -> "):
                break
            out_.append(x)
        return lines[i], out_
    head, ls = links_of("Table row · Table 2B-1 sheet 1 · p.1: Sign = Stop; Size = 30 x 30")
    check(any(x.startswith("  -> GOVERNED_BY") and "(Support 2B.01 §4)" in x for x in ls) and sum("GOVERNED_BY" in x for x in ls) == 1
          and any(x.startswith("  -> ROW_OF") for x in ls), "K5: a row keeps its own note link and its table; not 'whole table'")
    head, ls = links_of("Sentence · Standard · Section 2B.01 §1 · p.1: First standard sentence.")
    check(any("REFERS_TO" in x and "(Figure 2B-1)" in x and "(Figure 9Z-9)" in x for x in ls),
          "K5: a sentence's references, also to a figure that is not on the pages")
    check(any(x.endswith("Figure 9Z-9 (not on these pages)") for x in lines), "K5: a node off the pages is named, not shown")
    check(any("Figure · Figure 2B-1 · p.5 · [Image 1]: Figure 2B-1. Made-up figure" in x for x in lines),
          "K5: a figure node names its picture and its caption")
    head, ls = links_of("Sentence · Guidance · Section 2B.01 §2 · p.1: A guidance sentence")
    check(any(x.startswith("  -> EXCEPTS") for x in ls), "K5: the manual's type and paragraph (not VINE's label); a named exception kept")
    check("by heading" not in k5 and "Standard · Section 2B.01 §7" not in k5, "K5: VINE's own sentence labels are not shown")
    head, ls = links_of("Sentence · Standard · Section 2B.01 §1 · p.1: First standard sentence.")
    check(not any("EXCEPTS" in x for x in ls) and "ENGINEER" not in k5, "K5: an exception ruled by reading is left out")
    check(any(x.endswith("] Section 2B.09 §1 (not on these pages)") for x in lines) and "Standard 2B.09" not in k5
          and "FAR SECTION TITLE" not in k5 and any(x.endswith("] Section 2B.09") for x in lines)
          and any(x.endswith("] Section 2B.01: Made-up Section") for x in lines),
          "K5: a node off the pages is only named (no type, title or text)")
    check("this rule has an exception: that sentence is the exception to it" in k5, "K5: the legend gives EXCEPTS' direction")
    check(set(F[("K5", "VQ901")]["allowed_cites"]) == set(F[("K3", "VQ901")]["allowed_cites"]),
          "K3 and K5 allow the same citations")
    check(any("Table · Table 2C-1 · p.1 · [Image 3, Image 4]" in x for x in lines), "K5: a table's retrieved sheets show their crops")
    check("SHEET THREE ROW" not in k5 and "SHEET THREE ROW" not in k3 and not any("row of Table 2C-1 (not on these pages)" in x for x in lines),
          "K5: a row of a sheet that was not retrieved is not there, not even as a name")
    check(not any(x.endswith("Section 2B.09 §1 (not on these pages)") and i + 1 < len(lines) and lines[i + 1].startswith("  -> ")
                  for i, x in enumerate(lines)), "K5: a node off the pages has no links of its own")
    check(any(x.startswith("  -> ITEM_OF") for x in lines) and any(x.startswith("  -> EXCEPTS") for x in lines)
          and any(x.startswith("  -> USES_TERM") for x in lines) and any(x.startswith("  -> PART_OF") for x in lines)
          and any(x.startswith("  -> NOTE_OF") for x in lines), "K5: the kept link types are there")
    check("Not on a retrieved page" not in k5 and not any("Section 2B.01" in x and "REFERS_TO" in x and "C5" in x for x in lines),
          "K5: links between nodes that are both off the pages are left out")
    k6 = F[("K6", "VQ901")]["evidence_text"]
    check(k6.startswith(k5) and k6.endswith(k2) and "=== The original text of the retrieved pages ===" in k6,
          "K6: the graph, then the same page text as K2")
    imgs = {f: [i["image_path"] for i in F[(f, "VQ901")]["images"]] for f in ("K2", "K3", "K5", "K6")}
    check(len({tuple(v) for v in imgs.values()}) == 1 and imgs["K2"] == [str(base / "figures" / x) for x in (
        "figure_2B-1_p0105.png", "table_2B-1_p0101.png", "table_2C-1_p0101.png", "table_2C-1_p0102.png")],
          "K2-K6: the same pictures, in page order, found under this machine's folder")
    check(F[("K2", "VQ901")]["visual_lines"][0] == "[Image 1] Figure 2B-1 (p.5): Figure 2B-1. Made-up figure",
          "the picture lines are GEMS-RAG's")
    check("Page 5" in F[("K2", "VQ901")]["allowed_cites"] and "Section 2B.01 Option §3 (p.5)" in F[("K3", "VQ901")]["allowed_cites"]
          and "Table 2B-1 (p.1)" in F[("K3", "VQ901")]["allowed_cites"] and "Figure 2B-1 (p.5)" in F[("K5", "VQ901")]["allowed_cites"]
          and "Page 1" in F[("K6", "VQ901")]["allowed_cites"], "the allowed citations of each form")
    k1 = F[("K1", "VQ902")]
    check(k1["evidence_text"] == "" and k1["visual_lines"][0] == "[Image 1] Page 20 (full page view)"
          and len(k1["images"]) == 20, "K1: the 20 page pictures, as the 814-point run")

    print("3. rank (K4)")
    rank_driver = r'''
import sys, types
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import mrag.embeddings as emb
KIND = sys.argv[2]
class MxbaiRerankV2:
    def rank(self, query, documents, top_k):
        sc = [(i, 2.0 if "Yield" in d else (len(d) % 97) / 97) for i, d in enumerate(documents)]
        sc.sort(key=lambda x: -x[1])
        return [types.SimpleNamespace(index=i, score=s) for i, s in sc[:top_k]]
class CrossEncoder(MxbaiRerankV2):
    pass
def load(self):
    self._model = MxbaiRerankV2() if KIND == "mxbai" else CrossEncoder()
    return self
emb.Reranker.load = load
sys.argv = [sys.argv[3], "rank"]
import runpy
runpy.run_path(sys.argv[0], run_name="__main__")
'''
    rc, out = run([str(REPO), "bge", str(BUILD)], env, rank_driver)
    check(rc != 0 and "would fall back to BGE" in out and not (exp1 / "ranking.jsonl").exists(),
          "the BGE fallback is refused (no ranking written)")
    rc, out = run([str(REPO), "mxbai", str(BUILD)], env, rank_driver)
    check(rc == 0, f"rank with VINE's code and a stand-in reranker ({out[-400:]})")
    R = {r["question_id"]: r for r in jsonl(exp1 / "ranking.jsonl")}
    check(R["VQ901"]["n_views"] == 3 and R["VQ902"]["n_views"] == 1, "views: the question and its informative sentences")
    check(R["VQ901"]["order"][0] == "vine:trow:Table 2B-1#s1r1" and len(R["VQ901"]["order"]) == 9,
          "the order is the reranker's (all 9 pieces, the best first)")
    rc, out = run([str(BUILD), "forms"], env)
    F = {(r["form"], r["question_id"]): r for r in jsonl(exp1 / "forms.jsonl")}
    k4 = F[("K4", "VQ901")]["evidence_text"]
    check(rc == 0 and k4.index("Sign: Yield") < k4.index("Sign: Stop") and sorted(x.strip() for x in k4.split("\n\n")) == sorted(
        x.strip() for x in F[("K3", "VQ901")]["evidence_text"].split("\n\n")), "K4: the same pieces as K3, in the reranker's order")
    rk = json.loads((exp1 / "ranking.jsonl").read_text().splitlines()[0])
    rk["order"] = rk["order"][:-1]
    saved = (exp1 / "ranking.jsonl").read_text()
    (exp1 / "ranking.jsonl").write_text(json.dumps(rk) + "\n" + saved.splitlines()[1] + "\n")
    rc, out = run([str(BUILD), "forms"], env)
    check(rc != 0 and "differ from K3's" in out, "a ranking that lost a piece is refused")
    (exp1 / "ranking.jsonl").write_text(saved)
    run([str(BUILD), "forms"], env)

    print("4. run_exp1 check")
    ref_driver = r'''
import sys, json, hashlib
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1] + "/gems_rag")
from mrag.config import CFG
from mrag.vlm import VLM
CFG.set_answer_style("fewshot")
m = str(CFG.set_vlm_model("claude-sonnet-5-5"))
vlm = VLM(CFG.vlm_model, CFG.vlm_model_fallback)
out = open(sys.argv[2], "w")
for r in [json.loads(x) for x in open(sys.argv[3]) if x.strip()]:
    if r["form"] != "K1":
        continue
    pages = [{"image_path": i["image_path"], "page_printed": i["page_printed"]} for i in r["images"]]
    prompt, imgs = vlm._build_prompt_and_images(r["question"], [], [], pages)
    s = hashlib.sha256(prompt.encode()).hexdigest()
    req = hashlib.sha256((s + "".join(hashlib.sha256(open(p, "rb").read()).hexdigest() for p in imgs)).encode()).hexdigest()
    out.write(json.dumps({"question_id": r["question_id"], "model_id": m, "prompt_sha256": s, "request_sha256": req,
                          "max_new_tokens": CFG.max_new_tokens, "latency_s": 12.0,
                          "api_debug": {"usage": {"input_tokens": 50000, "output_tokens": 1500},
                                        "requested_max_tokens": 16000}}) + "\n")
'''
    reference = base / "compare40_runs/visrag/answers_p20_questions_150.jsonl"
    rc, out = run([str(REPO), str(reference), str(exp1 / "forms.jsonl")], env, ref_driver)
    check(rc == 0 and len(jsonl(reference)) == 2, f"a reference made by GEMS-RAG's own path ({out[-300:]})")
    rc, out = run([str(RUNNER), "check"], env)
    check(rc == 0 and "same prompt + pictures 2/2" in out and "CHECK PASSED" in out and "output limit 16000 tokens" in out,
          f"K1 through run_exp1's path: GEMS-RAG's own prompt and pictures ({out[-300:]})")
    from PIL import Image
    pg = base / "compare40_runs/visrag/pages/page_0110.png"
    Image.new("RGB", (30, 40), (9, 9, 9)).save(pg)
    rc, out = run([str(RUNNER), "check"], env)
    check(rc != 0 and "CHECK FAILED" in out and "pictures False" in out, "a changed page picture is caught")
    Image.new("RGB", (30, 40), (110, 0, 0)).save(pg)

    api_driver = r'''
import sys, json, types, re, hashlib, os
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1] + "/gems_rag")
import mrag.vlm as V
ROOT = os.environ["TEST_ROOT"]
def log(**k):
    with open(os.path.join(ROOT, "api_calls.jsonl"), "a") as f:
        f.write(json.dumps(k) + chr(10))
def size(messages):
    c = messages[0]["content"]
    return sum(1 for x in c if x["type"] == "image") * 1000 + len(c[-1]["text"]) // 4
def count_tokens(model, messages):
    return types.SimpleNamespace(input_tokens=size(messages))
def reply(model, max_tokens, messages):
    text = messages[0]["content"][-1]["text"]
    q = re.findall(r"Question: (.*)", text)[-1]
    cut = q.startswith("Made-up question two") and "SHEET ONE ROW" in text and "[Section" in text and max_tokens == 16000
    req = hashlib.sha256((json.dumps(messages, sort_keys=True) + str(max_tokens)).encode()).hexdigest()[:12]
    return {"id": "msg_test", "type": "message", "role": "assistant", "model": model,
            "stop_reason": "max_tokens" if cut else "end_turn",
            "content": [{"type": "thinking", "thinking": "hidden"}, {"type": "text", "text": f"Direct Answer: made up. {q} [request {req}]"}],
            "usage": {"input_tokens": size(messages), "output_tokens": 16000 if cut else 2000}}
SDK_RULE = os.environ.get("FAKE_SDK_RULE") == "1"
if SDK_RULE:                                     # the anthropic library's rule for long non-streaming calls
    k = types.ModuleType("anthropic._constants")
    k.DEFAULT_TIMEOUT, k.MODEL_NONSTREAMING_TOKENS = "default-timeout", {}
    an = types.ModuleType("anthropic")
    an._constants, an.__version__ = k, "test"
    sys.modules["anthropic"], sys.modules["anthropic._constants"] = an, k
def rule(max_tokens, _limit=None):
    if os.environ.get("FAKE_RULE_BROKEN") == "1":
        raise TypeError("made-up: another signature")
    if max_tokens > 21333:
        raise ValueError("Streaming is strongly recommended for operations that may take longer than 10 minutes")
def create(model, max_tokens, messages):
    if SDK_RULE:
        rule(max_tokens)
    log(kind="message", max_tokens=max_tokens)
    return types.SimpleNamespace(**reply(model, max_tokens, messages))
FB = os.path.join(ROOT, "fake_batches")
os.makedirs(FB, exist_ok=True)
def b_path(bid):
    return os.path.join(FB, bid + ".json")
import datetime
def stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
def b_create(requests):
    if os.environ.get("FAKE_CREATE_FAIL") == "1":
        raise TimeoutError("made-up timeout while sending")
    bid = "msgbatch_%03d" % len(os.listdir(FB))
    json.dump({"requests": requests, "polls": 0, "created_at": stamp()}, open(b_path(bid), "w"))
    log(kind="batch", id=bid, n=len(requests))
    if os.environ.get("FAKE_DOUBLE") == "1":   # as if the library had sent it twice
        b2 = "msgbatch_%03d" % len(os.listdir(FB))
        json.dump({"requests": requests, "polls": 0, "created_at": stamp()}, open(b_path(b2), "w"))
    return {"id": bid, "processing_status": "in_progress", "created_at": stamp()}
def b_retrieve(bid):
    d = json.load(open(b_path(bid)))
    d["polls"] += 1
    json.dump(d, open(b_path(bid), "w"))
    ended = os.environ.get("FAKE_HANG") != "1" and d["polls"] >= 2
    return {"id": bid, "processing_status": "ended" if ended else "in_progress",
            "request_counts": {"processing": 0 if ended else len(d["requests"])}, "ended_at": "2026-12-06T01:00:00Z"}
def b_results(bid):
    for rq in json.load(open(b_path(bid)))["requests"]:
        cid, p = rq["custom_id"], rq["params"]
        if cid == "K5_VQ901_0":
            yield {"custom_id": cid, "result": {"type": "errored", "error": {"type": "api_error"}}}
            continue
        m = reply(**p)
        if cid == "K2_VQ902_0":
            m.update(stop_reason="refusal", content=[])
        yield {"custom_id": cid, "result": {"type": "succeeded", "message": m}}
def b_list(limit=20):
    out = []
    for name in sorted(os.listdir(FB), reverse=True):
        d = json.load(open(os.path.join(FB, name)))
        out.append({"id": name[:-5], "created_at": d["created_at"], "processing_status": "in_progress",
                    "request_counts": {"processing": len(d["requests"])}})
    return iter(out)
batches = types.SimpleNamespace(create=b_create, retrieve=b_retrieve, results=b_results, list=b_list)
client = types.SimpleNamespace(messages=types.SimpleNamespace(count_tokens=count_tokens, create=create, batches=batches))
if SDK_RULE:
    client.timeout, client._calculate_nonstreaming_timeout = "default-timeout", rule
V.VLM.load = lambda self: self
V.VLM._anthropic_client_for = lambda self, m: client
import time
polls = [0]
def sleep(s):
    polls[0] += 1
    if os.environ.get("FAKE_HANG") == "1" and polls[0] > 3:
        raise SystemExit("the job was stopped (made up)")
time.sleep = sleep
sys.argv = [sys.argv[2]] + sys.argv[3:]
import runpy
runpy.run_path(sys.argv[0], run_name="__main__")
'''
    print("5. run_exp1 price")
    rc, out = run([str(REPO), str(RUNNER), "run", "--budget-usd", "5"], env, api_driver)
    check(rc != 0 and "price.json" in out, "run without a price is refused")
    rc, out = run([str(REPO), str(RUNNER), "price"], env, api_driver)
    P = json.loads((exp1 / "price.json").read_text())
    check(rc == 0 and len(P["input_tokens"]) == 10 and len(P["k1_calibration"]) == 2,
          f"price: every (form, question) of K2-K6 counted, K1 compared with the billed run ({out[-300:]})")
    tot = sum(P["input_tokens"].values()) * 2e-6 + 10 * 1500 * 10e-6
    check(abs(P["total_usd_expected"] - tot) < 0.011 and abs(P["total_usd_high"] - (tot + 10 * 1500 * 10e-6)) < 0.011,
          "price: input at $2/M + the 814-point run's mean output at $10/M (high: twice the output)")

    print("6. run_exp1 run")
    one = P["input_tokens"]["K2|VQ901"] * 2e-6 + 1500 * 10e-6
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K1"], env, api_driver)
    check(rc != 0, "run needs a budget")
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K1", "--budget-usd", "9"], env, api_driver)
    check(rc != 0 and "K1 is the 814-point run" in out, "K1 is never run again")
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K2,K3", "--budget-usd", f"{one * 1.5:.4f}"], env, api_driver)
    A2 = jsonl(exp1 / "answers_K2_questions_150.jsonl")
    check(rc == 3 and "STOPPED before K2 VQ902" in out and len(A2) == 1, "the run stops before a call would pass the budget")
    a = A2[0]
    check(a["status"] == "ok" and a["form"] == "K2" and a["cost_usd"] > 0 and a["evidence_sha256"] == F[("K2", "VQ901")]["evidence_sha256"]
          and a["images"] == [i["image_path"] for i in F[("K2", "VQ901")]["images"]] and a["prompt_style"] == "fewshot"
          and QUESTIONS["VQ901"] in a["answer"] and a["sent_via"] == "messages" and a["latency_s"] is not None, "a record: the form, the evidence, the pictures, the cost, the answer")
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K2", "--only", "VQ999", "--budget-usd", "50"], env, api_driver)
    check(rc != 0 and "K2 is not in forms.jsonl" in out, "a form or question not in forms.jsonl stops the run before any call")
    pj = exp1 / "price.json"
    saved_price = pj.read_text()
    pr = json.loads(saved_price)
    del pr["input_tokens"]["K6|VQ902"]
    pj.write_text(json.dumps(pr))
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K3,K6", "--budget-usd", "50"], env, api_driver)
    check(rc != 0 and "no count for K6" in out and not (exp1 / "answers_K3_questions_150.jsonl").exists(),
          "a (form, question) that price.json did not count stops the run before the first call")
    pj.write_text(saved_price)
    rc, out = run([str(REPO), str(RUNNER), "run", "--forms", "K2,K3,K4,K5,K6", "--budget-usd", "50"], env, api_driver)
    check(rc == 0 and "SKIP VQ901" in out and "already spent on Experiment 1 before this run: $" in out,
          f"run again: what is done is skipped, the earlier spending is shown ({out[-300:]})")
    check(all(len(jsonl(exp1 / f"answers_{f}_questions_150.jsonl")) == 2 for f in ("K2", "K3", "K4", "K5", "K6")),
          "every form answered for every question, once")
    a3 = {r["question_id"]: r for r in jsonl(exp1 / "answers_K3_questions_150.jsonl")}["VQ902"]
    two = a3["billed_replies"]
    check(a3["status"] == "ok" and len(two) == 2 and two[0]["output_tokens"] == 16000 and a3["api_debug"]["requested_max_tokens"] == 32000
          and abs(a3["cost_usd"] - sum(u["input_tokens"] * 2e-6 + u["output_tokens"] * 1e-5 for u in two)) < 1e-4,
          "a reply cut off and retried by GEMS-RAG (16k, then 32k): both replies are counted")
    total = sum(r["cost_usd"] for f in ("K2", "K3", "K4", "K5", "K6") for r in jsonl(exp1 / f"answers_{f}_questions_150.jsonl"))
    check(f"Experiment 1 in all ${total:.2f}" in out, "the running total is the sum of what every record was billed")

    print("6b. run_exp1 batch (half price)")

    def calls():
        f_ = root / "api_calls.jsonl"
        return [json.loads(x) for x in f_.read_text().splitlines()] if f_.exists() else []
    n_messages = sum(c["kind"] == "message" for c in calls())
    exp1b = root / "exp1b"
    exp1b.mkdir()
    for name in ("forms.jsonl", "price.json"):
        shutil.copy(exp1 / name, exp1b / name)
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "0.05"],
                  env, api_driver)
    check(rc == 3 and "STOPPED before sending" in out and not any(c["kind"] == "batch" for c in calls()),
          "batch: a round that would pass the budget is not sent")
    hang = dict(env, FAKE_HANG="1")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "50"],
                  hang, api_driver)
    sent1 = [c for c in calls() if c["kind"] == "batch"]
    st = json.loads((exp1b / "batch" / "state.json").read_text())
    check(rc != 0 and len(sent1) == 1 and sent1[0]["n"] == 12 and st["batches"][0]["id"] == sent1[0]["id"]
          and not st.get("submitting"), "batch: 12 requests sent in one batch; its number saved before waiting")
    # as if a job had been stopped while saving the first batch's replies: 5 saved, half a line, not marked collected
    fake = json.loads((root / "fake_batches" / (sent1[0]["id"] + ".json")).read_text())
    rp = exp1b / "batch" / "replies.jsonl"
    with rp.open("w") as w:
        for rq in fake["requests"][:5]:
            f_, q_, n_ = rq["custom_id"].split("_")
            w.write(json.dumps({"form": f_, "question_id": q_, "n": int(n_), "custom_id": rq["custom_id"],
                                "params_sha256": st["batches"][0]["requests"][rq["custom_id"]][3], "batch_id": sent1[0]["id"],
                                "kind": "succeeded", "message": {"id": "m", "type": "message", "role": "assistant",
                                "model": "claude-sonnet-5-5", "stop_reason": "end_turn", "content": [{"type": "text",
                                "text": "PARTLY SAVED"}], "usage": {"input_tokens": 1, "output_tokens": 1}}, "error": None}) + "\n")
        w.write('{"form": "K2", "question_id": "VQ9')
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "50"],
                  env, api_driver)
    reps = jsonl(rp)
    check("dropped an unfinished last line of replies.jsonl" in out and len({x["custom_id"] for x in reps}) == len(reps)
          and sum("PARTLY SAVED" in json.dumps(x) for x in reps) == 5,
          "batch: a job stopped while saving replies: half a line dropped, saved replies kept, none saved twice")
    for name in ("replies.jsonl", "state.json"):                     # the clean case for the checks below
        (exp1b / "batch" / name).unlink()
    for f_ in ("K1", "K2", "K3", "K4", "K5", "K6"):
        (exp1b / f"answers_{f_}_questions_150.jsonl").unlink(missing_ok=True)
    shutil.rmtree(root / "fake_batches")
    (root / "api_calls.jsonl").write_text("")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "50"],
                  hang, api_driver)
    sent1 = [c for c in calls() if c["kind"] == "batch"]
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "50"],
                  env, api_driver)
    sent = [c for c in calls() if c["kind"] == "batch"]
    check(rc == 0 and sent[0] == sent1[0] and len(sent) == 2 and sent[1]["n"] == 6,
          f"batch started again: it waits for the batch already sent (none sent twice); round 2 sends the 6 retries ({out[-500:]})")
    check(sum(c["kind"] == "message" for c in calls()) == 0, "batch: no normal (full-price) call")
    B = {f: {x["question_id"]: x for x in jsonl(exp1b / f"answers_{f}_questions_150.jsonl")} for f in ("K1", "K2", "K3", "K4", "K5", "K6")}
    Rn = {f: {x["question_id"]: x for x in jsonl(exp1 / f"answers_{f}_questions_150.jsonl")} for f in ("K2", "K3", "K4", "K5", "K6")}
    check(all(len(B[f]) == 2 and all(x["status"] == "ok" and x["sent_via"] == "batch" and x["latency_s"] is None for x in B[f].values())
              for f in B), "batch: every form (K1 too) answered for every question")
    check(all(B[f][q]["answer"] == Rn[f][q]["answer"] and B[f][q]["request_sha256"] == Rn[f][q]["request_sha256"]
              for f in Rn for q in Rn[f]), "batch: the same requests as the normal way (each answer names a hash of its request)")
    k3 = B["K3"]["VQ902"]
    check(len(k3["batch_replies"]) == 2 and k3["api_debug"]["requested_max_tokens"] == 32000 and len(k3["billed_replies"]) == 2
          and abs(k3["cost_usd"] - Rn["K3"]["VQ902"]["cost_usd"] / 2) < 1e-4,
          "batch: a reply cut off at 16k is asked again at 32k by GEMS-RAG's own code; both replies at half price")
    k2 = B["K2"]["VQ902"]
    check(k2["attempts"] == 2 and len(k2["batch_replies"]) == 2 and len(k2["billed_replies"]) == 2,
          "batch: a refused reply is tried again (the runner's tries)")
    k5 = B["K5"]["VQ901"]
    check(k5["attempts"] == 2 and [x["kind"] for x in k5["batch_replies"]] == ["errored", "succeeded"]
          and len(k5["billed_replies"]) == 1, "batch: a failed batch request is tried again and not counted as billed")
    total_b = sum(x["cost_usd"] for f in B for x in B[f].values())
    check(f"the batch way spent ${total_b:.2f} (half price)" in out, "batch: the spending printed is what the answers were billed")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1b), "--forms", "K1,K2,K3,K4,K5,K6", "--budget-usd", "50"],
                  env, api_driver)
    check(rc == 0 and len([c for c in calls() if c["kind"] == "batch"]) == 2 and "0 request(s) still to send" in out,
          "batch run again when all is done: nothing is sent")
    exp1c = root / "exp1c"
    (exp1c / "batch").mkdir(parents=True)
    for name in ("forms.jsonl", "price.json"):
        shutil.copy(exp1 / name, exp1c / name)
    (exp1c / "batch" / "state.json").write_text(json.dumps({"batches": [], "submitting": {
        "started_utc": "2026-12-06T00:00:00+00:00", "custom_ids": ["K2_VQ901_0"]}}))
    n_before = len(calls())
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(exp1c), "--forms", "K2", "--budget-usd", "50"], env, api_driver)
    check(rc == 4 and "being sent when the last job ended" in out and "msgbatch_0" in out and len(calls()) == n_before,
          "batch: if a job ended while sending, it stops and lists the batches (nothing sent twice)")

    def fresh(name):
        d = root / name
        d.mkdir()
        for nm in ("forms.jsonl", "price.json"):
            shutil.copy(exp1 / nm, d / nm)
        return d
    sdk = dict(env, FAKE_SDK_RULE="1")
    d_run, d_bat = fresh("exp1d"), fresh("exp1e")
    rc1, out1 = run([str(REPO), str(RUNNER), "run", "--exp1", str(d_run), "--forms", "K3", "--budget-usd", "50"], sdk, api_driver)
    rc2, out2 = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_bat), "--forms", "K3", "--budget-usd", "50"], sdk, api_driver)
    A1 = {x["question_id"]: x for x in jsonl(d_run / "answers_K3_questions_150.jsonl")}
    A2 = {x["question_id"]: x for x in jsonl(d_bat / "answers_K3_questions_150.jsonl")}
    check(A1["VQ902"]["status"] == A2["VQ902"]["status"] == "error" and len(A1["VQ902"]["billed_replies"]) == 3
          and len(A2["VQ902"]["billed_replies"]) == 3 and "Streaming is strongly recommended" in A2["VQ902"]["error"]
          and abs(A2["VQ902"]["cost_usd"] - A1["VQ902"]["cost_usd"] / 2) < 1e-4 and A1["VQ901"]["answer"] == A2["VQ901"]["answer"],
          "the library's rule (no 32k non-streaming call) holds the same in run and batch: same tries, same result")
    n_lines = len(jsonl(d_bat / "answers_K3_questions_150.jsonl"))
    n_b = len([c for c in calls() if c["kind"] == "batch"])
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_bat), "--forms", "K3", "--budget-usd", "50"], sdk, api_driver)
    check(rc == 0 and len(jsonl(d_bat / "answers_K3_questions_150.jsonl")) == n_lines
          and len([c for c in calls() if c["kind"] == "batch"]) == n_b,
          "batch again: an answer that failed its 3 tries is final (not written again, nothing sent)")
    d_open = fresh("exp1f")
    (d_open / "batch").mkdir()
    (d_open / "batch" / "state.json").write_text(json.dumps({"batches": [{"id": "msgbatch_open", "requests": {}}], "submitting": None}))
    rc, out = run([str(REPO), str(RUNNER), "run", "--exp1", str(d_open), "--forms", "K2", "--budget-usd", "50"], env, api_driver)
    check(rc != 0 and "batches of the batch way are still open" in out, "run refuses while batches are open (no paying twice)")
    d_dbl = fresh("exp1g")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_dbl), "--forms", "K2,K2", "--only", "VQ901", "--budget-usd", "50"],
                  dict(env, FAKE_DOUBLE="1"), api_driver)
    st_g = json.loads((d_dbl / "batch" / "state.json").read_text())
    check(rc == 4 and "other batches were made at the same time" in out and len(st_g["batches"]) == 1
          and len(st_g["batches"][0]["requests"]) == 1, "a second batch made by the library's retry is caught; a form named twice is sent once")
    d_fail = fresh("exp1h")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_fail), "--forms", "K2", "--budget-usd", "50"],
                  dict(env, FAKE_CREATE_FAIL="1"), api_driver)
    rc2, out2 = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_fail), "--forms", "K2", "--budget-usd", "50"], env, api_driver)
    check(rc == 4 and "sending a batch failed" in out and rc2 == 4 and "being sent when the last job ended" in out2,
          "a failed send stops, and the next start asks before sending again")
    d_bad = fresh("exp1j")
    rc, out = run([str(REPO), str(RUNNER), "batch", "--exp1", str(d_bad), "--forms", "K2", "--budget-usd", "50"],
                  dict(env, FAKE_SDK_RULE="1", FAKE_RULE_BROKEN="1"), api_driver)
    check(rc != 0 and "refuses a normal request" in out and not (d_bad / "answers_K2_questions_150.jsonl").exists(),
          "a library check that refuses even the normal request stops the batch way before anything (no error answers)")
    d_nl = fresh("exp1i")
    rec0 = jsonl(exp1 / "answers_K2_questions_150.jsonl")[0]
    (d_nl / "answers_K2_questions_150.jsonl").write_text(json.dumps(rec0))      # complete, no newline at the end
    rc, out = run([str(REPO), str(RUNNER), "run", "--exp1", str(d_nl), "--forms", "K2", "--budget-usd", "50"], env, api_driver)
    check(rc == 0 and len(jsonl(d_nl / "answers_K2_questions_150.jsonl")) == 2 and "SKIP VQ901" in out,
          "a last line without its newline is kept whole and not joined to the next")

    print("7. pictures")
    sys.path.insert(0, str(REPO / "compare40"))
    import importlib.util
    spec = importlib.util.spec_from_file_location("run_exp1_mod", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    import random
    rnd = random.Random(1)
    big = root / "big.png"
    Image.frombytes("RGB", (1300, 1300), bytes(rnd.getrandbits(8) for _ in range(1300 * 1300 * 3))).save(big)
    check(big.stat().st_size > 3_700_000, "a made-up picture over 3.7 MB")
    small = root / "small.png"
    Image.new("RGB", (40, 40)).save(small)
    out1 = mod.fit_images([{"image_path": str(big)}, {"image_path": str(small)}], root / "copies")
    check(out1[0]["sent_form"] == "jpeg" and out1[0]["source_image"] == str(big) and out1[1]["image_path"] == str(small)
          and Path(out1[0]["image_path"]).stat().st_size < 3_700_000, "over 3.7 MB: a JPEG copy; the rest as they are")
    wide = root / "wide.png"
    Image.new("RGB", (2500, 300)).save(wide)
    out2 = mod.fit_images([{"image_path": str(wide)}] + [{"image_path": str(small)}] * 20, root / "copies")
    with Image.open(out2[0]["image_path"]) as im:
        check(max(im.size) == 2000 and "over 20 pictures" in out2[0]["why_copy"], "above 20 pictures: a side over 2,000 px is made 2,000")
    out3 = mod.fit_images([{"image_path": str(wide)}] + [{"image_path": str(small)}] * 19, root / "copies")
    check(out3[0]["image_path"] == str(wide), "20 pictures or fewer: no smaller copy")
    check(big.exists() and wide.exists(), "the source pictures are never changed")

    print("8. run_exp1_grace.sh")
    clone = root / "clone"
    p = subprocess.run(["git", "clone", "-q", str(REPO), str(clone)], capture_output=True, text=True)
    p2 = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True)
    subprocess.run(["git", "-C", str(clone), "checkout", "-q", p2.stdout.strip()], capture_output=True)
    if p.returncode or not (clone / "compare40" / "exp1_job.slurm").exists():
        raise SystemExit("FAILED: section 8 needs the new files committed (git clone of this repo has none)")
    sc = root / "gscratch"
    bb = sc / "Beyond_RAG"
    vis2 = bb / "compare40_runs" / "visrag"
    for f in (sc / "questions150" / "questions_150.json", vis2 / "retrieval_questions_150" / "retrieval.jsonl",
              vis2 / "pages_questions_150_p20.json", vis2 / "answers_p20_questions_150.jsonl",
              bb / "vine_data" / "graph_cache.pkl", bb / "vine_data" / "vine_items.jsonl",
              bb / "mmrag_cache_v3" / "figures.jsonl", sc / "vine" / "anthropic_key"):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
    (vis2 / "pages").mkdir()
    (bb / "figures").mkdir()
    (bb / "gems_rag").mkdir()
    py = sc / "vine" / "envs" / "retrieval" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\nexit 0\n")
    py.chmod(0o755)
    stub = root / "stub"
    stub.mkdir()
    (stub / "sbatch").write_text(f"#!/bin/sh\necho \"$* KEY=$ANTHROPIC_API_KEY\" >> {root}/sbatch_calls\necho 4242\n")
    (stub / "squeue").write_text(f"#!/bin/sh\ncat {root}/squeue_out 2>/dev/null\nexit 0\n")
    for x in ("sbatch", "squeue"):
        (stub / x).chmod(0o755)
    genv = {"PATH": f"{stub}:/usr/bin:/bin", "SCRATCH": str(sc), "HOME": str(root), "USER": "tester",
            "ANTHROPIC_API_KEY": "must-not-travel"}

    def grace(*args):
        (root / "sbatch_calls").unlink(missing_ok=True)
        q = subprocess.run(["bash", str(clone / "compare40" / "run_exp1_grace.sh"), *args], capture_output=True,
                           text=True, env=genv, cwd=str(root))
        calls = (root / "sbatch_calls").read_text().splitlines() if (root / "sbatch_calls").exists() else []
        return q.returncode, q.stdout + q.stderr, calls
    rc, out, calls = grace("132692299628", "prepare")
    check(rc == 0 and len(calls) == 2 and "--gres=gpu:a100:1" in calls[0] and "exp1_rank_job.slurm" in calls[0]
          and "--dependency=afterok:4242" in calls[1] and "exp1_job.slurm" in calls[1], f"prepare: rank, then prepare after it ({out[-300:]})")
    check("EXP1_STEP=prepare" in calls[1] and "EXP1_FORMS=K2:K3:K4:K5:K6" in calls[1] and "must-not-travel" not in " ".join(calls) and calls[1].endswith(" KEY="),
          "prepare: the lists travel without commas; this shell's key does not travel")
    (bb / "compare40_runs" / "exp1" / "ranking.jsonl").write_text("x")
    rc, out, calls = grace("132692299628", "prepare")
    check(rc == 0 and len(calls) == 1 and "--dependency" not in calls[0] and "already there" in out,
          "prepare again: a ranking that is there is not made again")
    rc, out, calls = grace("132692299628", "run", "40")
    check(rc != 0 and "price.json" in out and not calls, "run before prepare is refused")
    (bb / "compare40_runs" / "exp1" / "price.json").write_text("{}")
    rc, out, calls = grace("132692299628", "run", "40.5", "K2,K5", "VQ001,VQ002")
    check(rc == 0 and len(calls) == 1 and "EXP1_BUDGET=40.5" in calls[0] and "EXP1_FORMS=K2:K5" in calls[0]
          and "EXP1_ONLY=VQ001:VQ002" in calls[0] and "--partition=medium" in calls[0], "run: budget, forms and questions")
    rc, out, calls8 = grace("132692299628", "batch", "70", "K1,K2,K3,K4,K5,K6")
    check(rc == 0 and len(calls8) == 1 and "EXP1_STEP=batch" in calls8[0] and "--time=24:00:00" in calls8[0]
          and "--job-name=exp1_batch" in calls8[0] and "EXP1_FORMS=K1:K2:K3:K4:K5:K6" in calls8[0] and "EXP1_BUDGET=70" in calls8[0],
          "batch: one CPU job of up to 24 h; it may take K1")
    for bad in (("x", "prepare"), ("132692299628", "run", "9", "K1,K2"), ("132692299628", "batch", "9", "K7"), ("132692299628", "run"), ("132692299628", "run", "ten"), ("132692299628", "run", "9", "K1"),
                ("132692299628", "run", "9", "K2", "VQ1;rm"), ("132692299628", "go")):
        rc, out, calls = grace(*bad)
        check(rc != 0 and not calls, f"refused: {' '.join(bad)}")
    (root / "squeue_out").write_text("777 exp1_run\n")
    rc, out, calls = grace("132692299628", "run", "9")
    check(rc != 0 and "wait for this job" in out and not calls, "another Experiment 1 job running: refused")
finally:
    shutil.rmtree(root, ignore_errors=True)
print(f"\nALL {ok} CHECKS PASSED")
