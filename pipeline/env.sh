# Loaded by setup.sh and job.sh. Uses the Alliance software stack; no pip installs needed.
if command -v module >/dev/null 2>&1; then
  module -q load StdEnv/2023 2>/dev/null
  module -q load python/3.11 2>/dev/null || module -q load python/3.12 2>/dev/null
  module -q load scipy-stack 2>/dev/null
fi
export DAFNY_EXTRA_LIB="$(pwd)/lib"   # libssl 1.1 for Dafny 3.0-3.3
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 GIT_TERMINAL_PROMPT=0 PYTHONUNBUFFERED=1
if ! python -c "import pandas, numpy, scipy, matplotlib" 2>/dev/null; then
  echo "scipy-stack not found; creating a small virtualenv instead"
  [ -d .venv ] || { python -m venv .venv && . .venv/bin/activate && pip -q install --no-index pandas numpy scipy matplotlib 2>/dev/null || pip -q install pandas numpy scipy matplotlib; }
  . .venv/bin/activate
fi
