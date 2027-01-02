# Build Blood Echoes 0.2.65 on Apple Silicon / 在 Apple Silicon 上构建

Use macOS 27+, a selected full Xcode 27 with macOS 27 SDK and Metal Toolchain, Git, native Homebrew and an internet connection. Allow several GiB of free space. Quit the game and keep the Mac unlocked while building. The guard can stop compilation on memory pressure, rapid swap growth or screen lock.

需要 macOS 27+、完整的 Xcode 27、macOS 27 SDK、Metal Toolchain、Git、原生 Homebrew 和网络。请退出游戏，保持屏幕解锁。遇到严重内存压力、交换空间快速增长或锁屏，构建可能停止。请预留数 GiB 可用空间。

## Get the source / 获取源码

```sh
git clone --depth 1 --branch optimized https://github.com/WiredThings/blood-echoes.git
cd blood-echoes
```

The default branch above tracks current source. For a published version replace `optimized` with its Git tag, for example `v0.2.65`. Use the build guide from that revision.

以上命令获取默认分支。要复现已发布的版本，请将 `optimized` 换成发布标签（如 `v0.2.65`），再按该版本自带的构建指南操作。

Alternatively, extract the verified **Blood-Echoes-0.2.65-source.tar.gz** release asset and enter its directory. Keep `SOURCE-MANIFEST.json` with the sources. A Git build requires a clean working tree. Use a short local path without spaces. Keep the external build directory outside the source tree, including for an extracted archive. Legacy submodules are unused by this build. No existing application, QA directory, game, login, shader library or save data is needed.

也可解压校验过的 Release 源码包并进入源码目录。保留根目录下的版本清单。Git 检出须保持干净。建议选择不含空格的本地短路径。编译目录须放在源码目录之外，解压的源码包也一样。ARM64 入口无需初始化旧版子模块，也不读取已安装应用、私有测试目录、游戏、账号、着色器缓存或存档。

## Build / 构建

Use this ARM64 entry point for both source formats. The root `build.sh` and `tools/macos/build_from_source.sh` belong to other build paths.

两种源码获取方式都使用下面的 ARM64 入口。根目录的 `build.sh` 和 `tools/macos/build_from_source.sh` 属于其他构建流程。

```sh
xcodebuild -version
xcrun --sdk macosx --show-sdk-version
xcrun metal --version
brew install cmake ninja pkgconf python@3.11 boost fmt magic_enum robin-map \
  vulkan-headers vulkan-loader glslang xxhash sdl3 miniz zydis ffmpeg \
  protobuf openssl@3 nlohmann-json miniupnpc
work=$(mktemp -d /private/tmp/BloodEchoes.XXXXXXXX)
echo "$work"
bash tools/macos/arm64_dependencies.sh "$work/deps"
BB_BUILD_JOBS=2 bash tools/macos/build_arm64.sh "$work"
codesign --verify --deep --strict "$work/Blood Echoes.app"
```

If the Metal compiler is missing, install the Metal Toolchain in Xcode Settings → Components. The dependency script retrieves Vulkan Memory Allocator and SPIRV-Cross by full Git revision, checks both revisions and installs into the external work directory. Homebrew formulae and the system SDK can change. No offline or byte-for-byte reproducibility guarantee is implied.

The second script builds Metal, its standalone preparation tools, FEX, the scanner, bbcpu, the network module and the Swift launcher. It collects the layout from this renderer, freezes runtime inputs and signs a new bundle in the work directory. It does not install or run a game. Preserve the work directory for logs. For a retry, use a fresh work directory. Reduce `BB_BUILD_JOBS` to 1 for lower memory use.

如果缺少 Metal 编译器，请在 Xcode 设置的组件中安装。依赖脚本从上游固定提交构建 VMA 和 SPIRV-Cross。Homebrew 版本及 SDK 随环境变化。这里的自包含指项目源码完整，首次准备第三方开发依赖仍需联网。

第二条脚本会编译 Metal、独立准备工具、FEX、扫描器、bbcpu、联网模块和 Swift 启动器，生成并签名 `$work/Blood Echoes.app`。不会自动安装或启动游戏。构建记录在 `$work/build/evidence`，构建收据为 `$work/build/build-manifest.json`。需要重试时请新建工作目录。内存紧张可设 `BB_BUILD_JOBS=1`。
