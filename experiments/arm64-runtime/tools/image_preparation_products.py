"""Reuse original Mod views and image/link preparation before runtime loading.

No patch/save/config processing is replaced. Actual source bytes and parser
rules identify images; original Mod precedence remains authoritative. Source
view reuse never admits native code or changes downstream compilation rules.
"""
from pathlib import Path
import base64,contextlib,hashlib,importlib.util,io,json,os,shutil,stat,sys,tempfile,time
from incremental_file_hashes import Hashes,digest,stat_stamp,replaceable
from launcher_runtime_profile import owned_dir,code_bytes,bundle,WORK
from launcher_source_view import clone
from launcher_game_catalog import file_sha,write_json
from game_pso_owned_audit import checked_bytes
import startup_change_journal as journal

INPUTS=('eboot.bin','sce_module/libc.prx','sce_module/libSceFios2.prx','sce_sys/param.sfo')
OUTPUTS=('boot.bin','boot-libc.bin','boot-linked.bin','eboot.elf','entry.bin','analysis.json','libc-link.json','link.json')
RULES=('scripts/prepare.py','scripts/game_check.py','scripts/link_libc.py','scripts/link_modules.py')

class OriginalFailure(Exception):
 def __init__(self,code,message):super().__init__(message);self.code=code

def original_algorithms(game,target,prepare,link_libc,link_modules):
 # Keep the original fatal statuses. Neither failure can become supervisor
 # menu restart (75), quickload (76), or an invented continuation protocol.
 try:prepare.prepare(game,target);link_libc.link(game,target);link_modules.link(game,target)
 except prepare.GameCheckError as error:raise OriginalFailure(2,'Unsupported game files: '+str(error))from error
 except Exception as error:raise OriginalFailure(1,'Image/link preparation failed: '+str(error))from error

def need(value,why):
 if not value:raise ValueError(why)

def read(path,limit=65536):
 s=Path(path).lstat();need(s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'private image scheduling receipt')
 doc=json.loads(checked_bytes(path,limit=limit)[0]);need(set(doc)=={'body','sha256'}and digest(doc['body'])==doc['sha256'],'image scheduling receipt checksum');return doc['body']

def write(path,body):write_json(path,dict(body=body,sha256=digest(body)))

def advance_clean_history(path,body,current,limit):
 # A clean query already validated ALL rows against the original overlap.
 # Keep the exact overlap, never repin from a fresh query or on uncertainty.
 try:
  old=body['journal']
  if current.get('unchanged')is not True or current.get('cursor')!=old.get('cursor'):return False
  token=journal.checkpoint(current)
  if (not token or token['pins']!=old['pins'] or token['code_roots']
      or token['cursor']-old['cursor']<4096):return False
  updated=dict(body,journal=token)
  if len(json.dumps(updated,sort_keys=True,separators=(',',':')).encode())+128>limit:return False
  if read(path,limit)!=body:return False
  write(path,updated)
  return True
 except(OSError,ValueError,TypeError,KeyError):return False

def fixed_hashes(path,binding,check):
 # INPUTS and OUTPUTS are small, complete literal file sets. Fresh full stamps
 # (device/inode/owner/mode/links/size/mtime/ctime) on every get and final verify
 # are cheaper than replaying whole directory histories. Changed stamps retain
 # the original byte hash and damaged-output recovery. Never carry an unused
 # old journal into a newly published file-stamp receipt.
 hashes=Hashes(path,binding,hasher=file_sha,check=check)
 hashes.journal_token=None
 return hashes

