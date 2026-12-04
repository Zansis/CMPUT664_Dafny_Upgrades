DAFNY UPGRADE STUDY - CLUSTER KIT (Digital Research Alliance of Canada)
======================================================================

Use Nibi (nibi.alliancecan.ca) or Fir (fir.alliancecan.ca) with your def- account: their compute nodes
have internet, so the job downloads everything itself. Vulcan (aip-hindle) also works: setup.sh then
downloads on the login node first (20-40 min), because Vulcan compute nodes have no internet.

The job uses 32 CPU cores. No GPU: Dafny and its Z3 solver run on CPUs only.

STEPS (replace USER with your Alliance username)
------------------------------------------------
1. On your laptop, in the folder where you downloaded the zip:
       scp dafny_cluster_kit.zip USER@nibi.alliancecan.ca:~/scratch/
   (approve the Duo/MFA prompt)

2. Log in, unzip, set up and submit:
       ssh USER@nibi.alliancecan.ca
       cd ~/scratch && unzip -q dafny_cluster_kit.zip && cd dafny_cluster_kit
       bash setup.sh
   setup.sh checks Python and two Dafny versions (1-3 min), then submits the job.
   You can log out after it says "Submitted".

3. Wait for the email (to hassan13@ualberta.ca) that the job ENDED.
   Check progress any time after logging in:
       cd ~/scratch/dafny_cluster_kit && bash status.sh

4. On your laptop, download the results:
       scp "USER@nibi.alliancecan.ca:~/scratch/dafny_cluster_kit/results_*.zip" .

WHAT IS IN results_*.zip
------------------------
report_numbers.md          all headline numbers, tables and tests (start here)
results_by_stratum.csv     break rates per stratum and target, with 95% CIs
classification_sheet.csv   one row per confirmed break: fill in documented / root_cause / repair columns
break_table.csv            every baseline-verified file and its label
bisect.csv                 first failing Dafny release for each break
z3_attribution.csv         Z3 change vs Dafny change
per_repo_latest.csv        per-repo break counts (used for the tests)
perils_mapping.csv         threats-to-validity table for the paper
fig_results.png            figures
runs.csv                   every verifier run (raw data)
repo_status.csv            which sampled repos ran, eligibility, minutes

IF SOMETHING GOES WRONG
-----------------------
- "Could not find your def- account": run  ACCOUNT=def-PROFNAME bash submit.sh
  (the account name is on ccdb.alliancecan.ca under My Account > Group Name).
- Self-test failed: send Claude the output of  bash setup.sh
- Job ran out of time: it resubmits itself (up to 6 times) and continues where it stopped.
- To change sample size or time limits: edit config.json, then  bash submit.sh
- After you fill in classification_sheet.csv, put it back in out/ and run
      source env.sh && python run_study.py report
  to rebuild the tables; your labels are kept.

Scratch space is purged after about 60 days of no use, so download the results zip promptly.
