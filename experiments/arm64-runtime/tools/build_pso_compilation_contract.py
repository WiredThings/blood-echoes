"""Build-only captured-SPIRV-to-Metal code domain from normal Ninja records.

No runtime source scanning and no DSO hash alias. Actual code remains separately
bound at package admission. Reviewed transitions preserve only the affected
cache namespaces; arbitrary future compiler changes remain dependencies.
"""
from pathlib import Path
import hashlib,json,re,shlex,subprocess,tarfile
from configure_native_build import cache_values,configured_tool,renderer_inputs
from gpu_candidate_identity import detached_module_edges,detached_pso_edges

PHI='vendor/metal_api/shadps4/shader_recompiler/ir/passes/phi_simplification_pass.cpp'
REVIEWED_PHI=frozenset(('9f3e749be4d6d4e740e293389e9899d31d1fe29cb6c24fb69f30372d3a6eec0c',
 '902e249cf668c7a41bab194fc08306e6907ecd34695dd7c8bba37baaae62a818'))
DOMAIN='complete-captured-SPIRV-to-Metal/spec-only-v1'
DETACHED_PSO_DOMAIN='complete-detached-captured-SPIRV-to-Metal-v1'
MODULE_DOMAIN='complete-owned-GCN-to-SPIRV-v1'
DETACHED_MODULE_DOMAIN='complete-detached-owned-GCN-to-SPIRV-v1'
HOST_DOMAIN='normal-host-library-export-compatibility-v1'
RAW_V7_ABI='75ee625f4de9d19a811717d4d70c4b563e7125923764daddea69143c6759dcbe'
# Reviewed f582c86a -> 59302bd4 normal-build transition. The exact normalized
# read sets and commands are pinned by these identities. The PSO factory moved
# from the DSO into shared objects and still uses the same presentation format.
# The module worker's GCN/typed-wire/host partitions are unchanged; its support
# change admits the new PSO role. Neither case changes the emitted wire ABI.
_DETACHMENT_CACHE_TRANSITIONS={
 'pipeline':(DETACHED_PSO_DOMAIN,
             '9e0957218970397179dc1f3fb1afcb039452b77d3175ef284ae0b218746d5566',
             '13f8bd0d5581a37b31d9c9a6acfc5f837bfde3350f6806e0b62ecb9f6a69ec55'),
 'module':(DETACHED_MODULE_DOMAIN,
           '3af246ea3e8a15fed2f7d756b36227a6c8db015acb72016b912e1880730bfbf4',
           'b8dc732bd2e51e1054ddc38dac747b00cacadcdbecf2d6bab482113768c228a2')}
# Round 38 compared normal link and compiler inputs and the actual v7 emitter.
# Only cache_storage.cpp's asynchronous loose-output writer changed. Pin the
# complete normal identities so a change to any reader, factory, or tool still
# selects a new domain. The signed code bindings continue to use actual bytes.
_WRITER_CACHE_TRANSITIONS={
 (DETACHED_PSO_DOMAIN,'5288bcc374bf6e393ffdf7d162db98a680fecc6b6f565cc289b47e9c2a52c56d'):
 '9e0957218970397179dc1f3fb1afcb039452b77d3175ef284ae0b218746d5566',
 (HOST_DOMAIN,'37b83bb723624d0c48670158eb54c502b8b802645590196fe48110362e7ca193'):
 '95ad7e0391ee52206d692a69a9cdc35ece22208233ff1ac89e8431b3ccef1ab7'}
EXCLUSION=hashlib.sha256(b'reviewed-pure-GCN-IR-Phi-before-and-stable-scheduling-v1').hexdigest()
FONT_ASM='vendor/metal_api/shim/bbport_overlay.cpp'
FONT_ASM_SHA='b98c9179d879aa60d97c06646f055a6cbc0a69204509038fc1d29a5a69ccc8b6'
def need(v,why):
 if not v:raise ValueError(why)
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()
def source_identity(relative,actual,domain):
 return EXCLUSION if domain=='pipeline'and relative==PHI and actual in REVIEWED_PHI else actual

