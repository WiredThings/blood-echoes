"""Stage every current dual-CPU feature as the original formal application.

Normal native products and the current launcher are required. No installation,
user preferences, saves, game input or existing cache is modified here.
"""
from pathlib import Path
import argparse,hashlib,json,os,plistlib,re,shutil,subprocess,sys,tempfile
from urllib.parse import urlsplit,urlunsplit
sys.path.insert(0,str(Path(__file__).resolve().parent))
from prepare_local_install import SOURCE,FORMAL_ID,QA_ID,need,sha,info,write,owned,disjoint_output,check_relative_payload
from native_package_assets import Relocator
from launcher_source_view import clone
from freeze_bbcpu_component import freeze_source
from launcher_runtime_profile import bundle,packaging_capabilities
from game_pso_component import finalize_inputs,load as load_component
from qa_build_guard import require_no_games
from fex_component import declaration as fex_declaration,CURRENT_PREPARATION_POLICY,CURRENT_STORAGE_SCHEMA
from prepare_local_aot_stage import write_source_closure,PRIVATE_PROJECT,gpu_preparation_code_contracts

def package_source_url(repository=SOURCE):
 """Public origin location, without Git credentials or private local paths."""
 remote=subprocess.check_output(['git','remote','get-url','origin'],cwd=repository,text=True).strip()
 match=re.fullmatch(r'[^/@:]+@([^/:]+):(.+)',remote)
 if match:remote='https://'+match[1]+'/'+match[2]
 value=urlsplit(remote)
 need(value.scheme in('http','https','ssh','git')and value.hostname and value.path,
      'complete package public source origin required')
 host=value.hostname
 if value.port and value.scheme!='ssh':host+=':'+str(value.port)
 path=value.path.removesuffix('.git')
 return urlunsplit(('https'if value.scheme=='ssh'else value.scheme,host,path,'',''))


def complete_source_manifest(engine,revision,sources,*,source_url):
 """Current package identity with exact inherited source/license provenance.

 The donor document described its own assembly. It cannot remain the current
 package revision, nor be relabelled as the actual CPU/GPU/GUI compilation.
 Keep its ORIGINAL bytes separately; components, notices and unknown dependency
 metadata remain untouched in both the current projection and that origin.
 """
 need(isinstance(revision,str)and re.fullmatch('[0-9a-f]{40}',revision),'exact complete package source revision')
 builds=dict(CPU=sources.get('CPU_revision',sources['native_revision']),
             GPU=sources['native_revision'],GUI=sources['GUI_revision'])
 need(all(isinstance(v,str)and re.fullmatch('[0-9a-f]{40}',v)for v in builds.values()),'actual separate normal build sources required')
 need(isinstance(source_url,str)and source_url.startswith(('https://','http://','git://')),'public package source location required')
 path=owned(Path(engine)/'SOURCE-MANIFEST.json');raw=path.read_bytes()
 need(0<len(raw)<=2*1024*1024,'bounded inherited source/license manifest')
 original=json.loads(raw)
 need(isinstance(original,dict)and isinstance(original.get('components'),list)and
      isinstance(original.get('license_files'),list),'inherited source/license metadata required')
 digest=hashlib.sha256(raw).hexdigest();origin=path.with_name('SOURCE-MANIFEST.origin-'+digest+'.json')
 if os.path.lexists(origin):need(owned(origin).read_bytes()==raw,'source/license origin changed')
 else:
  with origin.open('xb')as stream:stream.write(raw)
 current={**original,'schema':2,'kind':'complete-package-source-and-license-manifest',
  'source_commit':revision,'source':source_url,
  'source_commit_scope':'current complete package source; actual normal native and GUI builds are separate',
  'normal_build_sources':builds,
  'origin':dict(kind='inherited-source-and-license-manifest',path=origin.name,sha256=digest,
      source=original.get('source'),source_commit=original.get('source_commit'),
      scope='Original donor assembly and dependency/license provenance; components and license_files retained unchanged')}
 write(path,current)
 return current


