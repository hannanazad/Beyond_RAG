#!/bin/bash
# hprc/run.sh -- submit the VINE run on FASTER: three Slurm jobs, each starting
# only when the one before it finished well.
#
#   bash hprc/run.sh ACCOUNT [GPUS] [FIRST_STAGE]
#   bash hprc/run.sh ACCOUNT GPUS repeat NAME
#   bash hprc/run.sh ACCOUNT 4 probe NAME
#
#   ACCOUNT      your project account number (the `myproject` command shows it)
#   GPUS         A100s for the parse stage (default 8; at most 10)
#   FIRST_STAGE  retrieval (default), parse or execute: start from there
#   repeat NAME  the repeat test: the parse stage only, the 11 DEV questions,
#                into parser_runs_faster/repeat_NAME/ with its own empty model
#                cache (so every reply is a new model call). Then compare:
#                $SCRATCH/vine/envs/retrieval/bin/python hprc/compare_plans.py NAME
#   probe NAME   do servers started separately give the same reply? One job on
#                4 GPUs (hprc/repeat_probe.py, with hprc/pin_tuning); the result
#                is in the last lines of its log, and in parser_runs_faster/probe_NAME/
#
#   VINE_QUESTIONS=FILE bash hprc/run.sh ACCOUNT GPUS pages PAGES_FILE N [FROM]
#   pages        the pages run: the evidence is everything VINE's store holds on the
#                top N pages of each question in PAGES_FILE (VisRAG's retrieval.jsonl),
#                instead of VINE's own retrieval; the questions of FILE only, in a run
#                folder of its own. FROM: retrieval (default), parse or execute.
#                The execute stage stops before any checker call if the plans hold
#                more than VINE_MAX_CHECKS checks (default 2000, about $52).
#
#   VINE_QUESTIONS=FILE bash hprc/run.sh ACCOUNT 1 execute MODE
#   MODE         network or sequential: the network / one-by-one test (S4.4).
#                rerun: the plans run exactly as the plain execute stage runs them,
#                but with a fresh reply cache and files of their own (2 Dec 2026).
#                The execute stage only, on the plans already made: as a network
#                (a wave's checks all see the results as the wave began) or one
#                check at a time in one fixed line. Each mode has its own empty
#                reply cache, exec file and result files, and its own job name
#                and log (vine_execute_MODE_<job>.log). It waits for any VINE
#                retrieval or execute job already queued (the vector store can be
#                open in one job at a time), so both modes can be submitted at once.
#
#   VINE_QUESTIONS=FILE bash hprc/run.sh ACCOUNT GPUS replan NAME ID:ID:... [FROM]
#   replan       the re-plan (2 Dec 2026): the given questions of FILE only (no DEV),
#                planned again with more room for the parser's output (a window of
#                up to 131,072 tokens, at least 98,304; output limit the window minus
#                21,504, with no 49,152 cap; a resumed re-plan asks for the window its
#                first job got), into parser_runs_faster/replan_NAME/ with its own model
#                cache, plans and checker cache; then the plain execute stage on those
#                plans. FROM: parse (default) or execute; never retrieval (the shared
#                Kq is only read). The execute job also waits for any VINE retrieval
#                or execute job already queued (the vector store), and stops before any
#                checker call if the plans hold more than VINE_MAX_CHECKS checks
#                (default 600 here, about $16). Logs: vine_<stage>_replan_<job>.log
#
#   VINE_QUESTIONS=FILE VINE_MAX_CHECKS=N bash hprc/run.sh ACCOUNT 1 exp2 CELL PLANS_FILE
#   exp2         one cell of Experiment 2 (changes_128, 8 Dec 2026): the execute stage only,
#                on the fixed plans of PLANS_FILE ({id: plan record}), in
#                parser_runs_faster/exp2_CELL/ with its own copy of the plans and its own
#                reply cache. The cells (the checker is never the planner of its plans):
#                  V1   Qwen's plans; checker and writer Sonnet 5.5 (as old VINE), local
#                       context, the writer sees every reason
#                  V2   as V1, global context (the question and all of Kq, for every check)
#                  V3   as V1, the oracle plans
#                  V4   as V2, the oracle plans
#                  V7   as V1, the plans of hprc/exp2_plan_api.py (Opus 5.5)
#                  V1f  as V1, but the writer sees reasons of FALSE results only (as before);
#                       reads V1's reply cache, so only the writer is new (run it after V1;
#                       it stops if any checker reply was not in V1's cache)
#                A cell refuses plans made by another planner than its own.
#                VINE_MAX_CHECKS has no default here: give the agreed limit. The job waits for
#                any VINE retrieval or execute job already queued (the vector store).
#
#   retrieval : 1 A100, the retrieval check on 154 DEV cases (the gate) + Kq
#   parse     : GPUS A100s, one parser server on each, the plans
#   execute   : 1 A100, the checkers (Anthropic API) + the answers
#
# A job that stops cancels the jobs after it. Every stage carries on where it
# stopped, so after a fix, submit again from that stage.
set -euo pipefail
ACCT="${1:?usage: bash hprc/run.sh ACCOUNT [GPUS] [FIRST_STAGE]}"
NGPU="${2:-8}"
FIRST="${3:-retrieval}"
REPEAT=""
PROBE=""
PAGES_FILE=""
PAGES=""
EXEC_MODE=""
REPLAN=""
REPLAN_IDS=""
EXP2=""
EXP2_PLANS=""
EXP2_SET=""
if [ "$FIRST" = exp2 ]; then
    EXP2_USAGE="usage: VINE_QUESTIONS=FILE VINE_MAX_CHECKS=N bash hprc/run.sh ACCOUNT 1 exp2 CELL PLANS_FILE"
    EXP2="${4:-}"
    EXP2_PLANS="${5:-}"
    [ -z "${6:-}" ] || { echo "too many arguments"; echo "$EXP2_USAGE"; exit 1; }
    case "$EXP2" in                 # checker, writer, context, writer view, the plans it takes
        V1)  EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 local all qwen" ;;
        V2)  EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 global all qwen" ;;
        V3)  EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 local all oracle" ;;
        V4)  EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 global all oracle" ;;
        V7)  EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 local all api" ;;
        V1f) EXP2_SET="claude-sonnet-5-5 claude-sonnet-5-5 local failed qwen" ;;
        *) echo "CELL must be V1, V2, V3, V4, V7 or V1f"; echo "$EXP2_USAGE"; exit 1 ;;
    esac
    [ -n "$EXP2_PLANS" ] && [ -f "$EXP2_PLANS" ] || { echo "PLANS_FILE: no such file: $EXP2_PLANS"; echo "$EXP2_USAGE"; exit 1; }
    EXP2_PLANS="$(cd "$(dirname "$EXP2_PLANS")" && pwd)/$(basename "$EXP2_PLANS")"
    [ -n "${VINE_QUESTIONS:-}" ] && [ -f "${VINE_QUESTIONS:-}" ] || { echo "set VINE_QUESTIONS to the questions file first"; echo "$EXP2_USAGE"; exit 1; }
    VINE_QUESTIONS="$(cd "$(dirname "$VINE_QUESTIONS")" && pwd)/$(basename "$VINE_QUESTIONS")"
    [[ "${VINE_MAX_CHECKS:-}" =~ ^[0-9]+$ ]] || { echo "set VINE_MAX_CHECKS to the agreed limit of checks (no default for exp2)"; echo "$EXP2_USAGE"; exit 1; }
    [ "$NGPU" = 1 ] || { echo "exp2 runs the execute stage only: GPUS must be 1"; exit 1; }
    FIRST=execute
