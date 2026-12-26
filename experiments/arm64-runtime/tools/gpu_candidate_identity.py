"""Validate a private GPU child against its actual Mach-O load edge before launch."""
from pathlib import Path
import hashlib,os,re,stat,struct,subprocess

MODULE_STATIC_LINKAGE='static-compiler-objects-v1'
MODULE_ROLE='bin/game-module-preparer'
PSO_STATIC_LINKAGE='static-normal-psoworker-v1'
PSO_ROLE='bin/game-pso-preparer'
RENDERER_ROLE='bin/gpu-metal-arm64/libbbgpu.dylib'

def module_worker_linkage(manifest):
 if 'module_worker_linkage' not in manifest:return None
 if manifest['module_worker_linkage']!=MODULE_STATIC_LINKAGE:raise ValueError('unknown module worker linkage')
 return MODULE_STATIC_LINKAGE

def pso_worker_linkage(manifest):
 if 'pso_worker_linkage' not in manifest:return None
 if manifest['pso_worker_linkage']!=PSO_STATIC_LINKAGE:raise ValueError('unknown PSO worker linkage')
 return PSO_STATIC_LINKAGE

_verification_work=dict(hash_reads=0,hash_bytes=0,tools={})
def verification_work():return dict(_verification_work,tools=dict(_verification_work['tools']))
def output(command):
 name=Path(command[0]).name;_verification_work['tools'][name]=_verification_work['tools'].get(name,0)+1
 return subprocess.check_output(command,text=True)

def sha(path):
 value=hashlib.sha256();_verification_work['hash_reads']+=1
 with Path(path).open('rb')as f:
  for block in iter(lambda:f.read(1024*1024),b''):
   value.update(block);_verification_work['hash_bytes']+=len(block)
 return value.hexdigest()
def load_rpaths(target):
 """Only this main executable's declared paths; no environment/default search."""
 text=output(['/usr/bin/otool','-l',str(target)])
 paths=[];pending=False
 for raw in text.splitlines():
  line=raw.strip()
  if line.startswith('cmd '):
   if pending:raise ValueError('incomplete native RPATH command')
   pending=line=='cmd LC_RPATH'
  elif pending and line.startswith('path '):
   m=re.fullmatch(r'path (.+) \(offset [0-9]+\)',line)
   if not m or len(m[1])>4096:raise ValueError('invalid native RPATH')
   paths.append(m[1]);pending=False
 if pending or len(paths)>64:raise ValueError('invalid native RPATH count/extent')
 return paths

def resolve_gpu_edge(target,edge,*,rpaths=None):
 """Resolve one declared edge, refusing ambiguous or implicit RPATH lookup.

 The caller still verifies the resolved library's private root, owner, ARM64,
 signature and SHA. RPATH support does not grant a new filesystem read root.
 """
 target=Path(target)
 if edge.startswith(('@loader_path/','@executable_path/')):
  return(target.parent/edge.split('/',1)[1]).resolve(strict=True)
 if edge.startswith('/'):return Path(edge).resolve(strict=True)
 if not edge.startswith('@rpath/'):raise ValueError('unresolved GPU child load edge: '+edge)
 suffix=Path(edge[len('@rpath/'):])
 if suffix.is_absolute()or '..'in suffix.parts or not suffix.parts:raise ValueError('invalid GPU RPATH suffix')
 matches=set()
 for raw in load_rpaths(target)if rpaths is None else rpaths:
  if raw.startswith(('@loader_path/','@executable_path/')):base=target.parent/raw.split('/',1)[1]
  elif raw in('@loader_path','@executable_path'):base=target.parent
  elif raw.startswith('/'):base=Path(raw)
  else:raise ValueError('unresolved native RPATH: '+raw)
  candidate=base/suffix
  if os.path.lexists(candidate):matches.add(candidate.resolve(strict=True))
 if len(matches)!=1:raise ValueError('GPU RPATH must resolve to one unambiguous declared library')
 return matches.pop()
def identify(target,backend_root,*,code_owners=None):
 """Discover and verify the actual edge in one pass, without prehashing it."""
 return _verify(dict(target=str(target)),backend_root,code_owners=code_owners,discover=True)

def detached_module_edges(target):
 """Verify a thin direct compiler executable and describe its two local edges."""
 return _detached_edges(target,{'fmt','xxhash'},'module')