def complete_fex_declaration(stage,dependencies):
 """Final actual code, never stale capabilities inherited from a QA donor."""
 doc=fex_declaration(stage,dependencies)
 need(type(doc.get('preparation_policy'))is int and doc['preparation_policy']==CURRENT_PREPARATION_POLICY,'complete current FEX producer policy missing')
 need(type(doc.get('storage_schema'))is int and doc['storage_schema']==CURRENT_STORAGE_SCHEMA,'complete current FEX indexed-storage consumer missing')
 return doc

NORMAL_PRODUCTS=('cpu/Bin/bb-game-arm64','bbcpu/bb-game-bbcpu','bbcpu/bbcpu-scan',
 'bbcpu/bbrecomp','bbcpu/bbcpu-abi-identity.json','renderer/libbbgpu.dylib',
 'renderer/bb-gpu','renderer/game-pso-preparer','renderer/game-module-preparer',
 'gui/Blood Echoes.app/Contents/MacOS/bbport')

def normal_build_sources(build,gui_revision,*,revision=None):
 """Build/install confirmation only; no new runtime cache or code authority."""
 path=build/'NORMAL-BUILD-SOURCES.json'
 if not os.path.lexists(path):return dict(native_revision=gui_revision,GUI_revision=gui_revision)
 need(path==path.resolve(strict=True)and path.is_file()and path.stat().st_size<=16384,'bounded normal build source receipt required')
 value=json.loads(path.read_text())
 fields={'schema','native_revision','GUI_revision','products'}
 need(type(value.get('schema'))is int and value['schema']in(1,2),'normal build source schema')
 if value['schema']==2:fields|={'CPU_revision','CPU_build','CPU_build_receipt_sha256'}
 need(set(value)==fields,'normal build source fields')
 need(all(isinstance(value[k],str)and re.fullmatch('[0-9a-f]{40}',value[k])for k in ('native_revision','GUI_revision')),'normal build revisions required')
 need(value['GUI_revision']==gui_revision,'actual GUI source differs from normal build receipt')
 need(isinstance(value['products'],dict)and set(value['products'])==set(NORMAL_PRODUCTS),'complete exact normal build products required')
 for name,want in value['products'].items():
  target=build/name
  need(isinstance(want,str)and re.fullmatch('[0-9a-f]{64}',want)and target==target.resolve(strict=True)and target.is_file()and sha(target)==want,'normal build product identity changed: '+name)
 if value['schema']==2:
  need(isinstance(value['CPU_revision'],str)and re.fullmatch('[0-9a-f]{40}',value['CPU_revision'])and
       isinstance(revision,str)and re.fullmatch('[0-9a-f]{40}',revision),'explicit actual CPU and current source revisions required')
  from normal_cpu_source_reuse import verify
  verify(value['CPU_build'],source_revision=value['CPU_revision'],target_revision=revision,
         receipt_sha256=value['CPU_build_receipt_sha256'],repository=SOURCE)
 return value

def remove_source_bytecode(engine):
 """Discard inherited source-module pyc only in the NEW staging copy.

 Python/framework distributions keep their own payload. The declared runtime
 tools, original scripts and parsers are complete verified .py sources.
 """
 removed=[]
 for relative in ('native-runtime-tools','scripts','vendor/blood_echoes/loader'):
  root=engine/relative
  for path in sorted(root.rglob('__pycache__'),key=lambda p:len(p.parts),reverse=True):
   need(path==path.resolve(strict=True)and path.is_dir(),'linked source bytecode staging directory')
   shutil.rmtree(path);removed.append(str(path.relative_to(engine)))
 return removed

