#!/usr/bin/env bash
# Run under a fresh experiment root containing sf/, blis/, fast/, code/.
set -euo pipefail
test -f sf/src/main.cpp
test -f blis/go.mod
test -f code/batch.go
export GOTOOLCHAIN=local GOMAXPROCS=2 GOTELEMETRY=off
(
    cd blis
    go build -trimpath -mod=readonly -o ../blis-cli .
    go build -trimpath -mod=readonly -o ../blis-batch ../code/batch.go
)
make -C sf bin/servefold
flags=(-O3 -march=native -std=c++20 -DSTRONG -DCORE7 -DSPAN8)
g++ "${flags[@]}" -Wall -Wextra sf/src/main.cpp -o sf/bin/servefold-H
g++ "${flags[@]}" -DTAIL_LRU -Isf/src -Isf/baselines code/decode.cpp -o decode
sha256sum blis-cli blis-batch sf/bin/servefold{,-H} decode
