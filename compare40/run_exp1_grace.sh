#!/bin/bash
# compare40/run_exp1_grace.sh -- Experiment 1 (same knowledge, different presentations) on Grace.
#
#   bash compare40/run_exp1_grace.sh ACCOUNT prepare
#   bash compare40/run_exp1_grace.sh ACCOUNT run BUDGET_USD [FORMS] [ONLY]
#   bash compare40/run_exp1_grace.sh ACCOUNT batch BUDGET_USD [FORMS] [ONLY]
#
#   ACCOUNT     your project account number (Grace: 132692299628)
#   BUDGET_USD  run/batch: the most it may spend on the API, in dollars (it stops before passing it)
#   FORMS       run: comma-separated, from K2,K3,K4,K5,K6 (default all five); batch may add K1
#   ONLY        run/batch: comma-separated question ids, for a small first try (default all 150)
#
# prepare = two jobs:
#   1. rank (1 A100, gpu partition, up to 2 h): VINE's reranker orders each question's pieces (K4).
#      Not submitted when exp1/ranking.jsonl is already there (delete it to rank again).
#   2. prepare (CPU, after job 1 ended without error, up to 2 h): exp1_build.py forms (the evidence of
#      K1-K6), run_exp1.py check (K1 through the new path must give the 814-point run's exact prompts
#      and pictures; no API call), run_exp1.py price (Anthropic's free token counts; no answer is made).
#      Its log ends with the cost of each form. Nothing is paid in these two jobs.
# run = one job (CPU, medium partition, up to 10 h): the answers, one Sonnet 5.5 call a question.
# batch = one job (CPU, medium partition, up to 24 h): the same answers through Anthropic's Message
#   Batches API at half price; it sends, waits and saves. If it is stopped, the same command goes on.
#
# The questions are $SCRATCH/questions150/questions_150.json; the pages are the 814-point VisRAG
# run's (compare40_runs/visrag/). Output: $SCRATCH/Beyond_RAG/compare40_runs/exp1/. No earlier run's
# file is changed. The key is always read from $VINE_HOME/anthropic_key.
set -euo pipefail
USAGE="usage: bash compare40/run_exp1_grace.sh ACCOUNT prepare | ACCOUNT run|batch BUDGET_USD [FORMS] [ONLY]"
[ $# -ge 2 ] || { echo "$USAGE"; exit 1; }
ACCT="$1"; STEP="$2"
[[ "$ACCT" =~ ^[0-9]+$ ]] || { echo "ACCOUNT must be a number: $ACCT"; exit 1; }
BUDGET=""; FORMS="K2,K3,K4,K5,K6"; ONLY=""
case "$STEP" in
    prepare) [ $# -eq 2 ] || { echo "$USAGE"; exit 1; } ;;
    run|batch)
        [ $# -ge 3 ] && [ $# -le 5 ] || { echo "$USAGE"; exit 1; }
        BUDGET="$3"; FORMS="${4:-$FORMS}"; ONLY="${5:-}"
        [[ "$BUDGET" =~ ^[0-9]+(\.[0-9]+)?$ ]] || { echo "BUDGET_USD must be a number of dollars: $BUDGET"; exit 1; }
        if [ "$STEP" = "run" ]; then
            [[ "$FORMS" =~ ^K[2-6](,K[2-6])*$ ]] || { echo "FORMS must be from K2,K3,K4,K5,K6: $FORMS"; exit 1; }
        else
            [[ "$FORMS" =~ ^K[1-6](,K[1-6])*$ ]] || { echo "FORMS must be from K1,K2,K3,K4,K5,K6: $FORMS"; exit 1; }
        fi
        [[ -z "$ONLY" || "$ONLY" =~ ^[A-Za-z0-9_]+(,[A-Za-z0-9_]+)*$ ]] || { echo "ONLY must be ids joined by commas: $ONLY"; exit 1; }
        ;;
    *) echo "$USAGE"; exit 1 ;;
esac
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$REPO" != *,* ]] || { echo "the repo path must not contain a comma: $REPO"; exit 1; }
source "$REPO/hprc/env.sh"
QFILE="$SCRATCH/questions150/questions_150.json"
VIS="$MRAG_BASE_DIR/compare40_runs/visrag"
OUT="$MRAG_BASE_DIR/compare40_runs/exp1"
for f in "$QFILE" "$VIS/retrieval_questions_150/retrieval.jsonl" "$VIS/pages_questions_150_p20.json" \
         "$VIS/answers_p20_questions_150.jsonl" "$MRAG_BASE_DIR/vine_data/graph_cache.pkl" \
         "$MRAG_BASE_DIR/vine_data/vine_items.jsonl" "$MRAG_BASE_DIR/mmrag_cache_v3/figures.jsonl"; do
    [ -s "$f" ] || { echo "missing: $f"; exit 1; }
