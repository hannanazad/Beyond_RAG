"""compare40/exp1_build.py -- Experiment 1 (same knowledge, different presentations): the evidence.

    $RETR_ENV/bin/python -I -u compare40/exp1_build.py rank  [--only VQ001,VQ002]   # GPU: K4's order
    $RETR_ENV/bin/python -I -u compare40/exp1_build.py forms [--only VQ001,VQ002]   # CPU: forms.jsonl

The ChatGPT plan's Experiment 1. Every question keeps the SAME source pages: VisRAG's top 20 pages,
the pages of the 814-point run (answers_p20_questions_150.jsonl). The same writer (Sonnet 5.5 with
GEMS-RAG's few-shot prompt, compare40/run_exp1.py) sees them in six forms:

  K1  page pictures          the 20 page images. The 814-point run; built here only to check that
                             run_exp1.py makes exactly that run's prompts. Not run again.
  K2  page text              the full text of the 20 pages, in VisRAG's order.
  K3  pieces, page order     VINE's pieces on those pages: paragraphs, list items (with their
                             lead-in), figure and table notes, and table rows. Pages in VisRAG's
                             order; on a page, the manual's order (the rows of a page after its text).
  K4  pieces, ranked         the same pieces, in the order VINE's reranker gives them for the
                             question (mxbai-rerank-large-v2 with VINE's own ranking code: the whole
                             question and its informative sentences, slots taken in turn). Made by
                             the `rank` step (GPU) into exp1/ranking.jsonl.
  K5  graph                  VINE's graph of those pages: one node for each sentence, note, table
                             row, figure and table on them, the sections, signs and terms they link
                             to, and the typed links (see GRAPH_LEGEND).
  K6  graph + page text      K5, then K2's page text.

K2 to K6 attach the same pictures: every figure and table crop on the 20 pages (mmrag_cache_v3/
figures.jsonl), in page order. So K2 to K6 differ only in the text.

Nothing is cut. Left out on purpose, because they are VINE's own readings and not the manual's words
(the same rule for every form): VINE's figure readings and findings, its quantity types, its
computable rules, the engineer's rulings (also the exception links ruled by reading: only the
exceptions the manual names are kept), and VINE's notes on how list items combine. K5 labels each
sentence with its piece's type and paragraph, as K3 does (not VINE's own label of the sentence). A
node off the 20 pages is only named (e.g. "Section 2B.05 §3 (not on these pages)"), with no type,
title or text, and only as the target of a link from a node on the pages (a node off the pages has
no links of its own here: e.g. the rows of a table's sheets that were not retrieved). A table row is on its own sheet's page (the page of that sheet's crop). Links that only
repeat what a node already says are left out too: a table row's links to its columns, to its sign
and to its section (the row node holds every cell, the sign and the section among them), and
"whole table" note links (the table's own note link says it).

Output (default $SCRATCH/Beyond_RAG/compare40_runs/exp1/):
  ranking.jsonl + ranking_manifest.json   (rank)
  forms.jsonl + forms_manifest.json       (forms): one line per (form, question) with the exact
      evidence text, the picture lines, the allowed citations, the pictures, and counts.
The writer step (run_exp1.py) reads forms.jsonl only; it never sees this file's inputs.
No gold answer, grade or grader file is read by this step.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import pickle
import sys
import time
import types
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
REPO = HERE.parent

FORMS = ("K1", "K2", "K3", "K4", "K5", "K6")
FORM_NAMES = {"K1": "page pictures", "K2": "page text", "K3": "pieces, page order",
              "K4": "pieces, ranked by VINE's reranker", "K5": "graph", "K6": "graph + page text"}
COLAB_BASES = ("/content/drive/MyDrive/Beyond_RAG", "/content/drive/MyDrive/MRAG")

# the graph: what is kept
CONTENT_KINDS = {"SENTENCE", "NOTE", "CHUNK", "TABLE_ROW", "FIGURE", "TABLE", "SUBTABLE"}
ENTITY_KINDS = {"SECTION", "SIGNCODE", "TERM"}
KEEP_RELS = {"REFERS_TO", "EXCEPTS", "ITEM_OF", "NOTE_OF", "GOVERNED_BY", "ROW_OF", "USES_TERM", "PART_OF"}
# an exception link the manual's own words make; the others were ruled by reading (VINE's rulings)
EXCEPTS_FROM_THE_MANUAL = ("names Paragraph", "the exception names the rule")
GRAPH_LEGEND = (
    "Knowledge graph of the retrieved pages. Each [N...] line is one node: a sentence, note, table row,\n"
    "figure or table on these pages, or a section, sign or term they link to. The lines under a node\n"
    "that start with \"->\" are its links to other nodes:\n"
    "  REFERS_TO   the node's text names that section, figure, table, sign or paragraph\n"
    "  EXCEPTS     this rule has an exception: that sentence is the exception to it\n"
    "  ITEM_OF     this list item belongs to that lead-in sentence\n"
    "  NOTE_OF     that note is printed with this figure or table\n"
    "  ROW_OF      this row belongs to that table\n"
    "  GOVERNED_BY that table note applies to a column, cell or mark of this row\n"
    "  USES_TERM   this sentence uses a term that the manual defines\n"
    "  PART_OF     this sub-table is part of that table\n"
)


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def sha_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def blank(v) -> bool:
    return v is None or str(v).strip() in ("", "None", "null")


def as_int(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def jsonl(path: Path) -> list:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# --------------------------------------------------------------------------- inputs

class Data:
    """Everything the forms are made from, checked against each other."""

    def __init__(self, a):
        base = Path(a.base)
        self.paths = {
            "questions": Path(a.questions),
            "retrieval": base / "compare40_runs/visrag/retrieval_questions_150/retrieval.jsonl",
            "retrieval_manifest": base / "compare40_runs/visrag/retrieval_questions_150/retrieval_manifest.json",
            "page_text": base / "compare40_runs/visrag/pages_questions_150_p20.json",
            "graph": base / "vine_data/graph_cache.pkl",
            "items": base / "vine_data/vine_items.jsonl",
            "figures": base / "mmrag_cache_v3/figures.jsonl",
        }
        self.base = base
        self.pages_dir = base / "compare40_runs/visrag/pages"
        for k, p in self.paths.items():
            if not p.is_file():
                raise SystemExit(f"STOPPED: {k} file not found: {p}")
        self.questions = json.loads(self.paths["questions"].read_text(encoding="utf-8"))
        manifest = json.loads(self.paths["retrieval_manifest"].read_text())
        assert not manifest.get("dry_run") and manifest.get("save_top", 0) >= 20, "VisRAG retrieval: not a full run"
        self.ranked = {r["question_id"]: r for r in jsonl(self.paths["retrieval"])}
        self.page_text = json.loads(self.paths["page_text"].read_text(encoding="utf-8"))
        self.ids = [q.strip() for q in (a.only or "").split(",") if q.strip()] or list(self.questions)
        for q in self.ids:
            text = self.questions[q]
            assert q in self.ranked and self.ranked[q]["question_sha256"] == sha(text), \
                f"{q}: VisRAG's retrieval was made for another question text"
            top = self.ranked[q]["top_pages"][:20]
            assert len(top) == 20, f"{q}: fewer than 20 pages"
            pt = self.page_text[q]
            assert pt["question"] == text, f"{q}: the page-text file has another question text"
            assert [int(c["page_pdf"]) for c in pt["chunks"]] == [int(t["page_pdf"]) for t in top], \
                f"{q}: the page-text file's pages differ from VisRAG's top 20"
        # printed page number of every retrieved page
        self.printed = {}
        for r in self.ranked.values():
            for t in r["top_pages"]:
                self.printed[int(t["page_pdf"])] = str(t["page_printed"])

        # VINE's graph and pieces (the graph's own classes are needed to read it)
        sys.path.insert(0, str(REPO))
        import mrag.vine.graph_links  # noqa: F401,E402
        with open(self.paths["graph"], "rb") as f:
            self.N, self.E, chunks = pickle.load(f)
        self.chunks = [c if isinstance(c, dict) else dict(vars(c)) for c in chunks]
        self.chunk_by_id = {c["chunk_id"]: c for c in self.chunks}
        self.chunk_index = {c["chunk_id"]: i for i, c in enumerate(self.chunks)}
        self.rows = [r for r in jsonl(self.paths["items"]) if r.get("content_type") == "TableRow"]
        self.figures = jsonl(self.paths["figures"])
        assert len({r["graph_node"] for r in self.rows}) == len(self.rows) == \
            sum(1 for v in self.N.values() if v.kind == "TABLE_ROW"), "rows: vine_items and the graph disagree"

        # the page of everything. A figure or table is on the pages of its crops (one crop a sheet,
        # figures.jsonl); the graph's own pdf_page is only its first sheet's page.
        crops = collections.defaultdict(list)              # figure id -> [(sheet, page)]
        for f in self.figures:
            p = as_int(f.get("page_pdf"))
            if p is not None and not blank(f.get("figure_id")):
                crops[str(f["figure_id"])].append((as_int(f.get("sheet")), p))
        self.node_pages = {}
        for nid, v in self.N.items():
            if v.kind in ("FIGURE", "TABLE"):
                ps = sorted({p for _s, p in crops.get(nid.split(":", 1)[1], [])})
                ps = ps or [x for x in (as_int(str(p).split("=", 1)[1]) for p in (v.pieces or ())
                                        if str(p).startswith("pdf_page=")) if x]
                if ps:
                    self.node_pages[nid] = ps
        for e in self.E:                                   # a sub-table is on its table's pages
            if e.rel == "PART_OF" and e.dst in self.node_pages:
                self.node_pages[e.src] = self.node_pages[e.dst]

        def sheet_page(table, sheet):
            """The page of one sheet of a table: the crop of that sheet; a table of one crop is on
            its page; else the sheet-th of its crop pages."""
            cs = crops.get(table, [])
            for s, p in cs:
                if s is not None and s == sheet:
                    return p
            pages = sorted({p for _s, p in cs})
            if len(pages) == 1:
                return pages[0]
            if pages and sheet and 1 <= sheet <= len(pages):
                return pages[sheet - 1]
            return None
        # A row's page is its own sheet's page. (vine_items' page_pdf is the table's first page for
        # every sheet, and is missing for some tables.)
        self.row_page, self.row_order, unplaced = {}, {}, []
        for i, r in enumerate(self.rows):
            table = str(r.get("parent_id") or "").replace("figure:", "").split("#")[0]
            cells = dict(str(x).split("=", 1) for x in (self.N[r["graph_node"]].pieces or ()) if "=" in str(x))
            p = sheet_page(table, as_int(cells.get("sheet")) or 1)
            if p is None:
                unplaced.append(r["chunk_id"])
            self.row_page[r["chunk_id"]] = p
            self.row_order[r["chunk_id"]] = i
        if unplaced:
            raise SystemExit(f"STOPPED: {len(unplaced)} table row(s) have no page, e.g. {unplaced[:3]}")
        self.rows_on = collections.defaultdict(list)
        for r in self.rows:
            if self.row_page[r["chunk_id"]] is not None:
                self.rows_on[self.row_page[r["chunk_id"]]].append(r)
        self.chunks_on = collections.defaultdict(list)
        for c in self.chunks:
            p = as_int(c.get("page_pdf"))
            if p is not None:
                self.chunks_on[p].append(c)
        self.figs_on = collections.defaultdict(list)
        for f in self.figures:
            p = as_int(f.get("page_pdf"))
            if p is not None:
                self.figs_on[p].append(f)

    def pages(self, q) -> list:
        return [int(t["page_pdf"]) for t in self.ranked[q]["top_pages"][:20]]

    def image_path(self, recorded: str) -> str:
        """A figure crop recorded on Colab, as the same file under this machine's base folder."""
        s = str(recorded or "")
        for b in COLAB_BASES:
            if s.startswith(b + "/"):
                return str(self.base / s[len(b) + 1:])
        return s

    def pieces(self, q):
        """K3's pieces, in K3's order, and VINE's ranking payload of each."""
        out = []
        for p in self.pages(q):
            out += [("chunk", c["chunk_id"], c) for c in self.chunks_on[p]]   # graph order = manual order
            out += [("row", r["chunk_id"], r) for r in self.rows_on[p]]
        return out

    def figure_crops(self, q):
        out = []
        for p in self.pages(q):
            for f in self.figs_on[p]:
                out.append({"figure_id": f.get("figure_id"), "page_pdf": p, "page_printed": self.printed[p],
                            "caption": f.get("caption") or "", "image_path": self.image_path(f.get("image_path"))})
        return out