def prepare_images(*,stage,game,out,work,environment,build=None,check=lambda:None):
 start=time.monotonic();stage=Path(stage).resolve(strict=True);game=Path(game).absolute();out=owned_dir(out);work=owned_dir(work)
 root=owned_dir(work/'image-products',create=True);registrations=owned_dir(root/'registrations',create=True)
 rules={name:code_bytes(stage/name,limit=4*1024*1024,content=False)[1]['sha256']for name in RULES}
 # Scheduling/logging code is package-validated, but it does not change the
 # bytes emitted by these original image/link algorithms or their ABI.
 # The original merger forbids eboot/sce_module/sce_sys overrides. Resolve the
 # actual selected paths nevertheless; never assume the frontend enforced it.
 sources={name:(game/name).resolve(strict=True)for name in INPUTS}
 binding=dict(schema=1,role='original-image-inputs',sources={k:str(v)for k,v in sources.items()},rules=rules)
 hashes=fixed_hashes(registrations/('source-'+digest(binding)+'.json'),binding,check)
 inputs={name:dict(zip(('sha256','bytes'),hashes.get(path)))for name,path in sources.items()}
 semantic=dict(schema=1,abi='original-BBPROBE2-4-5',rules=rules,inputs=inputs,skip_game_check=environment.get('BB_SKIP_GAME_CHECK')=='1')
 identity=digest(semantic);record_path=registrations/(identity+'.json');generation=None;product_rows=None;output_hashes=None
 try:
  saved=read(record_path);need(saved['semantic']==semantic,'exact image compilation identity')
  generation=owned_dir(root/saved['generation']);need(generation.parent==root,'image product generation escaped')
  need(stat.S_IMODE(generation.stat().st_mode)==0o500,'sealed image product generation')
  products=saved['products'];need(set(products)==set(OUTPUTS),'complete original image outputs')
  output_hashes=fixed_hashes(registrations/('products-'+generation.name+'.json'),dict(role='sealed-original-images',identity=identity),check)
  for name in OUTPUTS:need(output_hashes.get(generation/name)==(products[name]['sha256'],products[name]['bytes']),'original image product damaged')
  output_hashes.verify()
  if output_hashes.previous!=output_hashes.seen:output_hashes.publish()
  product_rows=products
 except(OSError,ValueError,KeyError,TypeError):generation=None
 if generation is None:
  if build is None:
   # Original functions, original game checks, imports and relocation logic.
   sys.path.insert(0,str(stage/'scripts'))
   import prepare,link_libc,link_modules
   for module in(prepare,link_libc,link_modules):need(Path(module.__file__).resolve()==stage/'scripts'/Path(module.__file__).name,'image parser imported outside selected stage')
   def build(game,target):original_algorithms(game,target,prepare,link_libc,link_modules)
  with tempfile.TemporaryDirectory(prefix='image-build-',dir=root)as temporary:
   scratch=Path(temporary);check();build(game,scratch);hashes.verify()
   generation=root/(identity+'-'+str(time.time_ns()));generation.mkdir(mode=0o700)
   product_rows={}
   for name in OUTPUTS:
    source=scratch/name;sha,size=file_sha(source,check);need(0<size<=512*1024*1024,'bounded original output');clone(source,generation/name);(generation/name).chmod(0o400)
    need(file_sha(generation/name,check)==(sha,size),'exact cloned image output');product_rows[name]=dict(sha256=sha,bytes=size)
   generation.chmod(0o500)
   output_hashes=fixed_hashes(registrations/('products-'+generation.name+'.json'),dict(role='sealed-original-images',identity=identity),check)
   for name in OUTPUTS:need(output_hashes.get(generation/name)==(product_rows[name]['sha256'],product_rows[name]['bytes']),'sealed original output')
   output_hashes.publish();write(record_path,dict(semantic=semantic,generation=generation.name,products=product_rows))
  built=True
 else:built=False
 # The original shader integrity check depends on selected shader files, not
 # image compilation. A shader Mod change validates this range without relink.
 shader=(game/'dvdroot_ps4/shader').resolve(strict=False);watch=shader if shader.is_dir()else shader.parent
 watch=watch.resolve(strict=True);compatibility=dict(schema=1,identity=identity,shader=str(shader),skip=semantic['skip_game_check'])
 validation_path=registrations/('game-check-'+digest(compatibility)+'.json');valid=False
 try:
  value=read(validation_path)
  if value['binding']==compatibility and isinstance(value['journal'],dict):
   current=journal.query([watch],value['journal'])
   valid=current is not None and current.get('unchanged')is True
   if valid:advance_clean_history(validation_path,value,current,65536)
 except(OSError,ValueError,KeyError,TypeError):pass
 if not valid:
  token=journal.query([watch]);check()
  if not semantic['skip_game_check']:
   sys.path.insert(0,str(stage/'scripts'));import game_check
   need(Path(game_check.__file__).resolve()==stage/'scripts/game_check.py','original game validator path')
   problem=game_check.problem(game)
   if problem is not None:raise OriginalFailure(2,'Unsupported game files: '+game_check.explain(*problem))
  if token is not None and journal.unchanged(token,[watch]):write(validation_path,dict(binding=compatibility,journal=token))
 # Retain the actual published inode stamps; unchanged out files need no copy.
 destination_path=registrations/'current-output.json';previous={}
 try:
  previous=read(destination_path)
  if previous['identity']!=identity or previous['out']!=str(out):previous={}
 except(OSError,ValueError,KeyError,TypeError):pass
 destination={};restored=0
 for name in OUTPUTS:
  check();target=out/name
  if previous and target.exists()and stat_stamp(target.lstat())==previous.get('files',{}).get(name):destination[name]=previous['files'][name];continue
  need(replaceable(target),'unsafe generated image destination')
  temporary=out/('.image-'+str(time.time_ns())+'-'+name)
  clone(generation/name,temporary);temporary.chmod(0o600);os.replace(temporary,target);destination[name]=stat_stamp(target.lstat());restored+=1
 need({name:(game/name).resolve(strict=True)for name in INPUTS}==sources,'selected image input mapping changed')
 # publish() verifies the source again immediately before its receipt write.
 # Keep that final check after the output check; an earlier duplicate source
 # query adds no coverage to this already closed interval.
 output_hashes.verify();hashes.publish()
 write(destination_path,dict(identity=identity,out=str(out),files=destination))
 report=dict(status='built'if built else'reused',identity=identity,seconds=time.monotonic()-start,original_algorithms_invoked=built,restored_outputs=restored,source_hashes=hashes.report(),product_hashes=output_hashes.report(),file_validation='fixed-file-stamps',shader_validation_reused=valid)
 print('Image/link preparation: '+json.dumps(report,sort_keys=True),flush=True);return report

