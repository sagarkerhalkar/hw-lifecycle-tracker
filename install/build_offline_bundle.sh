#!/usr/bin/env bash
# Build an OFFLINE installation bundle on any machine that has internet (once).
# The zip contains the app plus Python packages ("wheels") for Windows, macOS (Intel + Apple Silicon)
# and Linux (x86_64 + ARM / Raspberry Pi), for Python 3.10 - 3.13.
# Copy the zip to the customer site by USB, unzip, run install/install.sh or install\install.ps1.
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION="$(python3 -c 'import re,pathlib; print(re.search(r"__version__ = \"(.+?)\"", pathlib.Path("app/__init__.py").read_text()).group(1))')"
OUT="dist/hwtrack-offline-$VERSION"
rm -rf "$OUT" && mkdir -p "$OUT/wheels"

PLATFORMS="win_amd64 macosx_11_0_arm64 macosx_10_12_x86_64 manylinux2014_x86_64 manylinux2014_aarch64"
for pyver in 310 311 312 313; do
  for plat in $PLATFORMS; do
    echo "== Python $pyver / $plat"
    python3 -m pip download -q -d "$OUT/wheels" --only-binary=:all: --python-version "$pyver" --platform "$plat" \
      -r requirements.txt -r requirements-optional.txt || echo "   (some packages unavailable for $plat/$pyver)"
  done
done

git archive --format=tar HEAD | tar -x -C "$OUT"
( cd dist && zip -qr "hwtrack-offline-$VERSION.zip" "hwtrack-offline-$VERSION" )
echo "Offline bundle: dist/hwtrack-offline-$VERSION.zip ($(du -h "dist/hwtrack-offline-$VERSION.zip" | cut -f1))"