fi
if [ "$FIRST" = execute ] && [ -z "$EXP2" ] && [ -n "${4:-}" ]; then
    EXEC_MODE="$4"
    case "$EXEC_MODE" in network|sequential|rerun) ;; *) echo "MODE must be network, sequential or rerun: bash hprc/run.sh ACCOUNT 1 execute network|sequential|rerun"; exit 1 ;; esac
    [ -z "${5:-}" ] || { echo "too many arguments: bash hprc/run.sh ACCOUNT 1 execute network|sequential|rerun"; exit 1; }
    [ -n "${VINE_QUESTIONS:-}" ] && [ -f "${VINE_QUESTIONS:-}" ] || { echo "set VINE_QUESTIONS to the questions file first"; exit 1; }
    VINE_QUESTIONS="$(cd "$(dirname "$VINE_QUESTIONS")" && pwd)/$(basename "$VINE_QUESTIONS")"
fi
case "$FIRST" in
    retrieval|parse) [ -z "${4:-}" ] || { echo "a 4th argument is only for: execute network|sequential|rerun, pages, repeat, probe"; exit 1; } ;;
esac
if [ "$FIRST" = pages ]; then
    PAGES_USAGE="usage: VINE_QUESTIONS=FILE bash hprc/run.sh ACCOUNT GPUS pages PAGES_FILE N [retrieval|parse|execute]"
    PAGES_FILE="${4:-}"
    PAGES="${5:-}"
    FIRST="${6:-retrieval}"
    [ -n "$PAGES_FILE" ] && [ -f "$PAGES_FILE" ] || { echo "the pages file is missing: '$PAGES_FILE'"; echo "$PAGES_USAGE"; exit 1; }
    PAGES_FILE="$(cd "$(dirname "$PAGES_FILE")" && pwd)/$(basename "$PAGES_FILE")"
    [[ "$PAGES" =~ ^[1-9][0-9]?$ ]] || { echo "N (pages per question) must be 1 to 99"; echo "$PAGES_USAGE"; exit 1; }
    [ -n "${VINE_QUESTIONS:-}" ] && [ -f "${VINE_QUESTIONS:-}" ] || { echo "set VINE_QUESTIONS to the questions file first"; echo "$PAGES_USAGE"; exit 1; }
    VINE_QUESTIONS="$(cd "$(dirname "$VINE_QUESTIONS")" && pwd)/$(basename "$VINE_QUESTIONS")"
    [[ "${VINE_MAX_CHECKS:-2000}" =~ ^[0-9]+$ ]] || { echo "VINE_MAX_CHECKS must be a whole number"; exit 1; }
    case "$FIRST" in retrieval|parse|execute) ;; *) echo "FROM must be retrieval, parse or execute"; echo "$PAGES_USAGE"; exit 1 ;; esac
