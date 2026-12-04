#!/bin/bash
#SBATCH --job-name=dafny-study
#SBATCH --cpus-per-task=32
#SBATCH --mem-per-cpu=4G
#SBATCH --time=24:00:00
#SBATCH --mail-type=END,FAIL
#SBATCH --output=logs/%x-%j.out
# CPU only on purpose: Dafny and Z3 cannot use a GPU.
cd "$SLURM_SUBMIT_DIR"
source env.sh
python run_study.py all --hours 23
rc=$?
if [ $rc -eq 3 ]; then
  echo "Not finished within this job; resubmitting to continue where it stopped."
  bash submit.sh
fi
