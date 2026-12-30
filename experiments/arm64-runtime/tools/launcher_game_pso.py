"""Original final-exec integration; selected QA cache, no second frontend."""
from pathlib import Path
import ast,hashlib,json,os,re,stat,struct,time
from game_pso_owned_audit import checked_bytes
from game_pso_component import load
from game_pso_candidates import build,digest
from launcher_local_aot import preparation_phase

def title_id(arguments,stage,project,runtime_profile=None):
 """Use the original admitted SFO reader on the ACTUAL original --app0 path."""
 i=arguments.index('--app0');app=Path(arguments[i+1]).resolve(strict=True)
 if runtime_profile is not None:runtime_profile.source(app)
 elif not app.is_relative_to(project.parent):raise ValueError('app0 outside isolated Shared root')
 sfo=(app/'sce_sys/param.sfo').resolve(strict=True)
 if runtime_profile is None and not sfo.is_relative_to(project.parent):raise ValueError('SFO outside isolated Shared root')
 raw,_=checked_bytes(sfo,limit=64*1024)
 code_args={'code_owners':(0,os.getuid())}if runtime_profile is not None else{}
 parity=json.loads(checked_bytes(stage/'SOURCE-PARITY.json',**code_args)[0]);relative='scripts/prepare.py'
 source,_=checked_bytes(stage/relative,limit=4*1024*1024,expected=parity['effective_sources'][relative],**code_args)
 tree=ast.parse(source);wanted={'span','unpack','sfo'}
 funcs=[n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name in wanted]
 if {n.name for n in funcs}!=wanted:raise ValueError('original SFO reader unavailable')
 # Exactly the admitted original function bodies, not a second SFO parser.
 ns={'struct':struct};exec(compile(ast.Module(body=funcs,type_ignores=[]),str(stage/relative),'exec'),ns)
 title=ns['sfo'](raw).get('TITLE_ID')
 if not isinstance(title,str)or not re.fullmatch(r'CUSA[0-9]{5}',title):raise ValueError('invalid actual TITLE_ID')
 return title

class StartupHealth:
 """Coalesce only OS health observations, never file/product validation.

 The fixed 100ms interval is shorter than the game harness's 250ms sampling.
 Forced handoffs read fresh state. No persistent watcher or runtime cache.
 """
 def __init__(self,observe,policy_factory,clock=time.monotonic):
  self.observe=observe;self.clock=clock;self.started=clock();self.last=self.started
  self.next_poll=self.started;self.policy=policy_factory(observe())if policy_factory is not None else None
  self.stats=dict(observations=int(self.policy is not None),coalesced=0,forced=0)
 def check(self,*,force=False):
  now=self.clock()
  if now<self.last:raise ValueError('startup health monotonic clock reversed')
  self.last=now
  if self.policy is None:return
  if not force and now<self.next_poll:self.stats['coalesced']+=1;return
  sample=self.observe();self.stats['observations']+=1
  if force:self.stats['forced']+=1
  reason=self.policy.observe(now-self.started,sample);self.next_poll=now+0.1
  if reason:raise RuntimeError('game PSO preparation safety stop: '+reason)


def verified_mixed_schedule(report):
 """Queue completion can combine per-recipe reuse and fresh native checks.

 GS recipes intentionally lack per-recipe persistence, but still use the
 original native worker and final environment commit. Do not mistake their
 absence from persistence counters for unverified GPU inputs. This only grants
 a same-session scheduling hint; runtime artifact/full-key admission is intact.
 """
 if report.get('status')!='completed' or report.get('required_preparation_complete')is not True or report.get('index_complete')is not True:return False
 counts=('unique_units','completed','scheduled_reused','verified_artifact_hits','collection_strict_hits','strict_lookup_attempts',
         'deferred','rejected','protection_stops','index_rejected','source_late_deferred')
 if not all(type(report.get(k))is int and report[k]>=0 for k in counts):return False
 total=report['unique_units'];reused=report['scheduled_reused'];native=report['verified_artifact_hits']
 if not(0<reused<total and report['completed']==total and reused+native==total
        and report['collection_strict_hits']==report['strict_lookup_attempts']==native):return False
 if any(report[k]for k in('deferred','rejected','protection_stops','index_rejected','source_late_deferred')):return False
 proof=report.get('warm_environment_verification',{}) if report.get('warm_fast_path')is True else report.get('final_environment_verification',{})
 identity=proof.get('environment_identity') if isinstance(proof,dict)else None
 return (proof.get('status')=='environment-verified' and isinstance(identity,str)and len(identity)==64
         and all(c in '0123456789abcdef'for c in identity))if isinstance(proof,dict)else False


def _run_required_queue(*,project,runtime_profile,component,manifest,cohort,gpu,artifact,environment,options,check,runner,selected=False,repair=False,record=False,repair_local=None):
 from launcher_runtime_profile import kw,work,preparation_memory_policy
 from quick_restart_preparation import PSO_NATIVE_PAGE_SIZE
 job=work(project,runtime_profile)/('game-pso-worker-'+str(time.time_ns()));job.mkdir(mode=0o700)
 if runner is None:
  from prepare_game_psos import prepare as runner
 config=dict(project=project,worker=component['worker'],worker_sha256=component['worker_sha256'],library_sha256=component['library_sha256'],
  manifest=manifest,layout=component['layout'],layout_sha256=component['layout_sha256'],source_root=component['source_root'],
  cohort=cohort,gpu_root=gpu,run_root=job,artifact_cache_dir=artifact,phase='all',allow_compile=True,
  page_size=PSO_NATIVE_PAGE_SIZE,max_recipes=None,seconds=7200 if preparation_memory_policy(runtime_profile)is None else 600,progress_root=gpu/'game-pso-progress',environment={k:v for k,v in environment.items()if k=='BB_GS_DEBUG' or k in ('MTL_SHADER_VALIDATION','MTL_SHADER_VALIDATION_ENABLE_PIPELINES','MTL_SHADER_VALIDATION_DISABLE_PIPELINES','MTL_DEBUG_LAYER')or k.startswith(('BB_MTL_','BB_LAYER_','BB_PC_','BB_GUEST_'))},options_identity=digest(options))
 if component.get('native_compilation_domains')is not None:config['native_compilation_domains']=component['native_compilation_domains']
 if selected or repair:
  # Do not replace the active membership of the normal full queue. A key-only
  # pass may use existing libraries but cannot record more shader requests.
  from game_pso_candidates import directory
  progress=directory(gpu/'game-pso-progress')/('repair-keys-v1' if repair else 'selected-keys-v1')
  progress.mkdir(mode=0o700,exist_ok=True);directory(progress)
  config.update(phase='prepare',progress_root=progress,seconds=min(120,config['seconds']))
 if (selected or repair) and not record and repair_local is not None:config['repair_local']=repair_local
 config.update(kw(runtime_profile))
 check(force=True)
 if record:
  from tempfile import TemporaryDirectory
  # The record-only queue must actually invoke the worker even after a previous
  # failed attempt. Its transient hints are neither outputs nor recipe proof.
  with preparation_phase('record-pso-keys'), TemporaryDirectory(prefix='record-',dir=progress) as scratch:
   report=runner(dict(config,phase='record',progress_root=Path(scratch),allow_compile=False))
 else:
  with preparation_phase('repair-pso-keys' if repair else 'new-pso-keys' if selected else 'complete-pso'):
   report=runner(config)
 check(force=True)
 return report


class _DeltaBudget(Exception):
 """Defer a valid but unfinished selection without re-running the full queue."""


