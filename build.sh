#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

BBTOOLS_DIR="BBTools"
BBTOOLS_VERSION="39.76"
BBTOOLS_ARCHIVE="BBTools-${BBTOOLS_VERSION}.tar.gz"
BBTOOLS_URL="https://github.com/bbushnell/BBTools/archive/refs/tags/${BBTOOLS_VERSION}.tar.gz"

JRE_DIR="jre"
JRE_ARCHIVE="OpenJDK25U-jre_x64_linux_hotspot_25.0.1_8.tar.gz"
JRE_URL="https://github.com/adoptium/temurin25-binaries/releases/download/jdk-25.0.1%2B8/${JRE_ARCHIVE}"

echo "Initializing git submodules..."
if [ -d ".git" ]; then
    git submodule sync --recursive || true
    git submodule update --init --recursive
fi

echo "Ensuring BBTools is available..."
if [ ! -d "$BBTOOLS_DIR" ]; then
    wget -nc -O "$BBTOOLS_ARCHIVE" "$BBTOOLS_URL"
    tar -xzf "$BBTOOLS_ARCHIVE"
    mv "BBTools-${BBTOOLS_VERSION}" "$BBTOOLS_DIR"
    rm -f "$BBTOOLS_ARCHIVE"
    echo "BBTools installed at $ROOT_DIR/$BBTOOLS_DIR"
else
    echo "BBTools already present at $ROOT_DIR/$BBTOOLS_DIR"
fi

echo "Ensuring JRE is available..."
if [ ! -d "$JRE_DIR" ]; then
    wget -nc -O "$JRE_ARCHIVE" "$JRE_URL"
    tar -xzf "$JRE_ARCHIVE"
    mv jdk-25.0.1+8-jre "$JRE_DIR"
    rm -f "$JRE_ARCHIVE"
    echo "JRE installed at $ROOT_DIR/$JRE_DIR"
else
    echo "JRE already present at $ROOT_DIR/$JRE_DIR"
fi

if command -v cargo >/dev/null 2>&1; then
    echo "Building biofaster Rust binaries..."
    cargo build --release

    if [ -d "helicase" ]; then
        echo "Building helicase example binaries..."
        pushd helicase >/dev/null
        cargo build --release --examples
        popd >/dev/null
    fi

    if [ -d "paraseq_filt" ]; then
        echo "Building paraseq_filt CLI..."
        pushd paraseq_filt >/dev/null
        cargo build --release
        popd >/dev/null
    fi
else
    echo "Warning: cargo not found; skipping Rust builds."
fi

if command -v pixi >/dev/null 2>&1; then
    if [ -d "paraseq_filt" ]; then
        echo "Installing paraseq_filt Python package into pixi environment..."
        pixi run uv pip install ./paraseq_filt
    fi
    echo "Ensuring polars-bio is installed in pixi environment..."
    pixi run uv pip install polars-bio
else
    echo "Warning: pixi not found; skipping Python package installs."
fi

echo "Build/setup complete"
echo "BBTools: $ROOT_DIR/$BBTOOLS_DIR"
echo "JRE: $ROOT_DIR/$JRE_DIR"