fi
if [ "$FIRST" = probe ]; then
    PROBE="${4:-}"
    [[ "$PROBE" =~ ^[A-Za-z0-9_-]{1,40}$ ]] || { echo "usage: bash hprc/run.sh ACCOUNT 4 probe NAME   (NAME: letters, digits, - and _ only)"; exit 1; }
    [ "$NGPU" = 4 ] || { echo "the probe uses exactly 4 GPUs: bash hprc/run.sh ACCOUNT 4 probe $PROBE"; exit 1; }
fi
if [ "$FIRST" = repeat ]; then
    REPEAT="${4:-}"
    [[ "$REPEAT" =~ ^[A-Za-z0-9_-]{1,40}$ ]] || { echo "usage: bash hprc/run.sh ACCOUNT GPUS repeat NAME   (NAME: letters, digits, - and _ only)"; exit 1; }
    [ -z "${VINE_QUESTIONS:-}" ] || { echo "a repeat run makes the DEV plans only -- unset VINE_QUESTIONS first"; exit 1; }
fi
if [ "$FIRST" = replan ]; then
    REPLAN_USAGE="usage: VINE_QUESTIONS=FILE bash hprc/run.sh ACCOUNT GPUS replan NAME ID:ID:... [parse|execute]"
    REPLAN="${4:-}"
    REPLAN_IDS="${5:-}"
    FIRST="${6:-parse}"
    [ -z "${7:-}" ] || { echo "too many arguments"; echo "$REPLAN_USAGE"; exit 1; }
    [[ "$REPLAN" =~ ^[A-Za-z0-9_-]{1,40}$ ]] || { echo "NAME: letters, digits, - and _ only"; echo "$REPLAN_USAGE"; exit 1; }
    REPLAN_IDS="${REPLAN_IDS//,/:}"          # sbatch --export splits at commas, so the ids are joined by ':'
    [[ "$REPLAN_IDS" =~ ^[A-Za-z0-9_-]+(:[A-Za-z0-9_-]+)*$ ]] || { echo "the question ids, joined by ':' (for example VQ025:VQ026)"; echo "$REPLAN_USAGE"; exit 1; }
    case "$FIRST" in parse|execute) ;; *) echo "FROM must be parse or execute (a re-plan never runs the retrieval stage)"; echo "$REPLAN_USAGE"; exit 1 ;; esac
    [ -n "${VINE_QUESTIONS:-}" ] && [ -f "${VINE_QUESTIONS:-}" ] || { echo "set VINE_QUESTIONS to the questions file first"; echo "$REPLAN_USAGE"; exit 1; }
    VINE_QUESTIONS="$(cd "$(dirname "$VINE_QUESTIONS")" && pwd)/$(basename "$VINE_QUESTIONS")"
    [[ "${VINE_MAX_CHECKS:-600}" =~ ^[0-9]+$ ]] || { echo "VINE_MAX_CHECKS must be a whole number"; exit 1; }