def _selected_pages(gpu,layout,keys,manifest,check,*,geometry=None):
 """Scan bounded chunks, then match shared static contexts ONCE across pages."""
 from game_pso_candidates import MAX_SELECTED_KEYS
 from game_pso_queue import MAX_LINE
 from quick_restart_preparation import MAX_PSO_DELTA_BYTES
 rows=[];size=0;sha=hashlib.sha256()
 with manifest.open('xb') as output:
  for offset in range(0,len(keys),MAX_SELECTED_KEYS):
   check()
   page=keys[offset:offset+MAX_SELECTED_KEYS]
   part=manifest.with_name('candidate-page-'+str(offset)+'.jsonl')
   result=build(gpu_root=gpu,title_id='CUSA03173',layout=layout,output=part,check=check,selected_keys=page)
   if not result['complete']:raise ValueError('incomplete selected candidates')
   raw,_=checked_bytes(part,limit=len(page)*MAX_LINE,expected=result['manifest_sha256'])
   size+=len(raw)
   if size>MAX_PSO_DELTA_BYTES:raise _DeltaBudget('selected-bytes')
   parsed=[json.loads(line) for line in raw.splitlines()]
   if len(parsed)!=len(page) or {row['key']['reference']['path'] for row in parsed}!=set(page):
    raise ValueError('selected key membership changed')
   if result['eligible']!=len(page):
    from geometry_packet_admission import is_geometry
    rejected=[r for r in parsed if not r['execution_policy']['candidate_preparation']['policy_eligible']]
    if (geometry is None or len(rejected)+result['eligible']!=len(page)
        or any(not is_geometry(r) or r.get('session_rejections')!=['geometry-session-chain-not-admitted'] for r in rejected)):
     raise ValueError('incomplete selected candidates')
    geometry.extend(rejected)
   rows.extend(parsed);output.write(raw);sha.update(raw)
 return rows,sha.hexdigest()


def _required_manifest_path(reference,work):
 from quick_restart_preparation import HEX64,directory
 old=Path(reference['path'])
 if (set(reference)!={'schema','path','sha256','required'} or type(reference['schema']) is not int
     or reference['schema']!=1 or type(reference['required']) is not int or reference['required']<=0
     or not isinstance(reference['sha256'],str) or not HEX64.fullmatch(reference['sha256'])
     or old.parent.parent!=work or not re.fullmatch(r'game-pso-launch-[0-9]+',old.parent.name)
     or old.name not in ('candidates.jsonl','candidates-owned.jsonl','candidates-static-variants.jsonl')
     or old!=old.resolve(strict=True)):
  raise ValueError('original required manifest role')
 directory(old.parent)
 return old


def _extend_required_manifest(reference,selected,output,*,work,check,allow_unprepared=False,
                              derived=None,dispatch=None,selected_sha=None):
 """Copy exact old coverage and check the selected input set before dispatch."""
 from game_pso_candidates import MAX_OUTPUT,MAX_RECORDS
 from game_pso_queue import MAX_LINE
 old=_required_manifest_path(reference,work)
 from quick_restart_preparation import MAX_PSO_DELTA_BYTES,MAX_PSO_DERIVED_BYTES,MAX_PSO_DERIVED_RECIPES
 raw,_=checked_bytes(selected,limit=MAX_PSO_DELTA_BYTES,expected=selected_sha)
 selected_rows=[json.loads(line) for line in raw.splitlines()]
 derived_rows={}
 if derived is not None:
  if Path(derived['path']).stat().st_size>MAX_PSO_DERIVED_BYTES:raise _DeltaBudget('derived-bytes')
  extra,_=checked_bytes(Path(derived['path']),limit=MAX_PSO_DERIVED_BYTES,expected=derived['sha256'])
  for line in extra.splitlines(keepends=True):
   check()
   if len(line)>MAX_LINE or not line.endswith(b'\n'):raise ValueError('invalid derived record')
   row=json.loads(line)
   derived_rows.setdefault(row['recipe_blob_identity'],(row,line))
   if len(derived_rows)>MAX_PSO_DERIVED_RECIPES:raise _DeltaBudget('derived-recipes')
 for row in selected_rows:
  derived_rows.pop(row['recipe_blob_identity'],None)
 def module_contexts(unit):
  # A new combination of known stages needs a full native PSO check, not
  # another source walk. Keep both vertex projection inputs in every match.
  decoded=unit['key']['decoded']
  shared=[unit['namespace'],unit['profile'],decoded.get('vertex_formats'),decoded.get('vertex_attributes')]
  for stage in unit['stages']:
   yield digest([shared,stage])
 wanted={key for row in selected_rows for key in module_contexts(row)} if not allow_unprepared else set()
 new_keys={(row['namespace']['cache'],row['key']['reference']['sha256']) for row in selected_rows}
 new_paths={row['key']['reference']['path'] for row in selected_rows}
 if len(new_keys)!=len(selected_rows) or not selected_rows:raise ValueError('distinct selected keys required')
 old_hash=hashlib.sha256();count=0;size=len(raw)+sum(len(line)for _,line in derived_rows.values())
 fd=os.open(old,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 with os.fdopen(fd,'rb')as source, output.open('xb')as target:
  while line:=source.readline(MAX_LINE+1):
   check();count+=1;size+=len(line)
   if len(line)>MAX_LINE or not line.endswith(b'\n') or count+len(selected_rows)>MAX_RECORDS or size>MAX_OUTPUT:
    raise ValueError('bounded merged PSO manifest')
   old_hash.update(line)
   row=json.loads(line)
   if row.get('record_type')=='offline-pso-input':
    derived_rows.pop(row['recipe_blob_identity'],None)
    ref=row['key']['reference']
    if ref['path'] in new_paths or (row['namespace']['cache'],ref['sha256']) in new_keys:
     raise ValueError('selected key already in original manifest')
    if row['execution_policy']['candidate_preparation']['policy_eligible'] is True and wanted:
     wanted.difference_update(module_contexts(row))
   target.write(line)
  if wanted or old_hash.hexdigest()!=reference['sha256']:
   raise ValueError('original manifest or previously prepared stages unavailable')
  if derived is not None:
   if count+len(selected_rows)+len(derived_rows)>MAX_RECORDS:raise ValueError('merged record limit')
   selected_rows.extend(row for row,_ in derived_rows.values())
   raw+=b''.join(line for _,line in derived_rows.values())
   with dispatch.open('xb')as queue:queue.write(raw)
  merged_hash=old_hash.copy()
  target.write(raw);target.flush();os.fsync(target.fileno());merged_hash.update(raw)
 return (dict(schema=1,path=str(output),sha256=merged_hash.hexdigest(),required=reference['required']+len(selected_rows)),
         selected_rows,hashlib.sha256(raw).hexdigest())


def _selected_generation(context,gpu):
 from quick_restart_preparation import WARM_MAX_BYTES,directory
 generation=directory(context['generation'])
 if generation.parent!=gpu/'automatic-game-inputs':raise ValueError('selected static generation role')
 raw,_=checked_bytes(generation/'READY.json',limit=WARM_MAX_BYTES,expected=context['ready_sha256'])
 ready=json.loads(raw)
 if ready['identity']!=context['identity']:raise ValueError('selected static generation identity')
 return generation,ready


def _selected_geometry(context,geometry,manifest,sha,*,project,gpu,component,cohort,environment,runtime_profile,check):
 """Re-run the original source controller only for the excluded GS rows."""
 from launcher_game_modules import prepare
 from game_pso_geometry_adapter import augment_manifest
 from quick_restart_preparation import MAX_PSO_DELTA_BYTES
 generation,ready=_selected_generation(context,gpu)
 inputs=dict(game_root=context['game_root'],identity=context['identity'])
 for role,name in [('index','static-program-index.jsonl'),('catalog','catalog.json')]:
  ref,=(r for r in ready['files'] if r['path']==name)
  inputs[role]=generation/name
  checked_bytes(inputs[role],limit=64*1024*1024,expected=ref['sha256'])
 subset=manifest.with_name('selected-geometry.jsonl')
 data=b''.join(json.dumps(r,sort_keys=True,separators=(',',':')).encode()+b'\n' for r in geometry)
 with subset.open('xb') as output:output.write(data)
 modules=prepare(inputs,project=project,caches=sorted({r['namespace']['cache'] for r in geometry}),
     component=component,cohort=cohort,environment=environment,runtime_profile=runtime_profile,check=check,
     candidate_manifest=dict(path=str(subset),sha256=hashlib.sha256(data).hexdigest(),records=len(geometry)),
     geometry_only=True)
 checked_bytes(manifest,limit=MAX_PSO_DELTA_BYTES,expected=sha)
 combined=manifest.with_name('selected-owned.jsonl')
 proof=augment_manifest(manifest,combined,layout=component['native_layout'],resolver=modules['geometry_resolver'],
     cache_root=modules['cache_root'],check=check)
 if proof['admitted']!=len(geometry) or proof['missing'] or proof['rejected']:
  raise ValueError('incomplete selected geometry proof')
 raw,_=checked_bytes(combined,limit=MAX_PSO_DELTA_BYTES)
 return combined,hashlib.sha256(raw).hexdigest()


def _selected_static_variants(context,selected,gpu,check):
 """Use the original static matcher on the exact retained index."""
 from io import BytesIO
 from static_variant_inputs import candidates
 generation,ready=_selected_generation(context,gpu)
 refs=[row for row in ready['files'] if row['path']=='static-program-index.jsonl']
 if len(refs)!=1:raise ValueError('selected static index declaration')
 check();ref=refs[0]
 raw,_=checked_bytes(generation/ref['path'],limit=64*1024*1024,expected=ref['sha256'])
 if len(raw)!=ref['bytes']:raise ValueError('selected static index size')
 records=[json.loads(line)for line in BytesIO(raw) if line.strip()]
 del raw
 choices=candidates(selected,records)
 if not choices:return None
 catalog_ref,=(row for row in ready['files']if row['path']=='catalog.json')
 catalog=json.loads(checked_bytes(generation/'catalog.json',limit=32*1024*1024,
                                  expected=catalog_ref['sha256'])[0])
 if catalog['game_root']!=context['game_root']:raise ValueError('selected static source differs')
 return records,choices,catalog


def _selected_outcomes(report,count,work,check):
 """A preview is never evidence for omitted rows. Recheck the full stream."""
 preview=report['outcomes_preview']
 if report.get('outcome_count',len(preview))!=count:raise ValueError('native outcome count')
 if len(preview)==count:
  yield from preview
  return
 from game_pso_queue import canonical,MAX_LINE
 from quick_restart_preparation import directory
 from incremental_file_hashes import stat_stamp
 path=Path(report['outcomes_jsonl'])
 if (path.parent.parent!=work or path.name!='outcomes.jsonl' or path!=path.resolve(strict=True)
     or not re.fullmatch('game-pso-worker-[0-9]+',path.parent.name)
     or directory(path.parent).stat().st_mode&0o077):
  raise ValueError('private selected outcomes required')
 info=path.lstat()
 if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1
     or info.st_mode&0o022 or not 0<info.st_size<=64*1024*1024):
  raise ValueError('unsafe selected outcome stream')
 pin=stat_stamp(info);actual=hashlib.sha256()
 with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC),'rb') as source:
  if stat_stamp(os.fstat(source.fileno()))!=pin:raise ValueError('selected results replaced')
  for _ in range(count):
   check();line=source.readline(MAX_LINE+1)
   if len(line)>MAX_LINE or not line.endswith(b'\n'):raise ValueError('selected outcome extent')
   row=json.loads(line);actual.update(canonical(row)+b'\n')
   yield row
  if (source.read(1) or stat_stamp(path.lstat())!=pin or stat_stamp(os.fstat(source.fileno()))!=pin
      or actual.hexdigest()!=report['prepare_outcomes_sha256']):
   raise ValueError('selected outcome stream changed')


