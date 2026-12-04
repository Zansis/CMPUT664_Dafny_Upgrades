# Numbers for the report (auto-generated)



Frame date 2026-11-14; seed 664; sample sha256 f2dc459181dddabf; n per stratum 30; files per repo 30; per-VC limit 30s



## Attrition

| step | repos |
|---|---|
| Frame: public GitHub repos with >=1 .dfy at default-branch HEAD | 1925 |
| Remove byte-identical copies (same git tree) | 1609 |
| Remove forks (Peril I) | 1103 |
| Remove self-described mirrors (Peril VI) | 1102 |
| Remove dataset/benchmark/LLM-study corpora (Peril IV) | 1040 |
| <= 2000 .dfy files | 1032 |
| Clonable and frame commit still present (Perils of Git: rewritten history) | 1029 |
| >= 1 commit(s) | 1029 |
| Baseline >= 3.0.0 (last .dfy commit after 2021-02-03 or CI pin) | 856 |
| Baseline older than 4.11.0 (something to upgrade to) | 552 |



## Strata

| stratum | N | files_med | files_max | commits_med | commits_max | authors_med | authors_max | pct_student_flag | pct_ci_pin | median_last_dfy |
|---|---|---|---|---|---|---|---|---|---|---|
| 0 | 264 | 2.000 | 42.000 | 3.000 | 22.000 | 1.000 | 2.000 | 0.370 | 0.020 | 2024-05-09 |
| 1 | 212 | 8.000 | 1220.000 | 13.000 | 177.000 | 2.000 | 5.000 | 0.240 | 0.040 | 2023-12-11 |
| 2 | 76 | 46.000 | 1879.000 | 85.500 | 6224.000 | 3.000 | 95.000 | 0.110 | 0.200 | 2023-12-11 |



## Repos tried and eligible (non-response = tried - eligible)

| stratum | tried | eligible |
|---|---|---|
| 0 | 38 | 30 |
| 1 | 33 | 30 |
| 2 | 38 | 30 |



## Results by stratum

| target | stratum | repos | repos_with_break | repo_rate | repo_rate_ci95 | files_verified_at_baseline | file_break_rate | file_rate_ci95 | proof_or_timeout_rate | syntax_breaks | migration_only_files | flaky_or_unstable |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mid | 0 | 25 | 2 | 0.080 | [0.02, 0.25] | 69 | 0.058 | [0.000, 0.115] | 0.058 | 0 | 3 | 0 |
| mid | 1 | 23 | 1 | 0.043 | [0.01, 0.21] | 167 | 0.018 | [0.000, 0.065] | 0.018 | 0 | 5 | 13 |
| mid | 2 | 22 | 5 | 0.227 | [0.10, 0.43] | 242 | 0.083 | [0.011, 0.179] | 0.012 | 17 | 34 | 6 |
| mid | case | 1 | 1 | 1.000 | [0.21, 1.00] | 97 | 0.072 | [0.072, 0.072] | 0.072 | 0 | 0 | 2 |
| latest | 0 | 30 | 3 | 0.100 | [0.03, 0.26] | 85 | 0.059 | [0.000, 0.113] | 0.059 | 0 | 3 | 0 |
| latest | 1 | 30 | 2 | 0.067 | [0.02, 0.21] | 189 | 0.026 | [0.000, 0.078] | 0.026 | 0 | 24 | 6 |
| latest | 2 | 29 | 9 | 0.310 | [0.17, 0.49] | 339 | 0.097 | [0.026, 0.198] | 0.038 | 20 | 62 | 12 |
| latest | case | 1 | 1 | 1.000 | [0.21, 1.00] | 97 | 0.113 | [0.113, 0.113] | 0.113 | 0 | 0 | 1 |



## Tests

Population-weighted share of in-scope repos with >=1 confirmed break when upgrading to mid: 0.086

Population-weighted share of in-scope repos with >=1 confirmed break when upgrading to latest: 0.116

Repo-level any-break by stratum (latest):
| stratum | False | True |
|---|---|---|
| 0 | 27 | 3 |
| 1 | 28 | 2 |
| 2 | 20 | 9 |

Chi-square p = 0.021 (small counts: treat with care)

Kruskal-Wallis on per-repo break fraction: p = 0.02451

Dunn post hoc (Holm):
| a | b | z | p | p_holm |
|---|---|---|---|---|
| 0 | 1 | 0.446 | 0.656 | 0.656 |
| 0 | 2 | -2.112 | 0.035 | 0.069 |
| 1 | 2 | -2.554 | 0.011 | 0.032 |

stratum 0 vs 1: Mann-Whitney p = 0.6108, Cliff's delta = 0.04

stratum 0 vs 2: Mann-Whitney p = 0.06526, Cliff's delta = -0.20

stratum 1 vs 2: Mann-Whitney p = 0.01594, Cliff's delta = -0.25

Sensitivity by baseline source (latest):
| baseline_source | repos | share_any_break | files | breaks |
|---|---|---|---|---|
| ci_pin | 6 | 0.333 | 72 | 18 |
| date_inferred | 83 | 0.145 | 541 | 25 |



## Causes

Labels by track:
| label | A | B |
|---|---|---|
| PROOF_BREAK | 16 | 27 |
| PROOF_OR_TIMEOUT_BREAK | 0 | 2 |
| SYNTAX_BREAK | 0 | 37 |
| TIMEOUT_BREAK | 2 | 4 |

First error kind:
| error_kind | n |
|---|---|
| frame | 20 |
| other | 15 |
| postcondition | 13 |
| include_or_project | 11 |
| precondition | 10 |
| timeout | 6 |
| unparsed | 3 |
| assertion | 3 |
| calc_step | 2 |
| subset_type | 2 |
| loop_invariant | 2 |
| assign_such_that | 1 |

Z3 attribution:
| z3_attribution | n |
|---|---|
| same_z3:dafny_side | 31 |
| dafny_side | 16 |
| z3_change | 4 |

First failing release (bisected):
| first_bad | breaks |
|---|---|
| 3.9.0 | 2 |
| 3.10.0 | 6 |
| 3.11.0 | 2 |
| 3.13.0 | 31 |
| 4.0.0 | 4 |
| 4.2.0 | 2 |
| 4.4.0 | 13 |
| 4.5.0 | 5 |
| 4.9.1 | 4 |
| 4.10.0 | 13 |
| 4.11.0 | 6 |