def normal_gpu_products(build,root,receipt,domains,*,edits=None,scratch_parent):
 """Bind the actual copies to the normal products supplying compiler domains.

 A relocation/signature is not a different compiler. Replay only those exact
 packaging edits on a fresh copy of the verified normal product; never accept
 an unrelated valid binary merely because its own manifest hashes agree.
 """
 root=owned(root);build=owned(build);receipt=Path(receipt).resolve(strict=True)
 raw=receipt.read_bytes();saved=json.loads(raw);receipt_sha=__import__('hashlib').sha256(raw).hexdigest()
 need(set(domains)=={'pipeline','module','host'},'complete normal GPU/host domains required')
 need(all(value['provenance']['receipt_sha256']==receipt_sha and
          value['provenance']['build']==str(root)for value in domains.values()),'same normal GPU source for every compilation domain')
 names={'libbbgpu.dylib','bb-gpu','game-pso-preparer','game-module-preparer'}
 edits={}if edits is None else edits
 need(isinstance(edits,dict)and set(edits)<=names,'exact normal GPU packaging edits required')
 bindings={}
 from native_package_assets import commands
 with tempfile.TemporaryDirectory(prefix='normal-gpu-products-',dir=scratch_parent)as temporary:
  for name in sorted(names):
   source=root/'renderer'/name;target=build/'renderer'/name;want=saved['products_sha256'][name]
   need(sha(source)==want,'normal source GPU product changed: '+name)
   recipe=edits.get(name,{})
   need(isinstance(recipe,dict)and set(recipe)<={'rpaths','identifier'},'supported packaging edits only')
   rpaths=recipe.get('rpaths',[]);identifier=recipe.get('identifier')
   need(isinstance(rpaths,list)and len(rpaths)<=4,'bounded normal GPU RPATH edits')
   need(identifier is None or isinstance(identifier,str)and re.fullmatch('[A-Za-z0-9][A-Za-z0-9.-]{0,159}',identifier),'plain signing identifier required')
   replay=Path(temporary)/name;clone(source,replay);seen=set()
   for row in rpaths:
    need(isinstance(row,dict)and set(row)=={'before','after'}and row['before']==str(root/'renderer')and
         row['after']=='@loader_path'and row['before']not in seen,'only normal renderer location rebasing is permitted')
    need(('LC_RPATH',row['before'])in commands(replay),'recorded normal GPU RPATH must exist')
    seen.add(row['before']);subprocess.run(['/usr/bin/install_name_tool','-rpath',row['before'],row['after'],str(replay)],check=True,capture_output=True)
   if rpaths:subprocess.run(['/usr/bin/codesign','--force','--sign','-',str(replay)],check=True,capture_output=True)
   if identifier is not None:subprocess.run(['/usr/bin/codesign','--force','--sign','-','--identifier',identifier,str(replay)],check=True,capture_output=True)
   expected=sha(replay);need(sha(target)==expected,'staged GPU product is not the declared normal product plus reviewed packaging edits: '+name)
   need(sha(source)==want,'normal source GPU product changed during packaging confirmation')
   bindings[name]=dict(normal_sha256=want,staged_sha256=expected,packaging_edits=recipe)
 need(receipt.read_bytes()==raw,'normal GPU receipt changed during packaging confirmation')
 return bindings

def confirm_normal_GPU_source_inputs(build,actual_source,repository):
 """Confirm all normally built GPU roles, including the renderer frontend.

 Compiler-domain derivation covers the library/producer graphs. The runtime
 frontend also needs its actual normal dependency closure; unrelated FEX-only
 source edits do not require rebuilding these unchanged GPU products.
 """
 from normal_cpu_source_reuse import dependency_inputs
 dependencies,records=dependency_inputs(Path(build)/'renderer')
 prefix='experiments/arm64-runtime/'
 for name in dependencies:
  need(name.startswith(prefix),'normal GPU runtime dependency scope')
  actual=Path(actual_source)/name[len(prefix):]
  need(sha(actual)==sha(Path(repository)/name),'normal GPU role source differs from current source: '+name)
 return dict(records=records,source_inputs=len(dependencies))

def finalize_complete_preparation(engine,candidate,local,*,admission_root,runtime_profile):
 """Only verified full component publication promotes code-only metadata."""
 finalize_inputs(engine,candidate,admission_root=admission_root,runtime_profile=runtime_profile,production=True)
 component=load_component(engine,runtime_profile=runtime_profile)
 need(component is not None,'complete final GPU component required')
 local.pop('catalogue_scoped_source_schema',None)
 if component.get('catalogue_scoped_source_schema')==1:local['catalogue_scoped_source_schema']=1
 local.update(code_closure_only=False,native_components_included=True,
              final_component_verified=True,default_game_pso_preparation=True)

