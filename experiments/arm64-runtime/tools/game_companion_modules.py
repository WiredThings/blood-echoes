"""Typed full-companion preparation inside the original automatic module phase.

Native code alone decodes the companion, source receipt and typed specialization.
Python never guesses V#, reads old Info, or confuses a blob locator with perm_hash.
"""
from pathlib import Path
import collections,hashlib,json,os,re,secrets,stat,time
from complete_pipeline_inputs import directory,digest,file_sha
from game_module_inputs import need
from game_pso_owned_audit import checked_bytes,metadata_sections
from prepare_game_psos import new_bytes
from startup_change_journal import query,unchanged

def progress_items(kind,items,total=None):
 """Report completed items, including skipped candidates. Never scan for a total."""
 if total is None:total=len(items)
 if not total:
  yield from items
  return
 def emit(done):
  try:print('Metal preparation work: '+json.dumps(dict(kind=kind,done=done,total=total)),flush=True)
  except (OSError,ValueError):pass
 emit(0)
 last=time.monotonic()
 for done,item in enumerate(items,1):
  yield item
  now=time.monotonic()
  if done==total or now-last>=0.75:
   emit(done);last=now

MAX_TARGET_SPECS=64
MAX_SHARED_PRODUCT_CASES=512
MAX_SHARED_PRODUCT_HISTORIES=16

FIELDS=('companion_key','input_integrity_sha256','program_hash','hardware_stage','logical_stage','permutation','permutation_hash','reference_origin','canonical_spec_sha256','code_sha256','observed_spirv_sha256','observed_spirv_bytes')
def association_key(f,profile_sha):
 return(f['program_hash'],f['hardware_stage'],f['logical_stage'],f['permutation_hash'],f.get('observed_spirv_sha256',f.get('spirv_sha256')),profile_sha)
def stage_key(unit,stage):
 return(stage['program_hash'],stage['hardware_stage'],stage['logical_stage'],stage['permutation_hash'],stage['spirv']['sha256'],unit['profile']['reference']['sha256'])

def target_product_key(f,target_specs):
 """An already-proved target product, NOT equivalence of captured sources.

 Keep the original full source UID and receipt. A different capture locator,
 origin or snapshot digest need not be compiled when a previously validated
 source already produces exactly this code/spec/SPIR-V for the current target.
 """
 return tuple(f[k]for k in ('program_hash','hardware_stage','logical_stage','permutation',
  'permutation_hash','canonical_spec_sha256','code_sha256','observed_spirv_sha256','observed_spirv_bytes'))+(tuple(sorted(target_specs)),)

def compiler_contract(component):
 domains=component.get('native_compilation_domains')
 if domains is None:return None
 from compilation_domains import native_domains
 from game_pso_progress_identity import layout_abi_identity
 native_domains(domains,library=component['library_sha256'],worker=component['worker_sha256'],
  module=component['module_consumer_sha256'],abi=layout_abi_identity(component['native_layout']))
 return dict(schema=1,kind='typed-companion-compilation-v1',module=domains['module'],serialization_abi=domains['serialization_abi'])

def compiler_inputs(component,*,consumer_key='consumer'):
 contract=compiler_contract(component)
 return dict(module_compilation=contract)if contract is not None else{consumer_key:component['module_consumer_sha256'],'library':component['library_sha256']}

def verified_entry(entry,*,profile_sha,component,nonce,cohort,game_root):
 raw,_=checked_bytes(Path(entry['packet']),limit=256*1024,expected=entry['packet_sha256']);packet=json.loads(raw)
 receipt=json.loads(checked_bytes(Path(entry['receipt']),limit=256*1024,expected=entry['receipt_sha256'])[0])
 # The controller verifies the current consumer/renderer load the same signed
 # DSO bytes. The original packet's path remains provenance, not a compiler ABI.
 contract=compiler_contract(component);saved=entry.get('compilation_contract')
 if saved is not None:
  need(contract is not None and isinstance(saved,dict)and type(saved.get('schema'))is int and
   set(saved)==set(contract)|{'producer_library_sha256'}and
   all(saved.get(k)==v for k,v in contract.items())and
   isinstance(saved['producer_library_sha256'],str)and re.fullmatch('[0-9a-f]{64}',saved['producer_library_sha256'])and
   saved['producer_library_sha256']==packet['selected_backend_sha256'],
   'same witnessed typed compiler and serialization ABI')
 else:need(packet['selected_backend_sha256']==component['library_sha256'],'same actual typed compiler')
 need(packet['game_root']==str(game_root),'same typed game source')
 need(packet['profile']['sha256']==profile_sha,'same typed profile')
 checked_bytes(Path(packet['profile']['path']),expected=profile_sha)
 need(packet['expected']==entry['facts']and entry['source_input_identity']==entry['facts']['input_integrity_sha256'],'original complete typed source identity')
 need(packet['automatic_preparation']==dict(schema=1,nonce=nonce,cohort=cohort),'same typed automatic admission')
 need(entry['target_spec_sha256s']==[r['sha256']for r in packet['target_specs']],'indexed typed target set')
 for ref in packet['target_specs']:checked_bytes(Path(ref['path']),limit=16384,expected=ref['sha256'])
 need(Path(entry['receipt']).parent==Path(entry['spirv']).parent and Path(entry['spirv']).name=='module.spv','same typed output root')
 need(entry['spirv_sha256']==receipt['spirv_sha256'],'indexed typed SPIR-V identity')
 validate_call(0,receipt,Path(entry['spirv']).parent,packet)
 if contract is not None and saved is None:
  # This registration follows the ORIGINAL exact current-code native receipt
  # and complete output validation; no old packet or result is rewritten.
  entry['compilation_contract']={**contract,'producer_library_sha256':packet['selected_backend_sha256']}
 return entry

