#!/bin/bash
# Build the FEX/Metal app from this checkout or the corresponding source archive.
set -euo pipefail
cd "$(dirname "$0")/../.."
repo=$(pwd -P)
work=${1:?pass an external working directory containing deps/prefix}
work=$(cd "$work" && pwd -P)
version=${2:-0.2.65}
brew_root=$(brew --prefix)
python_root=$(cd "$(brew --prefix python@3.11)" && pwd -P)
py="$python_root/bin/python3.11"
revision=$("$py" -B tools/macos/build_identity.py --required "$repo")
unset PYTHONPATH PYTHONHOME
export PYTHONDONTWRITEBYTECODE=1
"$py" -B experiments/arm64-runtime/tools/build_native_source.py \
  --repository "$repo" --build-root "$work/build" --version "$version" --revision "$revision" \
  --dependency-prefix "$work/deps/prefix" --dependency-prefix "$brew_root" \
  --protoc "$brew_root/bin/protoc" --python-provider "$python_root" \
  --openssl-root "$(cd "$(brew --prefix openssl@3)" && pwd -P)" --jobs "${BB_BUILD_JOBS:-2}" --build
BB_PACKAGE_PYTHON="$py" bash tools/macos/package.sh \
  --build-manifest "$work/build/build-manifest.json" --output "$work/Blood Echoes.app"
codesign --verify --deep --strict "$work/Blood Echoes.app"