# --------------------------------------------------------------------------- the forms

def page_text_block(d: Data, q) -> str:
    out = []
    for c in d.page_text[q]["chunks"]:
        out.append(f"=== Page {c['page_printed']} (full page text) ===\n{c['text'].strip()}\n")
    return "\n".join(out)


def piece_text(d: Data, kind, c) -> tuple:
    """(printed block, allowed citation) of one piece."""
    if kind == "chunk":
        pp = d.printed.get(as_int(c.get("page_pdf")), "?")
        ordinal = "?" if blank(c.get("ordinal")) else c.get("ordinal")
        text = c.get("text") or ""
        if not blank(c.get("lead_in")):
            text = f"{str(c['lead_in']).strip()} {text}".strip()
        head = (f"[Section {c.get('section_id')} {c.get('content_type')} §{ordinal} — "
                f"{c.get('section_title', '')} (p.{pp})]")
        return f"{head}\n{text}", f"Section {c.get('section_id')} {c.get('content_type')} §{ordinal} (p.{pp})"
    pp = d.printed.get(d.row_page[c["chunk_id"]], "?")
    table = str(c.get("parent_id") or "").replace("figure:", "").split("#")[0] or "Table"
    head = f"[Section {c.get('section_id')} table row — {c.get('section_title', '')} (p.{pp})] ({c.get('authority')})"
    return f"{head}\n{c.get('text') or ''}", f"{table} (p.{pp})"


