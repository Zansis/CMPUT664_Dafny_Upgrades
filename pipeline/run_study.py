#!/usr/bin/env python3
"""One entry point for the cluster.

  python run_study.py check            quick environment + Dafny binary self-test (login node, 1-2 min)
  python run_study.py prep             download all Dafny releases, release notes, clone + check out every sampled repo
  python run_study.py run --hours 23   Track A + Track B sweep + confirmation (stops cleanly at the time budget, exit 3)
  python run_study.py report           bisect, Z3 attribution, classification sheet, tables, stats, figures
  python run_study.py pack             zip out/ into results_<timestamp>.zip
  python run_study.py all --hours 23   prep + run + report + pack (what the Slurm job runs)
  python run_study.py status           progress so far
Everything is resumable: re-running skips work already recorded in out/runs.csv.
"""
import argparse, json, os, shutil, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed, FIRST_COMPLETED, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import pandas as pd
import dafnystudy as ds

OUT, CACHE = HERE / "out", HERE / "cache"
CASE = ["dafny-lang/libraries"]


def load_cfg():
    c = json.loads((HERE / "config.json").read_text())
    workers = int(os.environ.get("SLURM_CPUS_PER_TASK") or c.pop("workers", 0) or os.cpu_count() or 2)
    c.pop("workers", None)
    cfg = ds.Config(out=str(OUT), cache=str(CACHE), workers=workers, **c)
    cfg.paths()
    ds.set_max_procs(workers)
    return cfg


def releases(cfg):
    p = OUT / "releases.json"
    rel_all = [tuple(x) for x in json.loads(p.read_text())] if p.exists() else ds.RELEASES
    rel = ds.available_releases(rel_all, CACHE)
    stp = OUT / "dafny_selftest.csv"
    if stp.exists():           # releases whose binary will not start on this machine are treated as unavailable
        bad = set(pd.read_csv(stp).query("selftest != 'OK'").version.astype(str))
        rel = [(v, d) for v, d in rel if v not in bad]
    cfg.unavailable = tuple(v for v, _ in rel_all if v not in dict(rel))
    return rel_all, rel


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


# ------------------------------------------------------------------------------------------------
def check(cfg, versions=("3.13.1", "4.11.0")):
    log(f"python {sys.version.split()[0]}, pandas {pd.__version__}, workers {cfg.workers}")
    log("git:", subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip())
    ok = selftest(versions)
    log("self-test:", ok)
    return all(v == "OK" for v in ok.values())


def selftest(versions):
    t = CACHE / "selftest"; t.mkdir(parents=True, exist_ok=True)
    f = t / "ok.dfy"; f.write_text("method M(x: int) returns (y: int) ensures y > x { y := x + 1; }\n")
    res = {}
    for v in versions:
        try:
            exe = ds.install_dafny(v, CACHE)
        except Exception as e:
            res[v] = f"DOWNLOAD_FAILED: {e}"; continue
        r = ds.run_dafny(v, f, t, CACHE, time_limit=20, wall=120)
        if r["outcome"] != "VERIFIED" and shutil.which("setrpaths.sh"):
            # Alliance clusters: precompiled binaries sometimes need their RPATH patched
            subprocess.run(["setrpaths.sh", "--path", str(exe.parent)], capture_output=True)
            r = ds.run_dafny(v, f, t, CACHE, time_limit=20, wall=120)
        res[v] = "OK" if r["outcome"] == "VERIFIED" else f"{r['outcome']}: {r['tail'][-300:]}"
    return res


