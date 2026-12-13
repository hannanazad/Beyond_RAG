#!/bin/bash
# vine2/run_mh3_check_grace.sh -- must-have 3: one checking run of existing drafts, on Grace (CPU, API).
#
#   bash vine2/run_mh3_check_grace.sh ACCOUNT QUESTIONS_FILE DRAFTS_FILE CHECKER TAG [self] [SEED_CACHE_DIR]
#
#   DRAFTS_FILE  a plain-RAG answers file (compare40 runner format): one writer model in it
#   CHECKER      claude-sonnet-5-5 or claude-opus-5-5
#   TAG          the run folder: $SCRATCH/Beyond_RAG/vine2_runs/TAG (must be new or this run's own)
#   self         the checker checks its own model's drafts (self-verification); "-" for no
#   SEED_CACHE_DIR  optional: a finished run's checker_cache, copied in first (never overwriting),
#                so replies already paid for are read back at no cost. The old run is not touched.
#   V2_ONLY=VQ002,VQ003,... (in front): check only these questions (for example the 60).
# Every checking policy (full, corrections only, additions only; with and without the code guard)
# is written from the same replies: answers_final_clean.md, answers_final_corrections_only.md,
# answers_policy_*.md, and per question in final.jsonl ("policies").
# The job waits for any other vine2 checker job of yours (one at a time).
set -euo pipefail
USAGE="usage: bash vine2/run_mh3_check_grace.sh ACCOUNT QUESTIONS_FILE DRAFTS_FILE CHECKER TAG [self|-] [SEED_CACHE_DIR]"
[ $# -ge 5 ] && [ $# -le 7 ] || { echo "$USAGE"; exit 1; }
ACCT="$1"; QFILE="$(readlink -f -- "$2" || true)"; DRAFTS="$(readlink -f -- "$3" || true)"; CHECKER="$4"; TAG="$5"; SELF="${6:--}"; SEED="${7:-}"
[[ "$ACCT" =~ ^[0-9]+$ ]] || { echo "ACCOUNT must be a number: $ACCT"; exit 1; }
case "$CHECKER" in claude-sonnet-5-5|claude-opus-5-5) ;; *) echo "CHECKER must be claude-sonnet-5-5 or claude-opus-5-5"; exit 1 ;; esac
[[ "$TAG" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || { echo "TAG: letters, digits, _ . - only, starting with a letter or digit"; exit 1; }
[[ "${V2_ONLY:-}" =~ ^[A-Za-z0-9_,]*$ ]] || { echo "V2_ONLY must be ids separated by commas"; exit 1; }
case "$SELF" in self) V2SELF=1 ;; -) V2SELF=0 ;; *) echo "the 6th argument is 'self' or '-'"; exit 1 ;; esac
[ -s "$QFILE" ] || { echo "no question file: $2"; exit 1; }
[ -s "$DRAFTS" ] || { echo "no drafts file: $3"; exit 1; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$QFILE$DRAFTS$REPO" != *,* ]] || { echo "the paths must not contain a comma (sbatch --export): $QFILE $DRAFTS $REPO"; exit 1; }
source "$REPO/hprc/env.sh"
KQ="$MRAG_BASE_DIR/parser_runs_faster/kq_r4299665_s0c3805.json"
[ -s "$KQ" ] || { echo "VINE's evidence file is missing: $KQ"; exit 1; }
[ -s "$VINE_HOME/anthropic_key" ] || { echo "no Anthropic key in \$VINE_HOME/anthropic_key"; exit 1; }
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- vine2 mrag/vine/anthropic_client.py)" ]; then
    echo "the code is changed locally in $REPO: undo it first, so the run is exactly the pushed code"; exit 1