def visuals(crops) -> tuple:
    lines, cites = [], []
    for i, f in enumerate(crops, 1):
        lines.append(f"[Image {i}] {f['figure_id']} (p.{f['page_printed']}): {f['caption']}")
        cites.append(f"{f['figure_id']} (p.{f['page_printed']})")
    return lines, cites


def dedupe(xs) -> list:
    return list(dict.fromkeys(xs))


def pieces_form(d: Data, q, order=None) -> tuple:
    pcs = d.pieces(q)
    if order is not None:
        by_id = {pid: (k, pid, c) for k, pid, c in pcs}
        assert sorted(order) == sorted(by_id), f"{q}: the ranking's pieces differ from K3's"
        pcs = [by_id[pid] for pid in order]
    blocks, cites = [], []
    for kind, _pid, c in pcs:
        b, ct = piece_text(d, kind, c)
        blocks.append(b)
        cites.append(ct)
    return "\n\n".join(blocks) + "\n", cites, {"pieces": sum(k == "chunk" for k, _, _ in pcs),
                                              "table_rows": sum(k == "row" for k, _, _ in pcs)}


def graph_form(d: Data, q, crops) -> tuple:
    pages = d.pages(q)
    rank_of = {p: i for i, p in enumerate(pages)}
    image_of = collections.defaultdict(list)
    for i, f in enumerate(crops, 1):
        image_of[f"figure:{f['figure_id']}"].append(i)

    def page_of(nid, v):
        if v.kind in ("SENTENCE", "NOTE", "CHUNK"):
            c = d.chunk_by_id.get(nid.split(":", 1)[1].split("#")[0])
            return as_int(c.get("page_pdf")) if c else None
        if v.kind == "TABLE_ROW":
            return d.row_page.get(f"vine:{nid}")
        on = [p for p in d.node_pages.get(nid, []) if p in rank_of]
        return min(on, key=rank_of.get) if on else None

    # content nodes on these pages, in K3's order: text, then figures/tables, then rows
    here = {}
    for nid, v in d.N.items():
        if v.kind in CONTENT_KINDS:
            p = page_of(nid, v)
            if p in rank_of:
                if v.kind in ("SENTENCE", "NOTE", "CHUNK"):
                    cid = nid.split(":", 1)[1].split("#")[0]
                    k = nid.split("#")[1] if "#" in nid else "-1"
                    key = (rank_of[p], 0, d.chunk_index[cid], int(k) if k.lstrip("-").isdigit() else 0)
                elif v.kind == "TABLE_ROW":
                    key = (rank_of[p], 2, d.row_order[f"vine:{nid}"], 0)
                else:
                    key = (rank_of[p], 1, 0, 0)
                here[nid] = (key, p)
    links = collections.defaultdict(list)
    others = set()
    n_links = 0
    for e in d.E:
        if e.rel not in KEEP_RELS or e.src not in d.N or e.dst not in d.N:
            continue
        if e.rel == "GOVERNED_BY" and str(e.why).rstrip().split(":", 1)[-1].strip().startswith("whole table"):
            continue
        if e.rel == "EXCEPTS" and not str(e.why).startswith(EXCEPTS_FROM_THE_MANUAL):
            continue                                       # an exception ruled by reading, not named by the manual
        ks, kd = d.N[e.src].kind, d.N[e.dst].kind
        if ks not in CONTENT_KINDS | ENTITY_KINDS or kd not in CONTENT_KINDS | ENTITY_KINDS:
            continue
        if e.src not in here:                          # only the links of the nodes on these pages
            continue
        links[e.src].append((e.rel, e.dst))
        others.update(x for x in (e.src, e.dst) if x not in here)
        n_links += 1
    order = sorted(here, key=lambda n: (here[n][0], n)) + sorted(
        others, key=lambda n: ({"SECTION": 0, "SIGNCODE": 1, "TERM": 2}.get(d.N[n].kind, 3), n))
    short = {nid: f"N{i}" for i, nid in enumerate(order, 1)}

    def chunk_of(nid):
        return d.chunk_by_id[nid.split(":", 1)[1].split("#")[0]]

    def where(nid):
        """(type, section, paragraph) of a sentence, note or table note: the manual's own, from its
        piece, as K3 prints them (not VINE's label of the sentence)."""
        c = chunk_of(nid)
        return c.get("content_type"), c.get("section_id"), "?" if blank(c.get("ordinal")) else c.get("ordinal")

    on_pages = {str(where(n)[1]) for n in here if d.N[n].kind in ("SENTENCE", "NOTE", "CHUNK")}
    on_pages |= {str(d.N[n].section) for n in here if d.N[n].kind == "TABLE_ROW"}

    def label(nid):
        """How a node is named in another node's link line."""
        v = d.N[nid]
        if v.kind in ("SENTENCE", "NOTE", "CHUNK"):
            ctype, sec, o = where(nid)
            return f"{ctype} {sec} §{o}" if nid in here else f"Section {sec} §{o}"
        if v.kind == "TABLE_ROW":
            return f"row of {(dict(str(x).split('=', 1) for x in v.pieces if '=' in str(x))).get('table', 'a table')}"
        if v.kind in ("FIGURE", "TABLE", "SUBTABLE"):
            return nid.split(":", 1)[1]
        if v.kind == "SECTION":
            return f"Section {nid.split(':', 1)[1]}"
        if v.kind == "SIGNCODE":
            return f"sign {v.text}"
        return f"term '{v.text}'"

    def line(nid):
        v, s = d.N[nid], short[nid]
        if nid not in here:
            if v.kind == "SECTION":                       # its title only if it has text on these pages
                sid = nid.split(":", 1)[1]
                return f"[{s}] Section {sid}" + (f": {v.text}" if sid in on_pages else "")
            if v.kind == "SIGNCODE":
                return f"[{s}] Sign {v.text}"
            if v.kind == "TERM":
                return f"[{s}] Term: {v.text}"
            return f"[{s}] {label(nid)} (not on these pages)"
        pp = d.printed.get(here[nid][1], "?")
        if v.kind in ("SENTENCE", "NOTE", "CHUNK"):
            kind = {"SENTENCE": "Sentence", "NOTE": "Note", "CHUNK": "Table note"}[v.kind]
            ctype, sec, o = where(nid)
            return f"[{s}] {kind} · {ctype} · Section {sec} §{o} · p.{pp}: {v.text}"
        if v.kind == "TABLE_ROW":
            kv = [str(x).split("=", 1) for x in v.pieces if "=" in str(x)]
            meta = {k: val for k, val in kv if k in ("table", "sheet")}
            cells = "; ".join(f"{k} = {val}" for k, val in kv if k not in ("table", "sheet"))
            return f"[{s}] Table row · {meta.get('table', '?')} sheet {meta.get('sheet', '?')} · p.{pp}: {cells}"
        if v.kind in ("FIGURE", "TABLE"):
            fid = nid.split(":", 1)[1]
            caps = dedupe(f["caption"] for f in crops if f["figure_id"] == fid) or [str(v.text)]
            imgs = ", ".join(f"Image {i}" for i in image_of.get(nid, []))
            return (f"[{s}] {v.kind.title()} · {fid} · p.{pp}" + (f" · [{imgs}]" if imgs else "")
                    + f": {' / '.join(caps)}")
        return f"[{s}] Sub-table · {nid.split(':', 1)[1]}: {v.text}"

    out, cites = [GRAPH_LEGEND], []
    for nid in order:
        out.append(line(nid))
        by_rel = collections.defaultdict(list)
        for rel, dst in links.get(nid, []):
            by_rel[rel].append(f"{short[dst]} ({label(dst)})")
        for rel in sorted(by_rel):
            out.append(f"  -> {rel} " + ", ".join(dedupe(by_rel[rel])))
        if nid in here:
            v, pp = d.N[nid], d.printed.get(here[nid][1], "?")
            if v.kind in ("SENTENCE", "NOTE", "CHUNK"):
                ctype, sec, o = where(nid)
                cites.append(f"Section {sec} {ctype} §{o} (p.{pp})")
            elif v.kind == "TABLE_ROW":
                cites.append(f"{label(nid)[7:]} (p.{pp})")
    kinds = collections.Counter(d.N[n].kind for n in order)
    counts = {"nodes": len(order), "nodes_on_pages": len(here), "links": n_links,
              "node_kinds": dict(sorted(kinds.items()))}
    return "\n".join(out) + "\n", cites, counts