def prep(cfg, threads=12):
    try:
        rel = ds.refresh_release_table(CACHE, cfg.min_version)
        (OUT / "releases.json").write_text(json.dumps(rel))
        log(f"release table refreshed: {len(rel)} tags, newest {rel[-1]}")
    except Exception as e:
        log("could not refresh release table, using built-in list:", e)
    rel_all, rel = releases(cfg)
    log(f"{len(rel)} runnable releases; downloading the ones not cached yet")
    with ThreadPoolExecutor(4) as ex:
        list(ex.map(lambda v: ds.install_dafny(v, CACHE), [v for v, _ in rel]))
    st = selftest([v for v, _ in rel])
    pd.DataFrame([{"version": k, "selftest": v} for k, v in st.items()]).to_csv(OUT / "dafny_selftest.csv", index=False)
    bad = [k for k, v in st.items() if v != "OK"]
    log(f"Dafny self-test: {len(st) - len(bad)} OK, {len(bad)} failed {bad}")
    ds.release_notes(CACHE)
    sample = pd.read_csv(OUT / "sample_frame.csv")
    todo = sample[["full_name", "commit_sha"]].drop_duplicates().values.tolist()
    log(f"cloning and checking out {len(todo)} repos at their frame commits")
    fails, t0 = [], time.time()
    with ThreadPoolExecutor(threads) as ex:
        futs = {ex.submit(ds.checkout, n, s, CACHE): n for n, s in todo}
        for i, fu in enumerate(as_completed(futs), 1):
            try:
                wt, err = fu.result()
            except Exception as e:
                wt, err = None, str(e)
            if wt is None:
                fails.append((futs[fu], err))
            if i % 50 == 0:
                log(f"  {i}/{len(todo)} ({time.time() - t0:.0f}s)")
    pd.DataFrame(fails, columns=["repo", "error"]).to_csv(OUT / "prep_failures.csv", index=False)
    log(f"prep done: {len(todo) - len(fails)} checked out, {len(fails)} failed (see out/prep_failures.csv)")
    (OUT / "PREP_DONE").write_text(time.ctime())
    return len(bad) == 0


