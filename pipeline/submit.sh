#!/bin/bash
# Submits the job with your group's CPU account. Change EMAIL if you want the notice elsewhere.
cd "$(dirname "$0")"
EMAIL="${EMAIL:-hassan13@ualberta.ca}"
ACCTS="$(sacctmgr -nP show assoc where user=$USER format=account 2>/dev/null | sed 's/_[cg]pu$//' | sort -u)"
echo "Your Slurm accounts: $(echo $ACCTS)"
[ -z "${ACCOUNT:-}" ] && ACCOUNT="$(echo "$ACCTS" | grep '^def-' | head -1)"
[ -z "${ACCOUNT:-}" ] && ACCOUNT="$(echo "$ACCTS" | grep '^aip-' | head -1)"   # Vulcan / PAICE clusters
if [ -z "$ACCOUNT" ]; then echo "Could not find an account. Run: ACCOUNT=def-hindle bash submit.sh (or aip-hindle on Vulcan)"; exit 1; fi
mkdir -p logs
n=$(cat logs/submissions 2>/dev/null || echo 0); echo $((n+1)) > logs/submissions
if [ "$n" -ge 6 ]; then echo "Already submitted 6 times; not resubmitting. Check logs/."; exit 1; fi
sbatch --account="$ACCOUNT" --mail-user="$EMAIL" job.sh
echo "Submitted with account $ACCOUNT. You get an email at $EMAIL when it ends. Check progress any time: bash status.sh"