def build_form(d: Data, q, form, ranking=None) -> dict:
    question = d.questions[q]
    if form == "K1":
        pages = d.ranked[q]["top_pages"][:20]
        images = [{"image_path": str(d.pages_dir / f"page_{int(t['page_pdf']):04d}.png"), "kind": "page",
                   "page_pdf": int(t["page_pdf"]), "page_printed": str(t["page_printed"])} for t in pages]
        vis = [f"[Image {i}] Page {t['page_printed']} (full page view)" for i, t in enumerate(pages, 1)]
        ev, cites, counts = "", [f"Page {t['page_printed']}" for t in pages], {"page_images": 20}
    else:
        crops = d.figure_crops(q)
        images = [{"image_path": f["image_path"], "kind": "figure", "figure_id": f["figure_id"],
                   "page_pdf": f["page_pdf"], "page_printed": f["page_printed"]} for f in crops]
        vis, fig_cites = visuals(crops)
        page_cites = [f"Page {c['page_printed']}" for c in d.page_text[q]["chunks"]]
        if form == "K2":
            ev, cites, counts = page_text_block(d, q), page_cites, {"pages": 20}
        elif form in ("K3", "K4"):
            order = None
            if form == "K4":
                assert ranking is not None and q in ranking, f"{q}: no K4 ranking (run the rank step first)"
                order = ranking[q]["order"]
            ev, cites, counts = pieces_form(d, q, order)
        else:
            ev, cites, counts = graph_form(d, q, crops)
            if form == "K6":
                ev = ev + "\n=== The original text of the retrieved pages ===\n\n" + page_text_block(d, q)
                cites = cites + page_cites
                counts["pages"] = 20
        cites = dedupe(cites + fig_cites)
        counts["figure_images"] = len(images)
    counts["evidence_chars"] = len(ev)
    rec = {"form": form, "form_name": FORM_NAMES[form], "question_id": q, "question": question,
           "question_sha256": sha(question), "evidence_text": ev, "visual_lines": vis,
           "allowed_cites": cites, "images": images, "counts": counts}
    rec["evidence_sha256"] = sha(json.dumps([ev, vis, cites, [i["image_path"] for i in images]]))
    return rec


