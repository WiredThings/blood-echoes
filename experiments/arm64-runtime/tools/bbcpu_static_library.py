#!/usr/bin/env python3
"""Isolated local bbcpu producer: effective ELF -> upstream tools -> immutable ARM64 products.

No game selection, saves, UI, FEX execution or renderer implementation lives
here. The existing launcher supplies the effective input and selected tools.
"""
from pathlib import Path
import argparse, fcntl, hashlib, importlib.util, json, os
import re,shlex, shutil, stat, struct, subprocess, sys, tempfile, threading, time, uuid
from local_metal_builder import canonical, child_directory, regular_bytes, tool_fingerprint
from native_package_assets import Relocator, commands, loads, _system
from bbcpu_compile_schedule import Memory as CompileMemory,run as compile_schedule,maximum_jobs
from bbcpu_resume_catalog import compilation_catalog

SOURCE=Path(__file__).resolve().parents[1]
VENDOR=SOURCE/'vendor/bbcpu'
spec=importlib.util.spec_from_file_location('_bbcpu_original_library',VENDOR/'tools/recomp/build_library.py')
original=importlib.util.module_from_spec(spec);spec.loader.exec_module(original)

def need(ok,why):
 if not ok:raise ValueError(why)
def key(value):return hashlib.sha256(canonical(value)).hexdigest()
def digest(path):
 with Path(path).open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def snapshot(path,directory=False):
 path=Path(path).absolute();s=path.lstat()
 # Declared include directories (Homebrew commonly uses admin-writable dirs)
 # are change evidence, not a file admission. Opened input/tool files still
 # require the existing non-group/world-writable rule.
 need(path==path.resolve(strict=True)and(stat.S_ISDIR(s.st_mode)if directory else stat.S_ISREG(s.st_mode))and s.st_uid in(0,os.getuid())and(directory or not s.st_mode&0o022),'canonical trusted input required: '+str(path))
 return dict(path=str(path),directory=directory,stat=[s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns])
def unchanged(pins):
 try:return bool(pins)and all(snapshot(row['path'],row.get('directory',False))==row for row in pins)
 except(OSError,ValueError):return False
def read_json(path):return json.loads(regular_bytes(path,4*1024*1024))
def write_json(path,value):
 fd,name=tempfile.mkstemp(prefix=path.name+'.',suffix='.new',dir=path.parent)
 with os.fdopen(fd,'wb')as stream:stream.write(canonical(value)+b'\n');stream.flush();os.fsync(stream.fileno())
 os.replace(name,path)
def emit(event,**fields):print(json.dumps(dict(event=event,**fields)),flush=True)
def safe_env():
 return {k:v for k,v in os.environ.items()if not k.startswith(('BB_','BBCPU_','DYLD_'))}
def formal_producer_scope(args):
 """Admit only this frozen formal producer and its original data/product roles."""
 code=getattr(args,'formal_code_root',None);data=getattr(args,'formal_data_root',None)
 if code is None and data is None:return None
 need(code is not None and data is not None,'complete formal producer scope required')
 from launcher_runtime_profile import bundle,owned_dir,code_bytes
 from fex_component import formal_bbcpu_roles
 code=Path(code).absolute();admitted=bundle(code)
 need(admitted is not None,'actual formal producer bundle required')
 doc,roles=formal_bbcpu_roles(code,admitted.native,lambda name,want,limit:code_bytes(code/name,limit=limit,expected=want)[0])
 need(Path(__file__).resolve(strict=True)==code/'bbcpu-producer'/doc['producer_entry'],'producer must execute its frozen formal bundle role')
 data=owned_dir(data);snapshot(data/'bbport.ini')
 need(Path(args.work).absolute()==data/'bbcpu-preparation/products','formal producer output role mismatch')
 effective=Path(args.effective).absolute()
 need(effective==effective.resolve(strict=True)and effective.parent==data/'bbcpu-preparation/effective'and len(effective.name)==32 and all(c in'0123456789abcdef'for c in effective.name),'formal effective input role mismatch')
 need(args.tools==code/'bin/bbcpu-tools'and args.abi==code/doc['abi']['path'],'formal producer actual tool roles mismatch')
 for name in('compiler','linker','sdk'):
  need(getattr(args,name)==Path(doc['toolchain'][name]).resolve(strict=True),'formal producer toolchain selection mismatch')
 need(args.include==[code/'bbcpu-headers'],'formal producer header root mismatch')
 roots={Path(p).resolve(strict=True)for p in doc['toolchain']['dependency_roots']}|{(code/n).parent for n in doc['runtime_dependencies']}
 need({Path(p).resolve(strict=True)for p in args.dependency_root}==roots,'formal producer dependency roots mismatch')
 frozen={**roles,**doc['dependency_headers'],**{'bbcpu-producer/'+name:want for name,want in doc['producer_files'].items()}}
 return data,(code,frozen)

