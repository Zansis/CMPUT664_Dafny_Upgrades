"""dafnystudy: Do Dafny upgrades break existing proofs? A stratified cross-version study.

Pipeline (each stage writes CSVs into OUT and is resumable):
  1 frame + filters (attrition)      4 sample (frozen, seeded)        7 bisection
  2 enrichment via git (no API)      5 run baseline + targets         8 Z3 attribution
  3 baseline detection + strata      6 confirm candidate breaks       9 classification sheet + stats

No GitHub API token is needed: repository metadata comes from partial git clones
(--filter=blob:none), which avoids API limits and API data gaps (Perils XII/XIII).
"""
from __future__ import annotations

import csv, hashlib, json, os, re, shutil, signal, subprocess, sys, time, zipfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, asdict
from pathlib import Path
from threading import Lock

import numpy as np
import pandas as pd
from threading import BoundedSemaphore

os.environ.setdefault("DOTNET_SYSTEM_GLOBALIZATION_INVARIANT", "1")   # HPC nodes may lack libicu
os.environ.setdefault("DOTNET_CLI_TELEMETRY_OPTOUT", "1")
_PROC_SEM = BoundedSemaphore(64)


def set_max_procs(n):
    """Cap concurrent Dafny processes across all threads (repos run in parallel on a cluster)."""
    global _PROC_SEM
    _PROC_SEM = BoundedSemaphore(max(1, int(n)))

# ----------------------------------------------------------------------------------------------
# Dafny releases (tag dates from `git for-each-ref` on dafny-lang/dafny, fetched 2026-11-19).
# refresh_release_table() re-derives this from git so new releases are picked up automatically.
# ----------------------------------------------------------------------------------------------
RELEASES = [
    ("3.0.0", "2021-02-03"), ("3.1.0", "2021-04-21"), ("3.2.0", "2021-07-13"), ("3.3.0", "2021-11-04"),
    ("3.4.0", "2022-02-08"), ("3.4.1", "2022-02-15"), ("3.4.2", "2022-02-21"), ("3.5.0", "2022-03-14"),
    ("3.6.0", "2022-05-11"), ("3.7.0", "2022-06-20"), ("3.7.1", "2022-06-21"), ("3.7.2", "2022-07-13"),
    ("3.7.3", "2022-07-19"), ("3.8.0", "2022-08-23"), ("3.8.1", "2022-09-01"), ("3.9.0", "2022-10-03"),
    ("3.9.1", "2022-10-27"), ("3.10.0", "2023-01-11"), ("3.11.0", "2023-02-01"), ("3.12.0", "2023-02-21"),
    ("3.13.0", "2023-03-02"), ("3.13.1", "2023-03-02"), ("4.0.0", "2023-03-02"), ("4.1.0", "2023-05-10"),
    ("4.2.0", "2023-07-20"), ("4.3.0", "2023-09-28"), ("4.4.0", "2023-12-12"), ("4.5.0", "2024-03-15"),
    ("4.6.0", "2024-03-28"), ("4.7.0", "2024-06-26"), ("4.8.0", "2024-08-28"), ("4.8.1", "2024-09-16"),
    ("4.9.0", "2024-10-30"), ("4.9.1", "2024-12-20"), ("4.9.2", "2025-02-03"), ("4.10.0", "2025-02-04"),
    ("4.11.0", "2025-08-25"),
]


def vkey(v: str):
    return tuple(int(x) for x in v.split("."))


def refresh_release_table(cache: Path, min_version="3.0.0"):
    """Re-read release tags + dates from git (treeless bare clone, ~5 MB)."""
    d = cache / "dafny-meta.git"
    if not d.exists():
        subprocess.run(["git", "clone", "-q", "--bare", "--filter=tree:0",
                        "https://github.com/dafny-lang/dafny.git", str(d)], check=True)
    else:
        subprocess.run(["git", "--git-dir", str(d), "fetch", "-q", "--tags"], check=False)
    out = subprocess.run(["git", "--git-dir", str(d), "for-each-ref",
                          "--format=%(refname:short) %(creatordate:short)", "refs/tags/v*"],
                         capture_output=True, text=True).stdout
    rel = []
    for line in out.splitlines():
        m = re.fullmatch(r"v(\d+\.\d+\.\d+) (\S+)", line.strip())
        if m and vkey(m.group(1)) >= vkey(min_version):
            rel.append((m.group(1), m.group(2)))
    rel.sort(key=lambda r: vkey(r[0]))
    return rel


# ----------------------------------------------------------------------------------------------
# Config
# ----------------------------------------------------------------------------------------------
@dataclass
class Config:
    out: str = "out"
    cache: str = "cache"
    frame_csv: str = "confirmed_repositories.csv"
    frame_date: str = "2026-11-14"           # when the frame was checked (report it)
    seed: int = 664
    # filters
    drop_datasets: bool = True               # benchmark / dataset / LLM-study corpora (not projects; Peril IV)
    drop_mirrors: bool = True                # Peril VI
    max_dfy_files: int = 2000                # generated corpora; also infeasible
    min_commits: int = 1                     # keep tiny repos: they are Hindle's "student" stratum, not noise
    min_version: str = "3.0.0"               # oldest baseline we can run (2.x assets are not uniformly named)
    latest: str = "4.11.0"
    # stratification
    strat_mode: str = "composite"            # composite | size | cross
    strat_vars: tuple = ("dfy_files_at_sha", "n_commits", "n_authors")
    L: int = 3                               # Hindle: about three groups (small / medium / big)
    n_per_stratum: int = 15                  # eligible repos per stratum (equal allocation: compare strata)
    max_files_per_repo: int = 25             # second-stage file sample
    max_file_bytes: int = 400_000
    # verification
    time_limit: int = 30                     # per-VC seconds (--verification-time-limit / /timeLimit)
    wall_timeout: int = 600                  # per-file wall clock cap (seconds)
    workers: int = 2                         # parallel dafny processes (Colab free: 2 CPUs)
    confirm_seeds: tuple = (11, 22, 33)
    confirm_time_factor: int = 2
    targets: str = "mid,latest"              # which upgrade targets to run
    unavailable: tuple = ()                  # tags without a Linux zip (set by the notebook)
    repo_overrides: dict = field(default_factory=dict)   # {"owner/repo": {"baseline": "4.1.0", "opts": [...]}}

    def paths(self):
        o, c = Path(self.out).absolute(), Path(self.cache).absolute()   # absolute: dafny runs with cwd = repo
        o.mkdir(parents=True, exist_ok=True); c.mkdir(parents=True, exist_ok=True)
        return o, c


