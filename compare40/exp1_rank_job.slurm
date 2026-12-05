#!/bin/bash
# compare40/exp1_rank_job.slurm -- Experiment 1, job 1: VINE's reranker (mxbai-rerank-large-v2, VINE's
# own ranking code) orders each question's pieces on its 20 VisRAG pages; that order is form K4.
# Submitted by compare40/run_exp1_grace.sh prepare. Not meant to be submitted by hand. No API, no proxy.
#SBATCH --job-name=exp1_rank
#SBATCH --nodes=1
#SBATCH --ntasks=1

set -eo pipefail
REPO="${VINE_REPO:-$SLURM_SUBMIT_DIR}"
source "$REPO/hprc/env.sh"
: "${EXP1_QUESTIONS:?submit with compare40/run_exp1_grace.sh}"
unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ANTHROPIC_API_KEY
echo "job $SLURM_JOB_ID | Experiment 1: rank (K4) | node $(hostname) | $(date '+%Y-%m-%d %H:%M:%S')"
echo "repo $REPO at $(git -C "$REPO" rev-parse --short HEAD)"
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- compare40/exp1_build.py mrag)" ]; then
    echo "STOPPED: the Experiment 1 code or VINE is changed locally"; exit 1
fi
echo "questions $EXP1_QUESTIONS | sha256 $(sha256sum "$EXP1_QUESTIONS" | cut -c1-12)"
echo "code sha256: exp1_build.py $(sha256sum "$REPO/compare40/exp1_build.py" | cut -c1-12)"
nvidia-smi -L || true
cd "$REPO"
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PYTHONDONTWRITEBYTECODE=1 \
    "$RETR_ENV/bin/python" -I -u compare40/exp1_build.py rank --questions "$EXP1_QUESTIONS"
echo; echo "rank done | $(date '+%Y-%m-%d %H:%M:%S')"