def work_root(path,formal_data=None):
 root=path.resolve(strict=True)
 need(path.absolute()==root and root.stat().st_uid==os.getuid()and not root.stat().st_mode&0o022,'owned canonical isolated CPU work root required')
 if formal_data is None:
  need(any(root.is_relative_to(p)and root!=p for p in(Path('/private/tmp'),Path('/Users/Shared/BloodEchoesDevelopment'))),'this development producer requires isolated scratch')
 else:need(root==formal_data/'bbcpu-preparation/products','formal producer work root mismatch')
 marker=root/'.bbcpu-local-v1'
 if not marker.exists():
  need(not any(root.iterdir()),'new CPU work root must be empty; existing caches are not adopted')
  fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
  with os.fdopen(fd,'wb')as stream:stream.write(b'BloodEchoes.bbcpu.local.v1\n')
 need(regular_bytes(marker,128)==b'BloodEchoes.bbcpu.local.v1\n','CPU work marker mismatch')
 return root
def content_closure(rows,entry):
 return dict(executable=rows[str(entry.resolve())],dependencies=sorted(value for path,value in rows.items()if path!=str(entry.resolve())))
def compile_flags(resource,includes):
 return [*original.CFLAGS,'-DBBCPU_NATIVE_TSC=1','-isystem',str(resource),'-isystem',str(VENDOR/'tools/recomp/sdkless'),*[value for path in includes for value in('-I',str(path))]]
def rebind_identical_import_source(saved,current,source):
 # A -> B -> A can restore the exact original ELF at a new inode/ctime.
 # Rebind ONLY this declared import input after hashing its actual bytes;
 # compiler/header/generator/selected-image changes still fail normal checks.
 path=source['path'];old=saved.get('selected_inputs',[])
 if not old or {r['path']for r in old}!={r['path']for r in current}:return None
 now={r['path']:r for r in current}
 if any(r!=now[r['path']]and r['path']!=path for r in old):return None
 dependencies=[r for r in saved.get('pins',[])if r['path']!=path]
 if not unchanged(dependencies):return None
 before=snapshot(path)
 if now.get(path)!=before or digest(path)!=source['sha256']or snapshot(path)!=before:return None
 updated=dict(saved,selected_inputs=current,pins=[before if r['path']==path else r for r in saved['pins']])
 return updated if unchanged(updated['pins'])else None

def rebind_identical_effective_export(saved,current,effective,roles):
 """Reuse an existing ready record after a byte-identical fresh export."""
 selected=saved.get('selected_inputs',[])
 pins=saved.get('pins',[])
 if not selected or not pins:return None
 try:
  descriptor=Path(selected[0]['path']);old=descriptor.parent
  if descriptor.name!='effective-input.json' or old==effective or old.parent!=effective.parent or not re.fullmatch('[0-9a-f]{32}',old.name):return None
  pairs={str(old/role):str(effective/role)for role in roles}
  previous={row['path']:row for row in selected}
  now={row['path']:row for row in current}
  pinned={row['path']:row for row in pins}
  if len(previous)!=len(selected)or len(pinned)!=len(pins):return None
  if not pairs.keys()<=previous.keys() or not set(pairs.values())<=now.keys():return None
  if {pairs.get(name,name)for name in previous}!=now.keys():return None
  if any(row!=now[name]for name,row in previous.items()if name not in pairs):return None
  if any(previous[name]!=pinned.get(name)for name in pairs):return None
  if not unchanged(pins):return None
  for before,after in pairs.items():
   if snapshot(after)!=now[after]or digest(before)!=digest(after):return None
   if snapshot(before)!=previous[before]or snapshot(after)!=now[after]:return None
  updated=dict(saved,selected_inputs=current,pins=[now[pairs[row['path']]]if row['path']in pairs else row for row in pins])
  return updated if unchanged(updated['pins'])else None
 except(OSError,ValueError,KeyError,TypeError,IndexError):return None

# Do not adopt a compiled library across paths when implicit compiler inputs
# can enter through the environment rather than the observed dependency files.
IMPLICIT_TOOL_ENV = ('CPATH','C_INCLUDE_PATH','CPLUS_INCLUDE_PATH','OBJC_INCLUDE_PATH',
                     'OBJCPLUS_INCLUDE_PATH','LIBRARY_PATH','COMPILER_PATH','SDKROOT',
                     'DEVELOPER_DIR','TOOLCHAINS','MACOSX_DEPLOYMENT_TARGET',
                     'SOURCE_DATE_EPOCH','PYTHONPATH','PYTHONSTARTUP')