# ----------------------------------------------------------------------------------------------
# Stage 1: frame + filters
# ----------------------------------------------------------------------------------------------
DATASET_RE = re.compile(r"(?:dafnybench|benchmark|dataset|data[-_ ]?set|corpus|mutdafny|study[-_ ]?data|"
                        r"replication|artifact|llm|gpt|prompt|fine[-_ ]?tun|synthes|autoformal|large[-_ ]language|"
                        r"program[-_ ]repair|proof[-_ ]?lifting|spec[-_ ]?gen|specs?[-_ ]quality)", re.I)
STUDENT_RE = re.compile(r"(?:assignment|homework|\bhw\d*\b|\blab\d*\b|\bcourse\b|\bclass\b|tarefa|trabalho|"
                        r"projeto|\btema\b|laborator|facultate|universidad|exercise|exerc|practic|tutorial|"
                        r"learning|\bcs\d{3}|\bcmput|\bcse\d+|inginerie|semester|\bteme\b)", re.I)
MIRROR_RE = re.compile(r"\bmirror(?:ed)?\b", re.I)


def load_frame(path):
    df = pd.read_csv(path, encoding="utf-8-sig")
    for c in ("fork", "archived"):
        df[c] = df[c].astype(str).str.lower().eq("true")
    for c in ("dfy_file_count", "stars", "forks_count", "size_kb"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    text = df["full_name"].fillna("") + " " + df["description"].fillna("") + " " + df["first_dfy_path"].fillna("")
    df["flag_dataset"] = text.str.contains(DATASET_RE)
    df["flag_student"] = text.str.contains(STUDENT_RE)
    df["flag_mirror"] = df["description"].fillna("").str.contains(MIRROR_RE)
    return df


def apply_filters(df, cfg: Config):
    log = [("Frame: public GitHub repos with >=1 .dfy at default-branch HEAD", len(df))]
    df = df.sort_values(["fork", "stars", "pushed_at"], ascending=[True, False, False])
    df = df.drop_duplicates("tree_sha", keep="first"); log.append(("Remove byte-identical copies (same git tree)", len(df)))
    df = df[~df["fork"]]; log.append(("Remove forks (Peril I)", len(df)))
    if cfg.drop_mirrors:
        df = df[~df["flag_mirror"]]; log.append(("Remove self-described mirrors (Peril VI)", len(df)))
    if cfg.drop_datasets:
        df = df[~df["flag_dataset"]]; log.append(("Remove dataset/benchmark/LLM-study corpora (Peril IV)", len(df)))
    df = df[df["dfy_file_count"] <= cfg.max_dfy_files]; log.append((f"<= {cfg.max_dfy_files} .dfy files", len(df)))
    return df.reset_index(drop=True), log


# ----------------------------------------------------------------------------------------------
# Stage 2: enrichment from git (history, authors, CI pins, file list at the frame SHA)
# ----------------------------------------------------------------------------------------------
BOT_RE = re.compile(r"\[bot\]|github-actions|dependabot|noreply@github\.com$", re.I)


def git(*args, cwd=None, check=False, timeout=600):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    if check and r.returncode:
        raise RuntimeError(r.stderr[-500:])
    return r


def bare_clone(full_name, cache: Path):
    d = cache / "repos" / (full_name.replace("/", "__") + ".git")
    if not (d / "HEAD").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        r = git("clone", "-q", "--bare", "--filter=blob:none", f"https://github.com/{full_name}.git", str(d), timeout=900)
        if r.returncode:
            shutil.rmtree(d, ignore_errors=True)
            return None, r.stderr.strip()[-200:]
    return d, ""


def count_authors(lines):
    """Union-find over (name, email) so one person with two emails counts once (Peril X)."""
    parent = {}

    def f(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x

    for ln in lines:
        name, email = ln
        if BOT_RE.search(name) or BOT_RE.search(email):
            continue
        a, b = f("n:" + name.strip().lower()), f("e:" + email.strip().lower())
        parent[a] = b
    return len({f(x) for x in parent})


VER = r"([0-9]+\.[0-9]+\.[0-9]+)"
PIN_PATTERNS = [
    ("setup-dafny-action", re.compile(r"dafny-version[ \t]*:[ \t]*['\"]?([^'\"\n#]+?)['\"]?[ \t]*(?:#.*)?$", re.M)),
    ("release-download", re.compile(r"dafny-lang/dafny/releases/download/v" + VER)),
    ("dotnet-tool", re.compile(r"dotnet\s+tool\s+(?:install|update)[^\n]*dafny[^\n]*--version\s+" + VER, re.I)),
    ("env-var", re.compile(r"DAFNY_VERSION\s*[:=]\s*['\"]?" + VER)),
]
CI_PATH_RE = re.compile(r"(^\.github/workflows/.*\.ya?ml$|^\.config/dotnet-tools\.json$|(^|/)Dockerfile$|"
                        r"(^|/)Makefile$|^\.devcontainer/|^\.gitlab-ci\.yml$|^[^/]*\.sh$|^scripts?/[^/]*\.sh$)")


def matrix_values(txt, key):
    """Versions listed under a matrix key: `key: [4.0.0, 4.1.0]` or a `- 4.0.0` block list."""
    vals, lines = [], txt.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(r"^(\s*)" + re.escape(key) + r"\s*:\s*(.*)$", ln)
        if not m:
            continue
        rest = m.group(2)
        if rest.strip():
            vals += re.findall(VER, rest)
        else:
            ind = len(m.group(1))
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    continue
                if len(nxt) - len(nxt.lstrip()) <= ind and not nxt.lstrip().startswith("-"):
                    break
                vals += re.findall(VER, nxt)
    return vals


def matrix_floating(txt, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*:\s*\[([^\]]*)\]", txt, re.M)
    return [x.strip(" '\"") for x in m.group(1).split(",") if x.strip() and not re.fullmatch(VER, x.strip(" '\""))] if m else []


def detect_pins(gitdir, sha, paths):
    pins, floating = [], []
    for p in paths:
        if not CI_PATH_RE.search(p):
            continue
        r = git("--git-dir", str(gitdir), "cat-file", "-p", f"{sha}:{p}", timeout=120)
        if r.returncode:
            continue
        txt = r.stdout
        if p.endswith("dotnet-tools.json"):
            try:
                v = json.loads(txt).get("tools", {}).get("dafny", {}).get("version")
                if v:
                    pins.append(("dotnet-tools", v))
            except Exception:
                pass
        for kind, rx in PIN_PATTERNS:
            for m in rx.finditer(txt):
                v = m.group(1)
                if re.fullmatch(VER, v):
                    pins.append((kind, v))
                elif v.startswith("${{"):
                    # matrix: dafny-version: ${{ matrix.<key> }} -> versions listed under that matrix key;
                    # ${{ inputs.x }} is a reusable workflow: the caller file supplies the version
                    km = re.search(r"matrix\.([\w-]+)", v)
                    if km:
                        for mv in matrix_values(txt, km.group(1)):
                            pins.append(("matrix", mv))
                        for fv in matrix_floating(txt, km.group(1)):
                            floating.append(fv)
                elif v.strip():
                    floating.append(v)          # latest / nightly / 4.x
    return pins, floating


def enrich_one(full_name, sha, cache: Path):
    row = {"full_name": full_name}
    d, err = bare_clone(full_name, cache)
    if d is None:
        return {**row, "enrich_status": "CLONE_FAILED", "enrich_error": err}
    have = git("--git-dir", str(d), "cat-file", "-t", sha)
    if have.returncode or have.stdout.strip() != "commit":
        # history rewritten (rebase/force-push) or branch moved: Perils of Git #4 / GitHub XII
        return {**row, "enrich_status": "SHA_MISSING"}
    log = git("--git-dir", str(d), "log", "--format=%an\t%ae\t%ct", sha, timeout=600).stdout.splitlines()
    recs = [ln.split("\t") for ln in log if ln.count("\t") == 2]
    times = sorted(int(t) for _, _, t in recs)
    days = {time.strftime("%Y-%m-%d", time.gmtime(t)) for t in times}
    dfy_last = git("--git-dir", str(d), "log", "-1", "--format=%ct", sha, "--", "*.dfy", timeout=600).stdout.strip()
    paths = git("--git-dir", str(d), "ls-tree", "-r", "--name-only", sha, timeout=600).stdout.splitlines()
    dfy = [p for p in paths if p.endswith(".dfy")]
    pins, floating = detect_pins(d, sha, paths)
    row.update({
        "enrich_status": "OK",
        "n_commits": len(recs),
        "n_authors": count_authors([(a, e) for a, e, _ in recs]),
        "first_commit": time.strftime("%Y-%m-%d", time.gmtime(times[0])) if times else None,
        "last_commit": time.strftime("%Y-%m-%d", time.gmtime(times[-1])) if times else None,
        "active_days": len(days),
        "last_dfy_commit": time.strftime("%Y-%m-%d", time.gmtime(int(dfy_last))) if dfy_last else None,
        "dfy_files_at_sha": len(dfy),
        "has_dfyconfig": any(p.endswith("dfyconfig.toml") for p in paths),
        "has_ci_workflow": any(p.startswith(".github/workflows/") for p in paths),
        "ci_pins": ";".join(sorted({f"{k}:{v}" for k, v in pins})),
        "ci_floating": ";".join(sorted(set(floating))),
    })
    return row


def enrich(df, cfg: Config, workers=8, progress=True):
    out, cache = cfg.paths()
    path = out / "enriched.csv"
    done = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=["full_name"])
    todo = df[~df.full_name.isin(done.full_name)]
    rows, lock = [], Lock()
    t0 = time.time()
    with ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(enrich_one, r.full_name, r.commit_sha, cache): r.full_name for r in todo.itertuples()}
        for i, fu in enumerate(as_completed(futs), 1):
            try:
                rows.append(fu.result())
            except Exception as e:
                rows.append({"full_name": futs[fu], "enrich_status": "ERROR", "enrich_error": str(e)[:200]})
            if i % 25 == 0 or i == len(futs):
                with lock:
                    pd.concat([done, pd.DataFrame(rows)]).to_csv(path, index=False)
                if progress:
                    print(f"  enriched {i}/{len(futs)}  ({time.time()-t0:.0f}s)", flush=True)
    res = pd.concat([done, pd.DataFrame(rows)]) if rows else done
    res.to_csv(path, index=False)
    return res


