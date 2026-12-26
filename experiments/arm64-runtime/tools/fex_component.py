"""Production FEX code-role declaration; no game, cache or user-data access."""
from pathlib import Path
import hashlib,json,os,re,subprocess

CPU=('bin/bb-probe-metal','bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal')
SCANNER='bin/fex-disk-tools/bbcpu-scan'
CURRENT_PREPARATION_POLICY=3
CURRENT_STORAGE_SCHEMA=1
def need(value,reason):
    if not value:raise ValueError(reason)

def capabilities(executable,runner=subprocess.run):
    """Read retained producer/consumer markers once while freezing real code."""
    result=runner(['/usr/bin/nm','-jU',str(executable)],capture_output=True,text=True,timeout=10)
    need(result.returncode==0,'FEX producer policy symbols unavailable')
    values={int(m[1])for line in result.stdout.splitlines()if(m:=re.fullmatch(r'_bb_fex_preparation_policy_([0-9]+)',line))}
    need(not values or values in({2},{3}),'unsupported FEX producer policy marker')
    storage={int(m[1])for line in result.stdout.splitlines()if(m:=re.fullmatch(r'_bb_fex_storage_schema_([0-9]+)',line))}
    need(not storage or storage=={1},'unsupported FEX storage schema marker')
    found=dict(preparation_policy=next(iter(values))if values else 1,storage_schema=next(iter(storage))if storage else 0)

    if '_bb_fex_bounded_compaction_1' in result.stdout.splitlines():
        need(values=={3},'FEX compaction requires policy 3')
        found['bounded_compaction']=1
    return found

def preparation_policy(executable,runner=subprocess.run):
    return capabilities(executable,runner=runner)['preparation_policy']

def host_export_contract(doc,actual_host_sha256):
    """Package-time normal compatibility; actual host admission is separate."""
    value=doc.get('host_export_contract')
    if value is None:return None
    need(isinstance(value,dict)and set(value)=={'schema','kind','host_library_sha256','compilation_domain'}and
         type(value['schema'])is int and value['schema']==1 and value['kind']=='normal-host-export-compatibility-v1',
         'normal host export contract shape required')
    need(all(isinstance(value[k],str)and re.fullmatch('[0-9a-f]{64}',value[k])for k in('host_library_sha256','compilation_domain')),
         'normal host export contract digests required')
    need(value['host_library_sha256']==actual_host_sha256,'host export contract differs from actual host')
    return value

def formal_roles(stage,native,reader):
    """reader(relative, expected_sha, maximum) retains the caller's code gate."""
    selected=native.get('fex_preparation')
    present=os.path.lexists(Path(stage)/'FEX-COMPONENT.json')
    if selected is None and not present:return None,{}
    need(selected=='auto'and present,'declared automatic FEX component missing')
    want=native.get('fex_component_sha256')
    need(isinstance(want,str)and re.fullmatch('[0-9a-f]{64}',want),'FEX descriptor digest required')
    doc=json.loads(reader('FEX-COMPONENT.json',want,1024*1024))
    need(doc.get('schema')==1 and doc.get('development_only')is False and doc.get('backend')=='fex'
         and doc.get('automatic_default')is True,'formal automatic FEX declaration required')
    need(native.get('production')is True and native.get('game_runtime')in('fex-arm64','arm64'),'formal FEX runtime required')
    aliases=doc.get('cpu_aliases')
    need(isinstance(aliases,list)and len(aliases)==1,'exact FEX executable aliases required')
    declared=[doc.get('cpu'),aliases[0],doc.get('scanner')];roles={}
    for row,name in zip(declared,(*CPU,SCANNER)):
        need(isinstance(row,dict)and set(row)=={'path','sha256'}and row['path']==name,'FEX actual role path mismatch')
        sha=row['sha256'];need(isinstance(sha,str)and re.fullmatch('[0-9a-f]{64}',sha),'FEX role digest required')
        roles[name]=sha
    deps=doc.get('runtime_dependencies')
    need(isinstance(deps,dict)and len(deps)<=64,'bounded FEX dependency closure required')
    for name,sha in deps.items():
        p=Path(name)
        need(not p.is_absolute()and '..'not in p.parts and len(p.parts)==3
             and p.parts[:2]in(('deps-metal-arm64','lib'),('fex-disk-deps','lib'))and p.suffix=='.dylib'
             and isinstance(sha,str)and re.fullmatch('[0-9a-f]{64}',sha),'invalid formal FEX dependency role')
        need(name not in roles,'duplicate FEX role');roles[name]=sha
    frozen=native.get('frozen_runtime',{})
    need(isinstance(frozen,dict),'frozen FEX roles must be an object')
    need(all(frozen.get(name)==sha for name,sha in roles.items()),'FEX descriptor differs from frozen actual roles')
    host_export_contract(doc,frozen.get('bin/gpu-metal/libbbgpu.dylib'))
    return doc,roles

