#!/bin/bash
# compare40/exp1_job.slurm -- Experiment 1, CPU jobs. Submitted by compare40/run_exp1_grace.sh.
# Not meant to be submitted by hand.
#   EXP1_STEP=prepare  forms (the evidence), check (K1 = the 814-point run's prompts; no API call),
#                      price (Anthropic's free token counts; no answer is made). Nothing is paid.
#   EXP1_STEP=run      the answers, with the budget EXP1_BUDGET (dollars).
#   EXP1_STEP=batch    the same answers through Anthropic's Message Batches API (half price).
#SBATCH --job-name=exp1
#SBATCH --nodes=1
#SBATCH --ntasks=1

set -eo pipefail
REPO="${VINE_REPO:-$SLURM_SUBMIT_DIR}"
source "$REPO/hprc/env.sh"
: "${EXP1_QUESTIONS:?submit with compare40/run_exp1_grace.sh}"
: "${EXP1_STEP:?submit with compare40/run_exp1_grace.sh}"
FORMS="${EXP1_FORMS//:/,}"
ONLY="${EXP1_ONLY//:/,}"
echo "job $SLURM_JOB_ID | Experiment 1: $EXP1_STEP | node $(hostname) | $(date '+%Y-%m-%d %H:%M:%S')"
echo "repo $REPO at $(git -C "$REPO" rev-parse --short HEAD)"
if [ -n "$(git -C "$REPO" status --porcelain --untracked-files=no -- compare40/exp1_build.py compare40/run_exp1.py compare40/run_gems_rag.py gems_rag/mrag mrag)" ]; then
    echo "STOPPED: the Experiment 1 code, VINE or GEMS-RAG is changed locally"; exit 1
fi
echo "questions $EXP1_QUESTIONS | sha256 $(sha256sum "$EXP1_QUESTIONS" | cut -c1-12)"
echo "code sha256: exp1_build.py $(sha256sum "$REPO/compare40/exp1_build.py" | cut -c1-12) | run_exp1.py $(sha256sum "$REPO/compare40/run_exp1.py" | cut -c1-12)"
export PYTHONDONTWRITEBYTECODE=1
cd "$REPO"
key() {                                     # the key, only for the steps that call the API
    module load WebProxy
    export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
    [ -s "$VINE_HOME/anthropic_key" ] || { echo "no Anthropic key (\$VINE_HOME/anthropic_key)"; exit 1; }
    ANTHROPIC_API_KEY="$(cat "$VINE_HOME/anthropic_key")"
    export ANTHROPIC_API_KEY
}
if [ "$EXP1_STEP" = "prepare" ]; then
    unset ANTHROPIC_API_KEY
    echo; echo "=== forms ==="
    "$RETR_ENV/bin/python" -I -u compare40/exp1_build.py forms --questions "$EXP1_QUESTIONS" \
        || { echo "STOPPED after forms (look above: a missing picture or input)"; exit 1; }
    echo; echo "=== check: K1 through the new path = the 814-point run (no API call) ==="
    "$RETR_ENV/bin/python" -I -u compare40/run_exp1.py check \
        || { echo "STOPPED: the check failed, so no price and no run"; exit 1; }
    echo; echo "=== price: Anthropic's token counts (free; no answer is made) ==="
    key
    "$RETR_ENV/bin/python" -I -u compare40/run_exp1.py price --forms K2,K3,K4,K5,K6
elif [ "$EXP1_STEP" = "run" ] || [ "$EXP1_STEP" = "batch" ]; then
    : "${EXP1_BUDGET:?submit with compare40/run_exp1_grace.sh}"
    # a second answer job would ask (and pay for) the same questions again
    sq=$(squeue -h -u "$USER" -t RUNNING -o "%i %j") || { echo "STOPPED: squeue failed"; exit 1; }
    dup=$(grep -E " exp1_(run|batch)" <<<"$sq" | grep -v "^$SLURM_JOB_ID " || true)
    [ -z "$dup" ] || { echo "STOPPED: another Experiment 1 answer job is running:"; echo "$dup"; exit 1; }
    key
    set +e
    "$RETR_ENV/bin/python" -I -c "import anthropic; print('anthropic library', anthropic.__version__)" || true
    "$RETR_ENV/bin/python" -I -u compare40/run_exp1.py "$EXP1_STEP" --forms "$FORMS" --budget-usd "$EXP1_BUDGET" ${ONLY:+--only "$ONLY"}
    RC=$?
    set -e
    echo; echo "Experiment 1 answers exit $RC | $(date '+%Y-%m-%d %H:%M:%S')"
    exit "$RC"
else
    echo "STOPPED: unknown step $EXP1_STEP"; exit 1
fi
echo; echo "prepare done | $(date '+%Y-%m-%d %H:%M:%S')"