fi
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO/hprc/env.sh"

[ -f "$VINE_HOME/.done_models" ] || { echo "the setup has not finished -- run hprc/setup.sh first"; exit 1; }
case "$FIRST" in retrieval|parse|execute|repeat|probe) ;; *) echo "FIRST_STAGE must be retrieval, parse, execute, repeat or probe"; exit 1 ;; esac
if [ -z "$REPEAT$PROBE" ] && [ ! -s "$VINE_HOME/anthropic_key" ] && [ -z "${ANTHROPIC_API_KEY:-}" ]; then
    echo "the Anthropic key is missing; save it once with (it asks for the key, it is not shown):"
    echo '  read -rs -p "Anthropic key: " K; echo; printf "%s" "$K" > $SCRATCH/vine/anthropic_key; chmod 600 $SCRATCH/vine/anthropic_key; unset K'
    exit 1
fi
[ "$NGPU" -ge 1 ] && [ "$NGPU" -le 10 ] || { echo "GPUS must be 1 to 10"; exit 1; }
CPUS=$(( NGPU * 4 )); MEM=$(( NGPU * 24 + 16 )); [ "$MEM" -le 240 ] || MEM=240

cd "$REPO"
LOG="$VINE_HOME/logs"; mkdir -p "$LOG"
# VINE_REPEAT is always set (empty for a normal run), so a value left in this
# shell can never turn a normal run into a repeat run
# (the pages run's settings too: empty for any other run)
EXPORT="ALL,VINE_REPO=$REPO,VINE_QUESTIONS=${VINE_QUESTIONS:-},VINE_PAGES_FILE=$PAGES_FILE,VINE_PAGES=$PAGES"
# (the re-plan's name and question ids too: empty for any other run)
EXPORT="$EXPORT,VINE_REPLAN=$REPLAN,VINE_REPLAN_IDS=$REPLAN_IDS"
# (the network / one-by-one test's mode too: empty for any other run)
EXPORT="$EXPORT,VINE_EXEC_MODE=$EXEC_MODE"
EXPORT="$EXPORT,VINE_MAX_CHECKS=${VINE_MAX_CHECKS:-},VINE_REPEAT=$REPEAT,VINE_PROBE=$PROBE"
# (an Experiment 2 cell's settings too: empty for any other run, so none can leak into one)
read -r X2_CHECKER X2_WRITER X2_CONTEXT X2_REASONS X2_KIND <<< "${EXP2_SET:-}" || true
X2_CACHE=""
[ "$EXP2" != V1f ] || X2_CACHE=V1
EXPORT="$EXPORT,VINE_EXP2=$EXP2,VINE_EXP2_PLANS=$EXP2_PLANS,VINE_CHECKER_MODEL=${X2_CHECKER:-},VINE_WRITER_MODEL=${X2_WRITER:-}"
EXPORT="$EXPORT,VINE_CONTEXT=${X2_CONTEXT:-},VINE_WRITER_REASONS=${X2_REASONS:-},VINE_EXP2_CACHE_FROM=$X2_CACHE"
EXPORT="$EXPORT,VINE_EXP2_PLANS_KIND=${X2_KIND:-}"
NAME_TAG="${EXEC_MODE:+_$EXEC_MODE}"
[ -z "$REPLAN" ] || NAME_TAG="_replan"
[ -z "$EXP2" ] || NAME_TAG="_exp2_$EXP2"
dep=()
submit() {   # stage gpus cpus mem time
    local id
    id=$(sbatch --parsable --account="$ACCT" --job-name="vine_$1$NAME_TAG" --export="$EXPORT,STAGE=$1" \
         --gres="gpu:a100:$2" --cpus-per-task="$3" --mem="$4G" --time="$5" \
         --output="$LOG/vine_$1${NAME_TAG}_%j.log" "${dep[@]}" hprc/vine_job.slurm)
    if ! [[ "$id" =~ ^[0-9]+ ]]; then
        echo "  $1: Slurm did not return a job number. The job may still have been made (a 'Socket timed out'" >&2
        echo "  error can do that): look with  squeue -u $USER  before submitting again." >&2
        exit 1
    fi
    echo "  $1$NAME_TAG: job $id  (log: $LOG/vine_$1${NAME_TAG}_$id.log)" >&2
    dep=(--dependency="afterok:$id" --kill-on-invalid-dep=yes)
    echo "$id"
}
if [ -n "$PROBE" ]; then
    echo "submitting the probe '$PROBE' (account $ACCT, 4 GPUs): 4 servers with the tuning pin, about 25-35 minutes"
    if [ -d "$MRAG_BASE_DIR/parser_runs_faster/probe_$PROBE" ]; then
        echo "probe_$PROBE has been used already -- choose a new NAME"; exit 1
    fi
    submit probe 4 16 112 03:00:00 >/dev/null
    echo
    echo "watch it   : squeue -u $USER"
    echo "read a log : tail -n 30 \$(ls -t $LOG/vine_probe_*.log | head -1)"
    echo "the result is in the last lines of that log, after the line RESULT"
    exit 0