# --------------------------------------------------------------------------- steps

def cmd_rank(a, d: Data) -> int:
    from mrag.config import CFG                      # VINE's own settings and code
    from mrag.embeddings import Reranker
    from mrag.find_provisions import ProvisionFinder, informative_sentences
    t0 = time.time()
    rr = Reranker(CFG.reranker_model).load()
    model_class = type(rr._model).__name__
    if model_class != "MxbaiRerankV2":
        raise SystemExit(f"STOPPED: VINE's reranker did not load ({model_class}); it would fall back to BGE")
    judge = types.SimpleNamespace(rerank=rr)
    most = int(getattr(CFG, "compile_sentence_queries", 5))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "ranking.jsonl.part"
    with tmp.open("w", encoding="utf-8") as w:
        for i, q in enumerate(d.ids, 1):
            question = d.questions[q]
            pcs = d.pieces(q)
            pool = [pid for _, pid, _ in pcs]
            payloads = {pid: c for _, pid, c in pcs}
            views = [question] + [s for s in informative_sentences(question, most=most) if s != question.strip()]
            chosen, _rankings = ProvisionFinder.rank(judge, views, pool, payloads, len(pool))
            order = [c for c, _s in chosen]
            assert sorted(order) == sorted(pool), f"{q}: the ranking lost pieces"
            w.write(json.dumps({"question_id": q, "question_sha256": sha(question), "n_views": len(views),
                                "pool_sha256": sha(json.dumps(pool)), "order": order,
                                "score_whole_question": {c: round(s, 6) for c, s in chosen}}) + "\n")
            print(f"[{i}/{len(d.ids)}] {q} | {len(pool)} pieces | {len(views)} views | {time.time() - t0:.0f}s",
                  flush=True)
    tmp.replace(out / "ranking.jsonl")
    import importlib.metadata as md
    vers = {}
    for pkg in ("torch", "transformers", "mxbai-rerank"):
        try:
            vers[pkg] = md.version(pkg)
        except Exception:                            # noqa: BLE001
            vers[pkg] = "?"
    (out / "ranking_manifest.json").write_text(json.dumps({
        "step": "rank", "reranker": CFG.reranker_model, "model_class": model_class,
        "sentence_views_most": most, "questions": len(d.ids), "versions": vers,
        "inputs_sha256": {k: sha_file(p)[:16] for k, p in d.paths.items()},
        "finished_utc": now(), "seconds": round(time.time() - t0)}, indent=1))
    print(f"ranking -> {out / 'ranking.jsonl'}")
    return 0


