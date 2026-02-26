#!/bin/bash
# helicase: Rust SIMD FASTQ counter (single-threaded)
# Args: $1 = input FASTQ file path

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && cd .. && pwd )"
BIN="$SCRIPT_DIR/helicase/target/release/examples/helicase_counter"

if [ ! -f "$BIN" ]; then
    echo "Error: helicase_counter binary not found at $BIN" >&2
    echo "Build it with: (cd helicase && cargo build --release --examples)" >&2
    exit 1
fi

exec "$BIN" "$1"
