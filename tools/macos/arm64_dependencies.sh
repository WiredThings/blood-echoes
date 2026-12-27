#!/bin/bash
# Two dependencies absent from the standard Homebrew tool prefix.
set -euo pipefail
root=${1:?pass a fresh external dependency directory}
mkdir "$root"
root=$(cd "$root" && pwd -P)
build() {
  local name=$1 url=$2 rev=$3
  shift 3
  git init -q "$root/$name"
  git -C "$root/$name" fetch -q --depth 1 "$url" "$rev"
  git -C "$root/$name" checkout -q --detach FETCH_HEAD
  test "$(git -C "$root/$name" rev-parse HEAD)" = "$rev"
  cmake -S "$root/$name" -B "$root/$name-build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=27.0 -DCMAKE_INSTALL_PREFIX="$root/prefix" "$@"
  cmake --build "$root/$name-build" --parallel "${BB_BUILD_JOBS:-2}" --target install
}
build vma https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator.git \
  3aa921224c154a0d2c43912bc88e1c42ce1f7607
build spirv https://github.com/KhronosGroup/SPIRV-Cross.git \
  f11ba9f0b21ba8fc15153d50a2a1ae31ab1cf8f7 \
  -DBUILD_SHARED_LIBS=OFF -DSPIRV_CROSS_STATIC=ON -DSPIRV_CROSS_CLI=OFF -DSPIRV_CROSS_ENABLE_TESTS=OFF