def verify_normal_shader_cache_abi(stage,root,receipt,domains):
 """Refuse a raw metadata ABI change under the reviewed on-disk versions."""
 from build_pso_compilation_contract import RAW_V7_ABI
 from game_pso_owned_audit import load_canonical_layout
 from game_pso_progress_identity import layout_abi_identity
 version_header='vendor/metal_api/shadps4/video_core/pipeline_cache_wire_versions.h'
 runtime_header='vendor/metal_api/shadps4/shader_recompiler/runtime_info.h'
 source=Path(domains['pipeline']['provenance']['source'])
 for relative in (version_header,runtime_header):
  actual=sha(source/relative)
  need(all(domains[role]['inputs']['files']['@runtime/'+relative]==actual for role in ('pipeline','module')),
       'raw shader ABI header differs from the normal GPU graph: '+relative)
 text=(source/version_header).read_text()
 versions=[]
 for name in ('ShaderBinaryVersion','ShaderMetaVersion','PipelineKeyVersion'):
  values=re.findall(r'^inline constexpr u32 '+name+r' = ([1-9][0-9]*)u;',text,re.M)
  need(len(values)==1,'exact raw shader-cache version declaration required')
  versions.append(int(values[0]))
 need(versions==[10,7,5],'unreviewed shader-cache wire versions; update all native and Python readers together')

 component=json.loads((stage/'GAME-PSO-COMPONENT.json').read_text())
 layout=load_canonical_layout(stage/component['layout'],stage/component['source_root'],component['layout_sha256'])
 emitter=root/'renderer/metadata-layout'
 wanted=json.loads(receipt.read_text())['products_sha256']['metadata-layout']
 need(wanted==sha(emitter),'normal metadata emitter changed before raw ABI confirmation')
 actual=json.loads(subprocess.check_output([str(emitter)],cwd=emitter.parent,env={'PATH':'/usr/bin:/bin'},timeout=10))
 declared={name:value for name,value in layout.items() if type(value) in (bool,int)
           and name not in ('renderer_loaded','cached_code_registered')}
 need(actual==declared and sha(emitter)==wanted,'packaged raw shader layout differs from the actual normal emitter')
 need(layout['source_sha256']['shader_recompiler/runtime_info.h']==sha(source/runtime_header),
      'packaged raw RuntimeInfo layout source differs from the normal graph')
 abi=layout_abi_identity(layout)
 need(abi==RAW_V7_ABI,
      'raw shader-cache ABI changed under (10,7,5); advance the metadata version before packaging')
 return abi