def validate_call(exit_code,result,output,packet):
 need(type(packet.get('packet_schema'))is int and packet['packet_schema']==(2 if 'source_replay'in packet else 1),'typed companion packet schema')
 need(exit_code==0 and result.get('candidate_only')is True and result.get('companion_contract_schema')==1,'successful typed companion contract')
 need(all(result.get(k)is False for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read','full_final_pso_ready')),'typed companion forbidden state')
 need(result.get('input_packet_sha256')==file_sha(Path(packet['profile']['path']).parent/'packet.json'),'typed packet exact receipt')
 need(result.get('source_compiler_sha256')==packet['selected_backend_sha256'],'typed companion actual selected compiler')
 if 'source_replay'in packet:
  replay=packet['source_replay']
  need(isinstance(replay,dict)and set(replay)=={'schema','producer_receipt_sha256','producer_compiler_sha256','current_companion_root','current_receipt_sha256'}and
   type(replay['schema'])is int and replay['schema']==1,'explicit source replay contract')
  for key in('producer_receipt_sha256','producer_compiler_sha256','current_receipt_sha256'):
   need(isinstance(replay[key],str)and re.fullmatch('[0-9a-f]{64}',replay[key]),'source replay exact identity')
  need(type(result.get('source_replay_schema'))is int and result['source_replay_schema']==1 and
   result.get('source_producer_compiler_sha256')==replay['producer_compiler_sha256']and
   result.get('source_receipt_sha256')==replay['producer_receipt_sha256']and
   result.get('current_receipt_sha256')==replay['current_receipt_sha256'],'original producer and current replay receipt')
  for key in('source_abi_sha256','profile_canonical_sha256','current_source_game_sha256','source_game_sha256'):
   need(isinstance(result.get(key),str)and re.fullmatch('[0-9a-f]{64}',result[key]),'actual replay ABI/profile/game facts')
  need(result.get('current_program_registry_verified')is True,'current selected program registry membership')
  if packet['kind']!='owned-fetch-companion-inventory':
   need(bool(packet['target_specs']),'replay requires complete current targets')
   observed=packet['current_observed_spirv'];need(Path(observed['path']).parent==Path(packet['profile']['path']).parent,'one frozen current replay input root')
   raw,_=checked_bytes(Path(observed['path']),limit=512*1024,expected=observed['sha256'])
   need(observed['sha256']==packet['expected']['observed_spirv_sha256']and len(raw)==observed['bytes']==packet['expected']['observed_spirv_bytes'],'complete current replay observed module')
 if packet['kind']=='owned-fetch-companion-inventory':
  if 'source_replay'in packet:need(result.get('source_inventory_current_target_filtered')is False,'source inventory is unfiltered candidate data')
  need(result.get('status')=='inventoried'and result.get('native_module_compiled')is False and type(result.get('accepted'))is int and 0<=result['accepted']<=8192 and type(result.get('rejected'))is int,'typed bounded inventory result')
  need({p.name for p in output.iterdir()}==({'result.json','inventory.jsonl'}if result['accepted']else{'result.json'}),'only typed inventory outputs')
 else:
  need(result.get('status')=='completed'and all(result.get(k)is True for k in('native_module_compiled','expected_spirv_equal','runtime_after_equal','canonical_specialization_equal','program_base_from_owned_snapshot','current_generated_srt_verified','target_canonical_specs_verified')),'full owned translation gates')
  need('unknown_program_base_rejected_before_use'not in result,'known captured base is not an unknown-base proof')
  facts=result['association'];need(all(facts[k]==packet['expected'][k]for k in FIELDS),'actual runtime stage/perm facts unchanged')
  need(result.get('target_spec_sha256s')==[r['sha256']for r in packet['target_specs']],'all actual target canonical specs proved')
  need(result.get('spirv_sha256')==facts['observed_spirv_sha256']and result.get('spirv_bytes')==facts['observed_spirv_bytes'],'actual generated SPIR-V identity')
  raw,_=checked_bytes(output/'module.spv',expected=facts['observed_spirv_sha256']);need(len(raw)==facts['observed_spirv_bytes'],'actual complete SPIR-V extent')
  raw,_=checked_bytes(output/'canonical-spec.bin',limit=16384,expected=facts['canonical_spec_sha256'])
  need({p.name for p in output.iterdir()}=={'result.json','module.spv','canonical-spec.bin'},'only explicit typed outputs')

def _packet(*,kind,case,profile_ref,capture_root,game_root,component,nonce,cohort):
 inp=case/'input';inp.mkdir(mode=0o700);profile,_=checked_bytes(Path(profile_ref['path']),expected=profile_ref['sha256'])
 return dict(packet_schema=1,kind=kind,candidate_only=True,runtime_cache_import_allowed=False,native_info_srt_allowed=False,companion_root=str(capture_root),game_root=str(game_root),selected_backend=str(component['library']),selected_backend_sha256=component['library_sha256'],profile=new_bytes(inp,'profile.bin',profile),automatic_preparation=dict(schema=1,nonce=nonce,cohort=cohort),constraints=dict(guest_dereference_allowed=False,old_walker_execution_allowed=False,final_runtime_import_allowed=False,require_association=True))

def index_product(index,uid,entry,profile_sha):
 key=digest(list(association_key(entry['facts'],profile_sha)))
 bucket=index.setdefault('companion_required_index',{}).setdefault(key,[])
 if not isinstance(bucket,list):bucket=[];index['companion_required_index'][key]=bucket
 if uid not in bucket:bucket.append(uid)

def _product_fence(entry,packet,gpu,current_refs,current_source,history_by_scope=None):
 """Fresh private read-set proof for a cross-namespace complete product."""
 case=Path(entry['packet']).parent.parent
 paths=[entry['packet'],entry['receipt'],entry['spirv'],Path(entry['spirv']).parent/'canonical-spec.bin',packet['profile']['path']]
 paths.extend(ref['path']for ref in packet['target_specs'])
 if 'source_replay'in packet:paths.append(packet['current_observed_spirv']['path'])
 paths.extend(ref['path']for ref in current_refs)
 need(1<=len(paths)<=2*MAX_TARGET_SPECS+8,'bounded compatible product read set')
 pins={};directories={case,case/'input',case/'output',current_source}
 for raw in paths:
  path=Path(raw);need(path==path.resolve(strict=True)and(path.is_relative_to(case)or path.is_relative_to(gpu/'cache')),'compatible product frozen/current file scope')
  mode=path.lstat();need(stat.S_ISREG(mode.st_mode)and mode.st_uid==os.getuid()and mode.st_nlink==1 and not mode.st_mode&0o022 and mode.st_size>0,'private complete compatible product input')
  pins[str(path)]=_stamp(path);directories.add(path.parent)
 for path in directories:
  mode=path.lstat();need(path==path.resolve(strict=True)and stat.S_ISDIR(mode.st_mode)and mode.st_uid==os.getuid()and not mode.st_mode&0o022,'private compatible product directory')
  pins[str(path)]=_stamp(path)
 if history_by_scope is not None:
  roots=(case.parent,current_source)
  if roots not in history_by_scope and len(history_by_scope)<MAX_SHARED_PRODUCT_HISTORIES:
   history_by_scope[roots]=query(list(roots))
  shared=history_by_scope.get(roots)
  if shared is not None:return pins,roots,shared
 roots=[case,current_source]
 return pins,roots,query(roots)

def _close_product_fence(fence):
 pins,roots,history=fence
 need(all(_stamp(Path(path))==pin for path,pin in pins.items())and unchanged(history,roots),'compatible product changed or history unavailable')

def _close_shared_product_fences(fences,check):
 """Check each original read set before the final shared history fence."""
 stable=set()
 for key,(pins,_,_) in fences.items():
  check()
  try:
   if all(_stamp(Path(path))==pin for path,pin in pins.items()):stable.add(key)
  except OSError:pass
 groups={roots:history for key,(_,roots,history) in fences.items()if key in stable}
 current=set()
 for roots,history in groups.items():
  check()
  if unchanged(history,list(roots)):current.add(roots)
 retry={key for key in stable if fences[key][1] not in current}
 return (fences.keys()-stable)|retry,retry

def required_products(*,context,gpu,root,component,cohort,nonce,profiles,targets,index,required_code,observed_modules,check,validation_products=None,original_publication=False,history_by_scope=None):
 """Query products for CURRENT full targets, not historical capture sources.

 Lookup hints never grant admission: verify original native packet/output, the
 current static code identity, and actual profile/spec/SPIR-V bytes. A different
 readonly source view is provenance when all these witnessed inputs agree.
 """
 from launcher_source_view import catalogue_projection_identity,catalogue_projection_path
 if type(index.get('companion_required_index_schema'))is not int or index['companion_required_index_schema']!=1 or not isinstance(index.get('companion_required_index'),dict):
  index['companion_required_index']={}
  for uid,entry in index.get('companions',{}).items():
   check()
   try:
    packet=json.loads(checked_bytes(Path(entry['packet']),limit=256*1024,expected=entry['packet_sha256'])[0])
    index_product(index,uid,entry,packet['profile']['sha256'])
   except(ValueError,OSError,KeyError,TypeError):continue
  index['companion_required_index_schema']=1
 ready={};source_base=gpu/'automatic-game-inputs/source-views'
 fences={}
 for key,target in targets.items():
  check()
  if key not in required_code or key not in observed_modules or not target:continue
  candidates=index['companion_required_index'].get(digest(list(key)),[])
  if not isinstance(candidates,list):continue
  for uid in candidates[:64]:
   try:
    entry=index['companions'][uid]
    if entry['facts']['code_sha256']!=required_code[key]or not set(target)<=set(entry['target_spec_sha256s']):continue
    current_profile=profiles[key[-1]]
    current=dict(stage=list(key),code_sha256=required_code[key],profile=current_profile,
        observed=observed_modules[key],targets=target,nonce=nonce,cohort=cohort,
        compiler=compiler_contract(component)or component['library_sha256'])
    if not original_publication and validation_products is not None and validation_products.reuse_native('typed-module',entry,current):
     ready[key]=entry;break
    raw,_=checked_bytes(Path(entry['packet']),limit=256*1024,expected=entry['packet_sha256']);packet=json.loads(raw)
    case=Path(entry['packet']).parent.parent
    need(re.fullmatch(r'companion-module-[0-9a-f]{64}-[0-9a-f]{16}',case.name),'registered typed product case')
    if original_publication:
     need(compiler_contract(component)is not None and entry.get('compilation_contract')is not None,'witnessed original compatible typed compiler')
     need(case.parent.parent==gpu/'automatic-game-inputs'and re.fullmatch('[0-9a-f]{64}',case.parent.name),'registered compatible typed product store')
    else:need(case.parent==root,'same registered typed product store')
    if original_publication:
     # The original native packet already froze every consumed compile byte.
     # A retired historical view is provenance, like an old library pathname;
     # it is not consumed by this complete product admission.
     origin=Path(packet['game_root'])
     need(origin.is_absolute()and str(origin)==packet['game_root']and '..'not in origin.parts and
       origin.name=='view','original typed source provenance role')
     if origin.parent.parent!=source_base:catalogue_projection_identity(gpu,origin)
    else:origin=directory(Path(packet['game_root']))
    current_source=directory(Path(context['game_root']))
    for source in((current_source,)if original_publication else(origin,current_source)):
     if source.parent.parent!=source_base:catalogue_projection_path(gpu,source)
     need(source.name=='view'and stat.S_IMODE(source.stat().st_mode)==0o500,'registered readonly typed origin')
    attempt=None;fence=None
    if original_publication:
     histories=history_by_scope if len(fences)<MAX_SHARED_PRODUCT_CASES else None
     fence=_product_fence(entry,packet,gpu,[current_profile,observed_modules[key],*target.values()],current_source,histories)
    if not original_publication and validation_products is not None and origin==current_source:
     paths=[entry['packet'],entry['receipt'],entry['spirv'],Path(entry['spirv']).parent/'canonical-spec.bin',packet['profile']['path']]
     paths.extend(ref['path']for ref in packet['target_specs'])
     if 'source_replay'in packet:paths.append(packet['current_observed_spirv']['path'])
     paths.extend(ref['path']for ref in[current_profile,observed_modules[key],*target.values()])
     attempt=validation_products.begin_native('typed-module',entry,current,paths)
    publication=packet['automatic_preparation']if original_publication else dict(schema=1,nonce=nonce,cohort=cohort)
    need(isinstance(publication,dict)and set(publication)=={'schema','nonce','cohort'}and type(publication['schema'])is int and publication['schema']==1 and
      all(isinstance(publication[k],str)and re.fullmatch('[0-9a-f]{64}',publication[k])for k in('nonce','cohort')),'original typed publication scope')
    verified_entry(entry,profile_sha=key[-1],component=component,nonce=publication['nonce'],cohort=publication['cohort'],game_root=origin)
    if attempt is not None:
     # A just-registered compatibility declaration changes the lookup key,
     # not the captured BEFORE pins used to close full validation below.
     attempt=(validation_products.native_key('typed-module',entry,current),attempt[1],entry)
    for ref in [current_profile,observed_modules[key],*target.values()]:
     need(Path(ref['path']).is_relative_to(gpu/'cache'),'current target from selected runtime cache')
    previous_profile=checked_bytes(Path(packet['profile']['path']),expected=key[-1])[0]
    need(checked_bytes(Path(current_profile['path']),expected=current_profile['sha256'])[0]==previous_profile,'actual current profile equality')
    previous_spirv=checked_bytes(Path(entry['spirv']),expected=entry['spirv_sha256'])[0]
    observed=observed_modules[key]
    need(checked_bytes(Path(observed['path']),expected=observed['sha256'])[0]==previous_spirv,'actual current SPIR-V equality')
    old_specs={ref['sha256']:ref for ref in packet['target_specs']}
    for spec_sha,ref in target.items():
     raw,_=checked_bytes(Path(ref['path']),expected=ref['sha256']);_,sections=metadata_sections(raw,component['native_layout']);section=sections['specialization']
     actual=raw[section['offset']:section['offset']+section['bytes']]
     need(hashlib.sha256(actual).hexdigest()==spec_sha,'current complete target specialization')
     need(actual==checked_bytes(Path(old_specs[spec_sha]['path']),limit=16384,expected=spec_sha)[0],'actual current specialization equality')
    if fence is not None:
     if fence[1][0]==case.parent:fences[key]=fence
     else:_close_product_fence(fence)
    if validation_products is not None:validation_products.record_native(attempt)
    ready[key]=entry;break
   except(ValueError,OSError,KeyError,TypeError):continue
 # An unrelated write under an original namespace may make its broader
 # history inconclusive. Retry just that group's admitted products with the
 # original per-case scope and full byte verification before returning them.
 changed,retry=_close_shared_product_fences(fences,check)
 for key in changed:del ready[key]
 if retry:
  ready.update(required_products(context=context,gpu=gpu,root=root,component=component,
   cohort=cohort,nonce=nonce,profiles=profiles,targets={k:v for k,v in targets.items()if k in retry},
   index=index,required_code=required_code,observed_modules=observed_modules,check=check,
   validation_products=validation_products,original_publication=original_publication))
 return ready

def freeze_target_specs(target,case,component):
 """Freeze only CURRENT complete canonical targets through the original decoder."""
 need(len(target)<=MAX_TARGET_SPECS,'bounded exact target specialization set')
 refs=[]
 for n,(spec_sha,ref)in enumerate(sorted(target.items())):
  raw,_=checked_bytes(Path(ref['path']),expected=ref['sha256'])
  _,sections=metadata_sections(raw,component['native_layout']);spec=sections['specialization']
  need(spec['sha256']==spec_sha,'exact target spec identity')
  refs.append(new_bytes(case/'input',f'target-spec-{n}.bin',raw[spec['offset']:spec['offset']+spec['bytes']]))
 return refs

def completed_entry(path,work,result,facts,component):
 """Index an ORIGINAL successful native call; keep its exact packet and receipt."""
 entry=dict(packet=str(path),packet_sha256=file_sha(path),receipt=str(work/'output/result.json'),
  receipt_sha256=file_sha(work/'output/result.json'),spirv=str(work/'output/module.spv'),
  spirv_sha256=result['spirv_sha256'],target_spec_sha256s=result['target_spec_sha256s'],facts=facts,
  source_input_identity=facts['input_integrity_sha256'],native_typed_companion=True)
 contract=compiler_contract(component)
 if contract is not None:entry['compilation_contract']={**contract,'producer_library_sha256':component['library_sha256']}
 return entry

# These records are source LOOKUP hints, never module-product readiness. Only a
# new current native replay may turn a candidate into an admitted module.
SOURCE_REGISTRY_SCHEMA=2
SOURCE_ROOT_LIMIT=128
SOURCE_DISCOVERY_LIMIT=8192
SOURCE_FACT_LIMIT=8192
SOURCE_TOTAL_FACT_LIMIT=32768
SOURCE_REGISTRY_LIMIT=32*1024*1024
SOURCE_MARKER=b'Blood Echoes isolated fetch input storage v1\n'

def _stamp(path):
 s=path.lstat()
 return [s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]

def _source_file(path,*,limit,expected=None):
 before=path.lstat()
 need(stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid()and before.st_nlink==1 and stat.S_IMODE(before.st_mode)==0o600,'private owned replay source file')
 raw,_=checked_bytes(path,limit=limit,expected=expected)
 need(_stamp(path)==[before.st_dev,before.st_ino,before.st_mode,before.st_uid,before.st_nlink,before.st_size,before.st_mtime_ns,before.st_ctime_ns],'stable replay source file')
 return raw

def _source_receipt(root):
 need(root==root.resolve(strict=True)and stat.S_IMODE(root.stat().st_mode)==0o700,'private canonical replay source root')
 need(_source_file(root/'fetch-register-development.marker',limit=128)==SOURCE_MARKER,'original replay source marker')
 raw=_source_file(root/'fetch-producer.receipt',limit=2*1024*1024)
 # Public producer receipt header only. Compound/native Info/RuntimeInfo/SRT
 # remain entirely native decoded. The native call rechecks these raw bytes.
 need(len(raw)>=160 and raw[:8]==b'BEFPROD1'and int.from_bytes(raw[8:12],'little')==1,'original producer receipt header')
 count=int.from_bytes(raw[12:16],'little');need(0<count<=32768 and len(raw)==160+48*count,'bounded original producer receipt')
 return dict(path=str(root),receipt_sha256=hashlib.sha256(raw).hexdigest(),producer_compiler_sha256=raw[48:80].hex(),receipt_stamp=_stamp(root/'fetch-producer.receipt'),marker_stamp=_stamp(root/'fetch-register-development.marker'))

def _registered_receipt(root,previous,counts):
 # Metadata only avoids rereading an unchanged discovered producer receipt.
 # This record remains a lookup hint: freezing hashes exact selected bytes,
 # and current native replay independently authenticates both receipts.
 try:
  if previous['path']==str(root)and previous['receipt_stamp']==_stamp(root/'fetch-producer.receipt')and previous['marker_stamp']==_stamp(root/'fetch-register-development.marker'):
   counts['source_receipt_metadata_reuses']+=1;return previous
 except(OSError,ValueError,KeyError,TypeError):pass
 counts['source_receipt_hashes']+=1
 return _source_receipt(root)

class _SourceRegistry(dict):
 # Same-call persistence bookkeeping only, never a validation/readiness flag.
 def __init__(self,value,*,dirty=False):
  super().__init__(value);self._dirty=dirty;self._metadata_bytes=0

def _registry_changed(value):
 if isinstance(value,_SourceRegistry):value._dirty=True

def _registry_store(gpu):
 import os
 root=gpu/'automatic-game-inputs/owned-companion-sources-v1'
 root.mkdir(mode=0o700,exist_ok=True);directory(root)
 need(root.stat().st_uid==os.getuid()and stat.S_IMODE(root.stat().st_mode)==0o700,'private replay registry')
 path=root/'index.json'
 try:
  raw=_source_file(path,limit=SOURCE_REGISTRY_LIMIT);value=json.loads(raw);migrated=False
  old_fields={'schema','discovery','roots','inventories','owned_sources','products'}
  if type(value.get('schema'))is int and value['schema']==1 and set(value)==old_fields:
   value={**value,'schema':SOURCE_REGISTRY_SCHEMA,'source_indexes':dict(layout=None,files={}), 'source_products':{}};migrated=True
  need(set(value)==old_fields|{'source_indexes','source_products'}and type(value['schema'])is int and value['schema']==SOURCE_REGISTRY_SCHEMA,'owned replay registry schema')
  need(isinstance(value['roots'],dict)and len(value['roots'])<=SOURCE_ROOT_LIMIT and isinstance(value['inventories'],dict)and len(value['inventories'])<=SOURCE_ROOT_LIMIT*128,'bounded replay registry')
  need(isinstance(value['owned_sources'],dict)and len(value['owned_sources'])<=SOURCE_TOTAL_FACT_LIMIT,'bounded portable owned sources')
  need(isinstance(value['products'],dict)and len(value['products'])<=SOURCE_TOTAL_FACT_LIMIT,'bounded compatible module products')
  need(isinstance(value['source_indexes'],dict)and set(value['source_indexes'])=={'layout','files'}and isinstance(value['source_indexes']['files'],dict)and len(value['source_indexes']['files'])<=SOURCE_ROOT_LIMIT and isinstance(value['source_products'],dict)and len(value['source_products'])<=SOURCE_TOTAL_FACT_LIMIT,'bounded peer source hints')
  loaded=_SourceRegistry(value,dirty=migrated);loaded._metadata_bytes=len(raw)
  return root,loaded,True
 except(OSError,ValueError,KeyError,TypeError):
  # A corrupt registry stays intact. New fully verified work remains useful,
  # but an unrecognised existing index is never overwritten as a fresh one.
  return root,_SourceRegistry(dict(schema=SOURCE_REGISTRY_SCHEMA,discovery=None,roots={},inventories={},owned_sources={},products={},source_indexes=dict(layout=None,files={}),source_products={}),dirty=True),not path.exists()

def _publish_registry(root,value,write_allowed):
 import os
 if not write_allowed or isinstance(value,_SourceRegistry)and not value._dirty:return False
 raw=json.dumps(value,sort_keys=True,separators=(',',':')).encode()+b'\n'
 if len(raw)>SOURCE_REGISTRY_LIMIT:return False
 target=root/'index.json';temp=root/('pending-index-'+secrets.token_hex(8))
 fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'wb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
 os.replace(temp,target)
 if isinstance(value,_SourceRegistry):value._dirty=False
 return True

def _source_roots(gpu,registry,counts,check):
 auto=gpu/'automatic-game-inputs';layout=_stamp(auto)
 # Immediate directory metadata discovers new runtime namespaces. It is not a
 # recursive source scan; actual capture events are checked per registered root.
 if registry.get('discovery')!=layout:
  roots={};seen=0;candidates=[]
  for path in auto.iterdir():
   check();seen+=1;need(seen<=SOURCE_DISCOVERY_LIMIT,'bounded replay namespace discovery')
   if not re.fullmatch(r'runtime-[0-9a-f]{64}',path.name):continue
   try:
    # Source-only preserved receipts share the original role/byte checks, but
    # must never crowd ordinary capture roots out of bounded discovery. These
    # stat fields order locators only; native still authenticates all bytes.
    root=directory(path);retained=(root/'fetch-producer-origin.json').is_file()
    candidates.append((retained,-(root/'fetch-producer.receipt').lstat().st_mtime_ns,str(root),root))
   except(OSError,ValueError,KeyError,TypeError):continue
  for _,_,name,root in sorted(candidates):
   if len(roots)>=SOURCE_ROOT_LIMIT:counts['source_root_budget_deferred']+=1;continue
   try:roots[name]=_registered_receipt(root,registry.get('roots',{}).get(name),counts)
   except(OSError,ValueError,KeyError,TypeError):continue
  registry['roots']=roots;registry['discovery']=_stamp(auto);_registry_changed(registry);counts['source_namespace_discoveries']+=1
 else:counts['source_namespace_discovery_reuses']+=1
 return registry['roots']

def _replay_fields(source,current):
 return dict(schema=1,producer_receipt_sha256=source['receipt_sha256'],producer_compiler_sha256=source['producer_compiler_sha256'],current_companion_root=current['path'],current_receipt_sha256=current['receipt_sha256'])

def _peer_metadata(path,registry,counts,*,limit=256*1024,expected=None):
 path=Path(path);before=path.lstat()
 need(path==path.resolve(strict=True)and stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid()and before.st_nlink==1 and not before.st_mode&0o022,'owned source-routing metadata')
 used=getattr(registry,'_metadata_bytes',0)
 need(0<before.st_size<=limit and used+before.st_size<=SOURCE_REGISTRY_LIMIT,'bounded peer metadata bytes')
 raw,_=checked_bytes(path,limit=min(limit,SOURCE_REGISTRY_LIMIT-used),expected=expected)
 registry._metadata_bytes=used+len(raw);counts['source_peer_metadata_bytes']+=len(raw)
 return raw

def _proof_pins(paths):
 pins={}
 for value in paths:
  path=Path(value);mode=path.lstat()
  need(path==path.resolve(strict=True)and stat.S_ISREG(mode.st_mode)and mode.st_uid==os.getuid()and mode.st_nlink==1 and not mode.st_mode&0o022,'private source inventory proof input')
  pins[str(path)]=_stamp(path)
 return pins

def _inventory_identity_proof(case,source,profile_sha,registry,counts):
 """Retain the ORIGINAL native inventory observation, including empty roots.

 This proves routing provenance only. It can never admit a module product.
 """
 case=directory(case);history=query([case]);path=case/'input/packet.json';receipt=case/'output/result.json'
 raw=_peer_metadata(path,registry,counts);packet=json.loads(raw)
 need(packet.get('kind')=='owned-fetch-companion-inventory'and packet.get('packet_schema')==2 and packet.get('companion_root')==source['path']and packet['profile']['sha256']==profile_sha,'same original replay inventory request')
 need(packet['source_replay']['producer_receipt_sha256']==source['receipt_sha256']and packet['source_replay']['producer_compiler_sha256']==source['producer_compiler_sha256'],'same inventoried original receipt')
 refs=[path,receipt,Path(packet['profile']['path'])]
 result=json.loads(_peer_metadata(receipt,registry,counts))
 if result['accepted']:refs.append(case/'output/inventory.jsonl')
 pins=_proof_pins(refs)
 # validate_call hashes this exact packet once; account that bounded read too.
 need(registry._metadata_bytes+len(raw)<=SOURCE_REGISTRY_LIMIT,'bounded peer metadata bytes')
 registry._metadata_bytes+=len(raw);counts['source_peer_metadata_bytes']+=len(raw)
 validate_call(0,result,case/'output',packet)
 _peer_metadata(Path(packet['profile']['path']),registry,counts,limit=1024*1024,expected=profile_sha)
 identity={key:result[key]for key in('source_game_sha256','source_producer_compiler_sha256','source_abi_sha256','profile_canonical_sha256','source_receipt_sha256')}
 need(all(isinstance(v,str)and re.fullmatch('[0-9a-f]{64}',v)for v in identity.values()),'complete native source-routing identity')
 need(identity['source_receipt_sha256']==source['receipt_sha256']and identity['source_producer_compiler_sha256']==source['producer_compiler_sha256'],'original native receipt routing identity')
 need(_proof_pins(refs)==pins and unchanged(history,[case]),'original inventory observation changed')
 return identity,dict(case=str(case),files=pins,history=history),result['rejected']

def _inventory_identity_current(saved,source):
 try:
  identity=saved['source_identity'];proof=saved['identity_proof'];case=directory(Path(proof['case']))
  need(identity['source_receipt_sha256']==source['receipt_sha256']and identity['source_producer_compiler_sha256']==source['producer_compiler_sha256'],'registered peer receipt identity')
  need(all(isinstance(identity[k],str)and re.fullmatch('[0-9a-f]{64}',identity[k])for k in('source_game_sha256','source_producer_compiler_sha256','source_abi_sha256','profile_canonical_sha256','source_receipt_sha256')),'source-routing identity schema')
  need(re.fullmatch('companion-source-inventory-[0-9a-f]{24}',case.name)and case.parent.parent==Path(source['path']).parent,'original source inventory role')
  return _proof_pins(proof['files'])==proof['files']and unchanged(proof['history'],[case])
 except(OSError,ValueError,KeyError,TypeError):return False

def _recover_inventory_identity(root,source,profile_sha,registry,counts,check):
 """Only this current compiler's existing native inventory metadata, bounded."""
 scanned=0
 for case in root.iterdir():
  check();scanned+=1;need(scanned<=SOURCE_DISCOVERY_LIMIT,'bounded inventory provenance discovery')
  if not re.fullmatch('companion-source-inventory-[0-9a-f]{24}',case.name):continue
  try:return _inventory_identity_proof(case,source,profile_sha,registry,counts)
  except(OSError,ValueError,KeyError,TypeError):continue
 return None

def _legacy_source_hint(entry,source_index,gpu,registry,counts):
 """An old compiler's native source locator is DATA, not a current product."""
 packet_path=Path(entry['packet']);case=packet_path.parent.parent
 need(packet_path==case/'input/packet.json'and case.parent.parent==gpu/'automatic-game-inputs'and re.fullmatch('[0-9a-f]{64}',case.parent.name)and re.fullmatch('companion-module-[0-9a-f]{64}-[0-9a-f]{16}',case.name),'legacy source metadata role')
 receipt_path=Path(entry['receipt']);need(receipt_path==case/'output/result.json','original source receipt role')
 packet=json.loads(_peer_metadata(packet_path,registry,counts,expected=entry['packet_sha256']))
 result=json.loads(_peer_metadata(receipt_path,registry,counts,expected=entry['receipt_sha256']))
 facts=entry['facts'];need(set(facts)==set(FIELDS)and packet['expected']==facts and result['association']==facts,'original source association metadata')
 need(result.get('candidate_only')is True and result.get('status')=='completed'and result.get('native_module_compiled')is True and result['input_packet_sha256']==entry['packet_sha256'],'original native source metadata envelope')
 need(all(result.get(k)is False for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read','full_final_pso_ready')),'original candidate-only source metadata')
 source=Path(packet['companion_root']);need(source.parent==gpu/'automatic-game-inputs'and re.fullmatch('runtime-[0-9a-f]{64}',source.name),'original runtime source locator')
 producer=result.get('source_producer_compiler_sha256',result['source_compiler_sha256'])
 need(result['source_compiler_sha256']==packet['selected_backend_sha256'],'original native producer metadata')
 routing=dict(source_game_sha256=result['source_game_sha256'],source_producer_compiler_sha256=producer,source_abi_sha256=result['source_abi_sha256'],profile_canonical_sha256=result['profile_canonical_sha256'])
 need(all(isinstance(v,str)and re.fullmatch('[0-9a-f]{64}',v)for v in routing.values()),'complete original source routing metadata')
 return dict(facts=facts,profile_sha256=packet['profile']['sha256'],target_specs=[r['sha256']for r in packet['target_specs']],source_root=str(source),routing=routing,source_index=str(source_index),metadata_files=_proof_pins([source_index,packet_path,receipt_path]),original_packet=dict(path=str(packet_path),sha256=entry['packet_sha256']),original_receipt=dict(path=str(receipt_path),sha256=entry['receipt_sha256']))

def _source_hint_count(registry):
 native=sum(len(row.get('facts',[]))for histories in registry['inventories'].values()if isinstance(histories,dict)for row in histories.values()if isinstance(row,dict))
 hints=sum(len(rows)for rows in registry['source_products'].values()if isinstance(rows,list))
 return native+hints

def _register_legacy_source_hints(gpu,current_root,registry,counts,check):
 """Metadata only, first discovery or actual registered index/root changes."""
 auto=gpu/'automatic-game-inputs';state=registry['source_indexes'];files=state.setdefault('files',{})
 if state.get('layout')!=_stamp(auto):
  candidates={};scanned=0
  for root in auto.iterdir():
   check();scanned+=1;need(scanned<=SOURCE_DISCOVERY_LIMIT,'bounded source index namespace discovery')
   if root==current_root or not re.fullmatch('[0-9a-f]{64}',root.name):continue
   path=root/'index.json'
   if path.is_file():
    need(len(candidates)<SOURCE_ROOT_LIMIT,'bounded source index roots');candidates[str(path)]=files.get(str(path),{})
  files=state['files']=candidates;state['layout']=_stamp(auto);_registry_changed(registry)
 for name,registered in progress_items('shader-inventory',list(files.items())):
  check();path=Path(name)
  try:
   root=directory(path.parent);stamp=_stamp(path)
   if registered.get('stamp')==stamp and unchanged(registered.get('history'),[root]):continue
   history=query([root]);raw=_peer_metadata(path,registry,counts,limit=SOURCE_REGISTRY_LIMIT)
   counts['source_peer_index_reads']+=1;document=json.loads(raw)
   need(document.get('schema')==1 and document.get('compiler_identity')==root.name and isinstance(document.get('companions'),dict),'original module source index')
   need(len(document['companions'])<=SOURCE_TOTAL_FACT_LIMIT,'bounded legacy source facts')
   # Invalidate only this index's old routing hints, never its actual products.
   for key,rows in list(registry['source_products'].items()):
    kept=[row for row in rows if row.get('source_index')!=name]
    if kept!=rows:registry['source_products'][key]=kept;_registry_changed(registry)
   for entry in document['companions'].values():
    check()
    if _source_hint_count(registry)>=SOURCE_TOTAL_FACT_LIMIT:counts['source_peer_hint_budget_deferred']+=1;break
    try:
     hint=_legacy_source_hint(entry,path,gpu,registry,counts);key=digest(list(association_key(hint['facts'],hint['profile_sha256'])))
     bucket=registry['source_products'].setdefault(key,[])
     if len(bucket)<64:bucket.append(hint);_registry_changed(registry)
    except(OSError,ValueError,KeyError,TypeError):counts['source_peer_invalid_hint_metadata']+=1
   need(_stamp(path)==stamp and unchanged(history,[root]),'legacy index changed during source registration')
   files[name]=dict(stamp=stamp,history=history);_registry_changed(registry)
  except(OSError,ValueError,KeyError,TypeError)as error:
   # Unclosed metadata may not be reused as source-routing proof.
   for key,rows in list(registry['source_products'].items()):
    kept=[row for row in rows if row.get('source_index')!=name]
    if kept!=rows:registry['source_products'][key]=kept;_registry_changed(registry)
   counts['source_peer_index_refusals']+=1


def _compound_route(path,counts):
 """BEFCOMP1 v1 scalar routing prefix only; NEVER decode Info/Runtime/SRT."""
 path=Path(path);before=_proof_pins([path]);size=path.stat().st_size
 need(stat.S_IMODE(path.stat().st_mode)==0o600,'private original routing compound')
 need(258<=size<=2*1024*1024,'bounded original companion routing prefix')
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 try:raw=os.read(fd,258)
 finally:os.close(fd)
 counts['source_peer_route_reads']+=1
 need(len(raw)==258 and _proof_pins([path])==before,'stable original companion routing prefix')
 return _route_prefix(raw,size)

def _route_prefix(raw,size):
 need(len(raw)==258 and raw[:8]==b'BEFCOMP1'and int.from_bytes(raw[8:12],'little')==1 and raw[12:16]==bytes(4)and int.from_bytes(raw[16:24],'little')==size-56 and any(raw[24:56]),'supported original companion routing header')
 # Wire: 56B header, four SHA256 values, 74B CanonicalProfile. These
 # unauthenticated scalar fields select candidates; native checks full payload.
 return dict(source_game_sha256=raw[56:88].hex(),source_producer_compiler_sha256=raw[88:120].hex(),source_abi_sha256=raw[120:152].hex(),profile_canonical_sha256=hashlib.sha256(raw[184:258]).hexdigest())


def _peer_source_candidates(*,registry_context,context,gpu,root,profiles,targets,required_code,counts,gaps,check):
 registry_root,registry,_=registry_context;_register_legacy_source_hints(gpu,root,registry,counts,check)
 current=_source_receipt(directory(Path(context['capture_root'])))
 # Old metadata can rule out a route, never prove one. Only check journal
 # histories that could pair with a missing target in this pass.
 def route(identity):
  return tuple(identity[k]for k in ('source_game_sha256','source_producer_compiler_sha256','source_abi_sha256','profile_canonical_sha256'))
 def hints(key):
  return registry['source_products'].get(digest(list(key)),[])[:64]
 wanted=set()
 for key,target in targets.items():
  check()
  if not target:continue
  for hint in hints(key):
   try:wanted.add(route(hint['routing']))
   except(KeyError,TypeError):continue
 if not wanted:return
 routes=collections.defaultdict(dict)
 for histories in progress_items('shader-history',registry['inventories'].values()):
  for name,saved in histories.items():
   check()
   try:
    key=route(saved['source_identity'])
    if key not in wanted:continue
    source=_source_receipt(directory(Path(name)))
    if not unchanged(saved['history'],[Path(name)])or not _inventory_identity_current(saved,source):continue
    routes[key][source['receipt_sha256']]=source
   except(OSError,ValueError,KeyError,TypeError):continue
 verified_indexes={}
 for key,target in progress_items('shader-history',targets.items()):
  if not target:continue
  for hint in hints(key):
   check()
   try:
    choices=routes.get(route(hint['routing']),{})
    need(len(choices)==1,'no unique proved original peer receipt')
    source=next(iter(choices.values()))
    need(hint['profile_sha256']==key[-1]and hint['facts']['code_sha256']==required_code[key],'current target/source hint compatibility')
    need(_proof_pins(hint['metadata_files'])==hint['metadata_files'],'original source hint changed')
    name=hint['source_index'];index=registry['source_indexes']['files'][name]
    if name not in verified_indexes:verified_indexes[name]=unchanged(index['history'],[Path(name).parent])
    need(verified_indexes[name],'original source hint history unavailable')
    original=directory(Path(hint['source_root']));need(not original.stat().st_mode&0o022,'owned original compound directory')
    # The old root's CURRENT receipt may describe another producer. It is not
    # consumed by peer replay; record its failure without relabelling it as B.
    original_receipt={}
    try:original_receipt=_source_receipt(original)
    except(OSError,ValueError,KeyError,TypeError)as error:original_receipt=dict(error=str(error)[:256]);counts['source_peer_local_receipt_unavailable']+=1
    need(source['receipt_sha256']!=original_receipt.get('receipt_sha256'),'ordinary source receipt already matches')
    source_history=query([original]);compound=original/'fetch-compiler-companions-v1'/(hint['facts']['companion_key']+'.befetchc')
    routing=_compound_route(compound,counts);need(routing==hint['routing'],'original source route differs from prior exact native metadata')
    peer=directory(Path(source['path']))
    peer_history=query([peer]);counts['source_peer_receipt_matches']+=1
    yield registry_root,registry,original,source,current,key[-1],[hint['facts']],dict(receipt_root=peer,source_histories=[([original],source_history),([peer],peer_history),([Path(name).parent],index['history'])],route=routing,provenance=dict(original_root=str(original),original_current_receipt=original_receipt,peer_receipt_root=str(peer),peer_receipt_sha256=source['receipt_sha256'],compound=str(compound),routing=routing,source_index=hint['source_index']))
   except(OSError,ValueError,KeyError,TypeError)as error:
    gaps['source-peer: '+str(error)[:256]]+=1

def _source_inventories(*,context,gpu,root,component,identity,cohort,nonce,profiles,check,deadline,native_runner,counts,gaps,registry_context=None):
 """Native register only changed bounded roots; cached facts grant no trust."""
 from launcher_game_modules import atomic_json
 registry_root,registry,writable=registry_context or _registry_store(gpu)
 current=_source_receipt(directory(Path(context['capture_root'])))
 try:
  # Already carried sources are independent of the original capture root.
  # Facts are still only candidates; each request gets current native replay.
  for saved in progress_items('shader-sources',list(registry['owned_sources'].values())):
   check()
   try:
    if saved['profile_sha256']not in profiles:continue
    owned=directory(Path(saved['source']['path']))
    need(owned.parent==registry_root and re.fullmatch('[0-9a-f]{64}',owned.name),'registered single owned source root')
    source=_registered_receipt(owned,saved['source'],counts)
    need(source['receipt_sha256']==saved['source']['receipt_sha256'],'same portable source receipt')
    need(isinstance(saved['facts'],dict)and set(saved['facts'])==set(FIELDS),'portable source facts schema')
   except(OSError,ValueError,KeyError,TypeError):counts['invalid_owned_source_hints']+=1;continue
   counts['portable_source_candidates']+=1
   yield registry_root,registry,owned,source,current,saved['profile_sha256'],[saved['facts']]
  roots=_source_roots(gpu,registry,counts,check)
  # Newest receipts are only a preference, never a ready-product search.
  sources=sorted(roots.values(),key=lambda row:row['receipt_stamp'][-2],reverse=True)
  for source in progress_items('shader-inventory',sources):
   check()
   try:
    oldroot=directory(Path(source['path']))
    need(oldroot.parent==gpu/'automatic-game-inputs'and re.fullmatch(r'runtime-[0-9a-f]{64}',oldroot.name),'registered runtime replay namespace')
    if oldroot==Path(context['capture_root']):continue
    actual=_registered_receipt(oldroot,source,counts)
    if actual!=source:source=actual;registry['roots'][str(oldroot)]=actual;_registry_changed(registry)
   except(OSError,ValueError,KeyError,TypeError):counts['invalid_source_roots']+=1;continue
   for profile_sha,profile in profiles.items():
    check()
    if time.monotonic()>=deadline:gaps['source-registration-budget-pending']+=1;return
    from game_pso_progress_identity import layout_abi_identity
    contract=compiler_contract(component)
    reader=dict(schema='replay-source-facts-v1',module_consumer_sha256=component['module_consumer_sha256'],
      serialization_abi=contract['serialization_abi']if contract is not None else layout_abi_identity(component['native_layout']))
    key=digest(dict(source=source['receipt_sha256'],profile=profile_sha,reader=reader))
    # Identical producer receipts may have multiple independently changing
    # capture roots. Paths locate their histories, never compilation identity.
    bucket=registry['inventories'].get(key,{})
    if not isinstance(bucket,dict)or len(bucket)>SOURCE_ROOT_LIMIT:bucket={}
    saved=bucket.get(str(oldroot));facts=None
    if isinstance(saved,dict):
     try:
      if unchanged(saved['history'],[oldroot]):
       rows=saved['facts'];need(isinstance(rows,list)and len(rows)<=SOURCE_FACT_LIMIT,'bounded registered replay facts')
       need(all(isinstance(row,dict)and set(row)==set(FIELDS)for row in rows),'registered replay facts shape')
       facts=rows;counts['source_inventory_hint_reuses']+=1
       if not _inventory_identity_current(saved,source):
        recovered=_recover_inventory_identity(root,source,profile_sha,registry,counts,check)
        if recovered is not None:
         saved['source_identity'],saved['identity_proof'],saved['native_rejected']=recovered;_registry_changed(registry)
        else:facts=None
     except(OSError,ValueError,KeyError,TypeError):pass
    if facts is None:
     history=query([oldroot]);case=root/('companion-source-inventory-'+secrets.token_hex(12));case.mkdir(mode=0o700)
     packet=_packet(kind='owned-fetch-companion-inventory',case=case,profile_ref=profile,capture_root=oldroot,
       game_root=context['game_root'],component=component,nonce=nonce,cohort=cohort)
     packet['source_replay']=_replay_fields(source,current);packet['packet_schema']=2;path=case/'input/packet.json';atomic_json(path,packet)
     try:
      counts['source_inventory_attempts']+=1
      result=native_runner(component,path,case/'output',case,gpu,nonce,cohort,check,identity)
      facts=[];inventory_path=case/'output/inventory.jsonl'
      if result['accepted']:
       with inventory_path.open()as stream:
        for line in stream:
         check();need(len(facts)<SOURCE_FACT_LIMIT and len(line)<=16384,'bounded replay native facts')
         row=json.loads(line);need(set(row)==set(FIELDS),'native replay facts schema');facts.append(row)
      need(len(facts)==result['accepted'],'complete native replay inventory')
      if not unchanged(history,[oldroot]):gaps['source-changed-during-registration']+=1;continue
      total=_source_hint_count(registry)
      if total-len(bucket.get(str(oldroot),{}).get('facts',[]))+len(facts)<=SOURCE_TOTAL_FACT_LIMIT:
       source_identity,identity_proof,native_rejected=_inventory_identity_proof(case,source,profile_sha,registry,counts)
       registered=dict(history=history,facts=facts,source_identity=source_identity,identity_proof=identity_proof,native_rejected=native_rejected)
       if bucket.get(str(oldroot))!=registered:
        bucket[str(oldroot)]=registered;registry['inventories'][key]=bucket;_registry_changed(registry)
      else:counts['source_registration_fact_budget_deferred']+=1
      counts['source_inventory_completed']+=1
     except(OSError,ValueError,KeyError,TypeError)as error:gaps['source-inventory: '+str(error)[:256]]+=1;continue
    yield registry_root,registry,oldroot,source,current,profile_sha,facts
 finally:
  if registry_context is None:_publish_registry(registry_root,registry,writable)

def _freeze_owned_source(registry_root,oldroot,source,facts,check,expected_compound_sha256=None,*,receipt_root=None,source_histories=(),route=None):
 """Copy one native-selected compound unchanged; never copy all history."""
 from prepare_game_psos import new_bytes
 key=facts['companion_key'];need(isinstance(key,str)and re.fullmatch('[0-9a-f]{64}',key),'exact owned companion key')
 check();receipt_root=oldroot if receipt_root is None else Path(receipt_root)
 paths=[receipt_root/'fetch-register-development.marker',receipt_root/'fetch-producer.receipt',oldroot/'fetch-compiler-companions-v1'/(key+'.befetchc')]
 pins={str(path):_stamp(path)for path in paths}
 need(_source_receipt(receipt_root)==source,'same registered original producer')
 marker=_source_file(receipt_root/'fetch-register-development.marker',limit=128)
 receipt=_source_file(receipt_root/'fetch-producer.receipt',limit=2*1024*1024,expected=source['receipt_sha256'])
 raw=_source_file(oldroot/'fetch-compiler-companions-v1'/(key+'.befetchc'),limit=2*1024*1024,expected=expected_compound_sha256)
 if route is not None:need(_route_prefix(raw[:258],len(raw))==route,'source route changed before exact copy')
 compound_sha=hashlib.sha256(raw).hexdigest()
 identity=digest(dict(schema=1,receipt=source['receipt_sha256'],key=key,compound_sha256=compound_sha))
 destination=registry_root/identity
 existing=False
 if destination.exists()or destination.is_symlink():
  try:
   directory(destination);need(stat.S_IMODE(destination.stat().st_mode)==0o700,'private replay source snapshot')
   need(_source_receipt(destination)['receipt_sha256']==source['receipt_sha256'],'exact frozen producer receipt')
   _source_file(destination/'fetch-compiler-companions-v1'/(key+'.befetchc'),limit=2*1024*1024,expected=compound_sha);existing=True
  except(OSError,ValueError,KeyError,TypeError):
   # A bad carried copy is only replaced from an independently read original
   # source. Keep the damaged bytes; native still validates the rebuilt copy.
   need(oldroot!=destination and destination.lstat().st_uid==os.getuid(),'independent owned source required for local repair')
   destination.rename(registry_root/('retained-'+identity+'-'+secrets.token_hex(8)))
 if not existing:
  destination.mkdir(mode=0o700)
  # Both registration and the final native call authenticate the raw source.
  # A partially interrupted destination never becomes a source-ready boolean.
  new_bytes(destination,'fetch-register-development.marker',marker)
  new_bytes(destination,'fetch-producer.receipt',receipt)
  compounds=destination/'fetch-compiler-companions-v1';compounds.mkdir(mode=0o700)
  new_bytes(compounds,key+'.befetchc',raw)
 need(all(_stamp(Path(path))==pin for path,pin in pins.items())and all(unchanged(history,roots)for roots,history in source_histories),'original source changed during freezing')
 return destination,compound_sha

def prepare_replays(*,context,gpu,root,component,identity,cohort,nonce,profiles,targets,index,index_path,
                    required_code,observed_modules,check,deadline,native_runner,counts,gaps,registry_context=None):
 from launcher_game_modules import atomic_json,NativeModuleRejected
 # A historical source cannot supply these current-target proofs. Avoid
 # reading source roots for targets that can only use current discovery.
 eligible={key:target for key,target in targets.items()
           if target and required_code.get(key)is not None and key in observed_modules}
 counts['historical_replay_ineligible_targets']+=len(targets)-len(eligible)
 if not eligible:return {}
 targets=eligible
 ready={};attempted=set()
 required_profiles={key[-1]for key in targets};profiles={key:ref for key,ref in profiles.items()if key in required_profiles}
 def candidates():
  yield from _source_inventories(context=context,gpu=gpu,root=root,component=component,identity=identity,cohort=cohort,
   nonce=nonce,profiles=profiles,check=check,deadline=deadline,native_runner=native_runner,counts=counts,gaps=gaps,registry_context=registry_context)
  missing={key:target for key,target in targets.items()if key not in ready}
  if missing and registry_context is not None and time.monotonic()<deadline:
   yield from _peer_source_candidates(registry_context=registry_context,context=context,gpu=gpu,root=root,
    profiles=profiles,targets=missing,required_code=required_code,counts=counts,gaps=gaps,check=check)
 stream=candidates()
 try:
  for candidate_row in stream:
   registry_root,registry,oldroot,source,current,profile_sha,rows=candidate_row[:7]
   peer=candidate_row[7]if len(candidate_row)>7 else{}
   for facts in rows:
    check()
    try:key=association_key(facts,profile_sha);target=targets.get(key)
    except(KeyError,TypeError):counts['invalid_source_fact_hints']+=1;continue
    if key in ready or not target or required_code.get(key)!=facts['code_sha256']or key not in observed_modules:continue
    if time.monotonic()>=deadline:gaps['source-replay-budget-pending']+=1;return ready
    # Raw profile, actual code, hardware/program/permutation and observed bytes
    # locate a source. Full current canonical targets remain native checked.
    candidate=(source['receipt_sha256'],facts['input_integrity_sha256'],key,tuple(sorted(target)))
    try:
     frozen=registry['owned_sources'].get(digest(dict(source=oldroot.name,profile=profile_sha)),{})if oldroot.parent==registry_root else{}
     owned,compound_sha=_freeze_owned_source(registry_root,oldroot,source,facts,check,expected_compound_sha256=frozen.get('compound_sha256'),**{k:v for k,v in peer.items()if k!='provenance'})
     candidate=candidate+(compound_sha,)
     if candidate in attempted:continue
     attempted.add(candidate)
     uid=digest(dict(kind='typed-owned-source-replay-v1',source=compound_sha,facts=facts,profile=profile_sha,
        target_specs=sorted(target),cohort=cohort,**compiler_inputs(component,consumer_key='compiler')))
     work=root/('companion-module-'+uid+'-'+secrets.token_hex(8));work.mkdir(mode=0o700)
     packet=_packet(kind='owned-fetch-companion-module-input',case=work,profile_ref=profiles[profile_sha],capture_root=owned,
       game_root=context['game_root'],component=component,nonce=nonce,cohort=cohort)
     packet.update(packet_schema=2,companion_key=facts['companion_key'],expected=facts,target_specs=freeze_target_specs(target,work,component),
       source_replay=_replay_fields(source,current))
     observed=observed_modules[key];raw,_=checked_bytes(Path(observed['path']),expected=observed['sha256'])
     need(hashlib.sha256(raw).hexdigest()==facts['observed_spirv_sha256']and len(raw)==facts['observed_spirv_bytes'],'complete current replay observed SPIR-V')
     packet['current_observed_spirv']=new_bytes(work/'input','current-observed.spv',raw)
     path=work/'input/packet.json';atomic_json(path,packet);counts['source_replay_attempts']+=1;counts['native_attempts']+=1
     if peer:counts['source_peer_replay_attempts']+=1
     result=native_runner(component,path,work/'output',work,gpu,nonce,cohort,check,identity)
     entry=completed_entry(path,work,result,facts,component)
     if peer:
      entry['source_receipt_peer']={**peer['provenance'],'compound_sha256':compound_sha};counts['source_peer_replay_completed']+=1
     index['companions'][uid]=entry
     index_product(index,uid,entry,profile_sha);atomic_json(index_path,index);ready[key]=entry;counts['source_replay_completed']+=1;counts['native_completed']+=1
     if len(registry['owned_sources'])<SOURCE_TOTAL_FACT_LIMIT:
      source_key=digest(dict(source=owned.name,profile=profile_sha))
      registered=dict(source=_source_receipt(owned),compound_sha256=compound_sha,facts=facts,profile_sha256=profile_sha)
      if registry['owned_sources'].get(source_key)!=registered:
       registry['owned_sources'][source_key]=registered;_registry_changed(registry)
    except NativeModuleRejected as error:gaps['source-replay: '+str(error)[:256]]+=1
    except(OSError,ValueError,KeyError,TypeError)as error:gaps['source-replay: '+str(error)[:256]]+=1
   if len(ready)==len(targets):break
 finally:stream.close()
 return ready

def _register_complete_products(registry,ready,component):
 """Register only full products already admitted in this actual invocation."""
 contract=compiler_contract(component)
 if contract is None:return
 for key,entry in ready.items():
  saved=entry.get('compilation_contract')
  if not isinstance(saved,dict)or any(saved.get(k)!=v for k,v in contract.items())or not entry.get('target_spec_sha256s'):continue
  lookup=digest(list(key));bucket=registry['products'].get(lookup,[])
  if not isinstance(bucket,list):continue
  identity=digest(entry)
  if any(isinstance(row,dict)and row.get('identity')==identity for row in bucket):continue
  if len(bucket)<64 and sum(len(rows)for rows in registry['products'].values()if isinstance(rows,list))<SOURCE_TOTAL_FACT_LIMIT:
   bucket.append(dict(identity=identity,profile_sha256=key[-1],entry=entry));registry['products'][lookup]=bucket;_registry_changed(registry)

def compatible_products(*,registry_context,context,gpu,root,component,cohort,nonce,profiles,targets,index,
                        required_code,observed_modules,check,counts):
 """Same witnessed compiler/ABI and complete CURRENT targets, original outputs."""
 if compiler_contract(component)is None:return{}
 _,registry,_=registry_context;candidates=dict(companions={},companion_required_index={},companion_required_index_schema=1)
 for key in progress_items('shader-products',targets):
  rows=registry['products'].get(digest(list(key)),[])
  if not isinstance(rows,list):continue
  for row in rows[:64]:
   check()
   try:
    entry=row['entry'];identity=digest(entry)
    need(row['identity']==identity and row['profile_sha256']==key[-1],'indexed original complete module product')
    # A missing/forged declaration is not upgraded through a different code
    # producer. verified_entry checks every actual current contract dimension.
    need(entry.get('compilation_contract')is not None,'registered original compiler contract')
    candidates['companions'][identity]=entry;index_product(candidates,identity,entry,key[-1])
   except(ValueError,OSError,KeyError,TypeError):continue
 ready=required_products(context=context,gpu=gpu,root=root,component=component,cohort=cohort,nonce=nonce,
   profiles=profiles,targets=targets,index=candidates,required_code=required_code,observed_modules=observed_modules,
   check=check,original_publication=True,history_by_scope={})
 for key,entry in ready.items():
  uid=digest(dict(kind='compatible-original-typed-product-v1',entry=entry))
  index['companions'][uid]=entry;index_product(index,uid,entry,key[-1]);counts['compatible_product_reuses']+=1
 return ready

def prepare(*,context,gpu,root,component,identity,catalog,cohort,nonce,profiles,targets,index,index_path,check,deadline,native_runner,
            required_only=False,required_code=None,observed_modules=None,validation_products=None,capabilities=None):
 from launcher_game_modules import atomic_json,NativeModuleRejected
 capture=context.get('capture_root')
 if capture is None:return dict(status='unavailable',reason='normal-path typed capture not configured',counts={}),{}
 capture=directory(Path(capture));need(capture.is_relative_to(gpu/'automatic-game-inputs')and capture!=gpu/'automatic-game-inputs','selected owned companion root')
 counts=collections.Counter(native_attempts=0,native_completed=0,compatible_product_reuses=0,source_replay_attempts=0,source_replay_completed=0,source_inventory_attempts=0,source_inventory_completed=0,source_peer_index_reads=0,source_peer_metadata_bytes=0,source_peer_route_reads=0,source_peer_receipt_matches=0,source_peer_replay_attempts=0,source_peer_replay_completed=0,
  current_inventory_native_attempts=0,current_inventory_native_completed=0,historical_replay_ineligible_targets=0)
 gaps=collections.Counter();ready={};index.setdefault('companions',{});seen=set()
 replay_enabled=required_only and capabilities is not None and type(capabilities.get('companion_replay_schema'))is int and capabilities['companion_replay_schema']==1
 registry_context=None
 if required_only:
  previous_reuses=validation_products.native_hits if validation_products is not None else 0
  ready=required_products(context=context,gpu=gpu,root=root,component=component,cohort=cohort,nonce=nonce,
      profiles=profiles,targets=targets,index=index,required_code=required_code or{},observed_modules=observed_modules or{},check=check,validation_products=validation_products)
  counts['required_target_keys']=len(targets);counts['verified_required_products']=len(ready)
  counts['initial_verified_required_products']=len(ready)
  counts['native_validation_reuses']=(validation_products.native_hits-previous_reuses)if validation_products is not None else 0
  if len(ready)==len(targets)and not replay_enabled:
   atomic_json(index_path,index)
   return dict(status='prepared',counts=dict(counts),gaps={},historical_capture_inventory_skipped=True,
       required_target_scope=True,actual_stage_and_permutation_separate_from_input_integrity=True,full_final_PSO_ready=False),ready
 if replay_enabled:
  try:
   registry_context=_registry_store(gpu)
   ready.update(compatible_products(registry_context=registry_context,context=context,gpu=gpu,root=root,component=component,
     cohort=cohort,nonce=nonce,profiles=profiles,targets={key:target for key,target in targets.items()if key not in ready},index=index,
     required_code=required_code or{},observed_modules=observed_modules or{},check=check,counts=counts))
  except(OSError,ValueError,KeyError,TypeError)as error:gaps['product-registry: '+str(error)[:256]]+=1
  missing={key:target for key,target in targets.items()if key not in ready}
  if missing:
   try:
    ready.update(prepare_replays(context=context,gpu=gpu,root=root,component=component,identity=identity,cohort=cohort,
      nonce=nonce,profiles=profiles,targets=missing,index=index,index_path=index_path,required_code=required_code or{},
      observed_modules=observed_modules or{},check=check,deadline=deadline,native_runner=native_runner,counts=counts,gaps=gaps,registry_context=registry_context))
   except(OSError,ValueError,KeyError,TypeError)as error:gaps['source-registry: '+str(error)[:256]]+=1
  if len(ready)==len(targets):
   if registry_context is not None:
    _register_complete_products(registry_context[1],ready,component);_publish_registry(*registry_context)
   counts['verified_required_products']=len(ready);atomic_json(index_path,index)
   return dict(status='prepared',counts=dict(counts),gaps={},historical_capture_inventory_skipped=True,
       required_target_scope=True,actual_stage_and_permutation_separate_from_input_integrity=True,full_final_PSO_ready=False),ready
 products=collections.defaultdict(list);verified_products={}
 for entry in index['companions'].values():
  try:
   # This is only a lookup hint. Complete old packet/receipt/output validation
   # below is mandatory before a hint may satisfy a current target.
   if entry.get('native_typed_companion')is True and entry.get('target_spec_sha256s'):
    products[target_product_key(entry['facts'],entry['target_spec_sha256s'])].append(entry)
  except(KeyError,TypeError):pass
 pending_profiles={key[-1]for key in targets if key not in ready}if required_only else profiles.keys()
 counts['unneeded_inventory_profiles']=len(profiles.keys()-pending_profiles)
 for profile_sha,profile in profiles.items():
  if profile_sha not in pending_profiles:continue
  check()
  if time.monotonic()>=deadline:gaps['total-budget-pending']+=1;break
  # Inventory depends on capture/source/profile/compiler, not the requested
  # target set. Keep discovering new targets against these same complete facts.
  current=dict(profile=profile,capture=str(capture),nonce=nonce,cohort=cohort,**compiler_inputs(component))
  inventory=None;attempt=None;remember=None
  if validation_products is not None:
   try:
    saved=index.get('companion_inventories',{})[profile_sha];entry=saved['entry']
    if saved['current']==current and unchanged(saved['capture_history'],[capture])and validation_products.reuse_native('typed-inventory',entry,current):
     case=Path(entry['packet']).parent.parent
     inventory=json.loads(checked_bytes(Path(entry['receipt']),limit=256*1024,expected=entry['receipt_sha256'])[0])
     counts['inventory_process_reuses']+=1
   except(ValueError,OSError,KeyError,TypeError):pass
  if inventory is None:
   history=query([capture])if validation_products is not None else None
   case=root/('companion-inventory-'+secrets.token_hex(12));case.mkdir(mode=0o700);p=_packet(kind='owned-fetch-companion-inventory',case=case,profile_ref=profile,capture_root=capture,game_root=context['game_root'],component=component,nonce=nonce,cohort=cohort);path=case/'input/packet.json';atomic_json(path,p)
   counts['current_inventory_native_attempts']+=1
   try:inventory=native_runner(component,path,case/'output',case,gpu,nonce,cohort,check,identity)
   except(ValueError,OSError,KeyError)as error:gaps[str(error)]+=1;continue
   counts['current_inventory_native_completed']+=1
   if validation_products is not None and history is not None:
    try:
     receipt=case/'output/result.json';entry=dict(packet=str(path),receipt=str(receipt),receipt_sha256=file_sha(receipt))
     paths=[path,receipt,Path(p['profile']['path']),Path(profile['path'])]
     if inventory['accepted']:paths.append(case/'output/inventory.jsonl')
     attempt=validation_products.begin_native('typed-inventory',entry,current,paths)
     remember=dict(entry=entry,current=current,capture_history=history)
    except(ValueError,OSError,KeyError,TypeError):pass
  def remember_inventory():
   # Registration follows complete bounded consumption and the real native
   # contract. No old inventory/receipt is relabelled under a new validator.
   if remember is not None and unchanged(remember['capture_history'],[capture])and validation_products.record_native(attempt):
    index.setdefault('companion_inventories',{})[profile_sha]=remember
  counts['inventory_profiles']+=1;counts['source_rejections']+=inventory['rejected'];inventory_path=case/'output/inventory.jsonl'
  if not inventory['accepted']:remember_inventory();continue
  with inventory_path.open()as stream:
   count=0
   for line in stream:
    check();count+=1;need(count<=8192 and len(line)<=16384,'bounded native typed inventory facts');facts=json.loads(line);need(set(facts)==set(FIELDS),'native typed inventory schema');counts['inventory_records']+=1
    key=association_key(facts,profile_sha);target=targets.get(key,{})
    if required_only and key not in targets:counts['unrequired_capture_records']+=1;continue
    if required_only and required_code is not None and key in required_code and facts['code_sha256']!=required_code[key]:counts['different_current_code_candidates']+=1;continue
    if required_only and key in ready:counts['verified_target_reuses']+=1;continue
    product=target_product_key(facts,target)if target else None
    prepared=verified_products.get((profile_sha,product))if product is not None else None
    if prepared is None and product is not None:
     for old in products.get(product,()):
      check()
      try:prepared=verified_entry(old,profile_sha=profile_sha,component=component,nonce=nonce,cohort=cohort,game_root=context['game_root'])
      except(ValueError,OSError,KeyError,TypeError):continue
      verified_products[(profile_sha,product)]=prepared;counts['verified_target_products']+=1;break
    if prepared is not None:
     ready[key]=prepared;counts['verified_target_reuses']+=1;continue
    uid=digest(dict(kind='typed-owned-companion-v1',facts=facts,profile=profile_sha,cohort=cohort,target_specs=sorted(target),**compiler_inputs(component,consumer_key='compiler')))
    if uid in seen:counts['exact_reuses']+=1;continue
    seen.add(uid);entry=index['companions'].get(uid)
    if uid in index.get('companion_rejected',{}):gaps['same-producer-rejected-input']+=1;continue
    if entry is not None:
     try:
      verified_entry(entry,profile_sha=profile_sha,component=component,nonce=nonce,cohort=cohort,game_root=context['game_root']);ready[key]=entry;counts['verified_existing']+=1
      if product is not None:verified_products[(profile_sha,product)]=entry
      continue
     except(ValueError,OSError,KeyError):gaps['invalid-indexed-typed-module']+=1;continue
    if time.monotonic()>=deadline:gaps['total-budget-pending']+=1;continue
    work=root/('companion-module-'+uid+'-'+secrets.token_hex(8));work.mkdir(mode=0o700);packet=_packet(kind='owned-fetch-companion-module-input',case=work,profile_ref=profile,capture_root=capture,game_root=context['game_root'],component=component,nonce=nonce,cohort=cohort);packet.update(companion_key=facts['companion_key'],expected=facts,target_specs=[])
    try:
     packet['target_specs']=freeze_target_specs(target,work,component)
     path=work/'input/packet.json';atomic_json(path,packet);counts['native_attempts']+=1;result=native_runner(component,path,work/'output',work,gpu,nonce,cohort,check,identity)
     entry=completed_entry(path,work,result,facts,component)
     index['companions'][uid]=entry;index_product(index,uid,entry,profile_sha);atomic_json(index_path,index);ready[key]=entry;counts['native_completed']+=1
     if product is not None:verified_products[(profile_sha,product)]=entry
    except NativeModuleRejected as error:
     gaps[str(error)]+=1
     if error.deterministic:index.setdefault('companion_rejected',{})[uid]=dict(reason=str(error),consumer_sha256=component['module_consumer_sha256'],library_sha256=component['library_sha256']);atomic_json(index_path,index)
    except(ValueError,OSError,KeyError)as error:gaps[str(error)]+=1
   need(count==inventory['accepted'],'complete typed native inventory consumed')
  remember_inventory()
 if registry_context is not None:
  _register_complete_products(registry_context[1],ready,component);_publish_registry(*registry_context)
 if required_only:
  counts['verified_required_products']=len(ready)
  missing=set(targets)-set(ready)
  if missing:gaps['required-targets-unresolved']+=len(missing)
 return dict(status='prepared'if not gaps else'partial',counts=dict(counts),gaps=dict(gaps),required_target_scope=required_only,actual_stage_and_permutation_separate_from_input_integrity=True,full_final_PSO_ready=False),ready