fi
if [ -n "$REPEAT" ]; then
    echo "submitting the repeat test '$REPEAT' (account $ACCT, $NGPU GPUs): the 11 DEV plans again"
    if [ -d "$MRAG_BASE_DIR/parser_runs_faster/repeat_$REPEAT" ]; then
        echo "  note: repeat_$REPEAT already exists -- the job carries on in it. For a new test, use a new NAME."
    fi
    submit parse "$NGPU" "$CPUS" "$MEM" 24:00:00 >/dev/null
    echo
    echo "watch it   : squeue -u $USER"
    echo "read a log : tail -n 20 \$(ls -t $LOG/vine_parse_*.log | head -1)"
    echo "when done  : $SCRATCH/vine/envs/retrieval/bin/python hprc/compare_plans.py $REPEAT"
    exit 0
fi
echo "submitting (account $ACCT, $NGPU GPUs for the parser), from the $FIRST stage:"
[ -z "$PAGES_FILE" ] || echo "  pages run: the top $PAGES pages of each question in $PAGES_FILE"
if [ -n "$EXEC_MODE" ]; then
    echo "  execute mode $EXEC_MODE (fresh reply cache, own files), questions $VINE_QUESTIONS"
    # the vector store (embedded Qdrant) can be open in one job at a time: wait for
    # any VINE retrieval or execute job of this user that is queued or running
    QUEUE=$(squeue -h -u "$USER" -o "%i %j" 2>/dev/null) || {
        echo "could not read the queue (squeue failed): nothing submitted -- try again in a minute"; exit 1; }
    WAIT=$(printf '%s\n' "$QUEUE" | awk '$2 ~ /^vine_(retrieval|execute)/ {print $1}' | paste -sd: -)
    if [ -n "$WAIT" ]; then
        echo "  it starts when job(s) $WAIT end: the vector store can be open in one job at a time"
        dep=(--dependency="afterany:$WAIT")
    fi