def stage_complete(*,qa_app,baseline,output,build,revision,normal_gpu_build,version='0.2.63',normal_gpu_edits=None):
 require_no_games();qa=owned(qa_app);base=owned(baseline);build=owned(build)
 need(QA_ID.fullmatch(info(qa).get('CFBundleIdentifier','')),'complete isolated candidate source required')
 need(info(base).get('CFBundleIdentifier')==FORMAL_ID,'original formal baseline required')
 old=qa/'Contents/Resources/bbport';native=json.loads((old/'NATIVE-METAL.json').read_text())
 need(native.get('game_runtime')=='arm64'and native.get('cpu_backends')==['fex','bbcpu']and native.get('production')is False,'complete dual CPU source required')
 need(all(sha(old/n)==h for n,h in native['frozen_runtime'].items()),'candidate native payload changed')
 for app in (qa,base):subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(app)],check=True,capture_output=True)
 output=Path(output).absolute();owned(output.parent);need(not output.exists()and not output.is_relative_to('/Applications'),'fresh staged application required')
 disjoint_output(output,(qa,base,build));shell=build/'gui/Blood Echoes.app';gui_revision=info(shell)['BBSourceCommit']
 sources=normal_build_sources(build,gui_revision,revision=revision);built_revision=sources['native_revision']
 # New complete packages must carry the implemented compatibility feature.
 # Legacy installed packages remain readable without this optional metadata.
 from build_pso_compilation_contract import derive,cache_domain_identities,writer_compatible_identity,DETACHED_MODULE_DOMAIN,DETACHED_PSO_DOMAIN
 from gpu_candidate_identity import MODULE_STATIC_LINKAGE,PSO_STATIC_LINKAGE
 root,receipt=map(Path,normal_gpu_build)
 domains={role:derive(root,receipt=receipt,expected_source=SOURCE/'experiments/arm64-runtime',domain=role)for role in('pipeline','module','host')}
 detached_module=domains['module']['kind']==DETACHED_MODULE_DOMAIN
 detached_pso=domains['pipeline']['kind']==DETACHED_PSO_DOMAIN
 admitted_abi=verify_normal_shader_cache_abi(old,root,receipt,domains)
 gpu_bindings=normal_gpu_products(build,root,receipt,domains,edits=normal_gpu_edits,scratch_parent=output.parent)
 native_paths=['experiments/arm64-runtime/'+n for n in('src','vendor','config','generated','bbcpu','targets.cmake','shared_host_targets.cmake','configure.py')]
 if sources.get('schema')==2:
  # CPU provenance was independently confirmed above. Keep unknown source
  # membership changes conservative; compare known GPU inputs by their actual
  # normal read set instead of rejecting an unrelated loader-body edit.
  subprocess.run(['git','diff','--quiet','--diff-filter=AD',built_revision,revision,'--',*native_paths],cwd=SOURCE,check=True)
  confirm_normal_GPU_source_inputs(root,Path(domains['host']['provenance']['source']),SOURCE)
 else:
  subprocess.run(['git','diff','--quiet',built_revision,revision,'--',*native_paths],cwd=SOURCE,check=True)
 subprocess.run(['git','diff','--quiet',gui_revision,revision,'--','launcher-macos','tools/macos'],cwd=SOURCE,check=True)
 subprocess.run(['/usr/bin/ditto','--norsrc','--noextattr',str(base),str(output)],check=True)
 engine=output/'Contents/Resources/bbport';licenses=engine/'licenses';prior_licenses=output/'Contents/Resources/.prior-licenses'
 if licenses.is_dir():shutil.copytree(licenses,prior_licenses)
 shutil.rmtree(engine);shutil.copytree(old,engine,symlinks=True,copy_function=lambda s,d:(clone(Path(s),Path(d)),str(d))[1])
 if prior_licenses.exists():shutil.copytree(prior_licenses,engine/'licenses',dirs_exist_ok=True);shutil.rmtree(prior_licenses)
 shutil.copy2(shell/'Contents/MacOS/bbport',output/'Contents/MacOS/bbport')
 resource=output/'Contents/Resources/BBLauncher_BBLauncher.bundle';shutil.rmtree(resource)
 shutil.copytree(shell/'Contents/Resources/BBLauncher_BBLauncher.bundle',resource)
 meta=info(base)
 for key in list(meta):
  if key.startswith('BBPreview')or key in('BBQALaunchReceipt','BBRepoPath'):meta.pop(key)
 meta.update(BBSourceCommit=revision,BBNativeBuildSourceCommit=built_revision,BBLauncherBuildSourceCommit=gui_revision,CFBundleShortVersionString=version,CFBundleVersion=version.replace('.',''),LSMinimumSystemVersion='27.0')
 meta.update(BBNativeCPUBuildSourceCommit=sources.get('CPU_revision',built_revision),BBNativeGPUBuildSourceCommit=built_revision)
 (output/'Contents/Info.plist').write_bytes(plistlib.dumps(meta))
 (engine/'.version').write_text(version+'\n')
 # Only new staging code copies are removed. The formal/QA sources remain intact.
 for name in native['frozen_runtime']:
  if name!='bin/gpu-net/libbbnet.dylib':(engine/name).unlink()
 obsolete=engine/'fex-disk-deps'
 if obsolete.exists():shutil.rmtree(obsolete)
 library=build/'renderer/libbbgpu.dylib';host=engine/'bin/gpu-metal/libbbgpu.dylib';gpu=engine/'bin/gpu-metal-arm64/libbbgpu.dylib'
 search=[build,Path('/opt/homebrew'),Path('/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain'),Path('/Users/Shared/BloodEchoesDevelopment/arm64-runtime-prototype/evidence/upstream-deps-20261030/prefix'),Path('/Users/Shared/BloodEchoesDevelopment/arm64-runtime-prototype/evidence/normal-vma-source-20261027-01/prefix')]
 cpu_copy=Relocator(engine,search_dirs=search,bindings={library:host})
 gpu_copy=Relocator(engine,search_dirs=search,bindings={library:gpu})
 bbcpu_copy=Relocator(engine,search_dirs=search,library_subdir='bbcpu-deps/lib')
 cpu_copy.copy(library,host);gpu_copy.copy(library,gpu)
 fex_cpu=('bin/bb-probe-metal','bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal')
 for name in fex_cpu:cpu_copy.copy(build/'cpu/Bin/bb-game-arm64',engine/name)
 scanner='bin/fex-disk-tools/bbcpu-scan';cpu_copy.copy(build/'bbcpu/bbcpu-scan',engine/scanner)
 for name,raw in [('bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu','bb-gpu'),('bin/game-pso-preparer','game-pso-preparer'),('bin/game-module-preparer','game-module-preparer')]:gpu_copy.copy(build/'renderer'/raw,engine/name)
 bbcpu=json.loads((engine/'BBCPU-COMPONENT.json').read_text())
 for key,raw in [('cpu','bb-game-bbcpu'),('preparer','bb-game-bbcpu'),('scanner','bbcpu-scan'),('generator','bbrecomp')]:bbcpu_copy.copy(build/'bbcpu'/raw,engine/bbcpu[key]['path'])
 shutil.copy2(build/'bbcpu/bbcpu-abi-identity.json',engine/bbcpu['abi']['path'])
 abi=json.loads((build/'bbcpu/bbcpu-abi-identity.json').read_text())
 need(all(sha(engine/'bbcpu-headers'/n)==h for n,h in abi['dependency_headers'].items()),'current BBCPU ABI headers differ from bundled source kit')
 for relocator in (cpu_copy,gpu_copy,bbcpu_copy):relocator.sign_copied()
 # Preserve both original cover wrappers; normalize their formal identities.
 for name,suffix,quiet in [('Bloodborne Game.app','.game',True),('Bloodborne bbcpu Game.app','.game.bbcpu',True),('Bloodborne Metal.app','.metal-game',False)]:
  app=engine/'bin'/name;v=info(app);v.update(CFBundleIdentifier=FORMAL_ID+suffix,CFBundleShortVersionString=version,CFBundleVersion=meta['CFBundleVersion'])
  if quiet:v['LSUIElement']=True
  (app/'Contents/Info.plist').write_bytes(plistlib.dumps(v));subprocess.run(['/usr/bin/codesign','--force','--sign','-',str(app)],check=True,capture_output=True)
 def row(name):return dict(path=name,sha256=sha(engine/name))
 base_deps={str(p.relative_to(engine)):sha(p)for resolver in(cpu_copy,gpu_copy)for p in resolver.machos if p.parent==engine/'deps-metal-arm64/lib'}
 fex=complete_fex_declaration(engine,base_deps)
 # Both host and renderer came from this normal renderer product through
 # tracked relocation above. Keep actual host admission separate from its
 # conservative normal-build compatibility domain for export scheduling.
 fex['host_export_contract']=dict(schema=1,kind='normal-host-export-compatibility-v1',
  host_library_sha256=sha(host),compilation_domain=writer_compatible_identity(domains['host'],admitted_abi))
 write(engine/'FEX-COMPONENT.json',fex)
 for key in ('cpu','preparer','scanner','generator','abi'):bbcpu[key]=row(bbcpu[key]['path'])
 bbcpu.update(development_only=False,runtime_dependencies={str(p.relative_to(engine)):sha(p)for p in bbcpu_copy.machos if p.parent==engine/'bbcpu-deps/lib'})
 shutil.rmtree(engine/'bbcpu-producer');bbcpu['producer_files']=freeze_source(SOURCE,engine/'bbcpu-producer')
 write(engine/'BBCPU-COMPONENT.json',bbcpu)
 # Freeze current runtime tools, including all fixes, as one closure.
 # Re-emit the current original scripts AND generated entry hooks/bootstrap.
 # Copying only tools from the checkout silently retained an older run.sh.
 with tempfile.TemporaryDirectory(prefix='current-code-',dir=output.parent)as scratch:
  closure=Path(scratch)/'closure'
  write_source_closure(source=SOURCE/'experiments/arm64-runtime',repository=SOURCE,
    runtime_tools=SOURCE/'experiments/arm64-runtime/tools',destination=closure,project=PRIVATE_PROJECT)
  for path in closure.rglob('*'):
   target=engine/path.relative_to(closure)
   need(target==target.resolve(strict=False),'current code destination must not follow inherited links')
  shutil.copytree(closure,engine,dirs_exist_ok=True)
 local=json.loads((engine/'ARM64-LOCAL-PREPARATION.json').read_text())
 contracts=gpu_preparation_code_contracts({name:(engine/'native-runtime-tools'/name).read_bytes()
     for name in ('launcher_game_catalog.py','launcher_source_view.py','static_variant_store.py')})
 need(contracts is not None and contracts.get('schema')==2 and local.get('gpu_preparation_code_contracts')==contracts,
      'complete current catalogue/source/storage compatibility declaration missing or mismatched')
 for key in ('runtime_project','source_repository','catalogue_scoped_source_schema'):local.pop(key,None)
 local.update(host_local_only=False,portable_installer=True,production=True,final_component_verified=False)
 write(engine/'ARM64-LOCAL-PREPARATION.json',local)
 parity=json.loads((engine/'SOURCE-PARITY.json').read_text());parity.pop('previous_stage',None);write(engine/'SOURCE-PARITY.json',parity)
 roles=set(fex_cpu)|{scanner,'bin/gpu-metal/libbbgpu.dylib','bin/gpu-metal-arm64/libbbgpu.dylib','bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu','bin/game-pso-preparer','bin/game-module-preparer','bin/gpu-net/libbbnet.dylib'}|set(base_deps)|set(bbcpu['runtime_dependencies'])|{bbcpu[n]['path']for n in('cpu','preparer','scanner','generator','abi')}
 native.update(production=True,source_revision=revision,native_build_revision=built_revision,fex_component_sha256=sha(engine/'FEX-COMPONENT.json'),cpu_component_sha256=sha(engine/'BBCPU-COMPONENT.json'),frozen_runtime={name:sha(engine/name)for name in sorted(roles)})
 native.pop('module_worker_linkage',None)
 if detached_module:native['module_worker_linkage']=MODULE_STATIC_LINKAGE
 native.pop('pso_worker_linkage',None)
 if detached_pso:native['pso_worker_linkage']=PSO_STATIC_LINKAGE
 write(engine/'NATIVE-METAL.json',native)
 complete_source_manifest(engine,revision,sources,source_url=package_source_url())
 # The same previously admitted immutable layout/source inputs are retained;
 # republish only after querying the actual final relocated worker capability.
 component=json.loads((engine/'GAME-PSO-COMPONENT.json').read_text());(engine/'GAME-PSO-COMPONENT.json').unlink()
 component.update(enabled=False,production=False,metal_library_container_schema=1);component.pop('fixed_helper_seed_schema',None)
 component.pop('module_worker_linkage',None)
 if detached_module:component['module_worker_linkage']=MODULE_STATIC_LINKAGE
 component.pop('pso_worker_linkage',None)
 if detached_pso:component['pso_worker_linkage']=PSO_STATIC_LINKAGE
 for name in ('worker','module_consumer','library'):component[name+'_sha256']=sha(engine/component[name])
 # A donor's declaration must never survive new code without a normal-build
 # witness. The final binding uses the actual relocated/signed native bytes.
 component.pop('native_compilation_domains',None)
 if domains is not None:
  from compilation_domains import NATIVE_DOMAINS_KIND,digest,native_domains
  from game_pso_progress_identity import layout_abi_identity
  layout=json.loads((engine/component['layout']).read_text())
  abi=layout_abi_identity(layout);cache_domains=cache_domain_identities(domains,abi)
  normal_witness=dict(domains=domains,normal_products=gpu_bindings,cache_domains=cache_domains,
   host_export_domain=fex['host_export_contract']['compilation_domain'])
  value=dict(schema=1,kind=NATIVE_DOMAINS_KIND,**cache_domains,
   serialization_abi=abi,source_witness_sha256=digest(normal_witness),
   **{name+'_sha256':component[name+'_sha256']for name in('library','worker','module_consumer')})
  native_domains(value,library=component['library_sha256'],worker=component['worker_sha256'],module=component['module_consumer_sha256'],abi=abi)
  component['native_compilation_domains']=value
  witness=output.parent/(output.stem+'-native-compilation-domain-witness.json')
  with witness.open('x')as stream:json.dump(normal_witness,stream,indent=2);stream.write('\n')
 copied={component[n]:sha(engine/component[n])for n in ('worker','module_consumer','library','layout')}
 copied.update({str(p.relative_to(engine)):sha(p)for p in(engine/component['source_root']).rglob('*')if p.is_file()})
 candidate=dict(candidate_schema=1,kind='blood-echoes-prepared-component-inputs',stage=str(engine),component=component,copied_sha256=copied,capability_queried=False,component_published=False)
 with packaging_capabilities(engine,scratch_parent=output.parent)as caps:
  finalize_complete_preparation(engine,candidate,local,admission_root=build,runtime_profile=caps)
 write(engine/'ARM64-LOCAL-PREPARATION.json',local)
 admitted=bundle(engine);need(admitted is not None and admitted.native['cpu_backends']==['fex','bbcpu'],'complete formal profile admission failed')
 need(normal_build_sources(build,info(shell)['BBSourceCommit'],revision=revision)==sources,'normal build products changed during packaging')
 removed_bytecode=remove_source_bytecode(engine)
 rows=check_relative_payload(output)
 subprocess.run(['/usr/bin/codesign','--force','--sign','-',str(output)],check=True,capture_output=True);subprocess.run(['/usr/bin/codesign','--verify','--deep','--strict',str(output)],check=True,capture_output=True)
 need(all(sha(engine/n)==h for n,h in native['frozen_runtime'].items()),'frozen native roles changed while signing')
 need(all(sha(engine/'native-runtime-tools'/n)==h==sha(SOURCE/'experiments/arm64-runtime/tools'/n)for n,h in local['runtime_tools'].items()),'incomplete current tools in final bundle')
 return dict(status='complete-formal-staged-not-installed',app=str(output),source_revision=revision,version=version,cpu_backends=native['cpu_backends'],native_roles=len(roles),runtime_tools=len(local['runtime_tools']),payload_files=len(rows),removed_source_bytecode=removed_bytecode,formal_data_modified=False,game_started=False,QA_progress_adopted=False,native_sha256=native['frozen_runtime'])

def main():
 ap=argparse.ArgumentParser(description=__doc__)
 for name in ('qa-app','baseline','output','build','normal-gpu-build','normal-gpu-receipt'):ap.add_argument('--'+name,type=Path,required=True)
 ap.add_argument('--normal-gpu-edits',type=Path,help='exact normal-product RPATH/signing transformations to replay')
 ap.add_argument('--source-revision',required=True);ap.add_argument('--version',default='0.2.63');a=ap.parse_args()
 result=stage_complete(qa_app=a.qa_app,baseline=a.baseline,output=a.output,build=a.build,revision=a.source_revision,version=a.version,normal_gpu_build=(a.normal_gpu_build,a.normal_gpu_receipt),normal_gpu_edits=json.loads(a.normal_gpu_edits.read_text())if a.normal_gpu_edits else None)
 write(a.output.parent/'complete-local-stage.json',result);print(json.dumps(result,indent=2))
if __name__=='__main__':main()