fi
OUT="$MRAG_BASE_DIR/vine2_runs/$TAG"
# the questions, the evidence and the drafts, checked now (not after the queue): check.py's own rules
"$RETR_ENV/bin/python" -I - "$REPO" "$QFILE" "$KQ" "$DRAFTS" "$CHECKER" "$V2SELF" "${V2_ONLY:-}" <<'PY' || exit 1
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from vine2 import check
q = json.load(open(sys.argv[2], encoding="utf-8"))
kq = json.load(open(sys.argv[3], encoding="utf-8"))
ids = [i for i in sys.argv[7].split(",") if i] or list(q)
bad = [i for i in ids if i not in q or i not in kq or kq[i].get("question") != q[i]]
if bad:
    sys.exit(f"STOPPED: no VINE evidence with this exact question text for {len(bad)} ids, e.g. {bad[:5]}")
drafts, writer = check.latest_drafts(Path(sys.argv[4]), "", Path(sys.argv[3]).name, sys.argv[5], q, sys.argv[6] == "1")
have = sum(1 for i in ids if i in drafts)
print(f"drafts by {writer or '(none)'}: {have} of {len(ids)} questions")
if have < 0.95 * len(ids):
    sys.exit("STOPPED: fewer than 95% of these questions have a draft in this file")
PY
# a folder of another run (another drafts file, checker or self-check) is never written to
if [ -s "$OUT/manifest.json" ]; then
    "$RETR_ENV/bin/python" -I - "$OUT/manifest.json" "$DRAFTS" "$CHECKER" "$V2SELF" <<'PY' || exit 1
import json, sys
m = json.load(open(sys.argv[1], encoding="utf-8"))
want = {"drafts_file": sys.argv[2], "checker": sys.argv[3], "self_check": sys.argv[4] == "1"}
got = {"drafts_file": m.get("drafts_file"), "checker": m.get("checker"), "self_check": bool(m.get("self_check"))}
if got != want:
    sys.exit(f"STOPPED: {sys.argv[1]} is another run's folder {got}: choose a new TAG")
PY
fi
if [ -n "$SEED" ]; then
    SEED="$(readlink -f -- "$SEED" || true)"
    [ -d "$SEED" ] || { echo "no such cache folder: $7"; exit 1; }
    mkdir -p "$OUT/checker_cache"
    [ "$SEED" != "$(readlink -f "$OUT/checker_cache")" ] || { echo "the seed is this run's own cache"; exit 1; }
    echo "copying saved replies from $SEED (never overwriting) ..."
    before=$(find "$OUT/checker_cache" -type f | wc -l)
    cp -rn "$SEED"/. "$OUT/checker_cache"/
    after=$(find "$OUT/checker_cache" -type f | wc -l)
    echo "  $((after - before)) replies copied, $after in the cache now"
fi
LOG="$VINE_HOME/logs"; mkdir -p "$LOG"
WAIT=$(squeue -h -u "$USER" -o "%i %j" | awk '$2 ~ /^vine2_check_/ {print $1}' | paste -sd: -)
DEP=""; [ -z "$WAIT" ] || DEP="--dependency=afterany:$WAIT"
echo "drafts $DRAFTS ($(wc -l < "$DRAFTS") lines) | checker $CHECKER | self-check $V2SELF | tag $TAG${V2_ONLY:+ | only $(tr ',' '\n' <<<"$V2_ONLY" | wc -l) questions}"
# shellcheck disable=SC2086
b=$(sbatch --parsable --account="$ACCT" --job-name="vine2_check_$TAG" --partition=medium $DEP \
     --export="ALL,VINE_REPO=$REPO,V2_QUESTIONS=$QFILE,V2_STEM=$TAG,V2_TAG=$TAG,V2_KQ=$KQ,V2_IMAGES=4,V2_DRAFTS=$DRAFTS,V2_CHECKER=$CHECKER,V2_SELF=$V2SELF,V2_NOFALLBACK=1" \
     --nodes=1 --ntasks=1 --cpus-per-task=4 --mem=24G --time=08:00:00 \
     --output="$LOG/vine2_check_${TAG}_%j.log" "$REPO/vine2/check_job.slurm")
b="${b%%;*}"
[[ "$b" =~ ^[0-9]+$ ]] || { echo "Slurm did not return a job number. Look with  squeue -u $USER" >&2; exit 1; }
echo "checker job $b${DEP:+ (waits for $WAIT)} | log: $LOG/vine2_check_${TAG}_$b.log"