def writer_compatible_identity(proof,abi):
 actual=proof['identity']
 return _WRITER_CACHE_TRANSITIONS.get((proof['kind'],actual),actual) if abi==RAW_V7_ABI else actual

def cache_domain_identities(domains,abi):
 """Choose cache namespaces from already verified normal-build proofs."""
 result={}
 for role,(kind,current,previous)in _DETACHMENT_CACHE_TRANSITIONS.items():
  proof=domains[role];actual=writer_compatible_identity(proof,abi)
  result[role]=previous if abi==RAW_V7_ABI and (proof['kind'],actual)==(kind,current) else actual
 return result

def linked_inputs(run,render,target):
 """Follow only the linker and in-tree archives, excluding order-only work."""
 inputs=set();link_commands=[]
 pending=[target];seen=set()
 while pending:
  name=pending.pop()
  if name in seen:continue
  seen.add(name)
  rows=run('-t','query',name).splitlines()
  need(len(rows)>3 and rows[0]==name+':' and rows[1].startswith('  input: ')
       and '  outputs:'in rows,'normal linker query shape')
  commands=run('-t','commands',name).splitlines()
  need(commands,'normal linker command missing')
  link_commands.append(commands[-1])
  for row in rows[2:rows.index('  outputs:')]:
   need(row.startswith('    '),'normal linker input shape')
   value=row[4:]
   if value.startswith(('|| ','|@ ')):continue
   if value.startswith('| '):value=value[2:]
   relative=Path(value)
   p=(render/relative).resolve(strict=True)
   need(p.suffix in('.o','.a','.dylib')and p.is_file(),'unexpected normal link input: '+value)
   inputs.add(p)
   if p.suffix=='.a' and p.is_relative_to(render):
    pending.append(str(p.relative_to(render)))
 return inputs,link_commands

def compiled_partitions(*,commands,dependencies,files,compiler,compiler_information,detached=False,reader_split=False):
 """Build-only witnesses from the actual normal objects in the selected link graph."""
 def target_objects(target):
  # An absolute source path under .dir becomes @runtime in normalized keys.
  prefix='@build/CMakeFiles/'+target+'.dir'
  return {name for name in commands if name.startswith((prefix+'/',prefix+'@runtime/'))}
 compiler_objects=target_objects('bb-gpu-gcn-compiler')
 wire_objects=target_objects('bb-gpu-typed-wire')
 if not detached and not compiler_objects and not wire_objects:return None # historical normal build
 renderer_objects=target_objects('bbgpu')
 reader_unit='pipeline_cache_runtime_warmup.cpp' if reader_split else 'pipeline_cache_core_serialization.cpp'
 runtime_readers={name for name in renderer_objects if name.endswith('/'+reader_unit+'.o')}
 need(compiler_objects and len(wire_objects)==1,'complete normal GCN and typed wire object partitions required')
 groups={'gcn_compiler':compiler_objects,'typed_wire':wire_objects}
 if detached:
  need(not renderer_objects,'detached module must exclude the renderer object target')
  for role,target in (('module_support','bb-gpu-module-support'),('worker_host','game-preparation-host-services'),('module_worker','game-module-preparer')):
   group=target_objects(target)
   need(group,'detached module is missing normal '+role+' objects')
   groups[role]=group
  need(len(groups['module_worker'])==1,'one detached module main object required')
  worker,=groups['module_worker'];flags=json.loads(commands[worker])
  need(worker.endswith('/game_module_preparer.mm.o') and '-DBB_MODULE_STATIC_COMPILER=1' in flags
       and not any(flag.startswith('-DBB_MODULE_DIAGNOSTIC') for flag in flags),
       'detached module must be the real non-diagnostic worker build')
 else:
  need(len(runtime_readers)==1,'normal runtime reader object required')
  groups['runtime_reader']=runtime_readers
 result={}
 for role,objects in groups.items():
  inputs={leaf for name in objects for leaf in dependencies[name]}
  proof=dict(schema=1,role=role,commands={name:commands[name]for name in sorted(objects)},
   files={name:files[name]for name in sorted(inputs)},compiler=compiler,compiler_information=compiler_information)
  result[role]=dict(identity=digest(proof),objects=len(objects),inputs=len(inputs))
 return result