def managed_encoding(value):
 # ManagedInputConfirmation.swift uses JSONEncoder.sortedKeys, with escaped
 # slashes. This transport contains strings, integers and booleans only; the
 # journal JSON is an opaque base64 Data field, not re-encoded for its digest.
 return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).replace('/',r'\/').encode()

def managed_translation(*,stage,data,folder,language,inspect,query=journal.query):
 """Reuse the GUI's ORIGINAL asset inspection, never a compiler authority."""
 start=time.monotonic();stage=Path(stage);data=owned_dir(data)
 parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])['effective_sources']
 helper='scripts/chinese_translation.py'
 code_bytes(stage/helper,limit=4*1024*1024,expected=parity[helper],content=False)
 binding=dict(helper=parity[helper],protocol='managed-assets-v1',folder=str(folder),language=language)
 roots=[str(Path(folder).resolve())];directory=data/'input-confirmations'
 path=directory/('translation-'+hashlib.sha256(managed_encoding(binding)).hexdigest()+'.json')
 def safe_directory():
  try:
   s=directory.lstat()
   return directory==directory.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid()and not s.st_mode&0o077
  except OSError:return False
 def safe_receipt():
  try:
   s=path.lstat()
   return stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600 and 0<s.st_size<=2*1024*1024
  except OSError:return False
 def history(previous):
  token=query(roots,previous)
  return token if isinstance(token,dict)and type(token.get('schema'))is int and token['schema']in(1,2)and token.get('complete')is True and token.get('code_roots',False)is False else None
 reused=False;value=None;inspection_seconds=0
 if safe_directory()and safe_receipt():
  try:
   document=json.loads(checked_bytes(path,limit=2*1024*1024)[0]);body=document['body']
   need(set(document)=={'body','sha256'}and set(body)=={'schema','binding','roots','journal','value'},'managed confirmation schema')
   need(type(body['schema'])is int and body['schema']==1 and body['binding']==binding and body['roots']==roots,'managed confirmation binding')
   need(hashlib.sha256(managed_encoding(body)).hexdigest()==document['sha256'],'managed confirmation checksum')
   status=body['value'];need(set(status)=={'folder','valid'}and status['folder']==roots[0]and status['valid']is True,'confirmed translation status')
   token=history(json.loads(base64.b64decode(body['journal'],validate=True)))
   if token is not None and token.get('unchanged')is True:value=status;reused=True
  except(OSError,ValueError,KeyError,TypeError):pass
 if not reused:
  anchor=history(None);inspection_start=time.monotonic();value=inspect(folder,language)
  inspection_seconds=time.monotonic()-inspection_start
  current=history(anchor)if anchor is not None else None
  if current is not None and current.get('unchanged')is True:
   body=dict(schema=1,binding=binding,roots=roots,journal=base64.b64encode(json.dumps(current,separators=(',',':')).encode()).decode(),value=value)
   try:
    directory.mkdir(mode=0o700,exist_ok=True)
    if safe_directory()and(not os.path.lexists(path)or safe_receipt()):
     raw=managed_encoding(dict(body=body,sha256=hashlib.sha256(managed_encoding(body)).hexdigest()))
     temporary=None
     try:
      with tempfile.NamedTemporaryFile(prefix='.translation-',dir=directory,delete=False)as stream:
       temporary=Path(stream.name);stream.write(raw)
      os.replace(temporary,path)
     finally:
      if temporary is not None:temporary.unlink(missing_ok=True)
   except OSError:pass # A persistence failure cannot turn valid assets invalid.
 report=dict(seconds=time.monotonic()-start,reused=reused,full_inspections=int(not reused),inspection_seconds=inspection_seconds,
   asset_scan_passes=int(not reused),asset_hashes=0 if reused else 6)
 print('Managed translation preparation: '+json.dumps(report,sort_keys=True),file=sys.stderr,flush=True)
 return value