def declaration(stage,dependencies):
    """Freeze final relocated/signed products, never generated game artifacts."""
    stage=Path(stage)
    def row(name):
        with(stage/name).open('rb')as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
        return dict(path=name,sha256=sha)
    return dict(schema=1,development_only=False,backend='fex',automatic_default=True,
        **capabilities(stage/CPU[0]),
        cpu=row(CPU[0]),cpu_aliases=[row(CPU[1])],scanner=row(SCANNER),
        runtime_dependencies=dependencies,generated_game_assets_included=False,
        producer='same-original-game-host-after-original-runtime-hooks',
        runtime_loading='demand-copy-into-normal-invalidatable-FEX-JIT-buffer')


def formal_bbcpu_roles(stage,native,reader):
    """Bounded dual-CPU declaration, independent of the installation path."""
    if native.get('game_runtime')=='fex-arm64':
        need(not os.path.lexists(Path(stage)/'BBCPU-COMPONENT.json'),'undeclared BBCPU component')
        return None,{}
    need(native.get('game_runtime')=='arm64' and native.get('production')is True
         and native.get('cpu_backends')==['fex','bbcpu'],'formal independent CPU backends required')
    want=native.get('cpu_component_sha256')
    need(isinstance(want,str)and re.fullmatch('[0-9a-f]{64}',want),'BBCPU descriptor digest required')
    doc=json.loads(reader('BBCPU-COMPONENT.json',want,1024*1024))
    need(doc.get('schema')==2 and doc.get('development_only')is False and doc.get('backend')=='bbcpu'
         and doc.get('default_execution')=='static'and doc.get('runtime_image_export')==1
         and doc.get('producer_root')=='bbcpu-producer','formal bundle-local static BBCPU declaration required')
    roles={}
    names=dict(cpu='bin/Bloodborne bbcpu Game.app/Contents/MacOS/bb-probe-metal',
        preparer='bin/bbcpu-tools/bbcpu-code-preparer',scanner='bin/bbcpu-tools/bbcpu-scan',
        generator='bin/bbcpu-tools/bbrecomp',abi='bin/bbcpu-tools/bbcpu-abi-identity.json')
    for key,name in names.items():
        row=doc.get(key)
        need(isinstance(row,dict)and set(row)=={'path','sha256'}and row['path']==name,'BBCPU actual role mismatch')
        roles[name]=row['sha256']
    deps=doc.get('runtime_dependencies')
    need(isinstance(deps,dict)and 0<len(deps)<=64,'bounded BBCPU dependencies required')
    for name,want in deps.items():
        path=Path(name)
        need(path.parent==Path('bbcpu-deps/lib')and path.suffix=='.dylib'and name not in roles,'invalid BBCPU dependency role')
        roles[name]=want
    need('bbcpu-deps/lib/libbbgpu.dylib'in roles,'BBCPU renderer dependency missing')
    frozen=native.get('frozen_runtime',{})
    for name,want in roles.items():
        need(isinstance(want,str)and re.fullmatch('[0-9a-f]{64}',want)and frozen.get(name)==want,'BBCPU frozen role digest mismatch')
    return doc,roles
