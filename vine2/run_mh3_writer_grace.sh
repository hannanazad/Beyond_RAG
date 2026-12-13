#!/bin/bash
# vine2/run_mh3_writer_grace.sh -- must-have 3: first answers (drafts) by another open model, on Grace.
#
#   bash vine2/run_mh3_writer_grace.sh ACCOUNT QUESTIONS_FILE MODEL_ID REVISION WRITER_TAG
#
#   MODEL_ID     a Hugging Face model already downloaded into $HF_HUB_CACHE (for example Qwen/Qwen3.5-9B)
#   REVISION     its snapshot folder name (the commit hash printed by the download)
#   WRITER_TAG   short name for the drafts file: answers_<WRITER_TAG>_<question file stem>.jsonl
#   V2_WRITER_ONLY=VQ002,VQ003 (in front): a smoke test on these questions only; the full run later
#                answers the rest (answered questions are not asked again).
# The same plain-RAG writer as Qwen 27B's drafts (compare40/run_qwen_rag.py: VINE's full evidence,
# GEMS-RAG's answer prompt, up to 4 pictures), on 1 A100. No API.
set -euo pipefail
USAGE="usage: bash vine2/run_mh3_writer_grace.sh ACCOUNT QUESTIONS_FILE MODEL_ID REVISION WRITER_TAG"
[ $# -eq 5 ] || { echo "$USAGE"; exit 1; }
ACCT="$1"; QFILE="$(readlink -f -- "$2" || true)"; MID="$3"; REV="$4"; WTAG="$5"
[[ "$ACCT" =~ ^[0-9]+$ ]] || { echo "ACCOUNT must be a number: $ACCT"; exit 1; }
[[ "$WTAG" =~ ^[a-z0-9]+$ ]] || { echo "WRITER_TAG: lower-case letters and digits only"; exit 1; }
[ "$WTAG" != qwen ] || { echo "WRITER_TAG 'qwen' is the 27B writer's own name: choose another"; exit 1; }
[[ "$REV" =~ ^[0-9a-f]{40}$ ]] || { echo "REVISION must be the 40-character snapshot hash"; exit 1; }
[ -s "$QFILE" ] || { echo "no question file: $2"; exit 1; }
[[ "${V2_WRITER_ONLY:-}" =~ ^[A-Za-z0-9_,]*$ ]] || { echo "V2_WRITER_ONLY must be ids separated by commas"; exit 1; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[[ "$QFILE$REPO$MID" != *,* ]] || { echo "the paths must not contain a comma (sbatch --export)"; exit 1; }
source "$REPO/hprc/env.sh"
SNAP="$HF_HUB_CACHE/models--${MID//\//--}/snapshots/$REV"
[ -s "$SNAP/config.json" ] || { echo "the model is not downloaded: $SNAP"; exit 1; }
KQ="$MRAG_BASE_DIR/parser_runs_faster/kq_r4299665_s0c3805.json"
[ -s "$KQ" ] || { echo "VINE's evidence file is missing: $KQ"; exit 1; }
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- vine2 compare40 gems_rag/mrag mrag/vine/vllm_client.py hprc/vine_hprc.py hprc/pin_tuning)" ]; then
    echo "the code is changed locally in $REPO: undo it first, so the run is exactly the pushed code"; exit 1
fi
STEM="$(basename "$QFILE" .json)"; STEM="${STEM//[^A-Za-z0-9_]/_}"     # as run_vine2_grace.sh
LOG="$VINE_HOME/logs"; mkdir -p "$LOG"
sq=$(squeue -h -u "$USER" -o "%i %j") || { echo "squeue failed; try again in a minute"; exit 1; }
! grep -q " vine2_answer_${WTAG}_${STEM}$" <<<"$sq" || { echo "a writer job for these drafts is queued or running:"; grep " vine2_answer_${WTAG}_${STEM}$" <<<"$sq"; exit 1; }
cd "$REPO"
a=$(sbatch --parsable --account="$ACCT" --job-name="vine2_answer_${WTAG}_$STEM" --partition=gpu \
     --export="ALL,VINE_REPO=$REPO,V2_QUESTIONS=$QFILE,V2_STEM=$STEM,V2_KQ=$KQ,V2_IMAGES=4,V2_WRITER_TAG=$WTAG,WRITER_MODEL_ID=$MID,WRITER_REVISION=$REV" \
     --gres=gpu:a100:1 --cpus-per-task=8 --mem=64G --time=08:00:00 \
     --output="$LOG/vine2_answer_${WTAG}_${STEM}_%j.log" vine2/answer_job.slurm)
a="${a%%;*}"
[[ "$a" =~ ^[0-9]+$ ]] || { echo "Slurm did not return a job number. Look with  squeue -u $USER" >&2; exit 1; }
echo "writer job $a ($MID @ ${REV:0:12}, 1 A100, up to 8 h)"
echo "drafts -> $MRAG_BASE_DIR/compare40_runs/vine_rag/answers_${WTAG}_${STEM}.jsonl"
echo "log: $LOG/vine2_answer_${WTAG}_${STEM}_$a.log"