def admitted_stage(stage,data,*,admitted=None):
 work=owned_dir(data/WORK,create=True)
 if admitted is None:admitted=bundle(stage,registration_root=work/'code-registration')
 else:
  from launcher_runtime_profile import checked_bundle
  admitted=checked_bundle(admitted,stage)
 if admitted is None:
  project=Path('/Users/Shared/BloodEchoesDevelopment/arm64-runtime-prototype')
  need(stage.is_relative_to(project)and data.is_relative_to(project/'state'),'original Shared QA image scope')
  local=json.loads(code_bytes(stage/'ARM64-LOCAL-PREPARATION.json')[0]);need(local.get('host_local_only')is True and local.get('runtime_project')==str(project),'original QA preparation identity')
 return admitted,work

def private_directory(path):
 path=owned_dir(path,create=True)
 need(not path.stat().st_mode&0o077,'private Mod view cache directory required')
 return path

def mod_watch_roots(roots):
 # One ancestor stream covers ordinary nested Mods. A nested mount on another
 # device remains independent, as does a symlink-selected external Mod root.
 return journal.stream_roots({str(p):Path(p).stat().st_dev for p in roots})

def mod_configuration(config):
 """The exact order/disabled policy consumed by original mods.py selected().

 No name normalization: Python membership is exact, including Unicode. Keep
 unknown ordered names because later discovery can make them available.
 """
 settings={};raw=None
 if config is not None and Path(config).is_file():
  path=Path(config).resolve()
  if path.stat().st_size>1024*1024:
   # This optional projection must not turn an otherwise valid original
   # configuration into a new launch limit. Keep large files byte-bound.
   return dict(raw_sha256=file_sha(path)[0])
  raw=checked_bytes(path,limit=1024*1024)[0]
  try:settings=json.loads(raw.decode('utf-8'))
  except(ValueError,TypeError):return dict(invalid_sha256=hashlib.sha256(raw).hexdigest())
 if not isinstance(settings,dict):return dict(invalid_sha256=hashlib.sha256(raw).hexdigest())
 order=settings.get('order',[]);disabled=settings.get('disabled',[])
 if not(isinstance(order,list)and all(isinstance(n,str)for n in order)and isinstance(disabled,list)and all(isinstance(n,str)for n in disabled)):
  # Do not reinterpret malformed input as an empty valid selection. Its exact
  # bytes remain a dependency, and original main() owns refusal/loose policy.
  return dict(invalid_sha256=hashlib.sha256(raw).hexdigest())
 disabled=set(disabled)
 return dict(order=list(dict.fromkeys(n for n in order if n not in disabled)),disabled=sorted(disabled))

def mod_selection(*,game,mods,config,enabled,last,rules,translation):
 base=Path(game).resolve(strict=True);need(base.is_dir(),'original game directory required')
 roots=[str(base)];optional={};selected={}
 if enabled=='1':
  selected=dict(mods=str(Path(mods).resolve()),config=mod_configuration(config))
  candidates=[Path(mods).resolve(),Path(str(base)+'-mods')]
 else:candidates=[]
 if last is not None:candidates.append(Path(last).resolve())
 for path in candidates:
  optional[str(path)]=path.is_dir()
  if optional[str(path)]:roots.append(str(path))
 return dict(schema=2,role='original-loose-Mod-view-v2',base=str(base),enabled=enabled,
   selection=selected,last=str(Path(last).resolve())if last is not None else None,rules=rules,translation=translation),dict(roots=mod_watch_roots(roots),optional=optional)