# ----------------------------------------------------------------------------------------------
# Stage 3: baseline rule + eligibility + strata
# ----------------------------------------------------------------------------------------------
def release_at(date_str, releases):
    """Newest release published on or before date (what a developer would have installed)."""
    if not isinstance(date_str, str):
        return None
    cands = [v for v, d in releases if d <= date_str[:10]]
    return cands[-1] if cands else None


def choose_baseline(row, releases, cfg: Config):
    ov = cfg.repo_overrides.get(row["full_name"], {})
    if "baseline" in ov:
        return ov["baseline"], "override"
    pins = [p.split(":", 1)[1] for p in str(row.get("ci_pins") or "").split(";") if ":" in p]
    known = {v for v, _ in releases}
    pins = [p for p in pins if p in known]
    if pins:
        return max(pins, key=vkey), "ci_pin"          # newest version the project claims to support
    b = release_at(row.get("last_dfy_commit") or row.get("last_commit"), releases)
    return b, "date_inferred"


def targets_for(baseline, releases, which=("mid", "latest"), latest=None, unavailable=()):
    """`releases` is the full tag list (so 'mid' does not shift when a tag has no Linux zip);
    an unavailable pick moves to the next runnable release."""
    vs = [v for v, _ in releases]
    latest = latest or vs[-1]
    if baseline not in vs or vkey(baseline) >= vkey(latest):
        return []
    i, j = vs.index(baseline), vs.index(latest)

    def runnable(k):
        while k <= j and vs[k] in unavailable:
            k += 1
        return vs[min(k, j)]

    out = []
    if "next" in which:
        out.append(("next", runnable(i + 1)))
    if "mid" in which and j - i >= 2:
        out.append(("mid", runnable((i + j + 1) // 2)))
    if "latest" in which:
        out.append(("latest", latest))
    seen, res = set(), []
    for lab, v in out:
        if v not in seen:
            seen.add(v); res.append((lab, v))
    return res


def dalenius_hodges(x, L, nbins=None):
    x = np.asarray(x, float)
    nbins = nbins or max(20, min(100, int(np.sqrt(len(x)) * 2)))
    h, e = np.histogram(x, bins=nbins)
    cs = np.cumsum(np.sqrt(h))
    cuts = []
    for k in range(1, L):
        i = int(np.searchsorted(cs, cs[-1] * k / L))
        cuts.append(e[min(i + 1, len(e) - 1)])
    return sorted(set(cuts))


def stratify(df, cfg: Config):
    df = df.copy()
    X = np.column_stack([np.log10(df[v].astype(float).clip(lower=1)) for v in cfg.strat_vars])
    info = {"mode": cfg.strat_mode, "vars": list(cfg.strat_vars)}
    if cfg.strat_mode == "size":
        score = X[:, 0]
    elif cfg.strat_mode == "composite":
        Z = (X - X.mean(0)) / X.std(0).clip(min=1e-9)
        w, V = np.linalg.eigh(np.cov(Z.T))
        pc1 = V[:, -1] * np.sign(V[:, -1].sum())
        score = Z @ pc1
        info.update(pc1_loadings=dict(zip(cfg.strat_vars, np.round(pc1, 3))),
                    pc1_var_explained=round(float(w[-1] / w.sum()), 3))
    elif cfg.strat_mode == "cross":
        lv = []
        for k in range(X.shape[1]):
            c = dalenius_hodges(X[:, k], cfg.L)
            lv.append(np.digitize(X[:, k], c))
        df["stratum"] = ["-".join(map(str, t)) for t in zip(*lv)]
        return df, info
    else:
        raise ValueError(cfg.strat_mode)
    cuts = dalenius_hodges(score, cfg.L)
    df["strat_score"] = score
    df["stratum"] = np.digitize(score, cuts)
    info["cuts_score"] = [round(float(c), 3) for c in cuts]
    # per-variable DH levels, reported as a cross-tab for transparency
    for k, v in enumerate(cfg.strat_vars):
        df[f"lvl_{v}"] = np.digitize(X[:, k], dalenius_hodges(X[:, k], cfg.L))
    return df, info


def draw_order(df, seed):
    rng = np.random.default_rng(seed)
    parts = []
    for s, sub in df.groupby("stratum", sort=True):
        sub = sub.iloc[rng.permutation(len(sub))].copy()
        sub["draw_order"] = np.arange(1, len(sub) + 1)
        parts.append(sub)
    return pd.concat(parts).reset_index(drop=True)


def file_sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ----------------------------------------------------------------------------------------------
# Dafny installation and invocation
# ----------------------------------------------------------------------------------------------
OS_TAGS = ["ubuntu-22.04", "ubuntu-20.04", "ubuntu-18.04", "ubuntu-16.04"]
_install_lock = Lock()


def install_dafny(ver, cache: Path):
    root = Path(cache).absolute() / "dafny" / ver
    exe = root / "dafny" / "dafny"
    if exe.exists():
        return exe
    with _install_lock:
        if exe.exists():
            return exe
        root.mkdir(parents=True, exist_ok=True)
        last = None
        known = {}
        kp = cache / "release_assets.json"
        if kp.exists():
            known = json.loads(kp.read_text())
        tags = [known[ver].rsplit("-x64-", 1)[1][:-4]] if known.get(ver) else OS_TAGS
        for os_tag in tags:
            url = f"https://github.com/dafny-lang/dafny/releases/download/v{ver}/dafny-{ver}-x64-{os_tag}.zip"
            zp = root / "d.zip"
            try:
                urllib.request.urlretrieve(url, zp)
            except Exception as e:
                last = e; continue
            with zipfile.ZipFile(zp) as z:
                z.extractall(root)      # zipfile, not `unzip`, then restore exec bits
            zp.unlink()
            for p in (root / "dafny").rglob("*"):
                if p.is_file():
                    p.chmod(p.stat().st_mode | 0o111)
            return exe
        raise RuntimeError(f"no linux asset for Dafny {ver}: {last}")


def asset_url(ver):
    for os_tag in OS_TAGS:
        url = f"https://github.com/dafny-lang/dafny/releases/download/v{ver}/dafny-{ver}-x64-{os_tag}.zip"
        try:
            req = urllib.request.Request(url, method="HEAD")
            with urllib.request.urlopen(req, timeout=30) as r:
                if r.status == 200:
                    return url
        except Exception:
            continue
    return None


def available_releases(releases, cache: Path):
    """Keep only releases with a Linux x64 zip (some hotfix tags, e.g. 4.9.2, have none). Cached."""
    p = cache / "release_assets.json"
    known = json.loads(p.read_text()) if p.exists() else {}
    for v, _ in releases:
        if v not in known:
            known[v] = asset_url(v)
    p.write_text(json.dumps(known, indent=1))
    return [(v, d) for v, d in releases if known.get(v)]


_cli_cache = {}


def supports_verify_cmd(ver, cache):
    if ver not in _cli_cache:
        exe = install_dafny(ver, cache)
        r = subprocess.run([str(exe), "verify", "--help"], capture_output=True, text=True, timeout=120, env=_dafny_env())
        _cli_cache[ver] = r.returncode == 0 and "--verification-time-limit" in (r.stdout + r.stderr)
    return _cli_cache[ver]


def default_z3(ver, cache):
    """Dafny 3.x runs Z3 4.8.5, Dafny 4.0-4.11 runs Z3 4.12.1 (checked with strace)."""
    d = install_dafny(ver, cache).parent / "z3" / "bin"
    name = "z3-4.8.5" if vkey(ver) < (4, 0, 0) else "z3-4.12.1"
    p = d / name
    if not p.exists():
        p = d / "z3"
    return p if p.exists() else None


# options that change semantics and appear in RUN headers / dfyconfig; legacy <-> new names
SEMANTIC_OPTS = {
    "function-syntax": "functionSyntax", "unicode-char": "unicodeChar", "quantifier-syntax": "quantifierSyntax",
    "disable-nonlinear-arithmetic": "noNLarith", "relax-definite-assignment": None, "standard-libraries": None,
    "general-traits": "generalTraits", "general-newtypes": "generalNewtypes", "type-system-refresh": "typeSystemRefresh",
    "allow-axioms": None, "allow-deprecation": None, "default-function-opacity": None,
    "manual-triggers": None, "isolate-assertions": None, "allow-warnings": None, "resource-limit": "rlimit",
}
LEGACY_TO_NEW = {v: k for k, v in SEMANTIC_OPTS.items() if v}


def file_options(path: Path, repo_root: Path):
    """Options from `// RUN:` headers and the nearest dfyconfig.toml -> canonical {name: value}."""
    opts = {}
    try:
        head = path.read_text(errors="ignore").splitlines()[:30]
    except Exception:
        head = []
    for ln in head:
        if "RUN:" not in ln:
            continue
        for m in re.finditer(r"(?<!\S)--([a-z][a-z-]+)(?:[:= ]([^\s\"']+))?", ln):
            if m.group(1) in SEMANTIC_OPTS:
                v = m.group(2)
                opts[m.group(1)] = None if (v is None or v.startswith("%") or v.startswith("-")) else v
        for m in re.finditer(r"(?<!\S)/([a-zA-Z]+)(?::(\S+))?", ln):
            if m.group(1) in LEGACY_TO_NEW:
                opts[LEGACY_TO_NEW[m.group(1)]] = m.group(2)
    d = path.parent
    while True:
        cfgf = d / "dfyconfig.toml"
        if cfgf.exists():
            try:
                import tomllib
                t = tomllib.loads(cfgf.read_text())
                for k, v in (t.get("options") or {}).items():
                    if k in SEMANTIC_OPTS and k not in opts:
                        opts[k] = str(v).lower() if isinstance(v, bool) else str(v)
            except Exception:
                pass
            break
        if d == repo_root or d.parent == d:
            break
        d = d.parent
    return opts


def render_opts(opts, new_cli):
    out = []
    for k, v in opts.items():
        if new_cli:
            out.append(f"--{k}" if v in (None, "true") else f"--{k}:{v}")
        else:
            lk = SEMANTIC_OPTS.get(k)
            if not lk:
                continue
            if lk == "noNLarith":
                if v in (None, "true"):
                    out.append("/noNLarith")
            else:
                vv = {"true": "1", "false": "0", None: "1"}.get(v, v)
                out.append(f"/{lk}:{vv}")
    return out


def _dafny_env():
    """Dafny 3.0-3.3 run on .NET 5, which needs libssl 1.1 (absent on current Linux). DAFNY_EXTRA_LIB points to a
    folder holding libssl.so.1.1 + libcrypto.so.1.1; other versions ignore it (different sonames)."""
    env = dict(os.environ)
    extra = env.get("DAFNY_EXTRA_LIB")
    if extra and Path(extra).is_dir():
        env["LD_LIBRARY_PATH"] = extra + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    return env


SUMMARY_RE = re.compile(r"finished with (\d+) verified, (\d+) errors?(?:, (\d+) time outs?)?(?:, (\d+) out of resource)?")
ERR_RE = re.compile(r"^(.*?\.dfy)(?:\[[^\]\n]*\])*\((\d+),(\d+)\): Error: (.*)$", re.M)   # [Module] tags: refinement
TIMEOUT_LINE_RE = re.compile(r"(timed out|Verification out of resource|time out)", re.I)
ERROR_KINDS = [
    ("syntax_function_method", r"function method|predicate method|function-syntax"),
    ("syntax_quantifier", r"quantifier-syntax|quantifier syntax"), ("unicode_char", r"unicode"),
    ("include_or_project", r"included file|include directive|dfyconfig"),
    ("postcondition", r"postcondition"), ("precondition", r"precondition|call might violate|function precondition"),
    ("loop_invariant", r"invariant"), ("termination", r"decreases|terminat"), ("assertion", r"assertion"),
    ("calc_step", r"calculation step"), ("frame", r"reads|modif|frame"), ("bounds", r"index out of range|out of bounds"),
    ("division", r"division by zero"), ("subset_type", r"subset constraint|satisfy the subset|witness"),
    ("assign_such_that", r"cannot establish the existence|:\|"), ("definite_assignment", r"must be assigned|definitely assigned"),
    ("overflow_or_conversion", r"conversion|overflow|out of range"), ("out_of_resource", r"out of resource"),
    ("timeout", r"timed out|time out"),
]


def error_kind(msg):
    m = msg.lower()
    for k, rx in ERROR_KINDS:
        if re.search(rx, m):
            return k
    return "other"


def run_dafny(ver, file: Path, repo_root: Path, cache: Path, *, new_cli=None, time_limit=30, wall=600,
              seed=None, solver=None, opts=None):
    exe = install_dafny(ver, cache)
    new_cli = supports_verify_cmd(ver, cache) if new_cli is None else new_cli
    opts = dict(opts or {})
    dropped = []
    for attempt in range(len(opts) + 1):
        if new_cli:
            cmd = [str(exe), "verify", str(file), "--cores", "1", "--verification-time-limit", str(time_limit)]
            if seed is not None:
                cmd += ["--boogie", f"-randomSeed:{seed}"]
            if solver:
                cmd += ["--solver-path", str(solver)]
        else:
            cmd = [str(exe), "/compile:0", "/vcsCores:1", f"/timeLimit:{time_limit}", str(file)]
            if seed is not None:
                cmd.insert(-1, f"/randomSeed:{seed}")
            if solver:
                cmd.insert(-1, f"/proverOpt:PROVER_PATH={solver}")
        cmd += render_opts(opts, new_cli)
        with _PROC_SEM:
            t0 = time.time()
            p = subprocess.Popen(cmd, cwd=repo_root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 start_new_session=True, env=_dafny_env())
            try:
                out, _ = p.communicate(timeout=wall)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                out, _ = p.communicate()
                rc = None
            secs = time.time() - t0
        bad = re.search(r"['\"`](?:--|/)([A-Za-z][A-Za-z-]*)", out) if rc == 1 else None
        if bad and opts:
            name = bad.group(1)
            key = name if name in opts else LEGACY_TO_NEW.get(name, name)
            if key in opts:
                dropped.append(key); opts.pop(key); continue
        break
    return parse_output(out, rc, secs) | {"cmd": " ".join(cmd[1:]), "opts_dropped": ";".join(dropped),
                                          "new_cli": new_cli}


def parse_output(out, rc, secs):
    res = {"rc": rc, "secs": round(secs, 2), "n_verified": None, "n_errors": None, "n_timeouts": 0, "n_oor": 0,
           "first_error_kind": "", "first_error_msg": "", "first_error_loc": "", "error_kinds": "", "tail": out[-1500:]}
    m = SUMMARY_RE.search(out)
    errs = ERR_RE.findall(out)
    if errs:
        f, l, c, msg = errs[0]
        res.update(first_error_msg=msg.strip()[:300], first_error_loc=f"{Path(f).name}:{l}:{c}",
                   first_error_kind=error_kind(msg),
                   error_kinds=";".join(sorted({error_kind(e[3]) for e in errs})))
    if rc is None:
        res["outcome"] = "WALL_TIMEOUT"
    elif re.search(r"parse errors? detected", out):
        res["outcome"] = "PARSE_ERROR"
    elif re.search(r"resolution/type errors? detected|type errors? detected|resolution errors? detected", out):
        res["outcome"] = "RESOLVE_ERROR"
    elif rc == 1 and re.search(r"Command-line|CLI: Error|recognized option|\*\*\* Error", out):
        res["outcome"] = "CLI_ERROR"
    elif m:
        v, e, t, o = (int(x) if x else 0 for x in m.groups())
        res.update(n_verified=v, n_errors=e, n_timeouts=t, n_oor=o)
        if e > 0:
            res["outcome"] = "PROOF_FAIL"
        elif t + o > 0:
            res["outcome"] = "TIMEOUT"
        else:
            res["outcome"] = "VERIFIED" if v > 0 else "VERIFIED_EMPTY"
    elif re.search(r"Unhandled exception|Exception:|Internal error|crash", out, re.I):
        res["outcome"] = "CRASH"
    else:
        res["outcome"] = "UNKNOWN"
    return res


# Dafny 4.0 changed three defaults (documented breaking changes). Re-running with these flags separates
# "needs mechanical syntax migration" from "the proof itself broke".
COMPAT_3X = {"function-syntax": "3", "quantifier-syntax": "3", "unicode-char": "false"}


def crosses_major(base, ver):
    return vkey(base) < (4, 0, 0) <= vkey(ver)


GOOD = {"VERIFIED"}
SYNTAX = {"PARSE_ERROR", "RESOLVE_ERROR"}
SLOW = {"TIMEOUT", "WALL_TIMEOUT"}


# ----------------------------------------------------------------------------------------------
# Stage 5: run baseline and targets for one repo
# ----------------------------------------------------------------------------------------------
def checkout(full_name, sha, cache: Path):
    gitdir, err = bare_clone(full_name, cache)
    if gitdir is None:
        return None, err
    wt = cache / "work" / full_name.replace("/", "__")
    if (wt / ".sha").exists() and (wt / ".sha").read_text() == sha:
        return wt, ""
    shutil.rmtree(wt, ignore_errors=True)
    wt.mkdir(parents=True)
    r = git("--git-dir", str(gitdir), "--work-tree", str(wt), "checkout", "-f", sha, "--", ".", timeout=1800)
    if r.returncode:
        return None, r.stderr[-200:]
    (wt / ".sha").write_text(sha)
    return wt, ""


def restore_worktrees(repo_sha: dict, runlog: "RunLog", cfg: Config):
    """After a Colab restart the local cache is gone; re-create checkouts for every repo in the run log."""
    _, cache = cfg.paths()
    missing = []
    for repo in sorted(set(runlog.df.repo)):
        sha = repo_sha.get(repo)
        if not sha:
            missing.append(repo); continue
        wt, err = checkout(repo, sha, cache)
        if wt is None:
            missing.append(repo)
    return missing


def pick_files(wt: Path, k, max_bytes, seed, all_files=False):
    files = sorted(p for p in wt.rglob("*.dfy") if p.is_file() and ".git" not in p.parts)
    ok = [p for p in files if p.stat().st_size <= max_bytes]
    rng = np.random.default_rng(seed)
    if all_files or len(ok) <= k:
        sel = ok
    else:
        sel = [ok[i] for i in sorted(rng.choice(len(ok), k, replace=False))]
    return files, sel


class RunLog:
    """Append-only CSV of every verifier run; keys make the pipeline resumable."""
    COLS = ["repo", "file", "version", "role", "condition", "seed", "solver", "outcome", "n_verified", "n_errors",
            "n_timeouts", "n_oor", "first_error_kind", "first_error_msg", "first_error_loc", "error_kinds", "secs",
            "rc", "opts", "opts_dropped", "new_cli", "cmd", "tail"]

    def __init__(self, path):
        self.path, self.lock = Path(path), Lock()
        self.df = pd.read_csv(self.path, keep_default_na=False) if self.path.exists() else pd.DataFrame(columns=self.COLS)
        self.idx = {}
        for r in self.df.to_dict("records"):
            self.idx[self._key(r)] = r
        self.keys = set(self.idx)

    @staticmethod
    def _key(r):
        return (r["repo"], r["file"], str(r["version"]), r["condition"], str(r["seed"]), str(r["solver"]))

    def has(self, **k):
        return self._key({**k}) in self.keys

    def get(self, repo, file, version, condition="default", seed="", solver=""):
        return self.idx.get((repo, file, str(version), condition, str(seed), str(solver)))

    def add(self, rec):
        with self.lock:
            rec = {c: rec.get(c, "") for c in self.COLS}
            rec["tail"] = str(rec["tail"]).replace("\r", " ")
            new = not self.path.exists()
            with open(self.path, "a", newline="") as f:
                w = csv.DictWriter(f, self.COLS)
                if new:
                    w.writeheader()
                w.writerow(rec)
            self._pending.append(rec)
            self.idx[self._key(rec)] = rec
            self.keys.add(self._key(rec))

    @property
    def df(self):
        if self._pending:
            self._df = pd.concat([self._df, pd.DataFrame(self._pending)], ignore_index=True)
            self._pending = []
        return self._df

    @df.setter
    def df(self, v):
        self._df, self._pending = v, []


def verify_many(jobs, runlog: RunLog, cache: Path, cfg: Config):
    """jobs: dicts with repo, wt, file(rel), version, role, condition, seed, solver, opts, new_cli."""
    todo = [j for j in jobs if not runlog.has(repo=j["repo"], file=j["file"], version=j["version"],
                                              condition=j["condition"], seed=j.get("seed", ""), solver=j.get("solver", ""))]
    for v in sorted({j["version"] for j in todo}, key=vkey):
        install_dafny(v, cache); supports_verify_cmd(v, cache)

    def work(j):
        base_tl = cfg.repo_overrides.get(j["repo"], {}).get("time_limit", cfg.time_limit)
        tl = base_tl * (cfg.confirm_time_factor if j["condition"].startswith("confirm") else 1)
        r = run_dafny(j["version"], j["wt"] / j["file"], j["wt"], cache, new_cli=j.get("new_cli"),
                      time_limit=tl, wall=cfg.wall_timeout * (2 if j["condition"].startswith("confirm") else 1),
                      seed=(int(j["seed"]) if str(j.get("seed", "")).strip() else None),
                      solver=(j.get("solver_path") or None), opts=j.get("opts"))
        runlog.add({**{k: j.get(k, "") for k in ("repo", "file", "version", "role", "condition", "seed", "solver")},
                    **r, "opts": json.dumps(j.get("opts") or {})})
        return r["outcome"]

    if not todo:
        return 0
    with ThreadPoolExecutor(min(cfg.workers, len(todo))) as ex:
        list(ex.map(work, todo))
    return len(todo)


def run_repo(row, releases, runlog: RunLog, cfg: Config, all_files=False):
    """Baseline on sampled files, then targets on files that verify at baseline. Returns a status dict."""
    _, cache = cfg.paths()
    repo, sha, base = row["full_name"], row["commit_sha"], row["baseline"]
    wt, err = checkout(repo, sha, cache)
    if wt is None:
        return {"repo": repo, "status": "CHECKOUT_FAILED", "error": err}
    allf, sel = pick_files(wt, cfg.max_files_per_repo, cfg.max_file_bytes,
                           cfg.seed + int(hashlib.md5(repo.encode()).hexdigest()[:6], 16), all_files)
    ov = cfg.repo_overrides.get(repo, {})
    # one CLI mode per repo so the mode itself cannot cause a difference between versions
    new_cli = supports_verify_cmd(base, cache)
    jobs = []
    for f in sel:
        rel = str(f.relative_to(wt))
        opts = {**file_options(f, wt), **ov.get("opts", {})}
        jobs.append(dict(repo=repo, wt=wt, file=rel, version=base, role="baseline", condition="default", seed="",
                         solver="", opts=opts, new_cli=new_cli))
    verify_many(jobs, runlog, cache, cfg)
    base_ok = [j for j in jobs if (runlog.get(repo, j["file"], base) or {}).get("outcome") in GOOD]
    tg = targets_for(base, releases, tuple(cfg.targets.split(",")), cfg.latest, cfg.unavailable)
    tjobs = [dict(j, version=v, role=lab) for lab, v in tg for j in base_ok]
    verify_many(tjobs, runlog, cache, cfg)
    cjobs = []
    for j in tjobs:
        o = (runlog.get(repo, j["file"], j["version"]) or {}).get("outcome")
        if crosses_major(base, j["version"]) and o in SYNTAX:
            cjobs.append(dict(j, condition="compat", opts={**j["opts"], **COMPAT_3X}))
    verify_many(cjobs, runlog, cache, cfg)
    return {"repo": repo, "status": "DONE", "files_total": len(allf), "files_sampled": len(sel),
            "files_baseline_verified": len(base_ok), "eligible": len(base_ok) > 0 and len(tg) > 0,
            "targets": ";".join(f"{l}:{v}" for l, v in tg), "new_cli": new_cli}


# ----------------------------------------------------------------------------------------------
# Stage 6-8: confirm, bisect, attribute
# ----------------------------------------------------------------------------------------------
def outcome_family(o):
    return "ok" if o in GOOD else "syntax" if o in SYNTAX else "slow" if o in SLOW else "proof" if o == "PROOF_FAIL" else "other"


def candidates(runlog: RunLog):
    d = runlog.df
    dd = d[d.condition == "default"]
    base = dd[dd.role == "baseline"][["repo", "file", "version", "outcome", "new_cli", "opts"]].rename(
        columns={"version": "baseline", "outcome": "base_outcome"})
    cols = ["repo", "file", "version", "role", "outcome", "first_error_kind", "first_error_msg", "first_error_loc", "error_kinds"]
    tg = dd[dd.role.isin(["next", "mid", "latest"])][cols]
    cp = d[d.condition == "compat"][cols[:3] + cols[4:]].rename(columns={c: "compat_" + c for c in cols[4:]})
    m = tg.merge(base, on=["repo", "file"]).merge(cp, on=["repo", "file", "version"], how="left")
    m = m[m.base_outcome.isin(GOOD)].copy()
    m["default_outcome"] = m["outcome"]
    m["migration_needed"] = m["outcome"].isin(SYNTAX) & m["compat_outcome"].notna() & (m["compat_outcome"].astype(str) != "")
    for c in cols[4:]:
        m.loc[m.migration_needed, c] = m.loc[m.migration_needed, "compat_" + c]
    m["condition_used"] = np.where(m.migration_needed, "compat", "default")
    m["family"] = m.outcome.map(outcome_family)
    return m.drop(columns=[c for c in m.columns if c.startswith("compat_")])


def confirm(runlog: RunLog, sample_rows: dict, cfg: Config):
    """Re-run every candidate break (baseline ok, target not ok) with 3 seeds and a doubled time limit."""
    _, cache = cfg.paths()
    c = candidates(runlog)
    c = c[c.family.isin(["proof", "slow", "other"]) & (c.outcome != "CLI_ERROR")]
    jobs = []
    for r in c.itertuples():
        wt = cache / "work" / r.repo.replace("/", "__")
        opts = json.loads(r.opts) if r.opts else {}
        topts = {**opts, **COMPAT_3X} if r.migration_needed else opts
        for s in cfg.confirm_seeds:
            for v, role, o in ((r.baseline, "baseline", opts), (r.version, r.role, topts)):
                jobs.append(dict(repo=r.repo, wt=wt, file=r.file, version=v, role=role, condition="confirm", seed=s,
                                 solver="", opts=o, new_cli=str(r.new_cli) == "True"))
    n = verify_many(jobs, runlog, cache, cfg)
    return n


def break_table(runlog: RunLog, cfg: Config):
    c = candidates(runlog)
    rows = []
    for r in c.itertuples():
        rec = r._asdict(); rec.pop("Index", None)
        if r.family == "ok":
            rec["label"] = "MIGRATION_ONLY" if r.migration_needed else "STABLE"
        elif r.outcome == "CLI_ERROR":
            rec["label"] = "TOOL_ERROR"
        elif r.family == "syntax":
            rec["label"] = "SYNTAX_BREAK"          # language/resolver change not fixed by compat flags: deterministic
        else:
            bo = [(runlog.get(r.repo, r.file, r.baseline, "confirm", s) or {}).get("outcome") for s in cfg.confirm_seeds]
            to = [(runlog.get(r.repo, r.file, r.version, "confirm", s) or {}).get("outcome") for s in cfg.confirm_seeds]
            if None in bo + to:
                rec["label"] = "UNCONFIRMED"
            elif all(o in GOOD for o in bo) and all(outcome_family(o) == "proof" for o in to):
                rec["label"] = "PROOF_BREAK"       # confirmed: fails on every seed, baseline passes on every seed
            elif all(o in GOOD for o in bo) and all(outcome_family(o) in ("proof", "slow") for o in to):
                rec["label"] = "TIMEOUT_BREAK" if all(outcome_family(o) == "slow" for o in to) else "PROOF_OR_TIMEOUT_BREAK"
            elif not all(o in GOOD for o in bo):
                rec["label"] = "BASELINE_UNSTABLE"  # the proof was already seed-sensitive before the upgrade
            elif all(o in GOOD for o in to):
                rec["label"] = "FLAKY_TARGET"      # passed on every re-run: not a version effect
            else:
                rec["label"] = "FLAKY"             # seed-sensitive on the new version
            rec["confirm_base"] = ";".join(map(str, bo)); rec["confirm_target"] = ";".join(map(str, to))
        rows.append(rec)
    return pd.DataFrame(rows)


CONFIRMED = {"PROOF_BREAK", "TIMEOUT_BREAK", "PROOF_OR_TIMEOUT_BREAK", "SYNTAX_BREAK"}


def bisect(bt: pd.DataFrame, runlog: RunLog, releases, cfg: Config, include_syntax=True):
    """First failing release between baseline and target (assumes one transition). Breaks run in parallel."""
    _, cache = cfg.paths()
    vs = [v for v, _ in releases]
    labs = CONFIRMED if include_syntax else CONFIRMED - {"SYNTAX_BREAK"}
    todo = bt[bt.label.isin(labs)].sort_values("version", key=lambda s: s.map(vkey)).drop_duplicates(["repo", "file", "baseline"])

    def one(r):
        wt = cache / "work" / r.repo.replace("/", "__")
        opts = json.loads(r.opts) if r.opts else {}
        if r.baseline not in vs or r.version not in vs:
            return None
        lo, hi = vs.index(r.baseline), vs.index(r.version)   # lo good, hi bad
        seen = {}
        while hi - lo > 1:
            mid = (lo + hi) // 2
            comp = bool(r.migration_needed) and crosses_major(r.baseline, vs[mid])
            cond = "compat" if comp else "default"
            j = dict(repo=r.repo, wt=wt, file=r.file, version=vs[mid], role="bisect", condition=cond, seed="",
                     solver="", opts={**opts, **COMPAT_3X} if comp else opts, new_cli=str(r.new_cli) == "True")
            verify_many([j], runlog, cache, cfg)
            o = (runlog.get(r.repo, r.file, vs[mid], cond) or {}).get("outcome")
            seen[vs[mid]] = o
            if o in GOOD:
                lo = mid
            else:
                hi = mid
        hc = "compat" if (bool(r.migration_needed) and crosses_major(r.baseline, vs[hi])) else "default"
        return {"repo": r.repo, "file": r.file, "baseline": r.baseline, "last_good": vs[lo], "first_bad": vs[hi],
                "first_bad_outcome": (runlog.get(r.repo, r.file, vs[hi], hc) or {}).get("outcome", r.outcome),
                "probes": json.dumps(seen)}

    rows = list(todo.itertuples())
    if not rows:
        return pd.DataFrame(columns=["repo", "file", "baseline", "last_good", "first_bad", "first_bad_outcome", "probes"])
    with ThreadPoolExecutor(min(cfg.workers, len(rows))) as ex:
        out = [o for o in ex.map(one, rows) if o]
    return pd.DataFrame(out)


def z3_attribution(bt, runlog: RunLog, cfg: Config):
    """Re-run the target Dafny with the baseline's Z3. Pass -> Z3 change explains the break; fail -> Dafny-side."""
    _, cache = cfg.paths()
    rows, jobs, pend = [], [], []
    for r in bt[bt.label.isin(CONFIRMED - {"SYNTAX_BREAK"})].itertuples():
        zb, zt = default_z3(r.baseline, cache), default_z3(r.version, cache)
        base = {"repo": r.repo, "file": r.file, "version": r.version}
        if zb is None or zt is None:
            rows.append({**base, "z3_attribution": "unknown"}); continue
        if zb.name == zt.name:
            rows.append({**base, "z3_attribution": "same_z3:dafny_side", "z3_baseline": zb.name, "z3_target": zt.name}); continue
        o0 = json.loads(r.opts) if r.opts else {}
        jobs.append(dict(repo=r.repo, wt=cache / "work" / r.repo.replace("/", "__"), file=r.file, version=r.version,
                         role=r.role, condition="z3swap", seed="", solver=zb.name, solver_path=str(zb),
                         opts={**o0, **COMPAT_3X} if r.migration_needed else o0, new_cli=str(r.new_cli) == "True"))
        pend.append((base, zb.name, zt.name))
    verify_many(jobs, runlog, cache, cfg)
    for base, zbn, ztn in pend:
        o = (runlog.get(base["repo"], base["file"], base["version"], "z3swap", "", zbn) or {}).get("outcome")
        rows.append({**base, "z3_baseline": zbn, "z3_target": ztn, "z3swap_outcome": o,
                     "z3_attribution": "z3_change" if o in GOOD else "dafny_side" if o else "unknown"})
    return pd.DataFrame(rows, columns=["repo", "file", "version", "z3_baseline", "z3_target", "z3swap_outcome", "z3_attribution"])


# ----------------------------------------------------------------------------------------------
# Stage 9: release notes for the classification sheet
# ----------------------------------------------------------------------------------------------
def release_notes(cache: Path):
    p = cache / "RELEASE_NOTES.md"
    if not p.exists():
        urllib.request.urlretrieve("https://raw.githubusercontent.com/dafny-lang/dafny/master/RELEASE_NOTES.md", p)
    txt = p.read_text()
    secs, cur = {}, None
    for ln in txt.splitlines():
        m = re.match(r"^# (\d+\.\d+(?:\.\d+)?)\s*$", ln)
        if m:
            cur = m.group(1) if m.group(1).count(".") == 2 else m.group(1) + ".0"
            secs[cur] = []
        elif cur:
            secs[cur].append(ln)
    return {k: "\n".join(v).strip() for k, v in secs.items()}


KEYWORDS = ["trigger", "opaque", "reveal", "fuel", "function", "predicate", "ghost", "unicode", "char", "type",
            "subset", "witness", "quantifier", "nonlinear", "arith", "seq", "set", "map", "multiset", "datatype",
            "trait", "calc", "assert", "by", "forall", "exists", "lemma", "termination", "decreases", "z3",
            "solver", "encoding", "boogie", "prelude", "auto", "inline", "well-formed", "definite", "resolution",
            "breaking", "deprecat", "soundness"]


def note_excerpt(notes, last_good, first_bad, releases, msg=""):
    vs = [v for v, _ in releases]
    i, j = vs.index(last_good), vs.index(first_bad)
    texts = [(v, notes.get(v, "")) for v in vs[i + 1:j + 1]]
    words = set(re.findall(r"[a-z]+", msg.lower())) | set(KEYWORDS)
    hits = []
    for v, t in texts:
        for ln in t.splitlines():
            l = ln.lower()
            if ln.strip().startswith(("-", "*", "•")) and (("breaking" in l) or ("soundness" in l) or
                                                         sum(w in l for w in words if len(w) > 3) >= 2):
                hits.append(f"[{v}] {ln.strip()[:240]}")
    return "\n".join(hits[:15]), " | ".join(f"https://github.com/dafny-lang/dafny/releases/tag/v{v}" for v, _ in texts)


# ----------------------------------------------------------------------------------------------
# Statistics
# ----------------------------------------------------------------------------------------------
def wilson(k, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0, c - h), min(1, c + h))


def cluster_bootstrap_ratio(per_repo: pd.DataFrame, num="breaks", den="files", B=5000, seed=0):
    """Ratio estimator sum(num)/sum(den), resampling repos (files inside a repo are not independent)."""
    rng = np.random.default_rng(seed)
    a, b = per_repo[num].to_numpy(float), per_repo[den].to_numpy(float)
    if len(a) == 0 or b.sum() == 0:
        return np.nan, np.nan, np.nan
    idx = rng.integers(0, len(a), (B, len(a)))
    with np.errstate(invalid="ignore", divide="ignore"):
        r = a[idx].sum(1) / b[idx].sum(1)
    return a.sum() / b.sum(), np.nanpercentile(r, 2.5), np.nanpercentile(r, 97.5)


def cliffs_delta(x, y):
    x, y = np.asarray(x), np.asarray(y)
    if len(x) == 0 or len(y) == 0:
        return np.nan
    gt = (x[:, None] > y[None, :]).sum(); lt = (x[:, None] < y[None, :]).sum()
    return (gt - lt) / (len(x) * len(y))