IMPLICIT_TOOL_PREFIXES = ('CCC_', 'CLANG_', 'GCC_', 'LD_', 'LD64_', 'RC_', 'SDK_')

class PortableReady:
 """A second lookup for a ready product with complete bundle-role evidence."""

 def __init__(self,producer,request):
  self.producer=producer
  self.code,self.frozen=producer.a.portable_scope
  self.request=dict(request,tools=self.location(request['tools']),
                    include=[self.location(path)for path in request['include']],
                    dependency_roots=sorted(key(self.location(path))for path in request['dependency_roots']))
  self.platform=dict(os=os.uname().release,python=sys.version,
                     python_home=self.location(producer.env.get('PYTHONHOME')or '/'))
  self.index=producer.root/('portable-ready-'+key(self.request)+'.json')

 def location(self,path):
  path=Path(path)
  return {'role':str(path.relative_to(self.code))} if path.is_relative_to(self.code) else str(path)

 def include_tree(self,roots):
  # Record nested names as well as the observed positive dependencies. A
  # newly introduced shadow header can change preprocessing without touching
  # any of the headers listed in the old compiler depfiles.
  inventory={}
  pending=list(roots)
  count=0
  while pending:
   directory=pending.pop()
   pin=snapshot(directory,True)
   names={}
   with os.scandir(directory)as children:
    for child in children:
     count+=1
     need(count<=16384,'CPU portable include namespace budget exceeded')
     need(not child.is_symlink(),'CPU portable include namespace contains a link')
     if child.is_dir(follow_symlinks=False):
      names[child.name]='directory';pending.append(Path(child.path))
     else:
      need(child.is_file(follow_symlinks=False),'CPU portable include namespace contains a special file')
      names[child.name]='file'
   need(snapshot(directory,True)==pin,'CPU portable include directory changed during observation')
   self.producer.remember(pin)
   inventory[key(self.location(directory))]=names
  return inventory

 def file_roles(self,pins):
  roles={}
  for row in pins:
   path=Path(row['path'])
   if not path.is_relative_to(self.code)or row['directory']:continue
   role=str(path.relative_to(self.code));want=self.frozen.get(role)
   # Packaged Python has its own runtime closure outside the CPU manifest.
   need(want is not None or path.is_relative_to(self.code/'python'),
        'CPU portable input has no admitted role')
   observed=digest(path)
   need((want is None or observed==want)and snapshot(path)==row,
        'CPU portable file changed during observation')
   roles[role]=observed
  return roles

 def tool_closures(self,closures):
  return {name:sorted((key(self.location(path)),value)for path,value in files.items())
          for name,files in closures.items()}

 def proof(self,inventory,closures,pins):
  return dict(schema=1,request=self.request,code=str(self.code),platform=self.platform,
              includes=key(inventory),tools=key(self.tool_closures(closures)),files=self.file_roles(pins))

 def load(self,current,request,effective,export_roles,source):
  if not self.index.is_file():return None
  producer=self.producer;original_pins=dict(producer.pins)
  try:
   saved=read_json(self.index);proof=saved['portable'];old=Path(proof['code'])
   if (saved.get('schema')!=1 or proof['schema']!=1 or proof['request']!=self.request
       or proof['platform']!=self.platform):
    return None
   need(old.is_absolute() and old.parts[-3:]==('Contents','Resources','bbport'),'invalid former CPU bundle root')
   old_files=proof['files']
   need(set(old_files)=={str(Path(row['path']).relative_to(old))for row in saved['pins']
       if not row['directory'] and Path(row['path']).is_relative_to(old)},'incomplete CPU portable role proof')
   roots=tuple(Path(path)for path in request['dependency_roots'])
   inventory=self.include_tree(producer.package_includes())
   need(key(inventory)==proof['includes'],'CPU portable header search namespace changed')
   tools=producer.resolve_build_tools(roots)
   need(key(self.tool_closures(tools))==proof['tools'],'CPU portable tool resolution changed')
   python_files=producer.pin_python()
   need({str(Path(path).relative_to(self.code))for path in python_files if Path(path).is_relative_to(self.code)}
        =={name for name in old_files if Path(name).is_relative_to('python')},
        'CPU portable Python runtime inputs changed')
   rebound_files={}
   def rebind(row):
    if row['path'] in rebound_files:return rebound_files[row['path']]
    previous=Path(row['path'])
    if not previous.is_relative_to(old):return row
    role=str(previous.relative_to(old));path=self.code/role
    fresh=snapshot(path,row['directory'])
    if row['directory']:
     need(fresh==producer.pins.get(str(path)),'CPU portable header directory is unproved')
    else:
     want=old_files[role]
     need(self.frozen.get(role)==want or path.is_relative_to(self.code/'python'),
          'CPU portable package role is no longer admitted')
     need(digest(path)==want and snapshot(path)==fresh,'CPU portable package role bytes changed')
    rebound_files[row['path']]=fresh
    return fresh
   rebound=dict(saved,request=request,selected_inputs=[rebind(row)for row in saved['selected_inputs']],
                pins=[rebind(row)for row in saved['pins']])
   if rebound['selected_inputs']!=current or not unchanged(rebound['pins']):
    rebound=(rebind_identical_effective_export(rebound,current,effective,export_roles)
             or (rebind_identical_import_source(rebound,current,source)if source else None))
   need(rebound is not None and rebound['selected_inputs']==current and unchanged(rebound['pins'])
        and unchanged(list(producer.pins.values())),'CPU portable pinned dependency changed')
   rebound['portable']=dict(proof,code=str(self.code))
   return rebound
  except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError):
   return None
  finally:
   producer.pins=original_pins

