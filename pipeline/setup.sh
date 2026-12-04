#!/bin/bash
# Run once on the login node:  bash setup.sh
set -e
cd "$(dirname "$0")"
source env.sh
echo "== checking Python, git and two Dafny versions (1-3 min)"
python run_study.py check || { echo "Self-test failed. Send the output above to Claude."; exit 1; }
case "${CC_CLUSTER:-}" in
  nibi|fir)
    echo "== ${CC_CLUSTER} compute nodes have internet: the job downloads what it needs" ;;
  *)
    echo "== ${CC_CLUSTER:-this cluster}: compute nodes may have no internet, so downloading everything here first"
    echo "   (20-40 min). If your connection drops, log back in and run  bash setup.sh  again: it resumes."
    python run_study.py prep ;;
esac
bash submit.sh