def staged_prefix(build,cache):
 """Only the release builder's declared, relocatable dependency installation."""
 prefix=build.parent/'deps/prefix'
 if str(prefix) in cache.get('CMAKE_PREFIX_PATH','').split(';') and prefix.resolve()==prefix:
  return prefix

def dependency_location(token,prefix):
 # Keep flags, include order, library names and externally installed paths.
 # Never project arbitrary macro values, even if they look like a path.
 if prefix is not None:
  for flag in ('','-I','-L','-isystem'):
   head=flag+str(prefix)+'/'
   if token.startswith(head):
    return flag+'@release-deps/'+token[len(head):]
 return token

def derive(build,*,receipt,expected_source=None,domain='pipeline'):
 need(domain in('pipeline','module','host'),'known normal code domain required')
 worker={'pipeline':'game-pso-preparer','module':'game-module-preparer','host':None}[domain]
 products=('libbbgpu.dylib',)+((worker,)if worker is not None else())
 kind={'pipeline':DOMAIN,'module':MODULE_DOMAIN,'host':HOST_DOMAIN}[domain]
 build=Path(build).resolve(strict=True);receipt=Path(receipt).resolve(strict=True);before=receipt.read_bytes();saved=json.loads(before)
 need(saved.get('normal_build')is True and saved.get('status')=='passed','successful normal renderer receipt required')
 rt=Path(saved['source']).resolve(strict=True);render=build/'renderer';renderer_inputs(rt,render)
 need(receipt.parent==build and render==render.resolve(strict=True),'normal renderer receipt/build scope')
 for name in products:
  need(sha(render/name)==saved['products_sha256'][name],'normal renderer product changed: '+name)
 cache=cache_values(render/'CMakeCache.txt');ninja=configured_tool(cache,'CMAKE_MAKE_PROGRAM')['path']
 pins={str(p):sha(p)for p in(receipt,render/'CMakeCache.txt',render/'build.ninja',render/'.ninja_deps',render/'compile_commands.json')}
 def run(*args):return subprocess.check_output([ninja,'-C',str(render),*args],text=True)
 def path(text):
  p=Path(text);return(p if p.is_absolute()else render/p).resolve(strict=True)
 def target_inputs(*targets):
  return {path(row.strip())for row in run('-t','inputs',*targets).splitlines()if row.strip()not in('','.')}
 detached_edges=None
 if worker is not None:
  worker_inputs=target_inputs(worker)
  if render/'libbbgpu.dylib' not in worker_inputs:
   # The source graph AND actual binary must be detached. Merely declaring a
   # different compatibility hash cannot exclude an actual renderer edge.
   if domain=='pipeline':
    detached_edges,_=detached_pso_edges(render/worker)
    kind=DETACHED_PSO_DOMAIN
   else:
    detached_edges,_=detached_module_edges(render/worker)
    kind=DETACHED_MODULE_DOMAIN
   products=(worker,)
 prefix=staged_prefix(build,cache)
 def key(p):
  p=Path(p)
  if p.is_relative_to(rt):return '@runtime/'+str(p.relative_to(rt))
  if p.is_relative_to(render):return '@build/'+str(p.relative_to(render))
  return dependency_location(str(p),prefix)
 def normalize(text):
  # CMake embeds absolute source paths inside relative object names as well.
  for old,new in((str(rt),'@runtime'),(str(render),'@build'),(str(build),'@normal-build')):
   text=text.replace(old,new).replace(old.lstrip('/'),new)
  return text
 command_files=set()
 def command(text):
  # Definitions are values, not filesystem locations. An unknown future
  # -DROOT=/path must not become compatible merely by moving a build tree.
  result=[]
  for token in shlex.split(text):
   if token.startswith('-DBB_FONT_PATH='):
    font=rt/'vendor/metal_api/third_party/fonts/DejaVuSans.ttf'
    if token.split('=',1)[1].strip('"')==str(font):
     command_files.add(font.resolve(strict=True));token=normalize(token)
   elif token.startswith('-DHEADER_FILE='):
    header=Path(token.split('=',1)[1])
    if header.is_absolute()and header.is_relative_to(render/'include/video_core/host_shaders'):
     command_files.add(header.resolve(strict=True));token=normalize(token)
   elif not token.startswith('-D'):token=normalize(dependency_location(token,prefix))
   result.append(token)
  return json.dumps(result,separators=(',',':'))
 actual_link_commands=None
 shared_factories=None
 if kind==DETACHED_PSO_DOMAIN:
  inputs,actual_link_commands=linked_inputs(run,render,worker)
  groups=('bb-gpu-preparation-support','bb-gpu-pso-inputs','bb-gpu-pso-factories','bb-gpu-typed-wire')
  renderer_link=shlex.split(run('-t','commands','libbbgpu.dylib').splitlines()[-1])
  renderer_objects={path(value)for value in renderer_link if value.endswith('.o')}
  shared_factories={}
  for group in groups:
   folder=render/'CMakeFiles'/(group+'.dir')
   worker_objects={p for p in inputs if p.suffix=='.o'and p.is_relative_to(folder)}
   need(worker_objects and worker_objects=={p for p in renderer_objects if p.is_relative_to(folder)},
        'PSO worker and renderer must share the same linked '+group+' objects')
   shared_factories[group]=len(worker_objects)
 else:
  inputs=worker_inputs if detached_edges is not None else target_inputs(*products)
 objects={p for p in inputs if p.suffix=='.o'};need(objects,'normal pipeline object closure required')
 dependencies={};current=None;valid=None
 for line in run('-t','deps').splitlines():
  if not line:continue
  if not line.startswith(' '):
   match=re.fullmatch(r'(.+): #deps \d+, deps mtime \d+ \((VALID|STALE)\)',line)
   need(match is not None,'unknown Ninja dependency record')
   p=Path(match[1]);current=(p if p.is_absolute()else render/p).resolve(strict=False);valid=match[2]=='VALID'
   if current in objects:need(valid,'stale pipeline dependency record');dependencies[current]=set()
  elif current in objects:dependencies[current].add(path(line.strip()))
 need(set(dependencies)==objects,'complete normal pipeline object dependency records required')
 units=json.loads((render/'compile_commands.json').read_text());commands={}
 for unit in units:
  # compile_commands also lists optional targets never built in this graph.
  output=Path(unit['output']).resolve(strict=False)
  if output in objects:
   need(output not in commands,'unique native pipeline compilation unit')
   commands[output]=command(unit['command'])
 need(set(commands)==objects,'complete normal compile command closure required')
 if actual_link_commands is None:actual_link_commands=run('-t','commands',*products).splitlines()
 link_commands=[command(line)for line in actual_link_commands]
 leaves={p for values in dependencies.values()for p in values}
 # Ninja includes objects and internally-built archives in transitive link
 # inputs. Their current source/header/command closure is recorded above.
 # External libraries remain byte dependencies, including their actual archive.
 leaves|={p for p in inputs if p.is_file()and not(p.is_relative_to(render)and p.suffix in('.o','.a','.dylib'))}
 leaves|=command_files
 source_files={p for p in leaves if p.is_relative_to(rt)}
 archive=build/'source.tar';need(archive.is_file(),'normal frozen source archive required')
 archived={};wanted={'experiments/arm64-runtime/'+str(p.relative_to(rt))for p in source_files}
 with tarfile.open(archive)as tar:
  for member in tar:
   if member.name not in wanted:continue
   need(member.isfile(),'normal source archive member must be regular')
   archived[member.name]=hashlib.sha256(tar.extractfile(member).read()).hexdigest()
 overlay=saved.get('overlay_sha256',{});files={};actual_files={};excluded=[]
 for p in sorted(leaves):
  need(p.is_file(),'normal pipeline dependency must be regular: '+str(p));actual=sha(p);name=key(p)
  need(name not in actual_files,'ambiguous normalized compiler input')
  actual_files[name]=actual
  if p.is_relative_to(rt):
   relative=str(p.relative_to(rt));origin='experiments/arm64-runtime/'+relative
   want=overlay.get(origin,archived.get(origin));need(want==actual,'normal frozen compiler source changed: '+relative)
   if expected_source is not None:need(sha(Path(expected_source)/relative)==actual,'normal GPU source differs from current source: '+relative)
   if p.suffix in('.c','.cpp','.m','.mm','.h','.hpp','.inc')and b'.incbin 'in p.read_bytes():
    need(relative==FONT_ASM and actual==FONT_ASM_SHA and
         (rt/'vendor/metal_api/third_party/fonts/DejaVuSans.ttf')in command_files,
         'inline binary compilation input needs an explicit reviewed dependency: '+relative)
   projected=source_identity(relative,actual,domain)
   if projected!=actual:excluded.append(dict(path=relative,actual_sha256=actual,downstream_identity=projected))
   actual=projected
  else:
   # A dependency updated after the completed build is not evidence of what
   # that binary compiled. Reconfigure/rebuild rather than retagging it.
   need(p.stat().st_ctime_ns<=receipt.stat().st_mtime_ns,'external/generated input newer than normal build: '+str(p))
  files[name]=actual
 compiler={name:configured_tool(cache,name)for name in('CMAKE_C_COMPILER','CMAKE_CXX_COMPILER')}
 for tool in compiler.values():tool.pop('configured_path',None)
 compiler_information={}
 for language in('C','CXX','OBJCXX'):
  matches=list((render/'CMakeFiles').glob('*/CMake'+language+'Compiler.cmake'))
  need(len(matches)==1,'one actual normal '+language+' compiler record required')
  p=matches[0];pins[str(p)]=sha(p);compiler_information[language]=normalize(p.read_text())
 compiled_commands={normalize(key(p)):v for p,v in commands.items()}
 domain=dict(schema=1,kind=kind,files=files,commands=compiled_commands,link_commands=link_commands,compiler=compiler,compiler_information=compiler_information)
 partitions=None
 if kind!=DETACHED_PSO_DOMAIN:
  partitions=compiled_partitions(commands=compiled_commands,dependencies={normalize(key(p)):{key(x)for x in paths}for p,paths in dependencies.items()},
    files=actual_files,compiler=compiler,compiler_information=compiler_information,detached=kind==DETACHED_MODULE_DOMAIN,
    reader_split=(rt/'vendor/metal_api/shadps4/video_core/pipeline_cache_runtime_warmup.cpp').is_file())
 need(receipt.read_bytes()==before and all(sha(Path(p))==want for p,want in pins.items()),'normal build provenance changed during domain confirmation')
 provenance=dict(build=str(build),source=str(rt),receipt=str(receipt),receipt_sha256=hashlib.sha256(before).hexdigest(),
  normal_products={name:saved['products_sha256'][name]for name in products},
  dependency_records=len(objects),input_files=len(files),reviewed_IR_exclusions=excluded,build_pins=pins)
 if partitions is not None:provenance['compiled_partitions']=partitions
 if kind==DETACHED_MODULE_DOMAIN:provenance['module_load_edges']=detached_edges
 if kind==DETACHED_PSO_DOMAIN:
  provenance.update(pso_load_edges=detached_edges,shared_factory_objects=shared_factories)
 return dict(schema=1,kind=kind,identity=digest(domain),inputs=domain,provenance=provenance)