def detached_pso_edges(target):
 """Verify the reviewed normal PSO worker's direct dependencies."""
 return _detached_edges(target,{'fmt','miniz','xxhash'},'PSO')

def _detached_edges(target,families,kind):
 with Path(target).open('rb')as stream:header=stream.read(16)
 if len(header)!=16:raise ValueError('truncated '+kind+' Mach-O header')
 magic,cpu,_,filetype=struct.unpack('<4I',header)
 if (magic,cpu,filetype)!=(0xfeedfacf,0x0100000c,2):raise ValueError('detached '+kind+' worker must be a thin arm64 executable')
 edges=[];local={}
 for line in output(['/usr/bin/otool','-L',str(target)]).splitlines()[1:]:
  match=re.fullmatch(r'\s+(.+) \(compatibility version [^)]+\)',line)
  if match is None:raise ValueError('unrecognized detached worker Mach-O load edge')
  edge=match[1];edges.append(edge)
  if Path(edge).name.startswith('libbbgpu'):raise ValueError('detached worker links a renderer')
  if edge.startswith(('/usr/lib/','/System/Library/Frameworks/')):continue
  family=re.fullmatch(r'lib([a-z]+)(?:\.[0-9]+)+\.dylib',Path(edge).name)
  if family is None or family[1] not in families or family[1]in local:raise ValueError('unexpected detached worker load edge: '+edge)
  local[family[1]]=edge
 if set(local)!=families or len(edges)!=len(set(edges)):
  raise ValueError('detached worker requires all unique expected load edges')
 return edges,local

def identify_static_module(target,backend_root,frozen):
 """Check the packaged compiler and its direct libraries against frozen roles.

 The native worker independently admits the recursive graph and actual loaded
 images. This check binds the packaged topology without making the capture
 renderer an executable dependency.
 """
 result=_identify_static_worker(target,backend_root,frozen,MODULE_ROLE,detached_module_edges)
 return dict(result,module_worker_linkage=MODULE_STATIC_LINKAGE)

def bound_static_pso(target,backend_root,frozen):
 """Bind frozen code roles without reading the worker load graph again.

 The package checked the graph, and the native parent and worker independently
 admit it. The renderer fields identify the separate game consumer's library.
 """
 from launcher_runtime_profile import code_bytes
 root=Path(backend_root).absolute();target=Path(target).absolute()
 if root!=root.resolve(strict=True) or target!=root/PSO_ROLE:
  raise ValueError('formal detached PSO worker role required')
 library=root/RENDERER_ROLE
 for path,role in ((target,PSO_ROLE),(library,RENDERER_ROLE)):
  code_bytes(path,limit=512*1024*1024,expected=frozen[role],content=False)
 return dict(target=str(target),target_sha256=frozen[PSO_ROLE],library=str(library),
  library_sha256=frozen[RENDERER_ROLE],pso_worker_linkage=PSO_STATIC_LINKAGE)

def identify_static_pso(target,backend_root,frozen):
 """Confirm the final relocated worker and bind the separate game renderer."""
 result=_identify_static_worker(target,backend_root,frozen,PSO_ROLE,detached_pso_edges)
 result.update(bound_static_pso(target,backend_root,frozen))
 return result

def _identify_static_worker(target,backend_root,frozen,worker_role,read_edges):
 from launcher_runtime_profile import code_bytes
 from code_registration import code_stamp
 root=Path(backend_root).absolute();target=Path(target).absolute()
 if root!=root.resolve(strict=True) or target!=root/worker_role:
  raise ValueError('formal detached worker role required')
 files={}
 def confirm(path,role):
  if role not in frozen:raise ValueError('detached worker code role is not frozen: '+role)
  stamp=code_stamp(path)
  code_bytes(path,limit=64*1024*1024,expected=frozen[role],content=False)
  _verification_work['tools']['codesign']=_verification_work['tools'].get('codesign',0)+1
  subprocess.run(['/usr/bin/codesign','--verify','--strict',str(path)],check=True,capture_output=True,timeout=10)
  files[path]=stamp
 confirm(target,worker_role)
 edges,local=read_edges(target)
 rpaths=load_rpaths(target)if any(edge.startswith('@rpath/')for edge in local.values())else[]
 for family,edge in local.items():
  library=resolve_gpu_edge(target,edge,rpaths=rpaths)
  if library.parent!=root/'deps-metal-arm64/lib' or not re.fullmatch(r'lib'+family+r'(?:\.[0-9]+)+\.dylib',library.name):
   raise ValueError('detached worker dependency escaped its frozen role')
  confirm(library,str(library.relative_to(root)))
 if any(code_stamp(path)!=before for path,before in files.items()):
  raise ValueError('detached worker code changed during verification')
 return dict(target=str(target),target_sha256=frozen[worker_role],
  architecture='arm64',strict_signatures=True,declared_load_edges=edges)