def _selected_native_outputs(artifact,selected,report,scope,check,*,recipe_pointers=None,work=None):
 """Register only verified outputs of this selected native queue."""
 from incremental_file_hashes import stat_stamp
 from pso_startup_schedule import native_artifact_receipt
 from prepare_game_psos import preparation_ready
 from quick_restart_preparation import HEX64,_native_output_role,directory
 expected={row['recipe_blob_identity'] for row in selected}
 outcomes=_selected_outcomes(report,len(selected),work,check)
 if len(expected)!=len(selected):
  raise ValueError('one native prepare outcome per selected recipe required')
 roots=[]
 for parent in (artifact,artifact/'vertex-invariant-v1'):
  if not os.path.lexists(parent):continue
  for path in directory(parent).iterdir():
   if re.fullmatch('native-pipeline-artifacts-v1-[0-9a-f]{64}',path.name):
    if scope.get('native_namespaces') and path.name not in scope['native_namespaces']:continue
    roots.append(directory(path))
    if len(roots)>64:raise ValueError('bounded native output namespace lookup')
 outputs={};pins={}
 for outcome in outcomes:
  if (outcome['phase']!='prepare' or outcome['exit']!=0 or outcome['recipe'] not in expected
      or not preparation_ready(outcome)):
   raise ValueError('actual native ready output required')
  expected.remove(outcome['recipe'])
  for event in outcome['artifact_events']:
   key=event['key']
   if not HEX64.fullmatch(key):raise ValueError('actual native output key')
   matches=[]
   for root in roots:
    pointer=root/(key+'.json')
    if not os.path.lexists(pointer):continue
    check()
    pointer_pin=stat_stamp(pointer.lstat())
    raw,ref=checked_bytes(pointer,limit=4096)
    receipt=json.loads(raw)
    if receipt['archive_sha256']!=event['archive_sha256']:continue
    archive=root/receipt['archive']
    if not _native_output_role(pointer,scope) or archive.parent!=root or not _native_output_role(archive,scope):
     raise ValueError('selected native output role')
    archive_pin=stat_stamp(archive.lstat())
    if native_artifact_receipt(pointer,check)!=receipt:
     raise ValueError('selected native archive or pointer changed')
    for path,pin,sha,size in ((pointer,pointer_pin,ref['sha256'],ref['bytes']),
                             (archive,archive_pin,receipt['archive_sha256'],receipt['archive_bytes'])):
     info=path.lstat()
     if (stat_stamp(info)!=pin or not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
         or info.st_nlink!=1 or info.st_mode&0o022 or info.st_size!=size):
      raise ValueError('selected native output identity changed')
     name=str(path);row=['file',sha,size,info.st_mode,info.st_uid,info.st_gid]
     if outputs.setdefault(name,row)!=row or pins.setdefault(path,pin)!=pin:
      raise ValueError('inconsistent selected native output')
    matches.append(pointer)
   if len(matches)!=1:raise ValueError('unambiguous selected native output required')
   if recipe_pointers is not None:
    recipe_pointers.setdefault(str(matches[0]),set()).add(outcome['recipe'])
 return outputs,pins


def _selected_recipe_ranges(manifest,sha,merged,pointers):
 """Point to exact lines in the byte-preserving merged required manifest."""
 from game_pso_queue import MAX_LINE
 from quick_restart_preparation import MAX_PSO_DELTA_BYTES,MAX_PSO_DERIVED_BYTES
 raw,_=checked_bytes(manifest,limit=MAX_PSO_DELTA_BYTES+MAX_PSO_DERIVED_BYTES,expected=sha)
 offset=Path(merged['path']).stat().st_size-len(raw)
 ranges={}
 for line in raw.splitlines(keepends=True):
  unit=json.loads(line);recipe=unit['recipe_blob_identity']
  if not line.endswith(b'\n') or len(line)>MAX_LINE or recipe in ranges:
   raise ValueError('unique selected recipe lines required')
  ranges[recipe]=[offset,len(line),hashlib.sha256(line).hexdigest()]
  offset+=len(line)
 return {pointer:[ranges[recipe] for recipe in sorted(recipes)] for pointer,recipes in pointers.items()}


def _completed_native_keys(report,work,check):
 """Use only actual native prepare outcomes from this completed worker job."""
 from game_pso_queue import MAX_LINE,verified_completion_schedule
 from incremental_file_hashes import stat_stamp
 from prepare_game_psos import preparation_ready
 from quick_restart_preparation import HEX64,MAX_LOCAL_ADDITIONS,directory
 try:
  if not verified_completion_schedule(report):return {}
  count=report['outcome_count']
  if type(count)is not int or not 0<count<=3*MAX_LOCAL_ADDITIONS:return {}
  path=Path(report['outcomes_jsonl'])
  if (path.parent.parent!=work or path.name!='outcomes.jsonl'
      or not re.fullmatch('game-pso-worker-[0-9]+',path.parent.name)):return {}
  if directory(path.parent).stat().st_mode&0o077:return {}
  info=path.lstat()
  if (path!=path.resolve(strict=True) or not stat.S_ISREG(info.st_mode)
      or info.st_uid!=os.getuid() or info.st_nlink!=1 or info.st_mode&0o022
      or not 0<info.st_size<=64*1024*1024):return {}
  before=stat_stamp(info)
  fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
  current={}
  with os.fdopen(fd,'rb') as stream:
   opened=os.fstat(stream.fileno())
   if stat_stamp(opened)!=before:return {}
   for _ in range(count):
    check();line=stream.readline(MAX_LINE+1)
    if len(line)>MAX_LINE or not line.endswith(b'\n'):return {}
    row=json.loads(line)
    if row['phase']!='prepare' or row['exit']!=0 or not preparation_ready(row):continue
    recipe=row['recipe'];keys={event['key'] for event in row['artifact_events']}
    if not HEX64.fullmatch(recipe) or not all(HEX64.fullmatch(key) for key in keys):return {}
    current[recipe]=keys
   if (stream.read(1) or stat_stamp(path.lstat())!=before
       or stat_stamp(os.fstat(stream.fileno()))!=before):return {}
  return current
 except InterruptedError:raise
 except(OSError,ValueError,KeyError,TypeError,AttributeError):return {}


