"""Figure 1 of the report: independent causes by first failing release. Usage: python scripts/make_figure.py"""
from pathlib import Path
import pandas as pd, matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
ROOT = Path(__file__).resolve().parent.parent
g = pd.read_csv(ROOT / "classification/root_causes.csv")
g["kind"] = g.family.isin(["Language rule", "Library API"]).map({True: "Language rule or library API", False: "Proof, timeout, internal or unknown"})
key = lambda v: tuple(int(x) for x in v.split("."))
t = pd.crosstab(g.first_bad, g.kind)
t = t.loc[sorted(t.index, key=key)]
plt.rcParams.update({"font.size": 8, "font.family": "serif"})
fig, ax = plt.subplots(figsize=(6.2, 1.5))
colors = {"Language rule or library API": "#4C72B0", "Proof, timeout, internal or unknown": "#DD8452"}
bottom = None
for col in ["Language rule or library API", "Proof, timeout, internal or unknown"]:
    vals = t[col] if col in t else 0
    ax.bar(t.index, vals, bottom=bottom, color=colors[col], label=col, width=0.7, edgecolor="white", linewidth=0.5)
    bottom = vals if bottom is None else bottom + vals
ax.set_ylabel("Independent causes"); ax.set_xlabel("First failing Dafny release")
ax.spines[["top", "right"]].set_visible(False); ax.set_yticks(range(0, int(bottom.max()) + 2, 2))
ax.legend(frameon=False, loc="upper left")
fig.tight_layout(pad=0.2)
fig.savefig(ROOT / "report/fig_first_bad.pdf"); fig.savefig(ROOT / "results/fig_first_bad.png", dpi=200)
print(t)