def mod_active_paths(paths):
 # The original merger resolves selected layers. Retain their symlink route
 # as well: Z -> disabled A -> external still depends on replacing A itself.
 # This runs only during the original merge, never during an unchanged warm
 # confirmation; it visits path components, not Mod content trees.
 result=[]
 for path in paths:
  source=Path(path).absolute();pending=list(source.parts[1:]);current=Path(source.anchor);hops=0
  while pending:
   name=pending.pop(0)
   if name in('', '.'):continue
   if name=='..':current=current.parent;continue
   current=current/name
   if current.is_symlink():
    result.append(str(current));hops+=1;need(hops<=128,'bounded original Mod alias route')
    target=Path(os.readlink(current))
    if target.is_absolute():current=Path(target.anchor);pending=list(target.parts[1:])+pending
    else:current=current.parent;pending=list(target.parts)+pending
  result.append(str(current))
 return list(dict.fromkeys(result))

def disabled_mod_events(body,current):
 """Discard only events outside the CURRENT original merger's read set.

 The parent Mod root stays watched for automatic discovery. Its direct entry
 names are checked only when such metadata events accompany disabled content.
 Selected aliases, the base, legacy and final translation roots remain inputs.
 Lost/unknown history never authorizes ignoring an event.
 """
 try:
  binding=body['binding'];discovery=body['discovery'];old=body['journal']
  if binding['enabled']!='1' or not isinstance(discovery,dict):return 0
  need(set(discovery)=={'schema','mods','entries','active_roots','direct'}and type(discovery['schema'])is int and discovery['schema']==2,'Mod discovery receipt')
  need(type(discovery['direct'])is bool and isinstance(discovery['entries'],list)and
       all(isinstance(n,str)and n not in('','.', '..')and Path(n).name==n for n in discovery['entries'])and
       discovery['entries']==sorted(set(discovery['entries']))and
       isinstance(discovery['active_roots'],list)and
       all(isinstance(p,str)and Path(p).is_absolute()and str(Path(p))==p for p in discovery['active_roots'])and
       binding['base']in discovery['active_roots']and
       (binding['last']is None or binding['last']in discovery['active_roots']),'complete Mod discovery read set')
  if discovery['direct']:return 0
  mods=Path(binding['selection']['mods']);need(discovery['mods']==str(mods),'same Mod discovery root')
  disabled=binding['selection']['config']['disabled']
  ignored=[mods/name for name in disabled if name not in('','.', '..')and Path(name).name==name and not Path(name).is_absolute()]
  if not ignored:return 0
  need(current.get('complete')is True and current.get('code_roots',False)is False and current.get('pins')==old.get('pins')and isinstance(current.get('pins'),dict),'complete same-root Mod history')
  mounts={}
  for pin in current['pins'].values():
   if pin[0]in mounts:need(mounts[pin[0]]==pin[-1],'same Mod event mount')
   mounts[pin[0]]=pin[-1]
  known={json.dumps(row,separators=(',',':'))for row in journal.event_rows(old)}
  active=[Path(p)for p in discovery['active_roots']];parents=0;irrelevant=0
  for event in journal.event_rows(current):
   if json.dumps(event,separators=(',',':'))in known:continue
   relative=Path(event[3].lstrip('/'));need('..'not in relative.parts and event[0]in mounts,'canonical Mod event path')
   path=Path(mounts[event[0]])/relative
   if path==mods:parents+=1;continue
   if not any(path==p or path.is_relative_to(p)for p in ignored):return 0
   if any(path==p or path.is_relative_to(p)for p in active):return 0
   irrelevant+=1
  if not irrelevant:return 0
  if parents:
   with os.scandir(mods)as children:names=sorted(p.name for p in children)
   if names!=discovery['entries']:return 0
  return irrelevant
 except(OSError,ValueError,KeyError,TypeError,IndexError):return 0

def seal_mod_view(view,writable=False):
 # Only newly created REAL directories, never follow the links into assets.
 directories=[]
 for parent,dirs,files in os.walk(view,followlinks=False):
  path=Path(parent);need(not path.is_symlink(),'linked generated Mod directory')
  directories.append(path)
 for path in reversed(directories):path.chmod(0o700 if writable else 0o500)

