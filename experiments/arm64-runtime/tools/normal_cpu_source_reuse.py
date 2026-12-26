"""Build/install-only proof of unchanged CPU inputs from normal CMake records.

No runtime authority, cache alias, compiler invocation or historical command replay.
Unknown/stale dependency records require a fresh normal CPU build instead.
"""
from pathlib import Path
import hashlib,json,re,subprocess

CPU_PRODUCTS=('cpu/Bin/bb-game-arm64','bbcpu/bb-game-bbcpu','bbcpu/bbcpu-scan',
              'bbcpu/bbrecomp','bbcpu/bbcpu-abi-identity.json')
NATIVE_PATHS=['experiments/arm64-runtime/'+n for n in
    ('src','vendor','config','generated','bbcpu','targets.cmake','shared_host_targets.cmake','configure.py')]
RENDERER_ROOT='experiments/arm64-runtime/vendor/metal_api/'
RENDERER_SOURCES=RENDERER_ROOT+'shadps4/video_core/'

def need(ok,why):
    if not ok:raise ValueError(why)

def sha(path):
    with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def runtime_relative(path,build):
    p=Path(path);p=p if p.is_absolute()else build/p
    text=str(p.resolve(strict=False));marker='/experiments/arm64-runtime/'
    return 'experiments/arm64-runtime/'+text.split(marker,1)[1]if marker in text else None

def dependency_inputs(build,*,runner=subprocess.check_output):
    from configure_native_build import cache_values,configured_tool
    build=Path(build).resolve(strict=True)
    cache=cache_values(build/'CMakeCache.txt');ninja=configured_tool(cache,'CMAKE_MAKE_PROGRAM')['path']
    text=runner([ninja,'-C',str(build),'-t','deps'],text=True)
    dependencies=set();records=0
    for line in text.splitlines():
        if not line:continue
        if not line.startswith(' '):
            need(re.fullmatch(r'.+: #deps \d+, deps mtime \d+ \(VALID\)',line)is not None,
                 'unknown or stale normal CPU dependency record')
            records+=1
        else:
            name=runtime_relative(line.strip(),build)
            if name:dependencies.add(name)
    need(records>0 and dependencies,'empty normal CPU dependency closure')
    # CMake source/configuration changes matter even if they are not C++ headers.
    configured=runner([ninja,'-C',str(build),'-t','inputs','build.ninja'],text=True)
    for line in configured.splitlines():
        if not line.strip():continue
        name=runtime_relative(line.strip(),build)
        if name:dependencies.add(name)
    return dependencies,records

def verify(build,*,source_revision,target_revision,receipt_sha256,repository,runner=subprocess.check_output):
    build=Path(build).absolute();need(build==build.resolve(strict=True),'canonical normal CPU build required')
    path=build/'result.json';need(sha(path)==receipt_sha256,'normal CPU build receipt changed')
    before=path.read_bytes();saved=json.loads(before)
    need(saved['status']=='normal-current-FEX-and-BBCPU-hosts-built'and saved['normal_build']is True,
         'normal dual CPU build receipt required')
    need(saved['source_revision']==source_revision and saved['actual_CPU_native_source_revision']==source_revision,
         'actual CPU source revision differs')
    need(set(saved['products_sha256'])==set(CPU_PRODUCTS),'complete normal CPU products required')
    for name,want in saved['products_sha256'].items():need(sha(build/name)==want,'normal CPU product changed: '+name)
    changed=set(runner(['git','diff','--name-only','--no-renames',source_revision,target_revision,'--',*NATIVE_PATHS],cwd=repository,text=True).splitlines())
    membership=set(runner(['git','diff','--name-only','--no-renames','--diff-filter=AD',source_revision,target_revision,'--',*NATIVE_PATHS],cwd=repository,text=True).splitlines())
    # CPU links the renderer as a separate product. Require exact source
    # dependencies below, including configuration and old renderer headers.
    need(all(name.startswith(RENDERER_SOURCES) and Path(name).suffix in ('.cpp','.mm','.h')
             for name in membership),'native source membership changed; configure current CPU graph before reuse')
    headers={name for name in membership if Path(name).suffix=='.h'}
    if headers:
        removed=runner(['git','diff','--name-only','--no-renames','--diff-filter=D',source_revision,target_revision,
                        '--',*sorted(headers)],cwd=repository,text=True).splitlines()
        need(not removed,'renderer header removal requires current CPU configuration')
        # A novel private header must not activate an old optional include or
        # shadow a header already visible to the original CPU build.
        patterns=[arg for stem in sorted({Path(name).stem for name in headers}) for arg in ('-e',stem)]
        try:
            references=runner(['git','grep','-ilF',*patterns,source_revision,'--',*NATIVE_PATHS],
                              cwd=repository,text=True)
        except subprocess.CalledProcessError as error:
            if error.returncode!=1:raise
            references=''
        need(not references,'previously referenced renderer header requires current CPU configuration')
    all_dependencies=set();counts={};pins={}
    for role in ('cpu','bbcpu'):
        part=build/role
        for name in ('CMakeCache.txt','.ninja_deps','build.ninja'):
            p=part/name;pins[str(p)]=sha(p)
        dependencies,records=dependency_inputs(part,runner=runner)
        all_dependencies.update(dependencies);counts[role]=dict(records=records,source_inputs=len(dependencies))
    affected=sorted(changed&all_dependencies)
    need(not affected,'CPU source/header/configuration changed: '+','.join(affected))
    old_names={Path(name).name.casefold() for name in all_dependencies}
    need(not any(Path(name).name.casefold()in old_names for name in headers),
         'added renderer header can shadow an original CPU input')
    if membership:
        renderer_inputs=[Path(name) for name in all_dependencies if name.startswith(RENDERER_ROOT)]
        need(not any(str(path).startswith(RENDERER_SOURCES) or
                     path.suffix=='.cmake' or path.name=='CMakeLists.txt' for path in renderer_inputs),
             'CPU graph reads renderer sources or configuration; confirm current source membership')
    need(path.read_bytes()==before and all(sha(Path(p))==want for p,want in pins.items()),'normal CPU provenance changed during review')
    return dict(status='normal-CPU-inputs-unchanged',actual_source_revision=source_revision,
        target_revision=target_revision,changed_native_paths=sorted(changed),affected_CPU_inputs=[],
        renderer_only_membership=sorted(membership),
        dependency_counts=counts,receipt_sha256=receipt_sha256,provenance_sha256=pins,
        products_sha256=saved['products_sha256'],compiler_invoked=False)
