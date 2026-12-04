"""Builds dafny_upgrade_study.ipynb from the library files and the cell texts below."""
import json
from pathlib import Path

HERE = Path(__file__).parent
LIB = (HERE / "dafnystudy.py").read_text()
REP = (HERE / "repair.py").read_text()

cells = []


def md(s):
    cells.append({"cell_type": "markdown", "metadata": {}, "source": s.strip("\n")})


def code(s):
    cells.append({"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s.strip("\n")})


md(r"""
# Do Dafny upgrades break existing proofs? Full study notebook

**RQ1 (prevalence).** When a project upgrades Dafny, how often do files that verified before stop verifying?
**RQ2 (causes).** In which release does each break first appear, is it a Z3 change or a Dafny change, and is it documented in the release notes?
**RQ3 (repair).** How much proof text does a repair take, by hand and (optionally) with an LLM checked by Dafny?

The code is held fixed at one commit and only the Dafny version changes, so a break comes from the toolchain.

**Design, following Hindle's Nov 2 advice and the Perils papers**
1. **Frame.** All public GitHub repos with at least one `.dfy` file at HEAD, found on 2026-11-14. Filters are explicit and every step is logged as an attrition table. No "top N by stars".
2. **Enrichment from git, not the API.** Commits, authors (merged by name and email), active days, last `.dfy` commit, CI-pinned Dafny version. This avoids API limits and gaps (Perils XII and XIII).
3. **Strata.** Dalenius-Hodges cum-sqrt(f) on a size/activity score (log files, commits, authors). Three groups (small, medium, large) are analysed as three studies; the large group is rare and deliberately oversampled.
4. **Two-stage sample.** Repos at random within each stratum (seeded, frozen, with a reserve order), then up to 25 random `.dfy` files per repo.
5. **Baseline.** The newest CI-pinned version if the repo has one, else the release that was current at the repo's last `.dfy` commit. **Targets:** one mid-range release and the latest (4.11.0).
6. **Break.** A file verifies at the baseline but not at the target. Every candidate is re-run with 3 seeds at 2x the time limit. Labels are PROOF_BREAK, TIMEOUT_BREAK, SYNTAX_BREAK (parse/resolve, deterministic), FLAKY, or BASELINE_UNSTABLE (already seed-sensitive before the upgrade). For 3.x-to-4.x upgrades, files that fail only on syntax are re-run with Dafny 4's compatibility flags (`--function-syntax:3 --quantifier-syntax:3 --unicode-char:false`). A file that then verifies is labelled MIGRATION_ONLY (mechanical, documented), so syntax migration is not counted as broken proofs.
7. **Bisection** to the first failing release, then **Z3 attribution**: the target Dafny is re-run with the baseline's Z3. Dafny 4.0 to 4.11 all ship Z3 4.12.1 as the default, so 4.x-to-4.x breaks are Dafny-side by construction.
8. **Classification sheet** with release-note excerpts for manual labels (documented or undocumented, root cause, repair).
9. **Statistics:** per-stratum rates with Wilson and cluster-bootstrap CIs, Fisher/chi-square, Kruskal-Wallis plus Dunn, Mann-Whitney with Cliff's delta.

**Track A** (the proposal's case study) runs `dafny-lang/libraries` on every file through the same code. **Track B** is the stratified sample.

**Running it.** Use Colab with Google Drive mounted, because outputs are resumable and live in `OUT`. Run the cells top to bottom. Every stage skips work already in `runs.csv`, so after a disconnect just re-run from the top.
""")

md("## 0. Setup")
code(r"""
USE_DRIVE = True          # keep outputs across Colab sessions
import os, sys
if USE_DRIVE:
    try:
        from google.colab import drive
        drive.mount('/content/drive')
        BASE = '/content/drive/MyDrive/dafny_upgrade_study'
    except Exception:
        BASE = os.path.abspath('dafny_upgrade_study')
else:
    BASE = os.path.abspath('dafny_upgrade_study')
os.makedirs(BASE, exist_ok=True)
os.chdir(BASE)
!pip -q install scikit-posthocs anthropic >/dev/null
# Dafny 3.0-3.3 run on .NET 5, which needs libssl 1.1 (not on current Ubuntu)
!wget -q http://archive.ubuntu.com/ubuntu/pool/main/o/openssl/libssl1.1_1.1.1f-1ubuntu2_amd64.deb -O /tmp/libssl11.deb && dpkg -i /tmp/libssl11.deb >/dev/null 2>&1 || echo 'libssl1.1 not installed: Dafny 3.0-3.3 will be skipped'
print('working in', BASE)
""")

code("%%writefile dafnystudy.py\n" + LIB)
code("%%writefile repair.py\n" + REP)

code(r"""
import importlib, sys, json, time, os, re
from pathlib import Path
sys.path.insert(0, '.')
import numpy as np, pandas as pd
import dafnystudy as ds; importlib.reload(ds)
import repair; importlib.reload(repair)
pd.set_option('display.width', 200); pd.set_option('display.max_columns', 40)

cfg = ds.Config(
    out='out', cache='/content/cache' if os.path.exists('/content') else 'cache',  # cache = clones + Dafny zips (local disk, fast)
    frame_csv='confirmed_repositories.csv', frame_date='2026-11-14',
    seed=664, L=3, n_per_stratum=15, max_files_per_repo=25,
    time_limit=30, wall_timeout=600, workers=2,
    strat_mode='composite', strat_vars=('dfy_files_at_sha', 'n_commits', 'n_authors'),
    targets='mid,latest', latest='4.11.0',
    repo_overrides={'dafny-lang/libraries': {'time_limit': 60}},   # its CI uses 300 s; 60 s is what our reported run used
)
OUT, CACHE = cfg.paths()
json.dump({k: (list(v) if isinstance(v, tuple) else v) for k, v in cfg.__dict__.items()},
          open(OUT / 'config.json', 'w'), indent=1)
if not Path(cfg.frame_csv).exists():
    from google.colab import files
    up = files.upload()                       # upload confirmed_repositories.csv
    os.rename(next(iter(up)), cfg.frame_csv)
print('frame sha256', ds.file_sha256(cfg.frame_csv)[:16])
""")

md("## 1. Frame and filters (attrition table)")
code(r"""
frame = ds.load_frame(cfg.frame_csv)
filtered, attrition = ds.apply_filters(frame, cfg)
att = pd.DataFrame(attrition, columns=['step', 'repos'])
display(att)
print('student/course keyword flag in remaining repos: %.1f%%' % (100 * filtered.flag_student.mean()))
""")

md("""
## 2. Enrichment from git
Uses partial clones (`--filter=blob:none`), so file contents are only fetched for CI files and later for sampled repos.
It takes about 10 to 20 minutes for about 1,000 repos.
""")
code(r"""
try:
    RELEASES = ds.refresh_release_table(CACHE, cfg.min_version)
except Exception as e:
    print('using built-in release table:', e); RELEASES = ds.RELEASES
RELEASES_ALL = RELEASES                                  # every tag: used to pick the 'mid' target
RELEASES = ds.available_releases(RELEASES_ALL, CACHE)    # runnable tags (e.g. 4.9.2 has no Linux zip)
cfg.unavailable = tuple(v for v, _ in RELEASES_ALL if v not in dict(RELEASES))
print('releases:', RELEASES[0], '...', RELEASES[-1], f'({len(RELEASES)} runnable of {len(RELEASES_ALL)} tags; skipped {cfg.unavailable})')
if RELEASES[-1][0] != cfg.latest:
    print(f'NOTE: newest release is {RELEASES[-1][0]}; set cfg.latest if you want to use it')
enriched = ds.enrich(filtered, cfg, workers=8)
print(enriched.enrich_status.value_counts())
""")

md("""
## 3. Baselines, eligibility, strata
A repo is in scope if (a) its frame commit still exists, (b) its baseline is at least 3.0.0 (older releases cannot be run uniformly),
and (c) its baseline is older than the latest release, since otherwise there is nothing to upgrade to.
""")
code(r"""
pop = filtered.merge(enriched, on='full_name', how='left')
log = list(attrition)
pop = pop[pop.enrich_status == 'OK']; log.append(('Clonable and frame commit still present (Perils of Git: rewritten history)', len(pop)))
bl = pop.apply(lambda r: ds.choose_baseline(r, RELEASES, cfg), axis=1)
pop['baseline'] = [b for b, _ in bl]; pop['baseline_source'] = [s for _, s in bl]
pop = pop[pop.n_commits >= cfg.min_commits]; log.append((f'>= {cfg.min_commits} commit(s)', len(pop)))
pop = pop[pop.baseline.notna()]; log.append((f'Baseline >= {cfg.min_version} (last .dfy commit after {RELEASES[0][1]} or CI pin)', len(pop)))
pop = pop[pop.baseline.map(ds.vkey) < ds.vkey(cfg.latest)]; log.append((f'Baseline older than {cfg.latest} (something to upgrade to)', len(pop)))
att = pd.DataFrame(log, columns=['step', 'repos']); att.to_csv(OUT / 'attrition.csv', index=False); display(att)

print('\nBaseline source:'); print(pop.baseline_source.value_counts())
print('\nRepos with a Dafny CI workflow pin: %d (%.1f%%); floating pins (latest/nightly): %d' % (
    (pop.ci_pins.fillna('') != '').sum(), 100 * (pop.ci_pins.fillna('') != '').mean(), (pop.ci_floating.fillna('') != '').sum()))
print('\nBaseline versions:'); print(pop.baseline.value_counts().sort_index(key=lambda s: s.map(ds.vkey)).to_string())
pop.to_csv(OUT / 'population.csv', index=False)
""")
code(r"""
strat, info = ds.stratify(pop, cfg)
print(json.dumps(info, indent=1, default=str))
desc = strat.groupby('stratum').agg(N=('full_name', 'size'),
        files_med=('dfy_files_at_sha', 'median'), files_max=('dfy_files_at_sha', 'max'),
        commits_med=('n_commits', 'median'), commits_max=('n_commits', 'max'),
        authors_med=('n_authors', 'median'), authors_max=('n_authors', 'max'),
        pct_student_flag=('flag_student', 'mean'), pct_ci_pin=('baseline_source', lambda s: (s == 'ci_pin').mean()),
        median_last_dfy=('last_dfy_commit', lambda s: s.dropna().sort_values().iloc[len(s.dropna()) // 2] if s.notna().any() else None))
display(desc.round(2)); desc.to_csv(OUT / 'strata.csv')
for v in cfg.strat_vars:      # transparency: how each raw variable falls across strata
    display(pd.crosstab(strat['stratum'], strat[f'lvl_{v}'], rownames=['stratum'], colnames=[f'DH level of {v}']))
import matplotlib.pyplot as plt
plt.figure(figsize=(6, 3)); plt.hist(strat.strat_score, bins=60)
for c in info.get('cuts_score', []): plt.axvline(c, color='k', ls='--')
plt.xlabel('composite score (PC1 of log files, commits, authors)'); plt.ylabel('repos'); plt.tight_layout()
plt.savefig(OUT / 'fig_strata.png', dpi=150); plt.show()
""")

md("""
## 4. Freeze the sample
The draw order is a seeded random permutation within each stratum. Repos are taken in that order until `n_per_stratum`
eligible repos are done, where eligible means at least one sampled file verifies at the baseline. Skipped repos are reported as non-response.
**Do not redraw after you start running.** The file is reused if it exists.
""")
code(r"""
SAMPLE = OUT / 'sample_frame.csv'
if SAMPLE.exists():
    sample = pd.read_csv(SAMPLE); print('loaded frozen sample, sha256', ds.file_sha256(SAMPLE)[:16])
else:
    sample = ds.draw_order(strat, cfg.seed)
    sample.to_csv(SAMPLE, index=False); print('froze new sample, sha256', ds.file_sha256(SAMPLE)[:16])
display(sample.groupby('stratum').size().rename('frame_size'))
""")

md("""
## 5. Track A: `dafny-lang/libraries` case study (every file)
The baseline comes from its CI matrix (4.0.0 and 4.1.0, so 4.1.0). Add `'opts'` here if your spike used extra flags.
""")
code(r"""
RUNS = ds.RunLog(OUT / 'runs.csv')
CASE = ['dafny-lang/libraries']
case_rows = []
for name in CASE:
    r = frame[frame.full_name == name].iloc[0].to_dict()
    e = ds.enrich_one(name, r['commit_sha'], CACHE); r.update(e)
    r['baseline'], r['baseline_source'] = ds.choose_baseline(r, RELEASES, cfg)
    print(name, 'baseline', r['baseline'], r['baseline_source'], ds.targets_for(r['baseline'], RELEASES_ALL, ('mid', 'latest'), cfg.latest, cfg.unavailable))
    t0 = time.time(); st = ds.run_repo(r, RELEASES_ALL, RUNS, cfg, all_files=True); st['track'] = 'A'
    st['hours'] = round((time.time() - t0) / 3600, 2); case_rows.append(st); print(st)
pd.DataFrame(case_rows).to_csv(OUT / 'case_status.csv', index=False)
""")

md("""
## 6. Track B: stratified sweep (resumable)
Estimated cost per eligible repo is up to 25 files x 3 versions x about 20 s, or about 25 minutes on 2 CPUs. Run the pilot first.
`MAX_HOURS` stops cleanly so the next session continues where this one left off.
""")
code(r"""
STATUS = OUT / 'repo_status.csv'
status = pd.read_csv(STATUS) if STATUS.exists() else pd.DataFrame(columns=['repo'])
MAX_HOURS = 10
PILOT = True          # first run: 1 eligible repo per stratum to time things; then set False
want = 1 if PILOT else cfg.n_per_stratum
t_start = time.time()
for s, sub in sample.groupby('stratum'):
    sub = sub.sort_values('draw_order')
    for r in sub.to_dict('records'):
        done_s = status[status.get('stratum', pd.Series(dtype=int)) == s] if len(status) else status
        if len(done_s) and done_s['eligible'].astype(str).eq('True').sum() >= want:
            break
        if r['full_name'] in set(status.repo):
            continue
        if time.time() - t_start > MAX_HOURS * 3600:
            print('time budget reached; re-run this cell to continue'); break
        t0 = time.time()
        try:
            st = ds.run_repo(r, RELEASES_ALL, RUNS, cfg)
        except Exception as e:
            st = {'repo': r['full_name'], 'status': 'ERROR', 'error': str(e)[:300], 'eligible': False}
        st.update(stratum=int(s), draw_order=int(r['draw_order']), baseline=r['baseline'], baseline_source=r['baseline_source'],
                  minutes=round((time.time() - t0) / 60, 1), track='B')
        status = pd.concat([status, pd.DataFrame([st])], ignore_index=True); status.to_csv(STATUS, index=False)
        print(f"[stratum {s}] {r['full_name']}: {st.get('status')} eligible={st.get('eligible')} "
              f"base={r['baseline']} verified={st.get('files_baseline_verified')}/{st.get('files_sampled')} {st['minutes']} min")
display(status.groupby('stratum').agg(tried=('repo', 'size'), eligible=('eligible', lambda x: x.astype(str).eq('True').sum()),
                                      minutes=('minutes', 'sum')))
""")
code(r"""
# Budget estimate from what has run so far
d = RUNS.df[RUNS.df.condition == 'default'].copy(); d['secs'] = pd.to_numeric(d.secs, errors='coerce')
per_run = d.secs.mean(); n_strata = sample.stratum.nunique()
est_runs = n_strata * cfg.n_per_stratum * cfg.max_files_per_repo * 3
print(f'mean {per_run:.1f}s per verifier run; full Track B is about {est_runs} runs, '
      f'{est_runs * per_run / cfg.workers / 3600:.1f} h on {cfg.workers} workers (upper bound: many repos have fewer files)')
""")

md("## 7. Confirm candidate breaks (3 seeds, 2x time limit), bisect, Z3 attribution")
code(r"""
REPO_SHA = dict(zip(frame.full_name, frame.commit_sha))
print('checkouts restored; missing:', ds.restore_worktrees(REPO_SHA, RUNS, cfg))   # needed after a Colab restart
n = ds.confirm(RUNS, {}, cfg); print('confirmation runs executed:', n)
bt = ds.break_table(RUNS, cfg)
bt['track'] = np.where(bt.repo.isin(CASE), 'A', 'B')
print(bt.groupby(['track', 'role', 'label']).size().unstack(fill_value=0))
bis = ds.bisect(bt, RUNS, RELEASES, cfg)
z3 = ds.z3_attribution(bt, RUNS, cfg)
bt.to_csv(OUT / 'break_table.csv', index=False); bis.to_csv(OUT / 'bisect.csv', index=False); z3.to_csv(OUT / 'z3_attribution.csv', index=False)
display(bis.head(20)); display(z3.z3_attribution.value_counts() if len(z3) else 'no proof/timeout breaks yet')
""")

md("""
## 8. Classification sheet (manual labels)
One row per confirmed break, with the error, the failing source line, the bisected release and release-note lines that look related.
Fill in the empty columns: `documented` (Y/N/unclear), `note_ref`, `root_cause`, `repaired`, `lines_added`, `lines_removed` and `repair_notes`.
Split the rows between two people and double-label about 20% so you can report agreement (Cohen's kappa).
""")
code(r"""
notes = ds.release_notes(CACHE)
conf = bt[bt.label.isin(ds.CONFIRMED)].merge(bis, on=['repo', 'file', 'baseline'], how='left').merge(
    z3[['repo', 'file', 'version', 'z3_attribution']] if len(z3) else pd.DataFrame(columns=['repo', 'file', 'version', 'z3_attribution']),
    on=['repo', 'file', 'version'], how='left')
def src_line(r):
    try:
        f, l, _ = str(r.first_error_loc).split(':')
        lines = (CACHE / 'work' / r.repo.replace('/', '__') / r.file).read_text(errors='ignore').splitlines()
        return lines[int(l) - 1].strip()[:200]
    except Exception:
        return ''
rows = []
for r in conf.itertuples():
    lg = r.last_good if isinstance(r.last_good, str) else r.baseline
    fb = r.first_bad if isinstance(r.first_bad, str) else r.version
    ex, links = ds.note_excerpt(notes, lg, fb, RELEASES, str(r.first_error_msg))
    rows.append({'repo': r.repo, 'file': r.file, 'track': r.track, 'label': r.label, 'baseline': r.baseline,
                 'target': r.version, 'last_good': lg, 'first_bad': fb, 'z3_attribution': r.z3_attribution,
                 'error_kind': r.first_error_kind, 'error_msg': r.first_error_msg, 'error_loc': r.first_error_loc,
                 'source_line': src_line(r), 'release_note_hits': ex, 'release_links': links,
                 'documented': '', 'note_ref': '', 'root_cause': '', 'repaired': '', 'lines_added': '',
                 'lines_removed': '', 'repair_notes': '', 'labeler': ''})
SHEET_COLS = ['repo', 'file', 'track', 'label', 'baseline', 'target', 'last_good', 'first_bad', 'z3_attribution', 'error_kind',
              'error_msg', 'error_loc', 'source_line', 'release_note_hits', 'release_links', 'documented', 'note_ref',
              'root_cause', 'repaired', 'lines_added', 'lines_removed', 'repair_notes', 'labeler']
sheet = pd.DataFrame(rows, columns=SHEET_COLS).drop_duplicates(['repo', 'file', 'target'])
SHEET = OUT / 'classification_sheet.csv'
if SHEET.exists():      # keep labels already filled in
    old = pd.read_csv(SHEET, keep_default_na=False)
    keep = ['repo', 'file', 'target', 'documented', 'note_ref', 'root_cause', 'repaired', 'lines_added', 'lines_removed', 'repair_notes', 'labeler']
    sheet = sheet.drop(columns=keep[3:]).merge(old[keep], on=['repo', 'file', 'target'], how='left').fillna('')
sheet.to_csv(SHEET, index=False); print(len(sheet), 'rows ->', SHEET)
display(sheet.head(10))
""")

md("""
## 9. Results
Each stratum is analysed separately as its own study. The population figure weights strata by frame size, N_h/N.
It describes repos with at least one file that verifies at its baseline, so state that restriction when you report it.
""")
code(r"""
import scipy.stats as st
B = bt.copy(); B['broken'] = B.label.isin(ds.CONFIRMED); B['proof_or_timeout'] = B.label.isin(ds.CONFIRMED - {'SYNTAX_BREAK'})
B['syntax'] = B.label.eq('SYNTAX_BREAK'); B['flaky'] = B.label.str.startswith('FLAKY') | B.label.eq('BASELINE_UNSTABLE')
meta = pd.concat([status.assign(track='B')[['repo', 'stratum', 'baseline_source']] if len(status) else pd.DataFrame(columns=['repo', 'stratum', 'baseline_source']),
                  pd.DataFrame({'repo': CASE, 'stratum': 'case', 'baseline_source': 'ci_pin'})])
meta['stratum'] = meta['stratum'].map(lambda x: str(int(float(x))) if re.fullmatch(r'-?\d+(\.0)?', str(x)) else str(x))
B = B.merge(meta, on='repo', how='left'); B['stratum'] = B['stratum'].fillna('unknown')
B['migration_only'] = B.label.eq('MIGRATION_ONLY')

def per_repo(df):
    return df.groupby('repo').agg(files=('file', 'nunique'), breaks=('broken', 'sum'), proof=('proof_or_timeout', 'sum'),
                                  syntax=('syntax', 'sum'), flaky=('flaky', 'sum'), migration=('migration_only', 'sum'),
                                  stratum=('stratum', 'first'),
                                  baseline_source=('baseline_source', 'first')).reset_index()
results = []
for role in ['mid', 'latest']:
    R = per_repo(B[B.role == role])
    for s, g in R.groupby('stratum'):
        k = int((g.breaks > 0).sum()); n = len(g)
        lo, hi = ds.wilson(k, n)
        ratio, rlo, rhi = ds.cluster_bootstrap_ratio(g, 'breaks', 'files')
        pr, plo, phi = ds.cluster_bootstrap_ratio(g, 'proof', 'files')
        results.append({'target': role, 'stratum': s, 'repos': n, 'repos_with_break': k, 'repo_rate': k / n if n else np.nan,
                        'repo_rate_ci': f'[{lo:.2f}, {hi:.2f}]', 'files_verified_at_baseline': int(g.files.sum()),
                        'file_break_rate': ratio, 'file_rate_ci': f'[{rlo:.3f}, {rhi:.3f}]',
                        'proof_or_timeout_rate': pr, 'syntax_breaks': int(g.syntax.sum()), 'migration_only_files': int(g.migration.sum()),
                        'flaky_candidates': int(g.flaky.sum())})
res = pd.DataFrame(results); display(res.round(3)); res.to_csv(OUT / 'results_by_stratum.csv', index=False)

# population estimate (Track B only): sum_h W_h * p_h with W_h = N_h / N over the frame
Nh = sample.groupby('stratum').size(); Nh.index = Nh.index.astype(str); W = Nh / Nh.sum()
for role in ['mid', 'latest']:
    r = res[(res.target == role) & (res.stratum != 'case')].set_index('stratum')
    if len(r):
        est = sum(W.get(s, 0) * r.loc[s, 'repo_rate'] for s in r.index if not np.isnan(r.loc[s, 'repo_rate']))
        print(f'{role}: weighted share of eligible repos with >=1 break = {est:.3f}')
""")
code(r"""
# Tests between strata (Track B, upgrade to latest)
R = per_repo(B[(B.role == 'latest') & (B.stratum != 'case')]); R['frac'] = R.breaks / R.files
groups = {s: g.frac.values for s, g in R.groupby('stratum')}
if len(groups) >= 2 and all(len(v) > 1 for v in groups.values()):
    tab = pd.crosstab(R.stratum, R.breaks > 0)
    print('repo-level any-break by stratum:\n', tab)
    if tab.shape == (2, 2): print('Fisher exact p =', st.fisher_exact(tab.values)[1])
    elif tab.shape[1] == 2: print('chi-square p =', st.chi2_contingency(tab.values)[1], '(small counts: also report exact/permutation)')
    print('Kruskal-Wallis on per-repo break fraction: p =', st.kruskal(*groups.values()).pvalue)
    try:
        import scikit_posthocs as sp
        display(sp.posthoc_dunn(R, val_col='frac', group_col='stratum', p_adjust='holm'))
    except Exception as e: print('Dunn skipped:', e)
    ks = sorted(groups)
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            a, b = groups[ks[i]], groups[ks[j]]
            print(f'stratum {ks[i]} vs {ks[j]}: Mann-Whitney p = {st.mannwhitneyu(a, b).pvalue:.3g}, Cliff delta = {ds.cliffs_delta(a, b):.2f}')
else:
    print('need at least 2 strata with >1 repo')

# Sensitivity: CI-pinned vs date-inferred baselines
print('\nBy baseline source (latest):'); display(R.groupby('baseline_source').agg(repos=('repo', 'size'), any_break=('breaks', lambda x: (x > 0).mean()),
                                                                                  files=('files', 'sum'), breaks=('breaks', 'sum')))
""")
code(r"""
# Causes: error kinds, first failing release, Z3 vs Dafny side
C = sheet.copy() if len(sheet) else pd.DataFrame(columns=['label', 'error_kind', 'first_bad', 'z3_attribution', 'track'])
if len(C):
    display(pd.crosstab(C.label, C.track)); display(C.error_kind.value_counts().rename('error kind (first error)'))
    display(C.z3_attribution.fillna('n/a (syntax)').value_counts())
    fb = C.first_bad.value_counts().sort_index(key=lambda s: s.map(ds.vkey))
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.2))
    fb.plot.bar(ax=ax[0]); ax[0].set_title('first failing release (bisected)'); ax[0].set_ylabel('breaks')
    res[res.stratum != 'case'].pivot(index='stratum', columns='target', values='file_break_rate').plot.bar(ax=ax[1])
    ax[1].set_title('file break rate by stratum'); plt.tight_layout(); plt.savefig(OUT / 'fig_results.png', dpi=150); plt.show()
""")

md("## 10. Threats to validity: Perils mapping (paste into the paper)")
code(r"""
PERILS = [
 ('GitHub I',   'A repository is not necessarily a project', 'Forks and byte-identical trees removed; a project is analysed once at its frame commit.'),
 ('GitHub II',  'Most projects have low activity', 'Activity (commits, authors) is a stratification variable, not a filter, so low-activity repos form their own stratum.'),
 ('GitHub III', 'Most projects are inactive', 'Inactivity is expected here (old proofs are the population at risk). The baseline comes from each repo\'s own last .dfy commit date.'),
 ('GitHub IV',  'Many repositories are not software development', 'Dataset/benchmark/LLM corpora removed by rule; the sampled repos are hand-labelled from their README (repo_type column), and student/course work is flagged.'),
 ('GitHub V',   'Most projects are personal', 'Kept on purpose and analysed as a separate stratum (Hindle: small/medium/large as three studies).'),
 ('GitHub VI',  'Many projects do not use GitHub exclusively / mirrors', 'Self-described mirrors removed. We need only the code snapshot, which is the same wherever development happens.'),
 ('GitHub VII-IX', 'Pull request perils', 'Not applicable: no pull-request data is used.'),
 ('GitHub X',   'Not all activity is from registered users', 'Authors are counted from git metadata with name/email unification and bot removal, not from GitHub accounts.'),
 ('GitHub XI',  'Only public activity is visible', 'The frame is public repos only; private industrial Dafny use (e.g. AWS) is out of scope and stated as a limitation.'),
 ('GitHub XII', 'The API does not expose all data', 'No API used for metrics: everything comes from git clones; repos that are gone or private are reported in the attrition table.'),
 ('GitHub XIII','GitHub is continuously evolving', 'Frame date recorded (2026-11-14); each repo is pinned to its frame commit SHA; frozen sample with SHA-256.'),
 ('Git 4',      'Rebasing rewrites history', 'If the frame SHA no longer exists (force-push), the repo is excluded and counted.'),
 ('Git 3/5',    'No mainline / unknown branch of origin', 'Only the default branch at the frame commit is analysed; no history replay.'),
 ('Sampling',   'Top-N is not a sample', 'Seeded stratified random sample with Dalenius-Hodges boundaries, design weights N_h/n_h and a documented replacement order.'),
 ('Construct',  'Is it the version or SMT instability?', 'Every break is re-run with 3 seeds at 2x the time limit; FLAKY candidates are reported separately and not counted.'),
 ('Construct',  'Hardware-dependent timeouts', 'Timeouts are a separate label; Colab CPU speed is reported; confirmation uses 2x limits.'),
 ('Construct',  'Baseline choice', 'CI pin where present, else date rule; results are reported separately by baseline source as a sensitivity analysis.'),
]
pm = pd.DataFrame(PERILS, columns=['peril', 'statement', 'how this study handles it'])
pm.to_csv(OUT / 'perils_mapping.csv', index=False); display(pm)
""")

md("""
## 11. Repair (RQ3)
**Manual.** Copy a broken file, edit only proof text, and point `REPAIRED` at it. The cell checks it against the target version on all seeds,
runs the guard (no contract changes, no `assume` or `{:axiom}`), and reports lines added and removed.
**LLM (optional, off by default).** Set `ANTHROPIC_API_KEY` in Colab secrets and `RUN_LLM = True`. Every candidate is still judged by Dafny and the guard.
""")
code(r"""
def check_repair(repo, file, target, repaired_path, opts=None):
    wt = CACHE / 'work' / repo.replace('/', '__')
    old = (wt / file).read_text(); new = Path(repaired_path).read_text()
    ok, reasons, review = repair.guard(old, new)
    tmp = wt / (file + '.repair.dfy'); tmp.write_text(new)
    outs = [ds.run_dafny(target, tmp, wt, CACHE, time_limit=cfg.time_limit * 2, seed=s, opts=opts)['outcome'] for s in cfg.confirm_seeds]
    tmp.unlink()
    add, rem = repair.diff_size(old, new)
    return {'verified_all_seeds': all(o == 'VERIFIED' for o in outs), 'outcomes': outs, 'guard_ok': ok,
            'guard_reasons': reasons, 'needs_human_review': review, 'lines_added': add, 'lines_removed': rem}

REPAIRED = None   # e.g. 'repairs/Seq.dfy'
if REPAIRED:
    print(check_repair('dafny-lang/libraries', 'src/Collections/Sequences/Seq.dfy', '4.11.0', REPAIRED))
""")
code(r"""
RUN_LLM = False
MODEL = 'claude-sonnet-5-5'
MAX_ITERS = 3
if RUN_LLM:
    import anthropic
    try:
        from google.colab import userdata; os.environ['ANTHROPIC_API_KEY'] = userdata.get('ANTHROPIC_API_KEY')
    except Exception: pass
    client = anthropic.Anthropic()
    LLM = OUT / 'llm_repairs'; LLM.mkdir(exist_ok=True)
    out = []
    for r in sheet[sheet.label.isin(['PROOF_BREAK', 'TIMEOUT_BREAK', 'PROOF_OR_TIMEOUT_BREAK'])].itertuples():
        wt = CACHE / 'work' / r.repo.replace('/', '__'); src = (wt / r.file).read_text()
        rec = RUNS.get(r.repo, r.file, r.target) or {}
        errors, cur, result = rec.get('tail', ''), src, None
        for it in range(1, MAX_ITERS + 1):
            msg = client.messages.create(model=MODEL, max_tokens=8000, messages=[{'role': 'user', 'content':
                  repair.PROMPT.format(base=r.baseline, target=r.target, errors=str(errors)[-3000:], src=cur)}])
            cand = repair.extract_code(msg.content[0].text)
            if not cand: continue
            p = LLM / (r.repo.replace('/', '__') + '__' + r.file.replace('/', '__') + f'.it{it}.dfy'); p.write_text(cand)
            chk = check_repair(r.repo, r.file, r.target, p)
            result = {'repo': r.repo, 'file': r.file, 'target': r.target, 'iteration': it, **chk}
            if chk['verified_all_seeds'] and chk['guard_ok']: break
            tmp = wt / (r.file + '.llm.dfy'); tmp.write_text(cand)
            errors = ds.run_dafny(r.target, tmp, wt, CACHE, time_limit=cfg.time_limit)['tail']; tmp.unlink(); cur = cand
        out.append(result or {'repo': r.repo, 'file': r.file, 'target': r.target, 'iteration': MAX_ITERS, 'verified_all_seeds': False})
    llm = pd.DataFrame(out); llm.to_csv(OUT / 'llm_repairs.csv', index=False); display(llm)
""")

md("## 12. Numbers for the report, and export")
code(r"""
lines = ['# Numbers for the report (auto-generated)', '', f"Frame date {cfg.frame_date}; seed {cfg.seed}; sample sha256 {ds.file_sha256(SAMPLE)[:16]}", '',
         '## Attrition', att.to_markdown(index=False), '', '## Strata', desc.round(2).to_markdown(), '',
         '## Results', res.round(3).to_markdown(index=False)]
if len(sheet): lines += ['', '## Break labels', sheet.label.value_counts().to_markdown()]
(OUT / 'report_numbers.md').write_text('\n'.join(lines)); print('\n'.join(lines)[:3000])
import shutil; shutil.make_archive('results_export', 'zip', OUT); print('zip ->', Path('results_export.zip').resolve())
""")

nb = {"cells": cells, "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                                   "language_info": {"name": "python"}, "colab": {"provenance": []}},
      "nbformat": 4, "nbformat_minor": 5}
for i, c in enumerate(nb["cells"]):
    src = c["source"]; c["source"] = [l for l in src.splitlines(keepends=True)]; c["id"] = f"cell-{i:02d}"
Path(HERE / "dafny_upgrade_study.ipynb").write_text(json.dumps(nb, indent=1))
print("cells:", len(cells))
