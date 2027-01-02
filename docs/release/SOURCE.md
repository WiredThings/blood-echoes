# Blood Echoes source

For 0.2.65 see [Build ARM64](BUILD-ARM64.md) and [the source branch](https://github.com/WiredThings/blood-echoes/tree/optimized). The app records its Git revision. The corresponding release archive includes the project-owned runtime sources, vendored engine sources and build scripts. Apple tools and Homebrew dependencies are external. No proprietary game data is required for compilation.

## Original standalone release (historical)

Application source, build scripts and dependency patches are published at the `v0.1.0` tag:

```sh
git clone --recurse-submodules --branch v0.1.0 https://github.com/DiAvisoo/bbport-mac-optimized.git
cd bbport-mac-optimized
```

Follow [BUILD-OPTIMIZED.md](BUILD-OPTIMIZED.md) to fetch the pinned dependencies and build the app. GitHub's automatic source ZIP does not contain submodules; use the recursive clone above.

- [Exact dependency revisions and repositories](0.1.0-dependencies.json).
- [Dependency downloads, revisions and build flags](../../tools/macos/setup_deps.sh).
- [FSR-Vulkan patches](../../gpu/patches/fsr-vulkan), applied by `tools/macos/build.sh`.
- [KosmicKrisp/Mesa patches](../../tools/macos/kosmickrisp-patches), applied by `tools/macos/setup_deps.sh`.
- [M2 renderer build flags](../../tools/macos/build_m2_native.command).
- [Packaging and source export](../../tools/macos/package_optimized.py).

The committed FSR-Vulkan and Mesa patches were checked against the exact local dependency trees used for the release binaries. All source modifications match; no additional private patches are required.

Python 3.11 is bundled with its license; the precise version appears in `THIRD-PARTY-NOTICES.txt` inside the app. CPython source is available from [python.org](https://www.python.org/downloads/source/). Boost, magic_enum and robin-map headers come from the Homebrew packages used by the build scripts.

The packager also produces a local source export containing checked-out project and dependency sources. The public Release includes the app ZIP and a source archive with pinned submodule source. Source is also accessible through this tagged repository and the dependency links above. Component license notices are included in the app.

Networking sources are vendored under `gpu/bbnet`; dependency revisions are in
`gpu/bbnet/DEPENDENCIES.json`. The source asset includes pristine pinned OpenSSL,
Protobuf, MiniUPnP and nlohmann/json trees, not local dependency build directories.
See [online setup and validation](../ONLINE.md).