def verify(meta,backend_root,*,code_owners=None):
 return _verify(meta,backend_root,code_owners=code_owners,discover=False)

def _verify(meta,backend_root,*,code_owners,discover):
 root=Path(backend_root).absolute()
 if root!=root.resolve():raise ValueError('noncanonical private backend root')
 target=Path(meta['target']).absolute()
 def pin(path):
  if path!=path.resolve()or not path.is_relative_to(root):raise ValueError('GPU candidate outside private backend')
  st=path.stat()
  if not stat.S_ISREG(st.st_mode)or st.st_uid not in((os.getuid(),)if code_owners is None else code_owners)or st.st_nlink!=1:raise ValueError('unowned/nonregular GPU candidate')
  if code_owners is not None and st.st_mode&0o022:raise ValueError('writable bundled GPU code')
  return(st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
 target_pin=pin(target)
 target_sha=sha(target)
 lines=output(['/usr/bin/otool','-L',str(target)]).splitlines()[1:]
 deps=[x.strip().split(' (compatibility')[0]for x in lines]
 gpu=[x for x in deps if Path(x).name.startswith('libbbgpu')]
 rpaths=load_rpaths(target)if any(edge.startswith('@rpath/')for edge in gpu)else[]
 resolved=[str(resolve_gpu_edge(target,edge,rpaths=rpaths))for edge in gpu]
 if discover:
  if len(resolved)!=1:raise ValueError('selected executable must have exactly one GPU load edge')
  library=Path(resolved[0])
 else:library=Path(meta['library']).absolute()
 library_pin=pin(library)
 library_sha=sha(library)
 if not discover and library_sha!=meta['library_sha256']:raise ValueError('GPU candidate library identity changed')
 for path in(target,library):
  if output(['/usr/bin/lipo','-archs',str(path)]).strip()!='arm64':raise ValueError('GPU candidate must be native ARM64')
 with target.open('rb')as source:header=source.read(16)
 if len(header)!=16 or struct.unpack('<4I',header)[0]!=0xfeedfacf or struct.unpack('<4I',header)[3]!=2:raise ValueError('GPU child must be a thin native main executable')
 if resolved!=[str(library)]:raise ValueError('GPU child load edge does not match candidate library: '+repr(gpu))
 for path in(target,library):
  _verification_work['tools']['codesign']=_verification_work['tools'].get('codesign',0)+1
  signature=subprocess.run(['/usr/bin/codesign','--verify','--strict',str(path)],capture_output=True,text=True)
  if signature.returncode:raise ValueError('GPU signature rejected: '+path.name+': '+(signature.stdout+signature.stderr).strip()[:1024])
 # Validation tools can update filesystem metadata without changing code.
 # Re-read only a changed file, instead of rejecting it or always hashing the
 # library three times. A real byte change still rejects the whole result.
 for path,before,digest in((target,target_pin,target_sha),(library,library_pin,library_sha)):
  current=pin(path)
  if current!=before:
   if sha(path)!=digest or pin(path)!=current:raise ValueError('GPU candidate changed during verification')
 return dict(target=str(target),target_sha256=target_sha,library=str(library),library_sha256=library_sha,load_edge_verified=True,strict_signatures=True,architecture='arm64',declared_gpu_load_edges=gpu,declared_rpaths=rpaths)


def select_for_isolated_run(manifest_path, *, engine, graphics, private_root):
 """Optional private selection, using the same verified Mach-O contract as fixtures."""
 if manifest_path is None:return None
 if engine!='arm64' or not graphics:raise ValueError('GPU candidate requires isolated ARM64 graphics')
 import json
 private_root=Path(private_root).resolve(strict=True)
 manifest=Path(manifest_path).absolute()
 if manifest!=manifest.resolve(strict=True)or not manifest.is_relative_to(private_root/'evidence'):
  raise ValueError('GPU candidate manifest must be a canonical private evidence file')
 record=json.loads(manifest.read_text())
 return verify(record,private_root/'backend')