class Producer:
 def __init__(self,args):
  self.a=args;self.count=dict(generator_processes=0,preprocessor_processes=0,object_compiles=0,object_reuses=0,link_processes=0)
  self.env=safe_env();self.pins={};self.root=args.work;self.mutex=threading.Lock()
  self.logs=child_directory(self.root,'logs',create=True)
  self.session=uuid.uuid4().hex;self.log_sequence=0
 def remember(self,row):
  with self.mutex:
   need(self.pins.setdefault(row['path'],row)==row,'CPU input changed during preparation: '+row['path'])
  return row
 def pin(self,path,directory=False):
  return self.remember(snapshot(path,directory))
 def increment(self,name):
  with self.mutex:self.count[name]+=1
 def run(self,argv,name,*,env=None,timeout=900):
  with self.mutex:self.log_sequence+=1;sequence=self.log_sequence
  result=subprocess.run(list(map(str,argv)),env=env or self.env,capture_output=True,text=True,timeout=timeout)
  (self.logs/f'{self.session}-{sequence:04}-{name}.log').write_text(result.stdout+result.stderr)
  need(result.returncode==0,f'{name} failed ({result.returncode}): '+result.stderr[-1600:]);return result.stdout
 def closure(self,binary,roots):
  # Reuse the package resolver's exact load-command/runpath rules read-only;
  # never copy/relocate a tool, guess a missing dylib, or search PATH.
  resolver=Relocator(self.root,search_dirs=roots);rows={};seen=set()
  def visit(path,executable,inherited):
   path=Path(path).resolve(strict=True)
   if path in seen:return
   need(len(seen)<128,'CPU tool dependency budget exceeded');seen.add(path)
   before=self.pin(path);rows[str(path)]=tool_fingerprint(path)['sha256']
   # System absolute dependencies remain the supported macOS ABI, as in the
   # existing package resolver. Do not mistake /usr/lib/swift's shared-cache
   # runpath for an external, copied compiler dependency.
   metadata=[row for row in commands(path)if not(row[0]=='LC_RPATH'and _system(row[1]))]
   try:runpaths=resolver._runpaths(path,executable,inherited,metadata)
   except ValueError as error:raise ValueError(f'{path}: {error}; declared rpaths={metadata}')from error
   for ref in loads(path):
    if not _system(ref):
     try:dep=resolver._resolve(ref,path,executable,runpaths)
     except ValueError as error:raise ValueError(f'{path}: {ref}: {error}')from error
     visit(dep,executable,runpaths)
   need(snapshot(path)==before,'CPU tool changed during dependency registration')
  visit(binary,binary,());return rows
 def package_includes(self):
  return (VENDOR/'tools/recomp/sdkless',VENDOR/'src',*self.a.include)
 def resolve_build_tools(self,roots):
  a=self.a
  return {name:self.closure(path,roots)for name,path in
          (('scan',a.tools/'bbcpu-scan'),('generator',a.tools/'bbrecomp'),('compiler',a.compiler),('linker',a.linker))}
 def pin_python(self):
  # These modules are already loaded by the producer and its catalogue
  # parser. Pin their actual origins along with the interpreter runtime.
  python=Path(sys.executable).resolve(strict=True)
  scope=self.a.portable_scope[0]
  paths={python}
  if python.is_relative_to(scope/'python'):
   paths.add(scope/'python/lib/Python')
  for module in tuple(sys.modules.values()):
   path=getattr(module,'__file__',None)
   if path and Path(path).is_relative_to(scope/'python'):
    paths.add(Path(path).resolve(strict=True))
  for path in sorted(paths):self.pin(path)
  return paths
 def object(self,source,flags,salt,objects,scratch):
  # Compile the very preprocessed bytes used for the key, not a second read of
  # possibly changed headers. Comments/names and include-directory locations
  # cannot masquerade as machine-code dependencies.
  tag=source.stem;preprocessed=scratch/(tag+'.i');deps=scratch/(tag+'.d')
  self.run([self.a.compiler,*flags,'-E','-P','-MD','-MF',deps,'-MT','bbcpu',source,'-o',preprocessed],'preprocess-'+tag)
  self.increment('preprocessor_processes')
  deptext=deps.read_text().replace('\\\n','');need(deptext.startswith('bbcpu:'),'unexpected CPU dependency output')
  for name in shlex.split(deptext[len('bbcpu:'):]):
   path=Path(name).resolve(strict=True);self.pin(path)
   if not path.is_relative_to(self.root):
    self.pin(path.parent,True)
  fingerprint=key(dict(schema=1,compiler=salt,options=original.CFLAGS,clock='native-tsc-abi5',preprocessed_sha256=digest(preprocessed)))
  index=objects/(fingerprint+'.json')
  if index.exists():
   try:old=read_json(index)
   except(Exception):old={}
   file=objects/old.get('file','')
   if file.parent==objects and file.is_file()and old.get('key')==fingerprint:
    before=snapshot(file)
    if digest(file)==old.get('sha256')and snapshot(file)==before:
     self.increment('object_reuses');return file,fingerprint
   shutil.copyfile(index,objects/(fingerprint+'-old-index-'+uuid.uuid4().hex+'.json'))
  output=objects/(fingerprint+'-'+uuid.uuid4().hex+'.o')
  self.run([self.a.compiler,*flags,'-x','c','-c',preprocessed,'-o',output],'compile-'+tag)
  self.increment('object_compiles')
  write_json(index,dict(schema=1,key=fingerprint,file=output.name,sha256=digest(output)))
  return output,fingerprint
 def prepare(self):
  started=time.monotonic();a=self.a
  effective=a.effective.resolve(strict=True);need(a.effective.absolute()==effective,'effective input is linked')
  descriptor=effective/'effective-input.json';doc=read_json(descriptor)
  need(doc.get('schema')==1 and len(doc.get('effective_identity',''))==64,'effective input descriptor required')
  abi=read_json(a.abi);need(abi.get('abi')==5 and abi.get('architecture')=='arm64'and abi.get('native_tsc')is True,'actual native-clock CPU ABI required')
  basic=[descriptor,effective/'effective.elf',effective/'pointers.txt',a.abi,a.tools/'bbcpu-scan',a.tools/'bbrecomp',a.compiler,a.linker,(a.sdk/'usr/lib/libSystem.tbd').resolve(strict=True),Path(__file__).resolve(),Path(__file__).with_name('bbcpu_resume_catalog.py'),VENDOR/'annotations/functions.tsv',Path(original.__file__).resolve()]
  for path in basic:self.pin(path)
  import_input=doc.get('import_input');resume_entries=doc.get('resume_entries',[])
  need(doc.get('phase')!='runtime-hooks-installed-v1'or isinstance(import_input,dict),'runtime export import input absent')
  if import_input:
   need(set(import_input)=={'path','sha256'},'invalid real import input')
   self.pin(import_input['path'])
   for name in('imports.py','ps4elf.py','import_names.inc'):self.pin(VENDOR/'tools/recomp'/name)
  analysis=effective/'analysis/effective.elf'if doc.get('analysis_elf_sha256')else effective/'effective.elf'
  if analysis!=effective/'effective.elf':self.pin(analysis)
  selected_inputs=list(self.pins.values())
  request=dict(schema=1,effective_identity=doc['effective_identity'],resume_entries=resume_entries,import_input=import_input,cpu_contract=abi['header_contract_sha256'],compiler=str(a.compiler),linker=str(a.linker),sdk=str(a.sdk),tools=str(a.tools),include=[str(p.resolve(strict=True))for p in a.include],dependency_roots=sorted(str(p.resolve(strict=True))for p in a.dependency_root),options=original.CFLAGS,allowed_undefined=original.ALLOWED_UNDEFINED,clock='native-tsc-abi5')
  index=self.root/('ready-'+key(request)+'.json')
  export_roles=('effective-input.json','effective.elf','pointers.txt',*(('analysis/effective.elf',)if analysis!=effective/'effective.elf'else()))
  portable=None;portable_inputs=None
  if getattr(a,'portable_scope',None)and not any(value and
     (name in IMPLICIT_TOOL_ENV or name.startswith(IMPLICIT_TOOL_PREFIXES))for name,value in self.env.items()):
   portable=PortableReady(self,request)
  # A final library does not depend on retaining its intermediate .o/C files.
  # The entry records real input/closure pins and the final immutable products.
  reusable_compiled=None;saved={};inputs_match=False
  if index.exists():
   try:saved=read_json(index)
   except (OSError,ValueError):saved={}
   if not isinstance(saved,dict):saved={}
   same_request=saved.get('schema')==1 and saved.get('request')==request
   inputs_match=same_request and saved.get('selected_inputs')==selected_inputs and unchanged(saved.get('pins',[]))
   if not inputs_match and same_request:
    rebound=rebind_identical_effective_export(saved,selected_inputs,effective,export_roles)
    if rebound is None and import_input:
     rebound=rebind_identical_import_source(saved,selected_inputs,import_input)
    if rebound is not None:
     shutil.copyfile(index,index.with_name(index.stem+'-previous-'+self.session+'.json'));write_json(index,rebound);saved=rebound;inputs_match=True
  adopted=False
  if not inputs_match and portable is not None:
   rebound=portable.load(selected_inputs,request,effective,export_roles,import_input)
   if rebound is not None:
    saved=rebound;inputs_match=adopted=True
  if inputs_match:
   artifact=Path(saved.get('result',{}).get('artifact','/'))
   product_names={Path(p['path']).name for p in saved.get('products',[])}
   products_match=artifact.is_relative_to(self.root/'generations')and product_names=={'effective.elf','librecomp.dylib','bbcpu.aot-receipt'}and len(saved.get('products',[]))==3 and all(Path(p['path']).parent==artifact for p in saved['products'])
   if products_match and unchanged(saved.get('products',[])):
    if adopted:
     need(unchanged(saved['pins'])and unchanged(saved['products']),'CPU inputs changed before portable ready publication')
     if index.exists():shutil.copyfile(index,index.with_name(index.stem+'-previous-'+self.session+'.json'))
     write_json(index,saved)
    emit('done',**saved['result'],reused_ready=True,seconds=time.monotonic()-started,counters=self.count,
         **({'portable_ready_reused':True}if adopted else {}));return saved['result']
   # A broken final library/receipt needs a relink, not another whole-game
   # scan/preprocess pass, when its actual immutable objects still verify.
   candidate=saved.get('compiled',[])
   if candidate and saved.get('linker'):
    valid=True
    for row in candidate:
     file=Path(row['file'])
     try:valid=valid and file.parent==self.root/'objects'and snapshot(file)['stat'][2]==os.getuid()and digest(file)==row['sha256']
     except(OSError,ValueError):valid=False
    if valid:reusable_compiled=[(Path(row['file']),row['fingerprint'])for row in candidate]
  if reusable_compiled is None:
   need(digest(effective/'effective.elf')==doc['effective_elf_sha256'],'effective ELF digest mismatch')
   for name,expected in abi['headers'].items():
    path=VENDOR/name;self.pin(path);need(digest(path)==expected,'CPU build/header contract changed; rebuild selected tools')
   need(bool(abi.get('dependency_headers')),'selected CPU decoder ABI header contract absent')
   for name,expected in abi['dependency_headers'].items():
    rel=Path(name);need(not rel.is_absolute()and '..'not in rel.parts,'invalid CPU dependency header role')
    found=next((root/rel for root in a.include if(root/rel).is_file()),None)
    need(found is not None,'selected CPU dependency header missing: '+name)
    path=found.resolve(strict=True);self.pin(path);need(digest(path)==expected,'CPU dependency ABI header differs from compiled host: '+name)
   need(self.run([a.tools/'bbrecomp','--api'],'api',timeout=10).strip()=='5','selected generator ABI differs from CPU')
   need(self.run([a.tools/'bbrecomp','--abi-identity'],'compiled-cpu-contract',timeout=10).strip()==abi['header_contract_sha256'],'selected generator compiled CPU contract differs from descriptor')
   roots=tuple(p.resolve(strict=True)for p in a.dependency_root)
   closures=self.resolve_build_tools(roots)
   tools={name:content_closure(closures[role],a.tools/name)for name,role in
          (('bbcpu-scan','scan'),('bbrecomp','generator'))}
   compiler=content_closure(closures['compiler'],a.compiler)
   linker=content_closure(closures['linker'],a.linker)
   resource=Path(self.run([a.compiler,'-print-resource-dir'],'resource',timeout=15).strip()).resolve(strict=True)/'include'
   need(resource.is_dir(),'selected compiler resource headers absent')
   sdkless, *include = self.package_includes()
   flags=compile_flags(resource,include)
   compiler_key=key(compiler)
   for directory in [resource,sdkless,*include]:
    self.pin(directory.resolve(strict=True),True)
   if portable is not None:
    try:
     inventory=portable.include_tree(self.package_includes())
     portable.include_tree([resource])
     self.pin(a.sdk/'usr/lib',True)
     self.pin_python()
     portable_inputs=(inventory,closures)
    except (OSError,ValueError):
     portable=None
   generation_key=key(dict(effective=doc['effective_identity'],tools=tools,annotations=digest(VENDOR/'annotations/functions.tsv'),generator_options='upstream-defaults-native-tsc-v1'))
   attempts=child_directory(self.root,'generations',create=True);objects=child_directory(self.root,'objects',create=True)
   stage=attempts/(generation_key+'-'+self.session);stage.mkdir(mode=0o700);scan=stage/'scan';scan.mkdir();gen=stage/'gen';gen.mkdir();scratch=stage/'preprocessed';scratch.mkdir()
   emit('step',step='scan',effective_identity=doc['effective_identity'])
   if analysis!=effective/'effective.elf':need(digest(analysis)==doc['analysis_elf_sha256'],'actual pre-hook analysis ELF changed')
   # Analyze the real before-hook image, retaining calls hidden by entry
   # detours (including upstream setjmp exclusions). Compile/hash ONLY the
   # final post-hook image below; the analysis snapshot is never executed.
   self.run([a.tools/'bbcpu-scan',analysis,scan,effective/'pointers.txt'],'scan');self.count['generator_processes']+=1
   if import_input:
    need(digest(import_input['path'])==import_input['sha256'],'original import input changed after export')
    self.run([__import__('sys').executable,VENDOR/'tools/recomp/imports.py',import_input['path'],scan],'imports')
   functions,offsets,fragment_count=compilation_catalog(scan,resume_entries,doc.get('excluded_code_slots',[]))
   emit('resume-catalog',installed_sites=len(resume_entries),static_fragments=fragment_count)
   need(offsets,'no statically admissible functions found');listing=scan/'all.txt';listing.write_text('\n'.join(offsets)+'\n')
   env={**self.env,'BB_JIT':'0','BB_RECOMP_ANNOTATIONS':str(VENDOR/'annotations/functions.tsv')}
   if fragment_count:
    frames=scan/'continuation-frames.tsv';self.run([a.tools/'bbcpu-scan','--prefix-frames',analysis,scan/'continuation-prefixes.tsv',frames],'continuation-stack-frames')
    env['BB_RECOMP_CONTINUATIONS']=str(frames)
   generated=self.run([a.tools/'bbrecomp',effective/'effective.elf',functions,gen/'recomp.c','@'+str(listing)],'generate',env=env);self.count['generator_processes']+=1
   actual=re.findall(r'^([0-9]+) functions, [0-9]+ instructions:',generated,re.M)
   need(len(actual)==1 and 0<int(actual[0])<=len(offsets),'actual generator function inventory absent or inconsistent')
   sources=sorted(gen.glob('recomp*.c'));need(sources and len(sources)<=8192,'invalid generated source count')
   # Limit concurrent compilers; no game/GPU runs alongside this producer.
   memory=CompileMemory()
   try:
    compiled=compile_schedule(sources,lambda source:self.object(source,flags,compiler_key,objects,scratch),
      maximum=maximum_jobs(a.jobs),observe=memory,
      progress=lambda **row:emit('compile-progress',**row))
   finally:memory.close()
   function_count=int(actual[0]);source_count=len(sources)
  else:
   compiled=reusable_compiled;linker=saved['linker'];self.count['object_reuses']=len(compiled)
   self.pins.update({p['path']:p for p in saved['pins']})
   attempts=child_directory(self.root,'generations',create=True);stage=attempts/('repair-'+self.session);stage.mkdir(mode=0o700)
   function_count=saved['result']['functions'];source_count=saved['result']['generated_units']
   emit('step',step='relink-verified-objects',objects=len(compiled))
  artifact_key=key(dict(cpu_contract=abi['header_contract_sha256'],effective=doc['effective_identity'],objects=[fp for _,fp in compiled],linker=linker,link_options='apple-arm64-macos15-nostdlib-v1'))
  artifact=stage/'artifact';artifact.mkdir(mode=0o700)
  shutil.copyfile(effective/'effective.elf',artifact/'effective.elf');library=artifact/'librecomp.dylib'
  allowed=['-Wl,-U,'+symbol for symbol in original.ALLOWED_UNDEFINED]
  # Use the selected clang's Darwin linker. The produced library has no FEX,
  # renderer, Zydis or SDK runtime dependency; allowed undefineds are libSystem.
  dependency_file=stage/'link.dependencies'
  self.run([a.compiler,'--target=arm64-apple-macos15','-dynamiclib','-fuse-ld='+str(a.linker),'-isysroot',a.sdk,'-nostdlib','-Wl,-undefined,error','-Wl,-dependency_info,'+str(dependency_file),*allowed,'-install_name','@rpath/librecomp.dylib',*[obj for obj,_ in compiled],'-lSystem','-o',library],'link');self.count['link_processes']+=1
  # Apple's ld records the actual stubs it consumed. Register them rather than
  # pretending that a compiler version string identifies the entire link.
  raw=dependency_file.read_bytes();at=0;link_inputs={}
  while at<len(raw):
   opcode=raw[at];at+=1;end=raw.find(b'\0',at);need(end>=at,'invalid linker dependency record')
   value=raw[at:end].decode();at=end+1
   if opcode==0x10:
    path=Path(value).resolve(strict=True)
    if not path.is_relative_to(self.root):
     self.pin(path)
     if portable is not None and path.is_relative_to(a.sdk):self.pin(path.parent,True)
     link_inputs[str(path.relative_to(a.sdk))if path.is_relative_to(a.sdk)else path.name]=digest(path)
  artifact_key=key(dict(product=artifact_key,link_inputs=link_inputs))
  self.run(['/usr/bin/codesign','--force','--sign','-',library],'sign')
  library_sha=digest(library)
  (artifact/'bbcpu.aot-receipt').write_bytes(struct.pack('<8sQQ32s32s32s32s',b'BBAOT005',5,0x0100000c,bytes.fromhex(abi['header_contract_sha256']),bytes.fromhex(doc['effective_identity']),bytes.fromhex(doc['effective_elf_sha256']),bytes.fromhex(library_sha)))
  # Intermediate generated C paths are output provenance, not future warm-start
  # inputs. Actual shared headers/tool closures remain registered.
  pins=[row for path,row in self.pins.items()if not Path(path).is_relative_to(stage)]
  need(unchanged(pins),'CPU preparation inputs changed before publication')
  result=dict(artifact=str(artifact),artifact_key=artifact_key,functions=function_count,generated_units=source_count,library_bytes=library.stat().st_size,library_sha256=library_sha,effective_identity=doc['effective_identity'],header_contract_sha256=abi['header_contract_sha256'])
  products=[snapshot(artifact/name)for name in('effective.elf','librecomp.dylib','bbcpu.aot-receipt')]
  if index.exists():shutil.copyfile(index,index.with_name(index.stem+'-previous-'+self.session+'.json'))
  record=dict(schema=1,request=request,selected_inputs=selected_inputs,pins=pins,products=products,result=result,
              linker=linker,compiled=[dict(file=str(file),fingerprint=fp,sha256=digest(file))for file,fp in compiled])
  if portable is not None:
   if portable_inputs is not None:
    try:record['portable']=portable.proof(*portable_inputs,pins)
    except (OSError,ValueError):pass
   elif 'portable' in saved and saved['portable']['platform']==portable.platform:
    record['portable']=saved['portable']
  # Fence the complete inputs again after the portable role reads. No ready
  # index may publish against inputs that moved while the proof was made.
  need(unchanged(pins)and unchanged(products),'CPU preparation changed during ready publication')
  write_json(index,record)
  registered=False
  if 'portable' in record:
   try:write_json(portable.index,record);registered=True
   except OSError:pass  # The exact-path ready product has already published.
  emit('done',**result,reused_ready=False,seconds=time.monotonic()-started,counters=self.count,
       **({'portable_ready_registered':True}if registered else {}));return result

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for name in('effective','work','tools','abi','compiler','linker','sdk'):p.add_argument('--'+name,type=Path,required=True)
 p.add_argument('--dependency-root',type=Path,action='append',required=True);p.add_argument('--include',type=Path,action='append',default=[])
 p.add_argument('--formal-code-root',type=Path);p.add_argument('--formal-data-root',type=Path)
 p.add_argument('--jobs',default='auto');a=p.parse_args();maximum_jobs(a.jobs)
 a.compiler=a.compiler.resolve(strict=True);a.linker=a.linker.resolve(strict=True);a.sdk=a.sdk.resolve(strict=True);a.tools=a.tools.resolve(strict=True);a.abi=a.abi.resolve(strict=True)
 formal=formal_producer_scope(a);a.portable_scope=formal[1]if formal else None
 a.work=work_root(a.work,formal[0]if formal else None)
 lock=os.open(a.work/'.bbcpu-writer.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
 try:
  fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);Producer(a).prepare()
 finally:os.close(lock)
if __name__=='__main__':
 try:main()
 except(Exception)as error:emit('error',message=str(error));raise SystemExit(1)
