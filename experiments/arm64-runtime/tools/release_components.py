"""Assemble the two CPU backends and the two standalone Metal workers from this build."""
import json
from pathlib import Path
import subprocess

from build_pso_compilation_contract import (cache_domain_identities, derive,
    DETACHED_MODULE_DOMAIN, DETACHED_PSO_DOMAIN)
from compilation_domains import NATIVE_DOMAINS_KIND, digest, native_domains
from game_pso_progress_identity import layout_abi_identity
from game_pso_component import (checked_bytes, load_canonical_layout, need,
                                relative, runtime_layout_bytes, sha)
from gpu_candidate_identity import MODULE_STATIC_LINKAGE, PSO_STATIC_LINKAGE


def static_inputs(c, engine, library, relocator):
    root, products = c['root'], c['products']
    receipt = root / 'renderer-products.json'
    # Only normal CMake products are eligible. derive() checks the actual Ninja
    # dependency graph against the frozen input archive, including worker linkage.
    snapshot = dict(normal_build=True, status='passed', source=str(c['source']),
                    products_sha256={p.name: c['source_sha256'][str(p)]
                        for p in products.values() if p.parent == c['renderer']})
    if not receipt.exists():
        with receipt.open('x') as stream:
            json.dump(snapshot, stream)
    need(json.loads(receipt.read_text()) == snapshot, 'renderer receipt changed')
    domains = {key: derive(root, receipt=receipt, expected_source=c['source'], domain=key)
               for key in ('pipeline', 'module', 'host')}
    need(domains['pipeline']['kind'] == DETACHED_PSO_DOMAIN and
         domains['module']['kind'] == DETACHED_MODULE_DOMAIN, 'standalone workers required')
    built = c['layout']
    src = Path(built['source_root'])
    layout = load_canonical_layout(Path(built['layout']), src, built['layout_sha256'])
    inputs = engine / 'native-runtime-inputs'
    inputs.mkdir(mode=0o700)
    dst = inputs / 'layout.json'
    dst.write_bytes(runtime_layout_bytes(layout))
    headers = inputs / 'layout-source'
    headers.mkdir()
    for name, expected in layout['source_sha256'].items():
        data, _ = checked_bytes(relative(src, name), limit=4*1024*1024, expected=expected)
        target = relative(headers, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    abi = layout_abi_identity(load_canonical_layout(dst, headers, sha(dst)))
    paths = dict(library=library, layout=dst)
    for role, key in [('worker', 'worker'), ('module_consumer', 'module')]:
        binary = products[key]
        paths[role] = relocator.copy(binary, engine/'bin'/binary.name)
    relocator.sign_copied()
    component = dict(schema=1, kind='blood-echoes-game-pso-component', production=False,
        enabled=False, coherent_renderer=True, diagnostic_only=False, automatic_capture_schema=1,
        metal_library_container_schema=1, source_layout_sha256=built['layout_sha256'],
        source_root=str(headers.relative_to(engine)), module_worker_linkage=MODULE_STATIC_LINKAGE,
        pso_worker_linkage=PSO_STATIC_LINKAGE)
    for role, path in paths.items():
        component[role] = str(path.relative_to(engine))
        component[role+'_sha256'] = sha(path)
    data = dict(schema=1, kind=NATIVE_DOMAINS_KIND, serialization_abi=abi,
                **cache_domain_identities(domains, abi), source_witness_sha256=digest(domains),
                **{key+'_sha256': component[key+'_sha256'] for key in ('worker','module_consumer','library')})
    component['native_compilation_domains'] = native_domains(data, library=sha(library),
        worker=sha(paths['worker']), module=sha(paths['module_consumer']), abi=abi)
    copied = {str(path.relative_to(engine)): sha(path) for path in
              [*paths.values(), *headers.rglob('*')] if path.is_file()}
    return dict(candidate_schema=1, kind='blood-echoes-prepared-component-inputs',
        stage=str(engine), component=component, copied_sha256=copied, capability_queried=False,
        component_published=False), domains, abi


def add_cpu(c, engine, native, scratch, search):
    from freeze_bbcpu_component import assemble_kit
    from warm_archive_manifest import resolve_gpu_identity
    build = c['root'] / 'bbcpu'
    game = build / 'bb-game-bbcpu'
    edge = resolve_gpu_identity(game, c['root'])
    need(edge['library_sha256'] == sha(c['products']['library']), 'unexpected secondary renderer')
    def xcrun(*args):
        return subprocess.check_output(['/usr/bin/xcrun', *args], text=True).strip()
    compiler = Path(xcrun('--find', 'clang'))
    # Xcode exposes a version-specific symlink that may disappear on update.
    # Record the SDK directory itself, as the CPU producer does when compiling.
    sdk = Path(xcrun('--sdk', 'macosx', '--show-sdk-path')).resolve(strict=True)
    toolchain = dict(compiler=str(compiler), linker=xcrun('--find', 'ld'),
                     sdk=str(sdk),
                     dependency_roots=[str(compiler.parents[2])])
    assemble_kit(engine, repository=c['repo'], build=build, game=game,
                 toolchain=toolchain, search_dirs=search, scratch=scratch, native=native)
