#!/bin/bash
cd "$(dirname "$0")"
source env.sh >/dev/null 2>&1
squeue -u "$USER" -o "%.10i %.12j %.8T %.10M %.10l" 2>/dev/null
python run_study.py status
echo; echo "Last lines of the job log:"; tail -n 5 $(ls -t logs/*.out 2>/dev/null | head -1) 2>/dev/null