fi
EXEC_WAIT=""
if [ -n "$EXP2" ]; then
    echo "  Experiment 2 cell '$EXP2': plans $EXP2_PLANS, questions $VINE_QUESTIONS"
    echo "  checker $X2_CHECKER, writer $X2_WRITER, $X2_CONTEXT context, the writer sees the reasons of $X2_REASONS results"
    echo "  into $MRAG_BASE_DIR/parser_runs_faster/exp2_$EXP2; stops before any checker call above $VINE_MAX_CHECKS checks"
    QUEUE=$(squeue -h -u "$USER" -o "%i %j" 2>/dev/null) || {
        echo "could not read the queue (squeue failed): nothing submitted -- try again in a minute"; exit 1; }
    EXEC_WAIT=$(printf '%s\n' "$QUEUE" | awk '$2 ~ /^vine_(retrieval|execute)/ {print $1}' | paste -sd: -)
    [ -z "$EXEC_WAIT" ] || echo "  it starts only when job(s) $EXEC_WAIT end: the vector store can be open in one job at a time"
fi
if [ -n "$REPLAN" ]; then
    echo "  re-plan '$REPLAN': questions ${REPLAN_IDS//:/ } of $VINE_QUESTIONS"
    echo "  into $MRAG_BASE_DIR/parser_runs_faster/replan_$REPLAN"
    [ ! -d "$MRAG_BASE_DIR/parser_runs_faster/replan_$REPLAN" ] || \
        echo "  note: replan_$REPLAN already exists -- the jobs carry on in it. For a new re-plan, use a new NAME."
    # the execute job opens the vector store (embedded Qdrant), which one job at a time
    # can open: it also waits for any VINE retrieval or execute job queued or running now
    QUEUE=$(squeue -h -u "$USER" -o "%i %j" 2>/dev/null) || {
        echo "could not read the queue (squeue failed): nothing submitted -- try again in a minute"; exit 1; }
    EXEC_WAIT=$(printf '%s\n' "$QUEUE" | awk '$2 ~ /^vine_(retrieval|execute)/ {print $1}' | paste -sd: -)
    [ -z "$EXEC_WAIT" ] || echo "  the execute job starts only when job(s) $EXEC_WAIT end: the vector store can be open in one job at a time"
    echo "  the execute job stops before any checker call if the plans hold more than ${VINE_MAX_CHECKS:-600} checks (VINE_MAX_CHECKS)"
fi
started=0
for st in retrieval parse execute; do
    [ "$st" = "$FIRST" ] && started=1
    [ "$started" = 1 ] || continue
    case "$st" in
        retrieval) submit retrieval 1 8 64 03:00:00 >/dev/null ;;
        parse)     submit parse "$NGPU" "$CPUS" "$MEM" 24:00:00 >/dev/null ;;
        execute)
            if [ -n "$EXEC_WAIT" ]; then
                if [ "${#dep[@]}" -gt 0 ]; then dep=("${dep[0]},afterany:$EXEC_WAIT" --kill-on-invalid-dep=yes)
                else dep=(--dependency="afterany:$EXEC_WAIT"); fi
            fi
            submit execute 1 8 64 10:00:00 >/dev/null ;;
    esac
done
echo
echo "watch them : squeue -u $USER"
echo "read a log : tail -f $LOG/vine_<stage>${NAME_TAG}_<job>.log"
