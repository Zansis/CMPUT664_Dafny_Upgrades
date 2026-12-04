"""Builds every results table, figure and the classification sheet from out/ (no extra packages needed)."""
import json, re
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.stats as st

import dafnystudy as ds

PERILS = [
    ('GitHub I', 'A repository is not necessarily a project', 'Forks and byte-identical trees removed; a project is analysed once at its frame commit.'),
    ('GitHub II', 'Most projects have low activity', 'Activity (commits, authors) is a stratification variable, not a filter, so low-activity repos form their own stratum.'),
    ('GitHub III', 'Most projects are inactive', "Inactivity is expected here (old proofs are the population at risk); the baseline comes from each repo's own last .dfy commit date."),
    ('GitHub IV', 'Many repositories are not software development', 'Dataset/benchmark/LLM corpora removed by rule; sampled repos hand-labelled from README (repo_type); student/course work flagged.'),
    ('GitHub V', 'Most projects are personal', 'Kept on purpose and analysed as a separate stratum (small/medium/large as three studies).'),
    ('GitHub VI', 'Many projects do not use GitHub exclusively / mirrors', 'Self-described mirrors removed; only the code snapshot is needed.'),
    ('GitHub VII-IX', 'Pull request perils', 'Not applicable: no pull-request data is used.'),
    ('GitHub X', 'Not all activity is from registered users', 'Authors counted from git metadata with name/email unification and bot removal, not GitHub accounts.'),
    ('GitHub XI', 'Only public activity is visible', 'Frame is public repos only; private industrial Dafny use is out of scope (limitation).'),
    ('GitHub XII', 'The API does not expose all data', 'No API used for metrics: everything comes from git clones; vanished or private repos are in the attrition table.'),
    ('GitHub XIII', 'GitHub is continuously evolving', 'Frame date recorded; each repo pinned to its frame commit SHA; frozen sample with SHA-256.'),
    ('Git 4', 'Rebasing rewrites history', 'If the frame SHA no longer exists (force-push), the repo is excluded and counted.'),
    ('Git 3/5', 'No mainline / unknown branch of origin', 'Only the default branch at the frame commit is analysed; no history replay.'),
    ('Sampling', 'Top-N is not a sample', 'Seeded stratified random sample, Dalenius-Hodges boundaries, design weights N_h/n_h, documented replacement order.'),
    ('Construct', 'Is it the version or SMT instability?', 'Every break re-run with 3 seeds at 2x time limit; FLAKY and BASELINE_UNSTABLE reported separately, not counted.'),
    ('Construct', 'Hardware-dependent timeouts', 'Timeouts are a separate label; confirmation uses 2x limits; hardware reported.'),
    ('Construct', 'Baseline choice', 'CI pin where present, else date rule; results reported by baseline source as a sensitivity analysis.'),
    ('Construct', 'Dafny 4 syntax migration', '3.x->4.x files failing only on syntax are re-run with the documented compatibility flags; MIGRATION_ONLY is not counted as a broken proof.'),
]


def md_table(df, index=False):
    d = df.reset_index() if index else df
    cols = [str(c) for c in d.columns]
    fmt = lambda v: (f"{v:.3f}" if isinstance(v, float) else str(v)).replace("|", "/")
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(fmt(v) for v in row) + " |" for row in d.itertuples(index=False)]
    return "\n".join(lines)


def holm(p):
    p = np.asarray(p, float); m = len(p); o = np.argsort(p); adj = np.empty(m); run = 0
    for k, i in enumerate(o):
        run = max(run, (m - k) * p[i]); adj[i] = min(1, run)
    return adj