def cmd_forms(a, d: Data) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ranking = None
    rk = out / "ranking.jsonl"
    if rk.is_file():
        ranking = {r["question_id"]: r for r in jsonl(rk)}
        for q in d.ids:
            assert q in ranking and ranking[q]["question_sha256"] == sha(d.questions[q]), f"{q}: ranking mismatch"
    forms = [f for f in FORMS if f != "K4" or ranking is not None]
    if ranking is None:
        print("no ranking.jsonl yet: K4 is left out (run the rank step, then this step again)")
    tmp = out / "forms.jsonl.part"
    missing = set()
    stats = collections.defaultdict(list)
    with tmp.open("w", encoding="utf-8") as w:
        for q in d.ids:
            for f in forms:
                r = build_form(d, q, f, ranking)
                missing.update(i["image_path"] for i in r["images"] if not Path(i["image_path"]).is_file())
                stats[f].append(r["counts"]["evidence_chars"])
                w.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(out / "forms.jsonl")
    (out / "forms_manifest.json").write_text(json.dumps({
        "step": "forms", "forms": forms, "questions": len(d.ids), "missing_images": sorted(missing)[:50],
        "n_missing_images": len(missing), "inputs_sha256": {k: sha_file(p)[:16] for k, p in d.paths.items()},
        "ranking_sha256": sha_file(rk)[:16] if ranking is not None else None,
        "forms_sha256": sha_file(out / "forms.jsonl")[:16], "finished_utc": now()}, indent=1))
    for f in forms:
        v = sorted(stats[f])
        print(f"{f} {FORM_NAMES[f]:34s} text chars: median {v[len(v) // 2]:>8,}  max {v[-1]:>8,}")
    print(f"forms -> {out / 'forms.jsonl'} | sha256 {sha_file(out / 'forms.jsonl')[:12]}")
    if missing:
        print(f"WARNING: {len(missing)} picture file(s) not found, e.g. {sorted(missing)[:3]}")
        return 2
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=("rank", "forms"))
    scratch = os.environ.get("SCRATCH", "")
    ap.add_argument("--base", default=os.environ.get("MRAG_BASE_DIR") or f"{scratch}/Beyond_RAG")
    ap.add_argument("--questions", default=f"{scratch}/questions150/questions_150.json")
    ap.add_argument("--out", default="", help="default BASE/compare40_runs/exp1")
    ap.add_argument("--only", default="", help="comma-separated question ids (a smoke test)")
    a = ap.parse_args()
    a.out = a.out or str(Path(a.base) / "compare40_runs" / "exp1")
    if a.step == "rank":                             # VINE's settings: the HPRC paths, as hprc/env.sh sets
        os.environ.setdefault("MRAG_ENV", "hprc")
        os.environ.setdefault("MRAG_BASE_DIR", a.base)
    d = Data(a)
    print(f"{len(d.ids)} questions | base {d.base} | out {a.out}")
    return cmd_rank(a, d) if a.step == "rank" else cmd_forms(a, d)


if __name__ == "__main__":
    sys.exit(main())