def prepare_mod_overlay(*,stage,game,out,mods,config,enabled,last,work,translation=None,translation_check=None,query=journal.query):
 """Reuse the ORIGINAL sparse link tree; no second Mod precedence algorithm.

 The receipt proves an earlier original merge and unchanged sources/view. It
 is not source-byte, shader, image or native-code authority. Those original
 downstream compatibility checks and dynamic fallbacks remain independent.
 """
 start=time.monotonic();stage=Path(stage);out=owned_dir(out);work=owned_dir(work)
 parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])['effective_sources']
 helper='scripts/mods.py';code_bytes(stage/helper,limit=4*1024*1024,expected=parity[helper],content=False)
 need(enabled in('0','1'),'original Mod enable choice')
 counters=dict(original_main_invoked=0,original_build_invoked=0,mod_trees_enumerated=0,mod_files_enumerated=0,view_reused=False,view_published=False,journal_queries=0,journal_seconds=0.0,translation_confirmation_calls=0,ignored_disabled_content_events=0)
 binding=scope=path=root=None;cache_problem=None;cacheable=False
 def selection():return mod_selection(game=game,mods=mods,config=config,enabled=enabled,last=last,rules=parity[helper],translation=translation)
 def confirm_translation():
  if translation_check is None:return None
  counters['translation_confirmation_calls']+=1
  return translation_check()
 def history(roots,previous=None):
  if not 0<len(roots)<=16:return None
  started=time.monotonic();counters['journal_queries']+=1
  try:token=query(roots,previous)
  finally:counters['journal_seconds']+=time.monotonic()-started
  return token if isinstance(token,dict)and type(token.get('schema'))is int and token['schema']in(1,2)and token.get('complete')is True and token.get('code_roots',False)is False else None
 def report(view):
  value=dict(counters,start_monotonic=start,seconds=time.monotonic()-start,cache_miss_reason=cache_problem,translation_confirmed=translation is not None,
    mod_resource_hashes=0,compiled_product_authority=False)
  print('Mod view preparation: '+json.dumps(value,sort_keys=True),file=sys.stderr,flush=True)
  return dict(game_root=Path(view),report=value)
 try:
  root=private_directory(work/'mod-views-v1');private_directory(root/'generations')
  binding,scope=selection();path=root/('selection-'+digest(binding)+'.json')
  need(not any(root.is_relative_to(p)for p in map(Path,scope['roots'])),'Mod cache overlaps selected inputs')
  cacheable=True
  body=read(path,limit=1024*1024)
  need(set(body)=={'binding','scope','source_roots','journal','view','view_shape','translation','discovery'}and body['binding']==binding and body['scope']==scope,'Mod selection confirmation changed')
  sources=body['source_roots'];need(isinstance(sources,list)and 0<len(sources)<=16 and all(isinstance(p,str)for p in sources),'Mod source scope')
  need(all(any((Path(p)==Path(s)or Path(p).is_relative_to(s))and Path(p).stat().st_dev==Path(s).stat().st_dev for s in sources)for p in scope['roots']),'Mod discovery scope not covered')
  if body['view']is None:view=Path(binding['base']);roots=sources
  else:
   relative=Path(body['view']);need(not relative.is_absolute()and len(relative.parts)==2 and '..'not in relative.parts,'Mod view generation role')
   view=owned_dir(root/'generations'/relative);need(stat.S_IMODE(view.stat().st_mode)==0o500,'sealed Mod link view')
   need(isinstance(body['view_shape'],str)and len(body['view_shape'])==64 and all(c in'0123456789abcdef'for c in body['view_shape']),'confirmed Mod view shape')
   roots=sorted(set(sources+[str(view)]))
  if translation is not None:
   need(body['translation']==dict(folder=binding['last'],valid=True),'original managed asset proof')
  token=history(roots,body['journal']);need(token is not None,'Mod history unavailable')
  if token.get('unchanged')is not True:
   ignored=disabled_mod_events(body,token);need(ignored>0,'Mod sources or generated view changed')
   counters['ignored_disabled_content_events']=ignored
  need(selection()==(binding,scope),'Mod choice changed during confirmation')
  if counters['ignored_disabled_content_events']:
   # All new events were outside the current dependency set. Advance the
   # ORIGINAL receipt only after that validation, retaining exact overlap.
   write(path,dict(body,journal=journal.checkpoint(token)or token))
  else:counters['history_advanced']=advance_clean_history(path,body,token,1024*1024)
  counters['view_reused']=True
  return report(view)
 except(OSError,ValueError,KeyError,TypeError)as error:cache_problem=type(error).__name__+': '+str(error)[:160]
 # A bounded cache failure cannot make a valid original Mod setup unusable.
 # Capture discovery history BEFORE main(), including missing optional roots.
 initial=history(scope['roots'])if cacheable else None
 confirmed=confirm_translation()
 if translation is not None:need(confirmed==dict(folder=str(Path(last).resolve()),valid=True),'original managed translation validation failed')
 spec=importlib.util.spec_from_file_location('_original_mod_entry_'+parity[helper],stage/helper)
 module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
 build=module.build_overlay;mod_files=module.mod_files;expanded=None;anchor=None;discovery=None
 def files(folder):
  counters['mod_trees_enumerated']+=1
  for item in mod_files(folder):counters['mod_files_enumerated']+=1;yield item
 def original_build(base,target,layers):
  nonlocal expanded,anchor,cacheable,discovery
  counters['original_build_invoked']+=1
  if not cacheable:return build(base,target,layers)
  expanded=mod_watch_roots((scope['roots']if scope is not None else[])+[str(Path(folder).resolve())for _,folder in layers])
  if enabled=='1'and Path(mods).is_dir():
   mod_root=Path(mods).resolve();active=mod_active_paths([base,*[folder for _,folder in layers]])
   with os.scandir(mod_root)as children:names=sorted(p.name for p in children)
   discovery=dict(schema=2,mods=str(mod_root),entries=names,active_roots=active,direct=str(mod_root)in active)
  if root is not None and any(root.is_relative_to(p)for p in map(Path,expanded)):cacheable=False
  # The usual parent Mod directory already covers all selected children.
  # Reuse its BEFORE-discovery anchor rather than starting a duplicate query.
  anchor=(initial if expanded==scope['roots']else history(expanded))if cacheable else None
  return build(base,target,layers)
 module.build_overlay=original_build;module.mod_files=files
 args=[str(game),'--out',str(out),'--mods-dir',str(mods),'--enabled',enabled]
 if config is not None:args+=['--config',str(config)]
 if last is not None:args+=['--last-mod',str(last)]
 def invoke_original():
  original_argv=sys.argv;stdout=io.StringIO();counters['original_main_invoked']+=1
  try:
   sys.argv=[str(stage/helper),*args]
   with contextlib.redirect_stdout(stdout):module.main()
  finally:sys.argv=original_argv
  lines=stdout.getvalue().splitlines();need(len(lines)==1,'original Mod result envelope')
  return Path(lines[0]).resolve(strict=True)
 def original_fallback(view):
  nonlocal cacheable
  # A newly built tree that changed during confirmation cannot become the
  # dynamic fallback. Rebuild ONCE through the original uncached path instead.
  # This tree was never published or handed to a game process.
  if view!=Path(game).resolve():
   need(view.parent==out and view.name.startswith('mod-game-'),'unpublished original Mod view cleanup role')
   seal_mod_view(view,writable=True);shutil.rmtree(view)
  cacheable=False
  confirm_translation()
  return invoke_original()
 view=invoke_original()
 if not cacheable or initial is None or anchor is None:return report(view)
 generation=None;temporary_view=view;published=False
 try:
  relative=None
  if view!=Path(binding['base']):
   need(view.parent==out and view.name.startswith('mod-game-'),'original temporary overlay role')
   generation=Path(tempfile.mkdtemp(prefix=digest(binding)+'-',dir=root/'generations'))
   target=generation/view.name;view.rename(target);view=target;seal_mod_view(view)
   relative=str(view.relative_to(root/'generations'))
  roots=sorted(set(expanded+([str(view)]if relative is not None else[])))
  token=history(roots);need(token is not None,'Mod view journal unavailable')
  shape=None
  if relative is not None:
   # One integrity pass on a NEW sparse tree, before confirmation. Normal
   # startup never repeats this traversal; continuous view history replaces it.
   from launcher_source_view import overlay_shape
   shape=digest(overlay_shape(view,Path(binding['base']),list(map(Path,expanded)),lambda:None))
  current=history(expanded,anchor);need(current is not None and current.get('unchanged')is True,'Mod sources changed before publication')
  if expanded!=scope['roots']:
   current=history(scope['roots'],initial);need(current is not None and current.get('unchanged')is True,'Mod discovery inputs changed')
  current=history(roots,token);need(current is not None and current.get('unchanged')is True,'Mod view changed during confirmation')
  need(selection()==(binding,scope),'Mod choice changed before publication')
  write(path,dict(binding=binding,scope=scope,source_roots=expanded,journal=current,view=relative,view_shape=shape,translation=confirmed,discovery=discovery))
  counters['view_published']=True;published=True
 except(OSError,ValueError,KeyError,TypeError)as error:cache_problem=str(error)[:160]
 finally:
  if generation is not None and not published:
   # Only this call's UNPUBLISHED tree is returned to the original EXIT role.
   # Previous confirmed generations and views potentially in use are retained.
   seal_mod_view(view,writable=True);view.rename(temporary_view);generation.rmdir();view=temporary_view
 return report(view if published else original_fallback(view))

