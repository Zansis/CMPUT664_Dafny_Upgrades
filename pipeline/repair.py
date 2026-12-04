"""Repair helpers: guard that a repair only touches proof text, line-diff effort, optional LLM loop."""
import difflib, re

FORBIDDEN = [r"\bassume\b", r"\{:\s*axiom\s*\}", r"\{:\s*verify\s+false\s*\}", r"\{:\s*extern", r"\{:\s*only\b",
             r"@Axiom", r"\bexpect\b", r"--allow-axioms"]
SPEC_RE = re.compile(r"^\s*(requires|ensures|reads|modifies|returns|yields)\b(.*)$")
DECL_RE = re.compile(r"^\s*(?:ghost\s+|static\s+|opaque\s+|twostate\s+|least\s+|greatest\s+|abstract\s+)*"
                     r"(method|lemma|function|predicate|constructor|iterator|function\s+method|predicate\s+method)\s+"
                     r"(?:\{[^}]*\}\s*)*([A-Za-z_][\w']*)")
PROOF_LINE = re.compile(r"^\s*(assert\b|invariant\b|decreases\b|calc\b|reveal\b|\}|\{|//|/\*|\*|==|<==|==>|"
                        r"[A-Za-z_][\w.']*\([^;]*\);\s*$|forall\b.*ensures|by\s*\{|$)")


def strip_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def specs_by_decl(src):
    out, cur = {}, None
    for ln in strip_comments(src).splitlines():
        m = DECL_RE.match(ln)
        if m:
            cur = m.group(2); out.setdefault(cur, [])
            continue
        s = SPEC_RE.match(ln)
        if s and cur:
            out[cur].append(" ".join((s.group(1) + s.group(2)).split()))
    return out


def guard(old, new):
    """Returns (ok, reasons, needs_human_review)."""
    reasons = []
    o, n = strip_comments(old), strip_comments(new)
    for rx in FORBIDDEN:
        if len(re.findall(rx, n)) > len(re.findall(rx, o)):
            reasons.append(f"adds forbidden construct {rx}")
    so, sn = specs_by_decl(old), specs_by_decl(new)
    for name, clauses in so.items():
        if name not in sn:
            reasons.append(f"declaration removed or renamed: {name}")
        elif sorted(clauses) != sorted(sn[name]):
            reasons.append(f"contract changed: {name}")
    removed = [l for l in difflib.ndiff(old.splitlines(), new.splitlines()) if l.startswith("- ")]
    risky = [l for l in removed if not PROOF_LINE.match(l[2:])]
    return (len(reasons) == 0, reasons, len(risky) > 0)


def diff_size(old, new):
    d = [l for l in difflib.ndiff(old.splitlines(), new.splitlines()) if l[:2] in ("+ ", "- ")]
    return sum(l.startswith("+ ") for l in d), sum(l.startswith("- ") for l in d)


PROMPT = """You are repairing a Dafny file that verified with Dafny {base} but fails with Dafny {target}.
Rules: change ONLY proof text (assert, calc, invariant, decreases, reveal, lemma calls, new helper lemmas).
Do NOT change any requires/ensures/reads/modifies clause, any executable statement, or any signature.
Do NOT add assume, {{:axiom}}, {{:verify false}}, {{:extern}} or expect.
Verifier output with Dafny {target}:
```
{errors}
```
File:
```dafny
{src}
```
Reply with the complete repaired file in one ```dafny block and nothing else."""


def extract_code(text):
    m = re.findall(r"```(?:dafny)?\n(.*?)```", text, re.S)
    return m[-1] if m else None