done
[ -d "$VIS/pages" ] && [ -d "$MRAG_BASE_DIR/figures" ] || { echo "missing: the page pictures ($VIS/pages) or the figure crops ($MRAG_BASE_DIR/figures)"; exit 1; }
[ -x "$RETR_ENV/bin/python" ] || { echo "the retrieval environment is missing: $RETR_ENV"; exit 1; }
[ -d "$REPO/gems_rag/mrag" ] || { echo "the GEMS-RAG copy is missing: $REPO/gems_rag"; exit 1; }
[ -d "$MRAG_BASE_DIR/gems_rag" ] || { echo "GEMS-RAG's data folder is missing: $MRAG_BASE_DIR/gems_rag"; exit 1; }
[ -s "$VINE_HOME/anthropic_key" ] || { echo "no Anthropic key in \$VINE_HOME/anthropic_key"; exit 1; }
GUARDED="compare40/exp1_build.py compare40/run_exp1.py compare40/run_gems_rag.py gems_rag/mrag mrag
         compare40/run_exp1_grace.sh compare40/exp1_rank_job.slurm compare40/exp1_job.slurm"
# shellcheck disable=SC2086
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- $GUARDED)" ]; then
    echo "the Experiment 1 code, VINE or GEMS-RAG is changed locally in $REPO: undo it first (git checkout -- FILE),"
    echo "so the run is exactly the pushed code"; exit 1
fi
for f in compare40/exp1_build.py compare40/run_exp1.py compare40/run_exp1_grace.sh compare40/exp1_rank_job.slurm compare40/exp1_job.slurm; do
    git -C "$REPO" ls-files --error-unmatch "$f" >/dev/null 2>&1 \
        || { echo "$f is not committed in $REPO: pull the pushed code first"; exit 1; }
done
# two of these jobs would write the same files, and pay twice
sq=$(squeue -h -u "$USER" -o "%i %j") || { echo "squeue failed; try again in a minute"; exit 1; }
other=$(grep -E " exp1_" <<<"$sq" || true)
[ -z "$other" ] || { echo "wait for this job to end first:"; echo "$other"; exit 1; }
LOG="$VINE_HOME/logs"; mkdir -p "$LOG" "$OUT"
cd "$REPO"
unset ANTHROPIC_API_KEY                          # the jobs read the key file, never this shell's key
# sbatch --export splits on commas, so the lists travel with ":" (the job turns them back)
EXP="ALL,VINE_REPO=$REPO,EXP1_QUESTIONS=$QFILE,EXP1_STEP=$STEP,EXP1_BUDGET=$BUDGET,EXP1_FORMS=${FORMS//,/:},EXP1_ONLY=${ONLY//,/:}"
if [ "$STEP" = "prepare" ]; then
    DEP=""
    if [ -s "$OUT/ranking.jsonl" ]; then
        echo "1. rank: $OUT/ranking.jsonl is already there, not submitted (delete it to rank again)"
    else
        r=$(sbatch --parsable --account="$ACCT" --job-name="exp1_rank" --partition=gpu \
             --export="$EXP" --gres="gpu:a100:1" --nodes=1 --ntasks=1 --cpus-per-task=8 --mem=64G --time=02:00:00 \
             --output="$LOG/exp1_rank_%j.log" compare40/exp1_rank_job.slurm)
        r="${r%%;*}"
        [[ "$r" =~ ^[0-9]+$ ]] || { echo "Slurm did not return a job number for the ranking. Look with  squeue -u $USER" >&2; exit 1; }
        DEP="--dependency=afterok:$r"
        echo "1. rank (1 A100, up to 2 h): job $r"
        echo "   watch:  tail -f $LOG/exp1_rank_$r.log"
        echo "   (if it fails, Slurm cancels job 2 by itself)"
    fi
    # shellcheck disable=SC2086
    p=$(sbatch --parsable --account="$ACCT" --job-name="exp1_prepare" --partition=medium $DEP --kill-on-invalid-dep=yes \
         --export="$EXP" --nodes=1 --ntasks=1 --cpus-per-task=2 --mem=32G --time=02:00:00 \
         --output="$LOG/exp1_prepare_%j.log" compare40/exp1_job.slurm)
    p="${p%%;*}"
    [[ "$p" =~ ^[0-9]+$ ]] || { echo "Slurm did not return a job number for job 2. Look with  squeue -u $USER" >&2; exit 1; }
    echo "2. prepare: forms, check, price (CPU, ${DEP:+after the ranking, }up to 2 h, no answers, nothing paid): job $p"
    echo "   watch:  tail -f $LOG/exp1_prepare_$p.log"
else
    [ -s "$OUT/price.json" ] || { echo "no $OUT/price.json: run  bash compare40/run_exp1_grace.sh $ACCT prepare  first"; exit 1; }
    HOURS="10:00:00"; [ "$STEP" = "batch" ] && HOURS="24:00:00"
    a=$(sbatch --parsable --account="$ACCT" --job-name="exp1_$STEP" --partition=medium \
         --export="$EXP" --nodes=1 --ntasks=1 --cpus-per-task=1 --mem=16G --time="$HOURS" \
         --output="$LOG/exp1_${STEP}_%j.log" compare40/exp1_job.slurm)
    a="${a%%;*}"
    [[ "$a" =~ ^[0-9]+$ ]] || { echo "Slurm did not return a job number. Look with  squeue -u $USER" >&2; exit 1; }
    echo "$STEP: forms $FORMS${ONLY:+, questions $ONLY}, budget \$$BUDGET (CPU, up to ${HOURS%%:*} h): job $a"
    echo "   watch:  tail -f $LOG/exp1_${STEP}_$a.log"
    echo "   answers -> $OUT/answers_<FORM>_questions_150.jsonl"
fi