def mods_main():
 import argparse
 parser=argparse.ArgumentParser();parser.add_argument('game',type=Path);parser.add_argument('--out',type=Path,required=True);parser.add_argument('--mods-dir',type=Path,required=True);parser.add_argument('--config',type=Path);parser.add_argument('--enabled',choices=('0','1'),default='1');parser.add_argument('--last-mod',type=Path);args=parser.parse_args()
 stage=Path(__file__).resolve().parents[1];data=owned_dir(os.environ['BB_DATA_DIR']);_,work=admitted_stage(stage,data)
 need(args.out.absolute()==data/'out','original Mod output role')
 translation=None;translation_check=None
 if os.environ.get('BB_CHINESE_SOURCE','official')=='community':
  folder=os.environ.get('BB_CHINESE_TRANSLATION_DIR','');language=os.environ.get('BB_CHINESE_LANGUAGE','')
  need(bool(folder)and language in('10','11')and args.last_mod is not None and args.last_mod.resolve()==Path(folder).resolve(),'original community Mod selection')
  helper='scripts/chinese_translation.py';parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])['effective_sources']
  code_bytes(stage/helper,limit=4*1024*1024,expected=parity[helper],content=False)
  translation=dict(helper=parity[helper],language=language,folder=folder)
  def translation_check():
   def inspect(folder,language):
    sys.path.insert(0,str(stage/'scripts'));import chinese_translation
    need(Path(chinese_translation.__file__).resolve()==stage/helper,'translation inspector outside selected stage')
    return chinese_translation.inspect(folder,language)
   return managed_translation(stage=stage,data=data,folder=folder,language=language,inspect=inspect)
 result=prepare_mod_overlay(stage=stage,game=args.game,out=args.out,mods=args.mods_dir,config=args.config,enabled=args.enabled,last=args.last_mod,work=work,translation=translation,translation_check=translation_check)
 print(result['game_root'])

