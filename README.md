# Do Dafny Upgrades Break Existing Proofs?

CMPUT 664 (Formal Verification), Fall 2026. Ziqi Meng, Sean Meyers, Muhammad Shafay Tanveer Hassan.

We take public GitHub repositories that contain Dafny code, freeze each one at a commit, and verify its files
under the Dafny release it was written for (the *baseline*) and under newer releases (a mid-range release and
4.11.0). A file that verifies on the baseline but fails later is a candidate break; it counts only if it fails
under three random seeds at twice the time limit. Every confirmed break is bisected to its first failing
release, re-run with the old Z3 to separate solver changes from Dafny changes, classified by hand, checked
against the release notes, and three of them were repaired by hand.

The report is `report/main.pdf`.

## Repository layout

| Path | What it is |
|---|---|
| `report/` | LaTeX source (`main.tex`, `references.bib`, figure) and the compiled `main.pdf` |
| `pipeline/` | The study pipeline: `dafnystudy.py` (library), `run_study.py` (command line), `report.py` (tables and tests), Slurm scripts for the Alliance clusters, `config.json` |
| `notebook/` | Colab/Jupyter notebook version of the same study (`dafny_upgrade_study.ipynb`) |
| `data/confirmed_repositories.csv` | Sampling frame: 1,925 public repositories with a `.dfy` file (14 Nov 2026) |
| `results/` | Output of the full run on Nibi (22 Nov 2026): `runs.csv` has every verifier run; `report_numbers.md` has every number in the report |
| `classification/` | Manual labels: Ziqi's codebook (`Dafny_Root_Cause_Classification.docx`), Sean's documentation labels (`documented_labels_wip_sean.csv`), the merged sheet and the cause tables |
| `repaired_files/`, `repairs/original_files/`, `repair_log.md` | The three hand repairs, the original files at the studied commits, and the repair log |
| `scripts/` | `analyze_labels.py` (cause and documentation tables), `make_figure.py` (Figure 1), `check_repairs.sh` (re-verifies the repairs) |

## Setup (Linux)

Tested on Ubuntu 22.04/24.04 with Python 3.10 to 3.13.

```bash
sudo apt-get install -y git curl unzip python3 python3-pip libicu-dev
pip install -r requirements.txt
```

Dafny itself is downloaded automatically (official Linux release zips from GitHub). Dafny 3.0 to 3.3 need
OpenSSL 1.1, which newer distributions lack; `pipeline/lib/` contains the Ubuntu 20.04 copies and the pipeline
puts them on the library path. Set `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1` if Dafny complains about ICU.

## Reproducing the results

There are three levels, from fastest to slowest.

**1. Tables from the saved runs (about 1 minute, needs internet for the Dafny release list).**
Rebuilds `report_numbers.md`, `results_by_stratum.csv`, the bisection and Z3 tables and all statistical tests
from `results/runs.csv` without running Dafny:

```bash
mkdir -p pipeline/out && cp results/* pipeline/out/
cd pipeline && python3 run_study.py report && cd ..
diff <(grep -v '^$' pipeline/out/report_numbers.md) <(grep -v '^$' results/report_numbers.md) && echo "identical"
```

Then the label tables (Table 2) and Figure 1:

```bash
python3 scripts/analyze_labels.py     # writes classification/label_tables.md, root_causes.csv, classification_sheet_merged.csv
python3 scripts/make_figure.py        # writes report/fig_first_bad.pdf
```

**2. The three repairs and the solver-option probe (about 15 minutes on 4 cores).**
Clones the two repositories at the studied commits, downloads Dafny 4.1.0, 4.8.1, 4.10.0 and 4.11.0, and verifies
the original and repaired files on each. Results go to `results/repair_check.csv`.

```bash
bash scripts/check_repairs.sh          # CORES=8 bash scripts/check_repairs.sh to use more cores
```

Expected: every original file verifies on its baseline; originals fail on 4.10.0 and/or 4.11.0; every repaired
file verifies on all versions; the unmodified `Power2.dfy` verifies on 4.11.0 only with
`smt.qi.eager_threshold` of 100 or more.

**3. The full study from scratch (about 2.5 hours on 32 cores, about 25 hours on 4 cores).**
Clones the sampled repositories, installs every Dafny release from 3.0.0 to 4.11.0, and runs all verifier
calls. Sampling is seeded (seed 664), so the same repositories and files are drawn.

```bash
cd pipeline
python3 run_study.py check     # installs two Dafny versions and runs a self-test
python3 run_study.py all       # prep (clone, enrich, stratify, sample) + run + report; resumable
```

`run_study.py all` exits with code 3 if it runs out of its time budget (`--hours`, default 23); run it again
to continue where it stopped. On a Digital Research Alliance of Canada cluster, `bash setup.sh` submits it as a
Slurm job instead (see `pipeline/CLUSTER_README.txt`). Sample size, time limits and targets are in
`pipeline/config.json`.

## Building the report

```bash
cd report && latexmk -pdf main.tex
```

`acmart.cls` and `ACM-Reference-Format.bst` are included; the TeX Live packages `texlive-latex-extra`,
`texlive-fonts-extra`, `texlive-science` and `texlive-plain-generic` are needed.

## Status of the manual labels

`classification/documented_labels_wip_sean.csv` is a work-in-progress pass. Its `documented` column has the
values Yes, Yes (indirect), Partial and No; the analysis counts Yes and Yes (indirect) as documented and
Partial as undocumented, because Partial only means that a loosely related phrase was found in the release
notes. The `root_cause` column in that file holds Sean's free-text notes and is renamed `sean_cause_note` in the
merged sheet; the codebook labels used in the report come from Ziqi's classification document. A second
labelling pass on a subset (for agreement) is planned.
