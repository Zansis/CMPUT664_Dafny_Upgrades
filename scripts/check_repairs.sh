#!/usr/bin/env bash
# Re-check the three hand repairs (Section 3.3 of the report).
# For each file: original and repaired versions on the repo's baseline, 4.10.0 and 4.11.0,
# plus the Power2 solver-option probe. Needs: bash, git, curl, unzip, ~2 GB disk, internet.
# Usage: bash scripts/check_repairs.sh            (writes results/repair_check.csv)
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="${WORK:-$ROOT/.repair_work}"
CORES="${CORES:-4}"
mkdir -p "$WORK/dafny" "$WORK/src"
export DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=1

asset() {  # Dafny release zip for Linux
  case "$1" in 4.11.0) echo "https://github.com/dafny-lang/dafny/releases/download/v4.11.0/dafny-4.11.0-x64-ubuntu-22.04.zip";;
               *)      echo "https://github.com/dafny-lang/dafny/releases/download/v$1/dafny-$1-x64-ubuntu-20.04.zip";; esac; }

dafny_bin() {
  local v=$1 d="$WORK/dafny/$1"
  if [ ! -x "$d/dafny/dafny" ]; then
    mkdir -p "$d" && curl -sSL -o "$d/d.zip" "$(asset "$v")" && unzip -q -o "$d/d.zip" -d "$d" && rm "$d/d.zip"
    chmod +x "$d/dafny/dafny" "$d/dafny/z3/bin/"* 2>/dev/null
  fi
  echo "$d/dafny/dafny"
}

checkout() {  # repo commit dir
  local dir="$WORK/src/$3"
  [ -d "$dir/.git" ] || git clone -q --filter=blob:none --no-checkout "https://github.com/$1" "$dir"
  git -C "$dir" checkout -q -f "$2"
  echo "$dir"
}

OUTCSV="$ROOT/results/repair_check.csv"
echo "file,version,variant,extra,verified,errors" > "$OUTCSV"

verify() {  # label version variant srcdir relpath file_to_use limit extra...
  local name=$1 v=$2 variant=$3 dir=$4 rel=$5 use=$6 limit=$7; shift 7
  cp "$use" "$dir/$rel"
  local out
  out=$("$(dafny_bin "$v")" verify --cores "$CORES" --verification-time-limit "$limit" "$@" "$dir/$rel" 2>&1)
  local line; line=$(echo "$out" | grep -E "finished with" | tail -1)
  local ver err; ver=$(echo "$line" | grep -oE "[0-9]+ verified" | grep -oE "[0-9]+"); err=$(echo "$line" | grep -oE "[0-9]+ errors?" | grep -oE "[0-9]+")
  local extra; extra=$(echo "$*" | grep -oE "eager_threshold=[0-9]+" || true)
  echo "$name,$v,$variant,$extra,${ver:-NA},${err:-NA}" | tee -a "$OUTCSV"
}

LIB=$(checkout dafny-lang/libraries b486ff7faadbf306ed7e71386a2b0aeb1e38bd4d libraries)
ROAR=$(checkout Necried/RoaringBitmapsDafny 8d386b863353514e8d04263bd3dd9099b1f07469 roaring)
O="$ROOT/repairs/original_files"; F="$ROOT/repaired_files"

for v in 4.1.0 4.10.0 4.11.0; do
  for variant in original repaired; do
    src=$([ $variant = original ] && echo "$O" || echo "$F")
    verify Power2.dfy       $v $variant "$LIB" src/NonlinearArithmetic/Power2.dfy                 "$src/Power2.dfy"       60 --disable-nonlinear-arithmetic
    verify ModInternals.dfy $v $variant "$LIB" src/NonlinearArithmetic/Internals/ModInternals.dfy "$src/ModInternals.dfy" 60 --disable-nonlinear-arithmetic
  done
  cp "$O/Power2.dfy" "$LIB/src/NonlinearArithmetic/Power2.dfy"; cp "$O/ModInternals.dfy" "$LIB/src/NonlinearArithmetic/Internals/ModInternals.dfy"
done
for v in 4.8.1 4.10.0 4.11.0; do
  for variant in original repaired; do
    src=$([ $variant = original ] && echo "$O" || echo "$F")
    verify Utils.dfy $v $variant "$ROAR" utils/Utils.dfy "$src/Utils.dfy" 30
  done
done
# Solver-option probe: unmodified Power2 on 4.11.0 with an explicit quantifier-instantiation threshold
for t in 10 50 100 200; do
  verify Power2.dfy 4.11.0 original "$LIB" src/NonlinearArithmetic/Power2.dfy "$O/Power2.dfy" 60 \
    --disable-nonlinear-arithmetic --boogie "/proverOpt:O:smt.qi.eager_threshold=$t"
done
echo "wrote $OUTCSV"