def translation_main():
 import argparse
 parser=argparse.ArgumentParser();parser.add_argument('--language',choices=('10','11'),required=True);parser.add_argument('--folder',required=True);args=parser.parse_args()
 stage=Path(__file__).resolve().parents[1];data=owned_dir(os.environ['BB_DATA_DIR'])
 admitted_stage(stage,data)
 def inspect(folder,language):
  # Import only after managed_translation verifies the frozen helper identity;
  # a confirmed hit need not load either original directory-walking module.
  sys.path.insert(0,str(stage/'scripts'));import chinese_translation
  need(Path(chinese_translation.__file__).resolve()==stage/'scripts/chinese_translation.py','translation inspector outside selected stage')
  return chinese_translation.inspect(folder,language)
 value=managed_translation(stage=stage,data=data,folder=args.folder,language=args.language,inspect=inspect)
 print(json.dumps(value))

def main(*,admitted=None):
 if sys.argv[1:2]==['--prepare-mods']:
  sys.argv.pop(1)
  try:mods_main()
  except(OSError,ValueError,KeyError,TypeError)as error:
   print('Mods: '+str(error),file=sys.stderr,flush=True);raise SystemExit(1)
  return
 if sys.argv[1:2]==['--prepare-translation']:
  sys.argv.pop(1)
  try:translation_main()
  except(OSError,ValueError,KeyError,TypeError)as error:
   print(json.dumps(dict(error=str(error))));raise SystemExit(1)
  return
 import argparse
 parser=argparse.ArgumentParser();parser.add_argument('game',type=Path);parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
 stage=Path(__file__).resolve().parents[1];data=owned_dir(os.environ['BB_DATA_DIR'])
 admitted,work=admitted_stage(stage,data,admitted=admitted)
 if admitted is None:
  # Preserve the existing explicit Shared QA boundary; a failed formal bundle
  # raises above and can never silently become this development fallback.
  parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])['effective_sources']
  for name in RULES:code_bytes(stage/name,limit=4*1024*1024,expected=parity[name],content=False)
 need(args.out.absolute()==data/'out','original output role')
 try:prepare_images(stage=stage,game=args.game,out=args.out,work=work,environment=os.environ)
 except OriginalFailure as error:
  print(str(error),file=sys.stderr,flush=True);raise SystemExit(error.code)
 except Exception as error:
  print('Image/link preparation failed: '+str(error),file=sys.stderr,flush=True);raise SystemExit(1)

if __name__=='__main__':main()