# ------------------------------------------------------------------------------------------------
def run(cfg, hours):
    deadline = time.time() + hours * 3600
    rel_all, rel = releases(cfg)
    runs = ds.RunLog(OUT / "runs.csv")
    sample = pd.read_csv(OUT / "sample_frame.csv")

    # Track A: the case study, every file
    for name in CASE:
        r = sample[sample.full_name == name]
        if r.empty:
            continue
        r = r.iloc[0].to_dict()
        log(f"Track A {name}: baseline {r['baseline']} ({r['baseline_source']})")
        st = ds.run_repo(r, rel_all, runs, cfg, all_files=True)
        log("  ", st)

    # Track B: repos in draw order, many in parallel, until n eligible per stratum
    sp = OUT / "repo_status.csv"
    status = pd.read_csv(sp) if sp.exists() else pd.DataFrame(columns=["repo", "stratum", "eligible", "status", "draw_order"])
    done = set(status.repo)
    order = {s: g.sort_values("draw_order").to_dict("records") for s, g in sample.groupby("stratum")}
    ptr = {s: 0 for s in order}
    elig = {s: int(status[(status.stratum == s) & status.eligible.astype(str).eq("True")].shape[0]) for s in order}
    infl = {s: 0 for s in order}
    max_repos = max(2, cfg.workers // 2)
    futs = {}
    timed_out = False

    def one(row):
        t0 = time.time()
        if row["baseline"] in cfg.unavailable:
            return {"repo": row["full_name"], "status": "BASELINE_UNRUNNABLE", "eligible": False, "stratum": int(row["stratum"]),
                    "draw_order": int(row["draw_order"]), "baseline": row["baseline"], "baseline_source": row["baseline_source"],
                    "minutes": 0.0, "track": "B"}
        try:
            stt = ds.run_repo(row, rel_all, runs, cfg)
        except Exception as e:
            stt = {"repo": row["full_name"], "status": "ERROR", "error": str(e)[:300], "eligible": False}
        stt.update(stratum=int(row["stratum"]), draw_order=int(row["draw_order"]), baseline=row["baseline"],
                   baseline_source=row["baseline_source"], minutes=round((time.time() - t0) / 60, 1), track="B")
        return stt

    with ThreadPoolExecutor(max_repos) as ex:
        while True:
            if time.time() < deadline:
                for s in order:
                    while len(futs) < max_repos and ptr[s] < len(order[s]) and elig[s] + infl[s] < cfg.n_per_stratum:
                        row = order[s][ptr[s]]; ptr[s] += 1
                        if row["full_name"] in done:
                            continue
                        futs[ex.submit(one, row)] = s; infl[s] += 1
            else:
                timed_out = True
            if not futs:
                break
            fin, _ = wait(list(futs), return_when=FIRST_COMPLETED)
            for fu in fin:
                s = futs.pop(fu); infl[s] -= 1
                stt = fu.result()
                if str(stt.get("eligible")) == "True":
                    elig[s] += 1
                status = pd.concat([status, pd.DataFrame([stt])], ignore_index=True)
                status.to_csv(sp, index=False)
                log(f"[stratum {s}] {stt['repo']}: {stt.get('status')} eligible={stt.get('eligible')} "
                    f"verified={stt.get('files_baseline_verified')}/{stt.get('files_sampled')} {stt['minutes']} min | "
                    + " ".join(f"s{k}:{elig[k]}/{cfg.n_per_stratum}" for k in order))
    if timed_out:
        log("time budget reached during the sweep"); return 3
    log("sweep finished; confirming candidate breaks (3 seeds, 2x time limit)")
    n = ds.confirm(runs, {}, cfg)
    log(f"confirmation runs: {n}")
    return 3 if time.time() > deadline else 0


def report(cfg):
    import report as rp
    rel_all, rel = releases(cfg)
    runs = ds.RunLog(OUT / "runs.csv")
    sample = pd.read_csv(OUT / "sample_frame.csv")
    sp = OUT / "repo_status.csv"
    status = pd.read_csv(sp) if sp.exists() else pd.DataFrame(columns=["repo", "stratum", "eligible", "status", "draw_order", "baseline_source"])
    log("bisecting, Z3 attribution, tables")
    rp.build(cfg, runs, rel, rel_all, sample, status, CASE, OUT, CACHE)
    log("report written: out/report_numbers.md, out/classification_sheet.csv, out/results_by_stratum.csv")


def pack():
    name = HERE / f"results_{time.strftime('%Y%m%d_%H%M')}"
    shutil.make_archive(str(name), "zip", OUT)
    log(f"results zip: {name}.zip")
    return f"{name}.zip"


def status_cmd(cfg):
    sp, rp_ = OUT / "repo_status.csv", OUT / "runs.csv"
    if rp_.exists():
        runs = ds.RunLog(rp_).df
        print(f"verifier runs recorded: {len(runs)}  (last write {time.ctime(rp_.stat().st_mtime)})")
        print(runs.groupby("condition").size().to_string())
    if sp.exists():
        s = pd.read_csv(sp)
        g = s.groupby("stratum").agg(tried=("repo", "size"), eligible=("eligible", lambda x: x.astype(str).eq("True").sum()),
                                     minutes=("minutes", "sum"))
        g["target"] = load_cfg().n_per_stratum
        print(g.to_string())
    zips = sorted(HERE.glob("results_*.zip"))
    print("results zip:", zips[-1].name if zips else "not yet")
    if (OUT / "report_numbers.md").exists():
        print("\n" + (OUT / "report_numbers.md").read_text()[:2500])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "prep", "run", "report", "pack", "all", "status"])
    ap.add_argument("--hours", type=float, default=23)
    a = ap.parse_args()
    cfg = load_cfg()
    t0 = time.time()
    if a.cmd == "check":
        sys.exit(0 if check(cfg) else 1)
    if a.cmd == "prep":
        prep(cfg); return
    if a.cmd == "run":
        sys.exit(run(cfg, a.hours))
    if a.cmd == "report":
        report(cfg); pack(); return
    if a.cmd == "pack":
        pack(); return
    if a.cmd == "status":
        status_cmd(cfg); return
    # all
    if not (OUT / "PREP_DONE").exists():
        prep(cfg)
    left = a.hours - (time.time() - t0) / 3600
    rc = run(cfg, max(0.25, left - 1.0))      # keep the last hour for confirmation leftovers + report
    if rc == 3:
        log("not finished; partial report + zip, then the job resubmits itself")
    report(cfg)
    pack()
    sys.exit(rc)


if __name__ == "__main__":
    main()
