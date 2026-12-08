#!/bin/sh
# Rebuild the design1 report's data file from the scores in an experiment folder.
#   docs/reports/design1/build/build.sh [EXPERIMENT_DIR] [DATA_JSON]
# Run from the repository root, after the catalog, authorship and describe runs
# (see the report's Method page). The defaults rebuild the published report.
set -e
EXP=${1:-experiments/design1-all}
OUT=${2:-docs/reports/design1/data.json}
HERE=$(dirname "$0")
for step in report_data fidelity_data dims featured words topwords robustness; do
  echo "== $step"
  python "$HERE/$step.py" "$EXP" "$OUT"
done
