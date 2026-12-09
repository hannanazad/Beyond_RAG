#!/bin/bash
# hprc/exp2_plan_job.slurm -- Experiment 2, cell V7: VINE's plans made by an API model (changes_128).
# API calls only, so no GPU: 4 CPUs, 32 GB. Submit from the repository folder:
#
#   sbatch --account=ACCOUNT --export=ALL,KQ=<Kq file>,QFILE=<questions file>,NAME=<name>,BUDGET=<dollars> \
#          --output=$SCRATCH/vine/logs/exp2_plan_%j.log hprc/exp2_plan_job.slurm
#
# The plans go to $MRAG_BASE_DIR/parser_runs_faster/exp2plan_NAME/plans.json.
#SBATCH --job-name=exp2_plan
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=32G
#SBATCH --time=08:00:00

set -eo pipefail
REPO="${VINE_REPO:-$SLURM_SUBMIT_DIR}"
source "$REPO/hprc/env.sh"
: "${KQ:?KQ is not set}" "${QFILE:?QFILE is not set}" "${NAME:?NAME is not set}" "${BUDGET:?BUDGET is not set}"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
module load WebProxy                         # the planner calls the Anthropic API
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -s "$VINE_HOME/anthropic_key" ]; then
    ANTHROPIC_API_KEY="$(cat "$VINE_HOME/anthropic_key")"
    export ANTHROPIC_API_KEY
fi
echo "job $SLURM_JOB_ID | exp2 planner | node $(hostname) | $(date '+%Y-%m-%d %H:%M:%S')"
cd "$REPO"
"$RETR_ENV/bin/python" -u "$REPO/hprc/exp2_plan_api.py" --kq "$KQ" --questions "$QFILE" --name "$NAME" --budget "$BUDGET"
