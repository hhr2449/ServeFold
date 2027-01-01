#!/usr/bin/env bash
set -euo pipefail
export LC_ALL=C
src=$(cd "$(dirname "$0")" && pwd)
out=${1:-$src}
mkdir -p "$out"
out=$(cd "$out" && pwd)
tmp=$(mktemp -d "$out/.fast29.XXXXXXXX")
trap 'rm -f "$tmp/fast29"; rmdir "$tmp"' EXIT
export TMPDIR="$tmp"
source_id=$(cd "$src/src" && sha256sum *.cpp *.hpp | sha256sum | cut -d' ' -f1)
for page in 32 64; do
  name=fast29
  if [[ $page == 64 ]]; then name=fast29-p64; fi
  "${CXX:-g++}" "-DSF29_SOURCE=\"$source_id\"" -std=c++20 -O3 -Wall -Wextra -DSF_PAGE="$page" "$src/src/main.cpp" -o "$tmp/fast29"
  mv "$tmp/fast29" "$out/$name"
  sha256sum "$out/$name"
done