def dunn(groups):
    """Dunn's test with tie correction and Holm adjustment."""
    keys = sorted(groups)
    allv = np.concatenate([groups[k] for k in keys]); N = len(allv)
    r = st.rankdata(allv); _, t = np.unique(allv, return_counts=True)
    C = (t ** 3 - t).sum() / (12 * (N - 1))
    mr, pos = {}, 0
    for k in keys:
        n = len(groups[k]); mr[k] = r[pos:pos + n].mean(); pos += n
    rows = []
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = keys[i], keys[j]
            se = np.sqrt((N * (N + 1) / 12 - C) * (1 / len(groups[a]) + 1 / len(groups[b])))
            z = (mr[a] - mr[b]) / se if se > 0 else 0.0
            rows.append({"a": a, "b": b, "z": z, "p": 2 * (1 - st.norm.cdf(abs(z)))})
    d = pd.DataFrame(rows)
    if len(d):
        d["p_holm"] = holm(d.p)
    return d


def build(cfg, runs, releases, releases_all, sample, status, case_repos, out: Path, cache: Path):
    log = []
    bt = ds.break_table(runs, cfg)
    if bt.empty:
        (out / "report_numbers.md").write_text("# No results yet\n"); return
    bt["track"] = np.where(bt.repo.isin(case_repos), "A", "B")
    # restrict Track B to the first n eligible repos per stratum in draw order (the design), keep extras out
    used = set(case_repos)
    if len(status):
        s2 = status[status.status == "DONE"].copy()
        s2["elig"] = s2.eligible.astype(str).eq("True")
        for st_, g in s2.sort_values("draw_order").groupby("stratum"):
            used |= set(g[g.elig].repo.head(cfg.n_per_stratum))
    bt = bt[bt.repo.isin(used)]
    bis = ds.bisect(bt, runs, releases, cfg)
    z3 = ds.z3_attribution(bt, runs, cfg)
    bt.to_csv(out / "break_table.csv", index=False); bis.to_csv(out / "bisect.csv", index=False); z3.to_csv(out / "z3_attribution.csv", index=False)

    # classification sheet (keeps labels already filled in)
    notes = ds.release_notes(cache)
    conf = bt[bt.label.isin(ds.CONFIRMED)].merge(bis, on=["repo", "file", "baseline"], how="left").merge(
        z3[["repo", "file", "version", "z3_attribution"]], on=["repo", "file", "version"], how="left")
    rows = []
    for r in conf.itertuples():
        lg = r.last_good if isinstance(r.last_good, str) else r.baseline
        fb = r.first_bad if isinstance(r.first_bad, str) else r.version
        try:
            ex, links = ds.note_excerpt(notes, lg, fb, releases_all, str(r.first_error_msg))
        except Exception:
            ex, links = "", ""
        try:
            _, l, _ = str(r.first_error_loc).split(":")
            src = (cache / "work" / r.repo.replace("/", "__") / r.file).read_text(errors="ignore").splitlines()[int(l) - 1].strip()[:200]
        except Exception:
            src = ""
        rows.append({"repo": r.repo, "file": r.file, "track": r.track, "label": r.label, "baseline": r.baseline, "target": r.version,
                     "last_good": lg, "first_bad": fb, "z3_attribution": r.z3_attribution, "error_kind": r.first_error_kind,
                     "error_msg": r.first_error_msg, "error_loc": r.first_error_loc, "source_line": src,
                     "release_note_hits": ex, "release_links": links})
    manual = ["documented", "note_ref", "root_cause", "repaired", "lines_added", "lines_removed", "repair_notes", "labeler"]
    sheet = pd.DataFrame(rows, columns=["repo", "file", "track", "label", "baseline", "target", "last_good", "first_bad",
                                        "z3_attribution", "error_kind", "error_msg", "error_loc", "source_line",
                                        "release_note_hits", "release_links"]).drop_duplicates(["repo", "file", "target"])
    p = out / "classification_sheet.csv"
    if p.exists():
        old = pd.read_csv(p, keep_default_na=False)
        keep = [c for c in ["repo", "file", "target"] + manual if c in old.columns]
        sheet = sheet.merge(old[keep], on=["repo", "file", "target"], how="left")
    for c in manual:
        if c not in sheet.columns:
            sheet[c] = ""
    sheet.fillna("").to_csv(p, index=False)

    # per-stratum results
    meta = pd.concat([status[["repo", "stratum", "baseline_source"]] if len(status) else pd.DataFrame(columns=["repo", "stratum", "baseline_source"]),
                      pd.DataFrame({"repo": list(case_repos), "stratum": "case", "baseline_source": "ci_pin"})]).drop_duplicates("repo", keep="last")
    meta["stratum"] = meta["stratum"].map(lambda x: str(int(float(x))) if re.fullmatch(r"-?\d+(\.0)?", str(x)) else str(x))
    B = bt.merge(meta, on="repo", how="left")
    B["stratum"] = B["stratum"].fillna("unknown")
    B["broken"] = B.label.isin(ds.CONFIRMED); B["proof"] = B.label.isin(ds.CONFIRMED - {"SYNTAX_BREAK"})
    B["syntax"] = B.label.eq("SYNTAX_BREAK"); B["migration"] = B.label.eq("MIGRATION_ONLY")
    B["flaky"] = B.label.str.startswith("FLAKY") | B.label.eq("BASELINE_UNSTABLE")

    def per_repo(df):
        return df.groupby("repo").agg(files=("file", "nunique"), breaks=("broken", "sum"), proof=("proof", "sum"),
                                      syntax=("syntax", "sum"), migration=("migration", "sum"), flaky=("flaky", "sum"),
                                      stratum=("stratum", "first"), baseline_source=("baseline_source", "first")).reset_index()

    res = []
    for role in ["next", "mid", "latest"]:
        R = per_repo(B[B.role == role])
        for s, g in R.groupby("stratum"):
            k, n = int((g.breaks > 0).sum()), len(g)
            lo, hi = ds.wilson(k, n)
            ratio, rlo, rhi = ds.cluster_bootstrap_ratio(g, "breaks", "files")
            pr, _, _ = ds.cluster_bootstrap_ratio(g, "proof", "files")
            res.append({"target": role, "stratum": s, "repos": n, "repos_with_break": k, "repo_rate": k / n if n else np.nan,
                        "repo_rate_ci95": f"[{lo:.2f}, {hi:.2f}]", "files_verified_at_baseline": int(g.files.sum()),
                        "file_break_rate": ratio, "file_rate_ci95": f"[{rlo:.3f}, {rhi:.3f}]", "proof_or_timeout_rate": pr,
                        "syntax_breaks": int(g.syntax.sum()), "migration_only_files": int(g.migration.sum()),
                        "flaky_or_unstable": int(g.flaky.sum())})
    res = pd.DataFrame(res); res.to_csv(out / "results_by_stratum.csv", index=False)

    Nh = sample.groupby("stratum").size(); Nh.index = Nh.index.astype(str); W = Nh / Nh.sum()
    for role in ["mid", "latest"]:
        r = res[(res.target == role) & res.stratum.isin(W.index)].set_index("stratum")
        if len(r):
            est = sum(W[s] * r.loc[s, "repo_rate"] for s in r.index)
            log.append(f"Population-weighted share of in-scope repos with >=1 confirmed break when upgrading to {role}: {est:.3f}")

    # tests between strata (Track B, latest)
    R = per_repo(B[(B.role == "latest") & (B.stratum != "case")]); R["frac"] = R.breaks / R.files.clip(lower=1)
    groups = {s: g.frac.values for s, g in R.groupby("stratum") if len(g) > 1}
    if len(groups) >= 2:
        tab = pd.crosstab(R.stratum, R.breaks > 0)
        log.append("Repo-level any-break by stratum (latest):\n" + md_table(tab, index=True))
        if tab.shape[1] == 2:
            if tab.shape[0] == 2:
                log.append(f"Fisher exact p = {st.fisher_exact(tab.values)[1]:.4g}")
            else:
                log.append(f"Chi-square p = {st.chi2_contingency(tab.values)[1]:.4g} (small counts: treat with care)")
        log.append(f"Kruskal-Wallis on per-repo break fraction: p = {st.kruskal(*groups.values()).pvalue:.4g}")
        log.append("Dunn post hoc (Holm):\n" + md_table(dunn(groups).round(4)))
        ks = sorted(groups)
        for i in range(len(ks)):
            for j in range(i + 1, len(ks)):
                a, b = groups[ks[i]], groups[ks[j]]
                log.append(f"stratum {ks[i]} vs {ks[j]}: Mann-Whitney p = {st.mannwhitneyu(a, b).pvalue:.4g}, Cliff's delta = {ds.cliffs_delta(a, b):.2f}")
        sens = R.groupby("baseline_source").agg(repos=("repo", "size"), share_any_break=("breaks", lambda x: (x > 0).mean()),
                                                files=("files", "sum"), breaks=("breaks", "sum"))
        log.append("Sensitivity by baseline source (latest):\n" + md_table(sens, index=True))
        R.to_csv(out / "per_repo_latest.csv", index=False)

    # causes
    C = sheet
    causes = []
    if len(C):
        causes.append("Labels by track:\n" + md_table(pd.crosstab(C.label, C.track), index=True))
        causes.append("First error kind:\n" + md_table(C.error_kind.replace("", "unparsed").value_counts().rename("n"), index=True))
        causes.append("Z3 attribution:\n" + md_table(C.z3_attribution.replace("", "n/a (syntax)").value_counts().rename("n"), index=True))
        fb = C.first_bad.value_counts().sort_index(key=lambda s: s.map(ds.vkey))
        causes.append("First failing release (bisected):\n" + md_table(fb.rename("breaks"), index=True))
        try:
            import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
            fig, ax = plt.subplots(1, 2, figsize=(11, 3.2))
            fb.plot.bar(ax=ax[0]); ax[0].set_title("first failing release (bisected)"); ax[0].set_ylabel("breaks")
            pv = res[res.stratum != "case"].pivot(index="stratum", columns="target", values="file_break_rate")
            if len(pv):
                pv.plot.bar(ax=ax[1])
            ax[1].set_title("file break rate by stratum"); plt.tight_layout(); plt.savefig(out / "fig_results.png", dpi=150)
        except Exception as e:
            causes.append(f"(figure skipped: {e})")
    pd.DataFrame(PERILS, columns=["peril", "statement", "how this study handles it"]).to_csv(out / "perils_mapping.csv", index=False)

    att = pd.read_csv(out / "attrition.csv") if (out / "attrition.csv").exists() else pd.DataFrame()
    strata = pd.read_csv(out / "strata.csv") if (out / "strata.csv").exists() else pd.DataFrame()
    lines = ["# Numbers for the report (auto-generated)", "",
             f"Frame date {cfg.frame_date}; seed {cfg.seed}; sample sha256 {ds.file_sha256(out / 'sample_frame.csv')[:16]}; "
             f"n per stratum {cfg.n_per_stratum}; files per repo {cfg.max_files_per_repo}; per-VC limit {cfg.time_limit}s", ""]
    if len(att): lines += ["## Attrition", md_table(att), ""]
    if len(strata): lines += ["## Strata", md_table(strata.round(2)), ""]
    if len(status):
        tried = status.groupby("stratum").agg(tried=("repo", "size"), eligible=("eligible", lambda x: x.astype(str).eq("True").sum()))
        lines += ["## Repos tried and eligible (non-response = tried - eligible)", md_table(tried, index=True), ""]
    lines += ["## Results by stratum", md_table(res.round(3)), "", "## Tests", *log, "", "## Causes", *causes]
    (out / "report_numbers.md").write_text("\n\n".join(lines))
    return sheet, res