def _index_required_manifest(manifest,sha,recipes,check):
 """Hash the current manifest and collect only offsets with native evidence."""
 from game_pso_candidates import MAX_OUTPUT,MAX_RECORDS
 from game_pso_queue import MAX_LINE,fingerprint
 from incremental_file_hashes import stat_stamp
 from quick_restart_preparation import MAX_LOCAL_ADDITIONS,MAX_PSO_REPAIR_RECIPES
 if not recipes:
  return {} if fingerprint(manifest,check)==sha else None
 if manifest!=manifest.resolve(strict=True):return None
 info=manifest.lstat()
 if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_nlink!=1 or info.st_mode&0o022:return None
 before=stat_stamp(info)
 fd=os.open(manifest,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 offset=0;seen=0;hash_value=hashlib.sha256();indexed={}
 with os.fdopen(fd,'rb') as stream:
  if stat_stamp(os.fstat(stream.fileno()))!=before:return None
  while line:=stream.readline(MAX_LINE+1):
   check();seen+=1
   if len(line)>MAX_LINE or not line.endswith(b'\n') or offset+len(line)>MAX_OUTPUT or seen>MAX_RECORDS:return None
   hash_value.update(line);unit=json.loads(line);keys=recipes.get(unit.get('recipe_blob_identity'))
   if (keys and unit.get('record_type')=='offline-pso-input'
       and unit['execution_policy']['candidate_preparation']['policy_eligible'] is True):
    span=[offset,len(line),hashlib.sha256(line).hexdigest()]
    for key in keys:
     entries=indexed.setdefault(key,[])
     if len(entries)<=MAX_PSO_REPAIR_RECIPES:entries.append(span)
   offset+=len(line)
  if (stat_stamp(manifest.lstat())!=before or stat_stamp(os.fstat(stream.fileno()))!=before
      or hash_value.hexdigest()!=sha):return None
 if len(indexed)>MAX_LOCAL_ADDITIONS:return {}
 return {key:entries for key,entries in indexed.items() if len(entries)<=MAX_PSO_REPAIR_RECIPES}


def _recovery_pointer(path):
 path=Path(path)
 return str(path if path.suffix=='.json' else path.with_name(path.name.split('-',1)[0]+'.json'))


def _valid_recipe_span(span):
 from game_pso_queue import MAX_LINE
 from quick_restart_preparation import HEX64
 if not isinstance(span,list) or len(span)!=3:return False
 offset,length,sha=span
 return (type(offset)is int and offset>=0 and type(length)is int and 0<length<=MAX_LINE
     and isinstance(sha,str) and HEX64.fullmatch(sha) is not None)


def _merge_recipe_locators(context,observed,*,append=False):
 """A locator is optional; the already-confirmed required manifest is not."""
 from quick_restart_preparation import MAX_LOCAL_ADDITIONS,MAX_PSO_REPAIR_RECIPES
 overflow={p for p,spans in observed.items() if len(spans)>MAX_PSO_REPAIR_RECIPES}
 observed={p:spans for p,spans in observed.items() if p not in overflow}
 previous=context.get('required_native_recipes')
 if not isinstance(previous,dict) or len(previous)>MAX_LOCAL_ADDITIONS:return observed
 merged={**previous,**observed}
 for pointer in overflow:merged.pop(pointer,None)
 if len(merged)>MAX_LOCAL_ADDITIONS:return observed
 if append:
  for pointer,current in observed.items():
   prior=previous.get(pointer)
   if not isinstance(prior,list) or len(prior)>MAX_PSO_REPAIR_RECIPES or not all(map(_valid_recipe_span,prior)):continue
   offsets={span[0]:span for span in prior}
   offsets.update((span[0],span) for span in current)
   if len(offsets)>MAX_PSO_REPAIR_RECIPES:merged.pop(pointer)
   else:merged[pointer]=[offsets[offset] for offset in sorted(offsets)]
 return merged


def _select_repair_recipes(manifest,output,failed,recovery,check):
 """Return a bounded subset of the exact already-confirmed manifest."""
 from quick_restart_preparation import MAX_LOCAL_ADDITIONS,MAX_PSO_REPAIR_RECIPES
 if not isinstance(recovery,dict) or len(recovery)>MAX_LOCAL_ADDITIONS:return None
 pointers={_recovery_pointer(path) for path in failed}
 selected={}
 fd=os.open(manifest,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 with os.fdopen(fd,'rb') as source:
  size=os.fstat(source.fileno()).st_size
  for pointer in sorted(pointers):
   spans=recovery.get(pointer,recovery.get(Path(pointer).stem))
   if not isinstance(spans,list) or not 0<len(spans)<=MAX_PSO_REPAIR_RECIPES:return None
   for span in spans:
    check()
    if not _valid_recipe_span(span):return None
    offset,length,sha=span
    if offset+length>size:return None
    if offset and (source.seek(offset-1)!=offset-1 or source.read(1)!=b'\n'):return None
    source.seek(offset)
    line=source.read(length)
    if not line.endswith(b'\n') or hashlib.sha256(line).hexdigest()!=sha:return None
    unit=json.loads(line)
    if (unit['record_type']!='offline-pso-input'
        or unit['execution_policy']['candidate_preparation']['policy_eligible'] is not True):return None
    if selected.setdefault(offset,line)!=line or len(selected)>MAX_PSO_REPAIR_RECIPES:return None
 ordered=[selected[offset] for offset in sorted(selected)]
 payload=b''.join(ordered)
 with output.open('xb') as target:
  target.write(payload);target.flush();os.fsync(target.fileno())
 return [json.loads(line) for line in ordered],hashlib.sha256(payload).hexdigest(),pointers


def _prepare_pso_libraries(products,context,source,local,build_selected,check):
 """Confirm only newly captured request pairs under the existing product fence."""
 import quick_restart_preparation as quick
 from startup_change_journal import unchanged
 previous=None
 for attempt in range(2):
  delta={'local':local};diagnostic={}
  if not unchanged(source['journal'],source['scope']['roots']):return None
  if not quick._products_current(products,context,check,diagnostic=diagnostic,library_delta=delta):
   if attempt==0 and diagnostic.get('product_check')=='final-journal':continue
   return None
  plan=delta.get('plan')
  if previous is not None and (plan is None or plan['keys']!=previous[0]):return None
  if plan is None:return products,None
  if build_selected is None:return None
  result=quick._build_library_pages(build_selected,local,plan['keys'],check)
  if result.get('status')=='stopped' and result.get('stop_kind')=='time-budget':
   raise _DeltaBudget('native-time')
  if result.get('status')=='passed':
   if previous is not None:
    result=dict(result,built=result.get('built',0)+previous[1],targeted_rechecks=1)
   return quick._register_library_delta(products,plan,result.get('added_rows')),result
  # A final file-pin failure can leave complete new pairs on disk. Replay the
  # same interval and let the builder admit the exact pairs again under fresh
  # pins. A different key, changed bytes or another failure still refuses.
  if result.get('error')!='new request changed during preparation':return None
  previous=plan['keys'],result.get('built',0)
 return None


def _record_selection(manifest,sha,recipes,output,check):
 """Extract exact lines from the checked dispatch, preserving its order."""
 from game_pso_queue import MAX_LINE
 from quick_restart_preparation import MAX_PSO_DELTA_BYTES,MAX_PSO_DERIVED_BYTES,HEX64
 wanted=set(recipes)
 if not wanted or len(wanted)!=len(recipes) or not all(map(HEX64.fullmatch,wanted)):
  raise ValueError('invalid request recipe set')
 raw,_=checked_bytes(manifest,limit=MAX_PSO_DELTA_BYTES+MAX_PSO_DERIVED_BYTES,expected=sha)
 selected=hashlib.sha256();seen=set()
 with output.open('xb') as target:
  for line in raw.splitlines(keepends=True):
   check()
   if len(line)>MAX_LINE or not line.endswith(b'\n'):raise ValueError('invalid request line')
   recipe=json.loads(line)['recipe_blob_identity']
   if recipe in seen:raise ValueError('ambiguous request recipe')
   seen.add(recipe)
   if recipe in wanted:
    target.write(line);selected.update(line)
 if not wanted<=seen:raise ValueError('request outside dispatch')
 return selected.hexdigest()


def _record_complete(report,sha,n):
 return (report.get('cycle_stage')=='done' and report.get('index_complete') is True
     and report.get('manifest_sha256')==sha and report.get('not_visited')==0
     and report.get('rejected')==0 and report.get('index_rejected')==0
     and report.get('recorded')==n and report.get('unique_units')==n)


def _run_warm_queue(**config):
 """A stopped or timed-out worker must never trigger a larger retry."""
 result=_run_required_queue(**config)
 if result.get('status')in('stopped','failed-protection'):
  phase='selected PSO preparation' if config.get('selected') else 'game PSO repair'
  raise RuntimeError(phase+' stopped: '+str(result.get('error','unspecified stop')))
 if result.get('budget_deferred'):raise _DeltaBudget('native-time')
 return result


def _coverage_counts(report):
 body=report['completion_coverage']['body']
 return {k:body[k]for k in('required','scheduled_reused','native_hits','native_built')}


def _verified_required(report,count,sha):
 from game_pso_queue import verified_completion_schedule
 return verified_completion_schedule(report) and report['unique_units']==count and report['manifest_sha256']==sha


def _prepare_new_keys(*,schedule,project,runtime_profile,component,gpu,cohort,environment,options,check,runner,backend,configure_capture):
 """Prepare only the journal-selected keys and publish after original replay."""
 import shutil
 import quick_restart_preparation as quick
 from incremental_file_hashes import stat_stamp
 from launcher_runtime_profile import work
 from startup_change_journal import checkpoint,unchanged
 job=None;keep=False;phase='binding';accepted=False
 try:
  keys=schedule['_warm_pso_delta'];context=schedule['context'];products=schedule['products'];source=schedule['source']
  captures=set(schedule.get('_warm_pso_captures',keys))
  build_selected=schedule.get('_warm_pso_library_builder')
  if (type(schedule)is not quick._WarmSchedule or not 0<len(keys)<=len(captures)<=quick.MAX_LOCAL_ADDITIONS
      or schedule['binding']['value']['cohort']!=cohort or source['scope']!=quick.source_scope(schedule['binding'])
      or not quick._optional_current(products['scope']) or not unchanged(source['journal'],source['scope']['roots'])):
   return None
  root=work(project,runtime_profile)
  scratch=root/('game-pso-launch-'+str(time.time_ns()));scratch.mkdir(mode=0o700);job=scratch
  manifest=job/'selected-keys.jsonl'
  phase='candidate-pages'
  geometry=[]
  candidates,candidate_sha=_selected_pages(gpu,component['native_layout'],keys,manifest,check,geometry=geometry)
  # Match full preparation. A GS proof covers its exact captured key,
  # never an extra variant with a substituted shader stage.
  phase='selected-modules'
  selected_static=_selected_static_variants(context,candidates,gpu,check)
  del candidates
  if geometry:
   phase='geometry-inputs'
   with preparation_phase(phase):
    manifest,candidate_sha=_selected_geometry(context,geometry,manifest,candidate_sha,project=project,
        gpu=gpu,component=component,cohort=cohort,environment=environment,runtime_profile=runtime_profile,check=check)
  static=None;runtime_records=context.get('static_runtime_records');dispatch=None
  if selected_static is not None:
   phase='static-variant-inputs'
   from launcher_static_variants import prepare_delta
   with preparation_phase('static-variant-inputs'):
    static,runtime_records=prepare_delta(*selected_static,saved=runtime_records,gpu=gpu,component=component,
        cohort=cohort,environment=environment,runtime_profile=runtime_profile,check=check)
   if static['status']!='prepared':return None
   if static['recipes']:dispatch=job/'selected-with-variants.jsonl'
  stage_count=len(captures.difference(keys))
  allow_new=selected_static is not None or stage_count>0
  del selected_static
  phase='manifest-merge'
  merged,selected,selected_sha=_extend_required_manifest(context['required_manifest'],manifest,job/'candidates.jsonl',
      work=root,check=check,selected_sha=candidate_sha,allow_unprepared=allow_new,
      derived=static['manifest']if dispatch is not None else None,dispatch=dispatch)
  manifest=dispatch or manifest
  additions=dict(quick._pso_addition_rows(products))
  previous=len(additions)
  captured={}
  for row in selected:
   refs=[row['key']['reference']]
   for stage in row['stages']:refs.extend((stage['metadata'],stage['spirv']))
   for ref in refs:
    name=ref['path']
    if name not in captures:continue
    if name in captured:
     if captured[name]!=ref:return None
     continue
    captured[name]=ref
    path=Path(name);s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_nlink!=1 or s.st_mode&0o022:return None
    additions[str(path)]=['file',ref['sha256'],ref['bytes'],s.st_mode,s.st_uid,s.st_gid]
  if set(captured)!=captures or len(additions)!=len(captures)+previous:return None
  updated=dict(products,pso_additions=additions)
  quick._pso_addition_rows(updated)
  artifact=quick.directory(gpu/'cache/CUSA03173/metal')
  def run(*,record_manifest=None):
   record=record_manifest is not None
   return _run_warm_queue(project=project,runtime_profile=runtime_profile,component=component,manifest=record_manifest if record else manifest,
       cohort=cohort,gpu=gpu,artifact=artifact,environment=environment,options=options,check=check,
       runner=runner,selected=True,record=record,repair_local=schedule['local'])
  phase='selected-libraries'
  library=schedule.get('_warm_library_delta')
  if schedule.get('_warm_pso_library_pending'):
   initial=_prepare_pso_libraries(updated,context,source,schedule['local'],build_selected,check)
   if initial is None:return None
   updated,library=initial
  # Captured keys already had a chance to record their requests at runtime.
  # Only newly derived recipes need discovery up front. A genuine late miss
  # gets one targeted record pass and one complete revalidation, never a loop.
  request_counts={}
  def record_and_build(recipes,reason):
   nonlocal updated,library,phase
   phase='record-'+reason
   subset=job/('record-'+reason+'.jsonl')
   sha=_record_selection(manifest,selected_sha,recipes,subset,check)
   recorded=run(record_manifest=subset)
   if not _record_complete(recorded,sha,len(recipes)):return False
   request_counts[reason]=len(recipes)
   phase='libraries-'+reason
   rebuilt=_prepare_pso_libraries(updated,context,source,schedule['local'],build_selected,check)
   if rebuilt is None or (reason=='late' and rebuilt[1] is None):return False
   updated,new_libraries=rebuilt
   if new_libraries is not None:
    if library is None:library=new_libraries
    else:
     counters=('requests','request_tree_scans','built','skipped','reused_products','targeted_rechecks')
     library={key:library.get(key,0)+new_libraries.get(key,0)for key in counters if key in library or key in new_libraries}
   return True
  if build_selected is not None and len(selected)>len(keys):
   derived=[row['recipe_blob_identity'] for row in selected[len(keys):]]
   if not record_and_build(derived,'derived'):return None
  phase='native-pages'
  report=run()
  if (build_selected is not None and report.get('status')=='partial'
      and report.get('source_late_deferred',0)>0 and not report.get('rejected',0)):
   late=report.get('source_late_recipes')
   if late is None and len(selected)==1:late=[selected[0]['recipe_blob_identity']]
   if (not isinstance(late,list) or len(late)!=report['source_late_deferred']
       or not record_and_build(late,'late')):return None
   phase='native-recheck'
   report=run()
  if (not _verified_required(report,len(selected),selected_sha)
      or not quick.registered_local(schedule['local'],check)):
   return None
  pointers={}
  phase='native-output-verification'
  outputs,pins=_selected_native_outputs(artifact,selected,report,products['scope'],check,recipe_pointers=pointers,work=root)
  phase='product-replay'
  post={}
  if (not unchanged(source['journal'],source['scope']['roots'])
      or not quick._products_current(updated,context,check,checkpointed=post) or not post):
   return None
  token=checkpoint(post['journal'])
  if token is None:return None
  if any(stat_stamp(path.lstat())!=pin for path,pin in pins.items()):return None
  updated=dict(updated,pso_additions={**additions,**outputs})
  quick._pso_addition_rows(updated)
  updated=quick._product_journal(updated,token)
  # Old offsets stay valid because the previous manifest is an exact prefix.
  indexed=_merge_recipe_locators(context,_selected_recipe_ranges(manifest,selected_sha,merged,pointers),append=True)
  current=dict(context,required_manifest=merged,required_native_recipes=indexed)
  if static is not None:current['static_runtime_records']=runtime_records
  proof=quick._confirmed_static_context(current,gpu,updated)
  ready=quick._WarmSchedule({k:v for k,v in schedule.items()
      if k not in ('_warm_pso_delta','_warm_pso_captures','_warm_pso_library_builder','_warm_pso_library_pending')},proof)
  ready.update(context=quick._Context(current,proof),products=updated,_warm_pso_extended=True)
  phase='warm-publication'
  keep=True # The warm publication may retain this manifest.
  resumed=quick.resume_warm(schedule=ready,gpu=gpu,component=component,backend=backend,cohort=cohort,check=check,
      configure_capture=configure_capture,runtime_profile=runtime_profile)
  if resumed is None:return None
  schedule.update(context=ready['context'],products=ready['products'])
  delta=dict(keys=len(keys),previous_required=context['required_manifest']['required'],combined_required=merged['required'])
  if 'prepare_pages' in report:
   delta['recorded_recipes']=request_counts
   from game_pso_candidates import MAX_SELECTED_KEYS
   delta.update(candidate_pages=(len(keys)+MAX_SELECTED_KEYS-1)//MAX_SELECTED_KEYS,
      native_pages=report['prepare_pages'],max_page_items=report['max_page_items'],
      selected_recipes=len(selected),resumed=report.get('resumed_collection',False))
  if geometry:delta['geometry_verified']=len(geometry)
  if stage_count:delta['stage_files']=stage_count
  if library is not None:delta['libraries']={k:library[k] for k in ('requests','request_tree_scans','built','skipped','reused_products','targeted_rechecks') if k in library}
  if static is not None:delta['static_variants']=dict(candidates=static['candidates'],selected_recipes=len(selected)-len(keys),
      seconds=static['elapsed_seconds'],**static['counts'])
  accepted=True
  return dict(resumed,status='required-keys-prepared',preparation=report,
      completion_coverage_counts=_coverage_counts(report),
      pso_delta=delta)
 except _DeltaBudget as error:
  phase='budget-'+str(error)
  # Timeouts can make progress on retry. Fixed byte limits need a new base.
  if str(error)=='native-time':return dict(status='pso-delta-pending',reason=phase)
  return None
 except InterruptedError:raise
 except(OSError,ValueError,KeyError,TypeError):return None
 finally:
  if not accepted:
   if type(schedule)is quick._WarmSchedule:schedule['_delta_stop']=phase
   try:print('Metal incremental preparation stopped at '+phase,flush=True)
   except OSError:pass
  if job is not None and not keep:shutil.rmtree(job,ignore_errors=True)


def _repair_subset(manifest,failed,context,scope,artifact,run,check):
 """No whole-queue dispatch when every failed native key has a recipe."""
 from tempfile import TemporaryDirectory
 try:
  with TemporaryDirectory(prefix='game-pso-repair-',dir=manifest.parent.parent) as scratch:
   selected=Path(scratch)/'repair.jsonl'
   subset=_select_repair_recipes(manifest,selected,failed,context.get('required_native_recipes'),check)
   if subset is None:return None
   units,sha,pointers=subset
   report=run(selected,repair=True)
   if not _verified_required(report,len(units),sha):return None
   observed={}
   outputs,pins=_selected_native_outputs(artifact,units,report,scope,check,recipe_pointers=observed)
   if not pointers<=observed.keys():return None
   return (report,{name:row for name,row in outputs.items() if _recovery_pointer(name) in pointers},
           {path:pin for path,pin in pins.items() if _recovery_pointer(path) in pointers})
 except InterruptedError:raise
 except(OSError,ValueError,KeyError,TypeError):return None


def _repair_required_queue(*,schedule,project,runtime_profile,component,gpu,cohort,environment,options,check,runner,backend,configure_capture):
 """Reuse the original completed queue only for independently fenced outputs.

 The SAME queue runner owns recipe/input/ABI/native checks and repair. A missing
 queue, changed source/input, failed recipe or incomplete repair falls back to
 ordinary discovery; this scheduling route is never an artifact authority.
 """
 from launcher_runtime_profile import work
 import quick_restart_preparation as quick
 from startup_change_journal import unchanged
 from warm_product_inventory import rows
 from game_pso_queue import fingerprint
 from incremental_file_hashes import stat_stamp
 try:
  failed=schedule.get('_warm_native_recovery')
  if not isinstance(failed,list)or not 0<len(failed)<=64 or any(not isinstance(p,str)for p in failed):return None
  context=schedule['context'];reference=context['required_manifest']
  root=work(project,runtime_profile)
  manifest=_required_manifest_path(reference,root)
  manifest_pin=stat_stamp(manifest.lstat())
  if (fingerprint(manifest,lambda:check(force=True))!=reference['sha256']
      or stat_stamp(manifest.lstat())!=manifest_pin):return None
  source=schedule['source'];products=schedule['products']
  if schedule['binding']['value']['cohort']!=cohort or source['scope']!=quick.source_scope(schedule['binding'])or not quick._optional_current(products['scope']):return None
  if not unchanged(source['journal'],source['scope']['roots']):return None
  recoverable=set();product_checkpoint={}
  if not quick._products_current(products,context,check,recoverable=recoverable,checkpointed=product_checkpoint):return None
  confirmed=dict(products,journal=product_checkpoint['journal'])if product_checkpoint else products
  proof=quick._confirmed_static_context(context,gpu,confirmed)
  quick._context(context,gpu,check,static_proof=proof)
  failed=sorted(set(failed)|recoverable)
  if len(failed)>64:return None
  failed_rows={}
  additions=quick._pso_addition_rows(products)
  with rows(products['files'],context,check,lazy=True)as inventory:
   def lookup(name):
    return additions[name] if name in additions else inventory.get(name)
   for path in failed:
    row=quick._native_recovery_row(path,products['scope'],lookup)
    if not quick._repairable_native_output(path,products['scope'],row):return None
    failed_rows[path]=row
  artifact=gpu/'cache'/'CUSA03173'/'metal';quick.directory(artifact)
  subset_started=False
  def run(queue,*,repair=False):
   nonlocal subset_started
   if repair:subset_started=True
   config=dict(project=project,runtime_profile=runtime_profile,component=component,
       manifest=queue,cohort=cohort,gpu=gpu,artifact=artifact,environment=environment,options=options,
       check=check,runner=runner,repair=repair)
   result=_run_warm_queue(**config,repair_local=schedule['local'] if repair else None)
   if repair and result.get('status')=='partial' and result.get('repair_local_environment_reused')is True:
    # A missing local library or lost interval proof may still be recoverable
    # by the ordinary builder. Retry the same bounded recipe selection.
    result=_run_warm_queue(**config)
   return result
  indexed_repair=_repair_subset(manifest,failed,context,products['scope'],artifact,run,check)
  subset=indexed_repair is not None
  if subset:
   report,outputs,pins=indexed_repair
  else:
   if (stat_stamp(manifest.lstat())!=manifest_pin
       or not unchanged(source['journal'],source['scope']['roots'])):return None
   if subset_started and not quick._products_current(products,context,check,recoverable=set()):return None
   report=run(manifest)
   if not _verified_required(report,reference['required'],reference['sha256']):return None
  if (stat_stamp(manifest.lstat())!=manifest_pin or not unchanged(source['journal'],source['scope']['roots'])
      or not quick.registered_local(schedule['local'],check)):return None
  # The pre-repair journal can already include the failed event. Explicitly
  # re-read every failed pointer/archive before removing the recovery marker.
  for path,row in failed_rows.items():
   current=quick._native_pipeline_output(path,products['scope'],row,check)
   if current is False or current is None and list(quick.file_sha(path,check))!=row[1:3]:return None
  ready={k:v for k,v in schedule.items()if k!='_warm_native_recovery'}
  registered=0
  if subset:
   if any(stat_stamp(path.lstat())!=pin for path,pin in pins.items()):return None
   current_outputs={**additions,**outputs}
   if len(current_outputs)<=quick.MAX_LOCAL_ADDITIONS:
    updated=dict(products,pso_additions=current_outputs)
    quick._pso_addition_rows(updated)
    ready.update(products=updated,_warm_pso_repaired=True)
    registered=len(outputs)
  else:
   known=_completed_native_keys(report,root,check)
   indexed=_index_required_manifest(manifest,reference['sha256'],known,check) if known else None
   if indexed:
    for name in failed:
     pointer=_recovery_pointer(name);key=Path(pointer).stem
     if key in indexed:indexed[pointer]=indexed[key]
    context=dict(context,required_native_recipes=_merge_recipe_locators(context,indexed))
    ready.update(context=context,_warm_pso_repaired=True)
  reused=quick.resume_warm(schedule=ready,gpu=gpu,component=component,backend=backend,cohort=cohort,check=check,configure_capture=configure_capture,runtime_profile=runtime_profile,recovered_native_rows=failed_rows)
  if reused is None:return None
  return dict(status='required-artifacts-repaired',preparation=report,capture_environment=reused['capture_environment'],
      completion_coverage_counts=_coverage_counts(report),
      native_recovery=dict(outputs=len(failed),original_required_queue_reused=True,source_catalogue_modules_rescanned=False,
          full_required_queue_invoked=not subset,affected_recipes=report['unique_units'] if subset else None,
          covered_recipes=reference['required'],
          replacement_outputs_registered=registered if reused['source_history_checkpointed'] else 0),
      _restart_context=ready['context'],runtime_cache_import_allowed=False,original_arguments_preserved=True)
 except _DeltaBudget as error:
  if str(error)=='native-time':return dict(status='pso-delta-pending',reason='repair-native-time')
  return None
 except InterruptedError:raise
 except(OSError,ValueError,KeyError,TypeError):return None


def prepare(*,project,execution_root,arguments,environment,cohort,options,observe,
            runner=None,component_loader=None,candidate_builder=build,toolchain_probe=None,prepared_inputs=None,
            catalogue_prepare=None,module_prepare=None,capture_configure=None,source_view_prepare=None,restart_binding=None,runtime_profile=None,resume_only=False,warm_schedule=None):
 from launcher_runtime_profile import kw,work
 project=Path(project).resolve(strict=True)
 if execution_root is None:return dict(status='unavailable',reason='packaged PSO component unavailable')
 stage=Path(execution_root).resolve(strict=True)
 if component_loader is None:
  # Selected module preparation verifies the actual worker via
  # coherent_component before using it. Ordinary hits need no worker.
  component=load(stage,verify_module_worker=not resume_only,**kw(runtime_profile))
 else:component=component_loader(stage,**kw(runtime_profile))
 if component is None:return dict(status='unavailable',reason='packaged PSO component unavailable')
 from local_aot_policy import available_toolchain
 if not resume_only and not (toolchain_probe or available_toolchain)():return dict(status='source-fallback',reason='toolchain-unavailable')
 # Verify selected original renderer loads the SAME final packaged DSO; a mere
 # independently valid worker/library pair is insufficient for this launch.
 from warm_archive_manifest import resolve_gpu_identity
 selected=resolve_gpu_identity(Path(environment['BB_GPU_PROCESS']),stage,**({'code_owners':(0,os.getuid())}if runtime_profile is not None else{}))
 if selected['library_sha256']!=component['library_sha256']:raise ValueError('selected renderer/preparation DSO mismatch')
 gpu=Path(environment['BB_GPU_USER_DIR']).resolve(strict=True)
 if runtime_profile is not None:runtime_profile.work(project);runtime_profile.gpu(gpu)
 elif not gpu.is_relative_to(project/'state')or gpu==project/'state':raise ValueError('isolated selected GPU root required')
 from launcher_runtime_profile import preparation_memory_policy
 health=StartupHealth(observe,preparation_memory_policy(runtime_profile));check=health.check
 check(force=True)
 if restart_binding is not None or warm_schedule is not None:
  if capture_configure is None:
   from prepare_fetch_capture_receipt import configure_capture as capture_configure
  common=dict(gpu=gpu,component=component,backend=selected['library'],cohort=cohort,
      check=check,configure_capture=capture_configure)
  reused=None
  if restart_binding is not None:
   from quick_restart_preparation import resume
   reused=resume(bound=restart_binding,environment=environment,**common,**kw(runtime_profile))
  if reused is None and warm_schedule is not None:
   # The planner rejects simultaneous additions and repairs. Neither selection
   # can be resumed as an ordinary hit before its native evidence is complete.
   delta=bool(warm_schedule.get('_warm_pso_delta'))
   repair=bool(warm_schedule.get('_warm_native_recovery'))
   if delta!=repair:
    dispatch=_prepare_new_keys if delta else _repair_required_queue
    reused=dispatch(schedule=warm_schedule,project=project,runtime_profile=runtime_profile,
        environment=environment,options=options,runner=runner,**common)
   elif not delta:
    from quick_restart_preparation import resume_warm
    reused=resume_warm(schedule=warm_schedule,**common,**kw(runtime_profile))
  if reused is not None:
   check(force=True);return reused
 if resume_only:return None
 run=work(project,runtime_profile)/('game-pso-launch-'+str(time.time_ns()));run.mkdir(mode=0o700)
 # Default source preparation precedes cache enumeration, including a fresh
 # install with no shader-cache records. Keep original app0/arguments unchanged.
 if prepared_inputs is None:
  catalogue_scoped=runtime_profile is not None and component.get('catalogue_scoped_source_schema')==1
  if source_view_prepare is None:
   from launcher_source_view import prepare_automatic_source
   def source_view_prepare(**values):return prepare_automatic_source(catalogue_scoped=catalogue_scoped,**values)
  from launcher_source_view import SnapshotUnavailable
  try:
   with preparation_phase('source-view'):
    source_view=source_view_prepare(project=project,gpu_root=gpu,stage=stage,
        arguments=arguments,environment=environment,check=check,**kw(runtime_profile))
  except SnapshotUnavailable as error:
   return dict(status='source-fallback',reason='APFS source snapshot unavailable',
               source_view=dict(status='unavailable',errno=error.errno),original_arguments_preserved=True)
  if catalogue_prepare is None:
   from launcher_game_catalog import prepare as catalogue_prepare
  projection={}
  if 'source_kind' in source_view:
   if not catalogue_scoped:raise ValueError('catalogue projection requires actual worker support')
   projection['source_projection']=source_view
  check(force=True)
  with preparation_phase('static-catalog'):
   prepared_inputs=catalogue_prepare(project=project,gpu_root=gpu,game_root=source_view['game_root'],
       source_root=component['source_root'],cohort=cohort,check=check,**kw(runtime_profile),**projection)
  check(force=True)
  retain_source=source_view.get('_retain_catalogue_source')
  if retain_source is not None:
   retain_source(prepared_inputs.pop('_retained_source',None))
  prepared_inputs['report']['source_view']=source_view['report']
 # Use the admitted original SFO reader on the byte-equal canonical snapshot.
 # The actual final exec still receives the untouched original mod view.
 title_arguments=list(arguments)
 if prepared_inputs.get('game_root')is not None:
  title_arguments[title_arguments.index('--app0')+1]=str(prepared_inputs['game_root'])
 title=title_id(title_arguments,stage,project,**kw(runtime_profile))
 catalogue_report=prepared_inputs.get('report',dict(status='external-internal-test-context'))
 capture_environment={};capture_report=dict(status='unavailable',reason='packaged capture capability unavailable')
 if component.get('automatic_capture_schema')==1:
  if capture_configure is None:
   from prepare_fetch_capture_receipt import configure_capture as capture_configure
  capture_root=gpu/'automatic-game-inputs'/('runtime-'+cohort)
  capture_root.mkdir(mode=0o700,parents=True,exist_ok=True)
  with preparation_phase('capture-receipt'):
   capture_report=capture_configure(root=capture_root,game_root=prepared_inputs['game_root'],
       catalog=prepared_inputs['catalog'],index=prepared_inputs['index'],
       backend=Path(selected['library']),runtime_source_root=component['source_root'],**({'code_owners':(0,os.getuid())}if runtime_profile is not None else{}))
  expected_capture={'BB_FETCH_CAPTURE_ROOT':str(capture_root),'BB_FETCH_CAPTURE_GAME_ROOT':str(prepared_inputs['game_root'])}
  if capture_report.get('status')=='configured'and capture_report.get('capture_environment')==expected_capture:
   capture_environment=expected_capture;prepared_inputs['capture_root']=capture_root
  else:
   # A refused local receipt publication does not block generic/PSO preparation
   # or the ordinary dynamic compiler, and cannot lend a stale root to typed
   # source replay. Actual game/code validation exceptions still propagate.
   prepared_inputs.pop('capture_root',None)
 manifest=run/'candidates.jsonl'
 with preparation_phase('candidate-scan'):
  summary=candidate_builder(gpu_root=gpu,title_id=title,layout=component['native_layout'],output=manifest,check=check)
 summary['automatic_static_inputs']=catalogue_report
 summary['automatic_runtime_capture']={k:v for k,v in capture_report.items()if k!='capture_environment'}
 if not summary['complete']:return dict(status='deferred',reason='incomplete automatic candidate scan',scan=summary,
                                       capture_environment=capture_environment)
 if module_prepare is None:
  from launcher_game_modules import prepare as module_prepare
 with preparation_phase('module-inputs'):
  module_inputs=module_prepare(prepared_inputs,project=project,
      caches=[Path(r['cache'])for r in summary.get('cache_inventory_audits',[])],
      component=component,cohort=cohort,check=check,environment=environment,
      selected_renderer=Path(environment['BB_GPU_PROCESS']),backend_root=stage,
      candidate_manifest={'path':str(manifest),'sha256':summary['manifest_sha256'],'records':summary.get('records')},**kw(runtime_profile))
 prepared_inputs['static_runtime_records']=module_inputs.get('static_variants',{}).get('runtime_records')
 check(force=True)
 summary['automatic_modules']={k:v for k,v in module_inputs.items()if k not in('geometry_resolver','cache_root')}
 # A stable owned recipe is admitted only after this same-build controller's
 # native capability, load edge and complete input/result checks have succeeded.
 if module_inputs.get('geometry_resolver')is not None:
  prepared_inputs={**prepared_inputs,'geometry_resolver':module_inputs['geometry_resolver'],
                   'cache_root':module_inputs['cache_root']}
 # The source/index controller owns module preparation and producer admission.
 # Keep its resolved GS records in the original queue and native worker flow.
 resolver=prepared_inputs.get('geometry_resolver')if prepared_inputs else None
 if resolver is not None:
  from game_pso_geometry_adapter import augment_manifest
  combined=run/'candidates-owned.jsonl'
  with preparation_phase('geometry-inputs'):
   geometry=augment_manifest(manifest,combined,layout=component['native_layout'],resolver=resolver,cache_root=prepared_inputs['cache_root'],check=check)
  manifest=combined;summary['geometry_source_adapter']=geometry;summary['eligible']+=geometry['admitted'];summary['excluded']-=geometry['admitted']
  with manifest.open('rb')as stream:summary['manifest_sha256']=hashlib.file_digest(stream,'sha256').hexdigest()
  family='geometry-owned-source-existing-native-chain';summary.setdefault('eligible_by_family',{})[family]=geometry['admitted']
 else:summary['geometry_source_adapter']=dict(status='not-provided',admitted=0)
 variants=module_inputs.get('static_variants',{})
 if variants.get('recipes',0):
  from launcher_static_variants import append_manifest
  combined=run/'candidates-static-variants.jsonl'
  with preparation_phase('static-variant-inputs'):
   added=append_manifest(manifest,variants['manifest'],combined,check)
  manifest=combined;summary['eligible']+=added;summary['records']=summary.get('records',0)+added
  summary['static_variant_complete_inputs']=added
  with manifest.open('rb')as stream:summary['manifest_sha256']=hashlib.file_digest(stream,'sha256').hexdigest()
 if summary['eligible']==0:
  result=dict(status='empty',scan=summary,capture_environment=capture_environment)
  # An exhaustively scanned empty anticipatory queue has no PSO to prewarm.
  # This hint carries no native-ready claim; the original publisher still
  # checks Local/final guards and the strict context before atomic publication.
  if restart_binding is not None and summary['complete']is True and capture_report.get('status')=='configured'and capture_environment=={
      'BB_FETCH_CAPTURE_ROOT':str(capture_root),'BB_FETCH_CAPTURE_GAME_ROOT':str(prepared_inputs['game_root'])}:
   from quick_restart_preparation import pending
   try:result['_restart_context']=pending(prepared_inputs)
   except InterruptedError:raise
   except(ValueError,OSError,KeyError,TypeError):pass
  return result
 # This exact directory is ShaderCompiler::DefaultCacheDir / PsoCache cache_dir,
 # NOT a developer-created test artifact directory.
 artifact=gpu/'cache'/title/'metal';artifact.mkdir(parents=True,exist_ok=True)
 if artifact!=artifact.resolve(strict=True):raise ValueError('linked original renderer cache_dir')
 report=_run_required_queue(project=project,runtime_profile=runtime_profile,component=component,manifest=manifest,cohort=cohort,gpu=gpu,artifact=artifact,environment=environment,options=options,check=check,runner=runner)
 if report.get('status')in('stopped','failed-protection'):raise RuntimeError('game PSO preparation stopped: '+str(report.get('error','unspecified stop')))
 result=dict(status=report.get('status','failed'),scan=summary,preparation=report,artifact_cache_dir=str(artifact),title_id=title,
             runtime_cache_import_allowed=False,original_arguments_preserved=True,capture_environment=capture_environment,
             startup_health=dict(health.stats))
 actual_verified=report.get('status')=='completed' and report.get('full_manifest_preparation_verified')is True
 unchanged_schedule=(report.get('status')=='unchanged-schedule-reused' and report.get('persistent_schedule_reused')is True
                     and report.get('previous_actual_native_verification')is True and report.get('runtime_full_key_and_artifact_checks_retained')is True)
 recipe_schedule=report.get('recipe_schedule',{})
 from game_pso_queue import verified_completion_schedule
 current_coverage=verified_completion_schedule(report)
 if current_coverage:
  result['completion_coverage_counts']=_coverage_counts(report)
 required_count=report.get('unique_units')
 if 'unique_units'not in report and unchanged_schedule:
  # Original aggregate reuse reports its already-verified recipe count as
  # completed, not unique_units. Retain that count for local repair's manifest
  # reference; this does not invent a new queue/coverage/native-ready claim.
  required_count=report.get('completed')
 required_schedule=(report.get('status')=='completed'and report.get('required_preparation_complete')is True
     and type(required_count)is int and required_count>0
     and all(type(recipe_schedule.get(k))is int and recipe_schedule[k]>=0 for k in('reused','published'))
     and recipe_schedule['reused']+recipe_schedule['published']==required_count)
 if restart_binding is not None and (actual_verified or unchanged_schedule or required_schedule or verified_mixed_schedule(report)or current_coverage) and capture_environment:
  from quick_restart_preparation import pending
  try:
   context=pending(prepared_inputs)
   if type(required_count)is int and required_count>0:
    expected=summary['manifest_sha256']
    observed=_completed_native_keys(report,run.parent,check)
    check(force=True)
    indexed=_index_required_manifest(manifest,expected,observed,check)
    check(force=True)
    if indexed is not None:
     context['required_manifest']=dict(schema=1,path=str(manifest),sha256=expected,required=required_count)
     if indexed:context['required_native_recipes']=indexed
   result['_restart_context']=context
  except InterruptedError:raise
  except(ValueError,OSError,KeyError,TypeError):pass
 return result
