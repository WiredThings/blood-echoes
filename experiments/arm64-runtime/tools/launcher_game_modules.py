"""Bounded automatic module phase for the existing launcher preparation flow.

This controller consumes only the selected launch cache and the immutable static
catalogue. It never treats a module result as a final PSO or as permission for a
runtime-cache import. Unknown inputs remain explicit gaps for normal capture.

Ordinary reuse of completed work follows GPU_FLOW_PROTOCOL in
quick_restart_preparation. Bump it for changes to required module coverage,
recipe dependencies or acceptance rules. Dispatch-only edits keep the protocol.
"""
from pathlib import Path
from game_module_admission import (verify_existing_module,_ref_identity,compiler_identity,module_input_identity,stage_input_identity,indexed_stage_module,verify_projection_association,projection_row,_read_module_inputs,_stage_input_identity)
import collections,hashlib,json,os,re,secrets,signal,stat,struct,subprocess,time
from complete_pipeline_inputs import digest,directory,file_sha
from game_module_inputs import need,freeze_module,module_constraints
from game_pso_candidates import cache_records
from game_pso_owned_audit import checked_bytes,metadata_sections
from game_pso_progress_identity import layout_abi_identity
from static_program_links import rows,lookup_table
from fetch_projection_inputs import project,freeze_projection,FIELDS
from owned_geometry_inputs import freeze_geometry
from run_game_module_contracts import canonical_packet,validate_call,result_record
from prepare_game_psos import dyld_gpu_image,verify_loaded_gpu

ROOT_POLICY='selected-owned-gpu/automatic-game-inputs-v1'
MAX_RECORDS=100000
# Reviewed release transition to prefix-mapped builds. These IDs only
# nominate old generic packets for the full byte checks in verify(). Never
# alias a compiler, SPIR-V cache key, pipeline, or static variant globally.
_PRIOR_MODULE='f88d252a3b6710efc9f96b5f4c1c33279a1c2e49dbdf9ce6fe3795be6f72dc9e'
_PRIOR_LIBRARY='eb964fb2b481fdcc1e0660c6445fa2029390f1726e2abd896b24d7b5b6cab80c'
_MAPPED_MODULE='76769c3038feab96420cff8652b08e7bbbf3fd00db5974ec898fe0d611d16a41'
_MODULE_ABI='75ee625f4de9d19a811717d4d70c4b563e7125923764daddea69143c6759dcbe'

class NativeModuleRejected(ValueError):
 """A clean refusal; only immutable translation differences are persistent."""
 @property
 def deterministic(self):
  return str(self)in('owned companion runtime-after differs','owned companion complete canonical specialization differs','owned companion regenerated SPIR-V differs','actual cache target complete canonical specialization differs','retranslated specialization differs from captured state','retranslated SPIR-V differs from observed module','static variant differs outside the one program source marker')


def geometry_recipe_identity(unit,input_ids,compiler,module_index):
 # A repaired module may have a new proved packet/receipt under the same
 # semantic source ID. Invalidate only recipes that actually depend on it.
 products=[]
 for uid in input_ids:
  entry=module_index.get(uid)
  if entry is None:return None
  products.append(dict(input_id=uid,**{k:entry[k]for k in('packet_sha256','receipt_sha256','spirv_sha256')}))
 return digest(dict(schema=2,recipe=unit['recipe_blob_identity'],inputs=input_ids,compiler=compiler,module_products=products))





def freeze_stage(unit,stage,*,layout,catalog,table,output,source_products=None):
 matches=table.get((stage['program_hash'],stage['hardware_stage']),[])
 need(len(matches)==1,'unique native-stage static code source required');static=matches[0]
 raw,_=checked_bytes(Path(stage['metadata']['path']),expected=stage['metadata']['sha256']);meta,_=metadata_sections(raw,layout)
 if meta['stage']=='geometry':
  return freeze_geometry(metadata_ref=stage['metadata'],spirv_ref=stage['spirv'],profile_ref=unit['profile']['reference'],layout=layout,game_root=catalog['game_root'],catalog=catalog,table=table,output=output,source_products=source_products)
 if meta['fetch']is not None:
  row=projection_row(unit,stage,meta,static['identity']);project(row)
  return freeze_projection(row,layout=layout,catalog=catalog,table=table,output=output,source_products=source_products)
 reasons=module_constraints(meta);need(not reasons,';'.join(reasons))
 refs=[r for variant in static['variants']for r in variant['evidence_refs']];need(refs,'independent static source reference')
 return freeze_module(stage=stage,profile_reference=unit['profile']['reference'],layout=layout,game_root=catalog['game_root'],catalog=catalog,static_identity=static['identity'],evidence=refs[0],output=output,source_products=source_products)

def atomic_json(path,value):
 temp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp')
 with temp.open('x')as stream:
  json.dump(value,stream,sort_keys=True,separators=(',',':'));stream.write('\n');stream.flush();os.fsync(stream.fileno())
 os.replace(temp,path)

def _companion_stages(units):
 from game_companion_modules import stage_key
 for unit in units:
  if unit['record_type']!='offline-pso-input':continue
  for stage in unit['stages']:
   if stage['logical_stage']=='vertex'and stage['hardware_stage']in('vertex','export','local'):
    yield unit,stage,stage_key(unit,stage)


def companion_targets(units,table,*,generic=None):
 """Collect typed targets and, when requested, check generic coverage in one pass."""
 targets=collections.defaultdict(dict);required_code={};observed={};gaps=collections.Counter()
 for unit,stage,key in _companion_stages(units):
  matches=table.get((stage['program_hash'],stage['hardware_stage']),[])
  if generic is not None:generic(unit,stage,key,matches)
  if len(matches)!=1:
   gaps['missing-or-ambiguous-static-source']+=1;continue
  targets[key][stage['serialized_spec_sha256']]=stage['metadata']
  required_code[key]=matches[0]['identity']['code_sha256'];observed[key]=stage['spirv']
 return targets,required_code,observed,dict(gaps)


def _generic_target_admission(index,*,layout,catalog,products,nonce,cohort,check,finished=None):
 """Admit every distinct complete generic input for a typed scheduling target.

 Repeated draw keys with the SAME projection are not additional variants. This
 neither manufactures a typed companion nor consumes a generic proof as one.
 The full stage loop independently revalidates/uses its generic product.
 """
 covered={};verified=set()

 def admit(unit,stage,key,matches):
  check()
  # Prefer the existing typed admission path without another generic read.
  if index.get('companion_required_index',{}).get(digest(list(key))):return
  if covered.get(key)is False:return
  try:
   need(len(matches)==1,'unique native-stage static code source required')
   static=matches[0]['identity'];identity=catalog['game_identity']
   uid=stage_input_identity(unit,stage,static,layout,identity)
   if uid not in verified:
    entry,previous=indexed_stage_module(index,uid,unit,stage,static,layout,identity)
    if entry is None and finished is not None:
     entry=finished.find(uid,unit,stage,static)
     if entry is not None:index['modules'][uid]=entry
    need(entry is not None,'required generic module unavailable')
    if previous is not None or entry.get('input_id',uid)!=uid:
     verify_projection_association(uid,entry,unit,stage,static,layout,identity)
    if finished is not None and finished.foreign(entry):finished.verify(uid,entry,unit,stage,static)
    else:verify_existing_module(uid,entry,stage,products=products,catalog=catalog,nonce=nonce,cohort=cohort)
    verified.add(uid)
   covered[key]=True
  except(ValueError,OSError,KeyError,TypeError):covered[key]=False

 return admit,covered


def prepared_generic_targets(units,table,index,*,layout,catalog,products,nonce,cohort,check,finished=None):
 admit,covered=_generic_target_admission(index,layout=layout,catalog=catalog,products=products,
    nonce=nonce,cohort=cohort,check=check,finished=finished)
 for unit,stage,key in _companion_stages(units):
  admit(unit,stage,key,table.get((stage['program_hash'],stage['hardware_stage']),[]))
 return {key for key,valid in covered.items()if valid}


class FinishedModules:
 """Bounded candidate pool; only this phase's full original read grants reuse.

 Cohorts and automatic nonces locate original publications. They do not alter
 completed SPIR-V. No original packet, native receipt or output is rewritten.
 """
 LIMIT=32*1024*1024
 MAX_ROOTS=128
 MAX_ENTRIES=32768
 def __init__(self,*,gpu,root,component,catalog,layout,products,check):
  from game_companion_modules import compiler_contract
  self.gpu=gpu;self.root=root;self.component=component;self.catalog=catalog;self.layout=layout;self.products=products;self.check=check
  self.contract=compiler_contract(component);self.loaded=False;self.writable=False;self.dirty=False;self.value=None;self.path=None;self.metadata_bytes=0
  self.counts=collections.Counter();self.fences={};self.histories={};self.history_groups=[];self.discovered=False
 def _stamp(self,path):
  from incremental_file_hashes import stat_stamp
  return stat_stamp(Path(path).lstat())
 def _read(self,path,**options):
  raw,ref=checked_bytes(path,**options);self.counts['direct_validation_reads']+=1;self.counts['direct_validation_bytes']+=len(raw);return raw,ref
 def _metadata(self,path):
  need(self.metadata_bytes<self.LIMIT,'finished module metadata budget')
  raw,_=checked_bytes(path,limit=self.LIMIT-self.metadata_bytes);self.metadata_bytes+=len(raw)
  self.counts['metadata_bytes']+=len(raw);return json.loads(raw)
 def _load(self):
  if self.loaded:return
  self.loaded=True
  if self.contract is None:return
  source=directory(Path(self.catalog['game_root']))
  if source.parent.parent!=self.gpu/'automatic-game-inputs/source-views':
   from launcher_source_view import catalogue_projection_path
   catalogue_projection_path(self.gpu,source)
  need(source.name=='view'and stat.S_IMODE(source.stat().st_mode)==0o500,'current readonly finished-module source')
  store=self.gpu/'automatic-game-inputs/generic-module-products-v1';store.mkdir(mode=0o700,exist_ok=True);directory(store);need(stat.S_IMODE(store.stat().st_mode)==0o700,'private finished module registry')
  binding=dict(schema=1,kind='finished-generic-geometry-modules',compiler=self.contract)
  self.path=store/(digest(binding)+'.json');blank=dict(binding=binding,layout=None,indices={},products={})
  try:
   saved=self._metadata(self.path);need(set(saved)==set(blank)and saved['binding']==binding,'finished module registry contract')
   need(isinstance(saved['indices'],dict)and len(saved['indices'])<=self.MAX_ROOTS and isinstance(saved['products'],dict)and len(saved['products'])<=self.MAX_ENTRIES,'bounded finished module index')
   need(all(isinstance(rows,list)and len(rows)<=64 for rows in saved['products'].values()),'bounded finished module candidates')
   self.value=saved;self.writable=True
  except(OSError,ValueError,KeyError,TypeError):self.value=blank;self.writable=not os.path.lexists(self.path)
 def _before_history(self,paths):
  from startup_change_journal import query
  missing=sorted({str(Path(path))for path in paths}-self.histories.keys());groups=[]
  for start in range(0,len(missing),16):
   roots=[Path(p)for p in missing[start:start+16]];token=query(roots);self.counts['validation_history_queries']+=1
   need(token is not None,'finished module history unavailable');groups.append((roots,token))
  # Failed candidate reads never make unrelated fallback work depend on them.
  # Only a fully admitted product commits these original BEFORE tokens.
  return groups
 def _pins(self,paths,case):
  pins={};dirs={case,case/'input',case/'output',Path(self.catalog['game_root'])}
  for name in paths:
   p=Path(name);s=p.lstat();need(p==p.resolve(strict=True)and(p.is_relative_to(case)or p.is_relative_to(self.gpu/'cache')),'original/current finished module file role')
   need(stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1 and not s.st_mode&0o022 and s.st_size>0,'private finished module file')
   pins[str(p)]=self._stamp(p);dirs.add(p.parent)
  for p in dirs:
   s=p.lstat();need(p==p.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid()and not s.st_mode&0o022,'private finished module directory')
   if p==Path(self.catalog['game_root']):need(stat.S_IMODE(s.st_mode)==0o500,'current source remains readonly')
   pins[str(p)]=self._stamp(p)
  return pins
 def _same_pins(self,pins):return all(self._stamp(path)==stamp for path,stamp in pins.items())
 def _discover(self):
  """Refresh locators by index stamp. Selected products have their own proof."""
  self._load()
  if self.value is None or self.discovered:return
  self.discovered=True;auto=self.root.parent;state=self.value
  if state['layout']!=self._stamp(auto):
   indices={};seen=0;candidates=[]
   for path in auto.iterdir():
    self.check();seen+=1;need(seen<=8192,'bounded finished module namespace discovery')
    if path==self.root or len(path.name)!=64 or any(x not in'0123456789abcdef'for x in path.name):continue
    index=path/'index.json'
    try:
     info=index.lstat()
     if stat.S_ISREG(info.st_mode):candidates.append((-info.st_mtime_ns,str(index)))
    except OSError:continue
   # Prefer recent metadata only as a locator; no namespace or index body
   # supplies authority. Excess history does not cancel all selected roots.
   for _,name in sorted(candidates):
    if len(indices)>=self.MAX_ROOTS:self.counts['root_budget_deferred']+=1;continue
    indices[name]=state['indices'].get(name,{})
   state['indices']=indices;state['layout']=self._stamp(auto);self.dirty=True;self.counts['namespace_discoveries']+=1
  for name,old in list(state['indices'].items()):
   self.check();path=Path(name)
   try:
    need(path == auto/path.parent.name/'index.json' and path.parent != self.root
         and re.fullmatch('[0-9a-f]{64}', path.parent.name) is not None,
         'original finished module index role')
    stamp=self._stamp(path)
    # These rows only locate packets. Changes below a namespace are handled
    # by verify() and publish() for the actual selected files, not by
    # replaying every candidate namespace's journal during discovery.
    if isinstance(old, dict) and old.get('stamp')==stamp:
     self.counts['index_metadata_reuses']+=1;continue
    saved=self._metadata(path);self.counts['index_reads']+=1
    need(saved.get('schema')==1 and saved.get('compiler_identity')==path.parent.name and isinstance(saved.get('modules'),dict)and len(saved['modules'])<=self.MAX_ENTRIES,'original module candidate index')
    need(self._stamp(path)==stamp,'finished source index changed')
    # Replace this metadata producer's hints only, never original products.
    for key,rows in list(state['products'].items()):
     kept=[row for row in rows if row.get('source_index')!=name]
     if kept:state['products'][key]=kept
     else:state['products'].pop(key,None)
    total=sum(map(len,state['products'].values()))
    for uid,entry in saved['modules'].items():
     if not isinstance(uid,str)or len(uid)!=64 or any(x not in'0123456789abcdef'for x in uid):continue
     if total>=self.MAX_ENTRIES:self.counts['candidate_budget_deferred']+=1;break
     bucket=state['products'].setdefault(uid,[])
     if len(bucket)<64:bucket.append(dict(source_index=name,entry=entry));total+=1
    state['indices'][name]=dict(stamp=stamp);self.dirty=True
   except(OSError,ValueError,KeyError,TypeError):
    for key,rows in list(state['products'].items()):state['products'][key]=[row for row in rows if row.get('source_index')!=name]
    self.counts['index_refusals']+=1;self.dirty=True
 def foreign(self,entry):return Path(entry['packet']).parent.parent.parent!=self.root
 def _refs(self,p):
  refs=[p[k]for k in('code','profile','spec','flat','expected_spirv','walker')if p.get(k)is not None]
  if p.get('gs_copy'):refs.append(p['gs_copy']['code'])
  if p.get('source_metadata',{}).get('header'):refs.append(p['source_metadata']['header'])
  refs.extend(row['reference']for row in p.get('projection_source_keys',[]))
  return refs
 def _matching_contract(self, declared):
  if not isinstance(declared,dict) or not self.contract or type(declared.get('schema')) is not int:return False
  producer=declared.get('producer_library_sha256')
  if not isinstance(producer,str) or not re.fullmatch('[0-9a-f]{64}',producer):return False
  if declared==dict(self.contract,producer_library_sha256=producer):return True
  return (self.contract['module']==_MAPPED_MODULE and self.contract['serialization_abi']==_MODULE_ABI
          and declared==dict(self.contract,module=_PRIOR_MODULE,producer_library_sha256=_PRIOR_LIBRARY))

 def verify(self,uid,entry,unit,stage,static):
  """Full exact current inputs, original provenance and verified compiler compatibility."""
  from geometry_packet_admission import verify_stage_binding,verify_receipt
  self._load();need(self.value is not None,'witnessed module compatibility required')
  current_refs=dict(profile=unit['profile']['reference'],metadata=stage['metadata'],spirv=stage['spirv'],static=static,key=unit.get('key',{}).get('reference')if stage['logical_stage']=='vertex'else None)
  token=digest(dict(uid=uid,entry=entry,current=current_refs));cached=self.fences.get(token)
  if cached is not None:
   need(self._same_pins(cached),'finished module changed after admission');self.counts['same_phase_reuses']+=1;return entry
  packet_path=Path(entry['packet']);case=packet_path.parent.parent;origin=case.parent
  need(case.name.startswith('module-'+uid+'-')and len(case.name)==len('module-')+64+1+16 and all(x in'0123456789abcdef'for x in case.name[-16:]),'original exact module case')
  need(packet_path==case/'input/packet.json'and origin.parent==self.root.parent and len(origin.name)==64,'original module namespace role')
  directory(origin);need(not origin.stat().st_mode&0o022,'private original module namespace')
  need(Path(entry['receipt'])==case/'output/result.json'and Path(entry['spirv'])==case/'output/module.spv','original module outputs')
  declared = entry.get('module_compilation_contract')
  if declared is not None:
   need(self._matching_contract(declared),'original actual module contract')
  packet_pin = self._stamp(packet_path)
  raw,_=self._read(packet_path,limit=256*1024,expected=entry['packet_sha256']);p=json.loads(raw)
  need(self._stamp(packet_path) == packet_pin, 'original module packet changed during read')
  publication=p['automatic_preparation'];need(set(publication)=={'schema','nonce','cohort'}and type(publication['schema'])is int and publication['schema']==1 and all(isinstance(publication[k],str)and len(publication[k])==64 and all(x in'0123456789abcdef'for x in publication[k])for k in('nonce','cohort')),'original automatic publication')
  expected=compiler_identity(self.component,self.component['library_sha256'],self.layout,publication['cohort'])
  if declared is not None and declared['module']!=self.contract['module']:
   # Preserve the actual producer namespace and nonce. Static derivations,
   # marker-equivalent outputs and companion proofs are not generic modules.
   need(p['kind'] in ('owned-gcn-module-input','owned-gcn-fetch-projection-module-input',
                      'owned-gcn-tessellation-module-input','owned-gcn-geometry-module-input')
        and 'static_derivation' not in p and p['expected_spirv']['sha256']==stage['spirv']['sha256'],
        'original generic module must match the current observed SPIR-V')
   expected=digest(dict(schema=3,recipe='module-compilation-compatibility',
       native_module_domain=declared['module'],layout=layout_abi_identity(self.layout),cohort=publication['cohort']))
  need(expected==origin.name,'original same actual compiler domain')
  from incremental_file_hashes import stat_stamp
  nonce_path=origin/'nonce';ns=nonce_path.lstat();need(nonce_path==nonce_path.resolve(strict=True)and stat.S_ISREG(ns.st_mode)and ns.st_uid==os.getuid()and ns.st_nlink==1 and not ns.st_mode&0o022,'private original namespace nonce')
  nonce_pin=stat_stamp(ns)
  nonce=self._read(nonce_path,limit=64)[0].decode();need(self._stamp(nonce_path)==nonce_pin,'original nonce changed during read')
  need(publication['nonce']==nonce,'original namespace nonce')
  need(p['layout']['serialization_abi_sha256']==layout_abi_identity(self.layout),'actual module serialization ABI')
  verify_stage_binding(unit,stage,p)
  need(p['code']['sha256']==static['code_sha256'],'current exact program code')
  current=[unit['profile']['reference'],stage['metadata'],stage['spirv']]
  if 'fetch_projection'in p:current.append(unit['key']['reference'])
  frozen_refs=self._refs(p)
  need(all(type(ref['bytes'])is int and ref['bytes']>0 for ref in frozen_refs)and sum(ref['bytes']for ref in frozen_refs)<=2*1024*1024,'original complete module byte budget')
  paths=[packet_path,entry['receipt'],entry['spirv'],origin/'nonce',*(r['path']for r in frozen_refs),*(r['path']for r in current)]
  # nonce is the only source-root file outside the original case.
  pins=self._pins([x for x in paths if x!=origin/'nonce'],case)
  need(pins[str(packet_path)] == packet_pin, 'original module packet changed before input verification')
  pending_history=self._before_history([origin,Path(self.catalog['game_root']),Path(stage['metadata']['path']).parent])
  source_products = getattr(self.products, 'source_products', None)
  if stage['hardware_stage']=='geometry':
   from run_owned_geometry_contracts import _read_geometry_inputs
   original = _read_geometry_inputs(packet_path, p, self.catalog, source_products=source_products,
                                    allow_compatible_container=True, read=self._read)
  else:
   original = _read_module_inputs(packet_path, p, self.catalog, source_products=source_products, read=self._read)
  proof = json.loads(self._read(Path(entry['receipt']), limit=256*1024, expected=entry['receipt_sha256'])[0])
  output = validate_call(0, proof, case/'output', p, read=self._read)
  verify_receipt(p, proof, entry['packet_sha256'])
  need(proof['spirv_sha256'] == entry['spirv_sha256'], 'indexed original module output digest')
  # The original native fetch reader also consumes these frozen key/header
  # references. Preserve their integrity, beyond ordinary code/spec inputs.
  extra=([p['source_metadata']['header']]if p.get('source_metadata',{}).get('header')else[])+[row['reference']for row in p.get('projection_source_keys',[])]
  for ref in extra:
   data,_=self._read(Path(ref['path']),expected=ref['sha256']);need(len(data)==ref['bytes'],'original frozen fetch proof extent')

  held={}
  for ref in current:
   data,_=self._read(Path(ref['path']),expected=ref['sha256']);need(len(data)==ref['bytes'],'actual current compile input extent');held[ref['path']]=data;self.counts['current_input_bytes']+=len(data)
  for name,ref in [('profile',unit['profile']['reference']),('expected_spirv',stage['spirv'])]:need(held[ref['path']]==original[name],'actual current '+name+' equality')
  need(output==held[stage['spirv']['path']],'actual completed module output equality')
  metadata=held[stage['metadata']['path']];meta,sections=metadata_sections(metadata,self.layout)
  need(_stage_input_identity(unit,stage,static,self.layout,self.catalog['game_identity'],meta)==uid,
       'complete current compilation identity')
  spec=sections['specialization'];actual_spec=metadata[spec['offset']:spec['offset']+spec['bytes']]
  if stage['hardware_stage']=='geometry':
   from owned_geometry_inputs import sanitized_spec
   actual_spec,rebinding,geometry=sanitized_spec(metadata,meta,sections,self.layout)
   need(rebinding==p['spec_rebinding']and geometry==p['geometry_runtime'],'exact GS copy/rebinding/scalar input')
  need(actual_spec==original['spec'],'actual complete specialization equality')
  for name,section in [('flat','flattened_table_audit_only'),('walker','walker_forbidden')]:
   s=sections[section];data=metadata[s['offset']+(8 if name=='flat'else 0):s['offset']+s['bytes']]
   need(data==original.get(name,b''),'actual current '+name+' equality')
  if 'fetch_projection'in p:
   from decode_shader_cache import decode_key
   need(decode_key(held[unit['key']['reference']['path']],self.layout)==unit['key']['decoded'],'actual current fetch key decoding')
   need(project(projection_row(unit,stage,meta,static))==p['fetch_projection'],'actual current complete fetch projection')
  need(self._same_pins(pins)and self._stamp(origin/'nonce')==nonce_pin,'finished module changed during admission')
  pins[str(origin/'nonce')]=nonce_pin;self.fences[token]=pins;self.counts['verified_products']+=1
  for roots,history in pending_history:
   self.history_groups.append((roots,history));self.histories.update({str(path):history for path in roots})
  self.counts['verified_geometry'if stage['hardware_stage']=='geometry'else'verified_generic']+=1
  return entry
 def find(self,uid,unit,stage,static):
  try:self._discover()
  except(OSError,ValueError,KeyError,TypeError):self.counts['discovery_refusals']+=1;return None
  if self.value is None:return None
  current, legacy = [], []
  for row in self.value['products'].get(uid,[])[:64]:
   try:
    entry = row['entry']
    if not self.foreign(entry):
     continue
    declared = entry.get('module_compilation_contract')
    if declared is None:
     legacy.append(entry)
    elif self._matching_contract(declared):
     current.append(entry)
    else:
     self.counts['candidate_contract_refusals'] += 1
   except (OSError, ValueError, KeyError, TypeError):
    self.counts['candidate_contract_refusals'] += 1
  # A matching declaration only orders work. Full original-byte admission
  # still checks every selected candidate, including a legacy fallback.
  for entry in current + legacy:
   self.check()
   self.counts['candidate_attempts'] += 1
   try:
    return self.verify(uid,entry,unit,stage,static)
   except (OSError, ValueError, KeyError, TypeError):
    self.counts['candidate_refusals'] += 1
  return None
 def register(self,uid,entry):
  """Called only after this phase's original full product admission."""
  try:self._load()
  except(OSError,ValueError,KeyError,TypeError):return
  if self.value is None:return
  rows=self.value['products'].setdefault(uid,[])
  if any(row.get('entry')==entry for row in rows):return
  if len(rows)>=64 or sum(map(len,self.value['products'].values()))>=self.MAX_ENTRIES:return
  rows.append(dict(source_index=None,entry=entry));self.dirty=True;self.counts['registered_products']+=1
 def publish(self):
  from startup_change_journal import unchanged
  # ORIGINAL permissions: until this phase closes, emitted wrappers/indexes
  # are merely retained candidates. A failed fence never returns ready.
  need(all(self._same_pins(pins)for pins in self.fences.values()),'finished product changed before phase publication')
  for roots,history in self.history_groups:
   self.counts['validation_history_queries']+=1
   need(unchanged(history,roots),'finished product history unavailable or changed')
  if not self.dirty or not self.writable:return False
  raw=json.dumps(self.value,sort_keys=True,separators=(',',':')).encode()+b'\n'
  if len(raw)>self.LIMIT:return False
  temp=self.path.with_name(self.path.name+'.'+secrets.token_hex(8)+'.tmp');fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600)
  with os.fdopen(fd,'wb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
  os.replace(temp,self.path);self.dirty=False;return True


def _automatic_packet(packet,path,nonce,cohort):
 packet['automatic_preparation']=dict(schema=1,nonce=nonce,cohort=cohort)
 atomic_json(path,packet)

def _capability(component,gpu,*,runner=None,require_companion=False,runtime_profile=None):
 from game_pso_component import _run_bounded_capability,module_linkage
 from gpu_candidate_identity import module_worker_linkage
 from launcher_runtime_profile import capability_environment
 linkage=module_linkage(component,runtime_profile,stage=component.get('backend_root'))
 with capability_environment(gpu,runtime_profile,'module-cap-',qa_root=gpu)as env:
  result=(runner or _run_bounded_capability)([str(component['module_consumer']),'--capability'],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=10,env=env)
 need(result.returncode==0,'module capability query failed')
 lines=result.stdout.decode().splitlines();need(len(lines)==1 and lines[0].startswith('GAME_MODULE_CAPABILITY '),'actual module capability envelope')
 cap=json.loads(lines[0].split(' ',1)[1]);need(cap.get('schema')==1 and cap.get('cpu_only')is True and cap.get('automatic_input_root')==ROOT_POLICY and cap.get('requires_nonce_and_cohort')is True and cap.get('diagnostic_only')is False and cap.get('packet_schema')==1,'actual automatic module capability required')
 need(module_worker_linkage(cap)==linkage,'actual module capability linkage differs from the package')
 if require_companion:need(cap.get('companion_contract_schema')==1,'actual typed companion consumer capability required')
 return cap

def coherent_component(component,*,gpu,selected_renderer,backend_root,resolver=None,capability_runner=None,runtime_profile=None,capability_sink=None):
 """Verify actual signed ARM load edges and bytes, not an asserted ready flag."""
 need(component.get('coherent_renderer')is True and component.get('diagnostic_only')is False,'coherent non-diagnostic module component required')
 from warm_archive_manifest import resolve_gpu_identity
 from game_pso_component import module_worker_identity
 resolver=resolver or resolve_gpu_identity
 code_args={'code_owners':(0,os.getuid())}if runtime_profile is not None else{}
 consumer=Path(component['module_consumer']);raw,ref=checked_bytes(consumer,limit=64*1024*1024,expected=component['module_consumer_sha256'],**code_args)
 if runtime_profile is not None:
  runtime_profile.code(consumer);runtime_profile.code(selected_renderer)
  need(Path(backend_root)==runtime_profile.bundle.stage,'formal module backend root')
 original=resolver(Path(selected_renderer),Path(backend_root),**code_args)
 actual=module_worker_identity(consumer,Path(backend_root),component,runtime_profile=runtime_profile,resolver=resolver)
 if actual.get('module_worker_linkage')is not None:
  need(original['library_sha256']==component['library_sha256']and original['library']==str(component['library']),
       'detached module requires the actual selected capture renderer')
  actual=dict(actual,renderer_provenance=original)
 else:need(actual['library_sha256']==original['library_sha256']==component['library_sha256']and actual['library']==original['library'],'consumer and selected renderer require identical actual DSO')
 capabilities=_capability(component,gpu,runner=capability_runner,require_companion=True,runtime_profile=runtime_profile)
 if capability_sink is not None:capability_sink(capabilities)
 return actual

def run_module(component,packet,output,case,gpu,nonce,cohort,check,identity):
 """One CPU child; verify actual native linkage before accepting any outputs."""
 from gpu_candidate_identity import module_worker_linkage
 output.mkdir(mode=0o700);temp=case/'tmp';temp.mkdir(mode=0o700)
 env={k:v for k,v in os.environ.items()if not k.startswith(('BB_','DYLD_'))};env.update(BB_GPU_USER_DIR=str(gpu),BB_MODULE_PREPARATION_NONCE=nonce,BB_MODULE_PREPARATION_COHORT=cohort,TMPDIR=str(temp),DYLD_PRINT_LIBRARIES='1')
 if component.get('_runtime_profile')is not None:env.update(component['_runtime_profile'].child_environment())
 out=case/'stdout.log';err=case/'stderr.log';start=time.monotonic()
 with out.open('x')as stdout,err.open('x')as stderr:
  proc=subprocess.Popen([str(component['module_consumer']),str(packet),str(output)],stdout=stdout,stderr=stderr,env=env,start_new_session=True)
  try:
   while proc.poll()is None:
    check();need(time.monotonic()-start<=30,'module compiler30s budget');need(out.stat().st_size+err.stat().st_size<=8*1024*1024,'module output budget')
    try:proc.wait(timeout=.05)
    except subprocess.TimeoutExpired:pass
  finally:
   if proc.poll()is None:
    os.killpg(proc.pid,signal.SIGTERM)
    try:proc.wait(timeout=3)
    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
 loaded=set()
 with err.open()as lines:
  for line in lines:
   need(len(line)<=65536,'bounded native load record');image=dyld_gpu_image(line,proc.pid)
   if image is not None:loaded.add(image)
 need(out.stat().st_size+err.stat().st_size<=8*1024*1024,'module output budget')
 linkage=module_worker_linkage(identity)
 if linkage is None:verify_loaded_gpu(loaded,identity)
 else:need(not loaded,'detached compiler unexpectedly loaded a renderer')
 result=result_record(out.read_text());p=json.loads(checked_bytes(packet,limit=256*1024)[0])
 need(module_worker_linkage(result)==linkage,'native module result did not attest the admitted linkage')
 if proc.returncode==65 and result.get('status')=='rejected':
  need(result.get('candidate_only')is True and all(result.get(k)is False for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read'))and not list(output.iterdir()),'clean native refusal without partial outputs')
  raise NativeModuleRejected(result.get('error','native input rejected'))
 if p['kind'].startswith('owned-fetch-companion-'):
  from game_companion_modules import validate_call as validate_typed_companion
  validate_typed_companion(proc.returncode,result,output,p)
 else:validate_call(proc.returncode,result,output,p)
 checked_bytes(Path(component['module_consumer']),limit=64*1024*1024,expected=component['module_consumer_sha256'],**({'code_owners':(0,os.getuid())}if component.get('_runtime_profile')is not None else{}))
 return result

def selected_units(caches,*,gpu,state_root,title,layout,check,candidate_manifest=None):
 """Reuse the original candidate builder's snapshot when one is supplied."""
 allowed=set()
 for rawcache in caches:
  cache=directory(Path(rawcache));need(cache.is_relative_to(gpu/'cache')and cache.name.startswith(title+'-metal-'),'only selected original launch cache');allowed.add(str(cache))
 if candidate_manifest is None:
  for cache in sorted(allowed):yield from cache_records(Path(cache),layout,check)
  return
 reference=candidate_manifest if isinstance(candidate_manifest,dict)else dict(path=str(candidate_manifest))
 path=Path(reference['path']);need(path.is_absolute()and path==path.resolve(strict=True)and path.is_relative_to(state_root),'owned original preparation manifest')
 fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
 with os.fdopen(fd,'rb')as stream:
  before=os.fstat(stream.fileno());need(stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid()and before.st_nlink==1 and before.st_size<=256*1024*1024,'bounded owned original candidate snapshot');sha=hashlib.sha256();n=0
  # Authenticate the complete original manifest before publishing any child
  # result. This is a streaming JSONL byte pass, not another cache inventory.
  initial=hashlib.sha256();total=0
  while block:=stream.read(1024*1024):
   check();total+=len(block);need(total<=256*1024*1024,'candidate snapshot byte bound');initial.update(block)
  if 'sha256'in reference:need(initial.hexdigest()==reference['sha256'],'original candidate snapshot SHA')
  stream.seek(0)
  while True:
   check();raw=stream.readline(256*1024+1)
   if not raw:break
   n+=1;need(n<=MAX_RECORDS and len(raw)<=256*1024 and raw.endswith(b'\n'),'bounded original candidate rows');sha.update(raw);unit=json.loads(raw);need(unit.get('namespace',{}).get('cache')in allowed,'candidate from selected original cache only');yield unit
  after=os.fstat(stream.fileno());need((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)==(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns),'original candidate snapshot changed')
  if 'sha256'in reference:need(sha.hexdigest()==reference['sha256'],'original candidate snapshot SHA')

def prepare(static_context,*,project,caches,component,cohort,check=lambda:None,environment=None,
            selected_renderer=None,backend_root=None,page_size=16,seconds=600,
            native_runner=run_module,identity_resolver=None,capability_runner=None,candidate_manifest=None,runtime_profile=None,geometry_only=False):
 """Original-launcher module preparation entry. No alternate frontend/CLI batch.

 All selected records are visited, exact states are indexed, and native misses
 are processed in consecutive bounded pages in this launch until the total
 budget/guard stops work. The same stable index resumes on the next launch.
 Return GS resolver feeds the existing original PSO queue, never a second queue.
 """
 if not component:return dict(status='unavailable',reason='coherent CPU module component unavailable',geometry_resolver=None)
 if not component.get('coherent_renderer')or component.get('diagnostic_only')is not False:return dict(status='unavailable',reason='targeted or diagnostic consumer cannot prepare runtime inputs',geometry_resolver=None)
 environment=environment or {};gpu=directory(Path(environment.get('BB_GPU_USER_DIR')or static_context['gpu_root']));project=directory(Path(project))
 from launcher_runtime_profile import work
 state_root=work(project,runtime_profile)
 if runtime_profile is not None:
  runtime_profile.work(project);runtime_profile.gpu(gpu);component={**component,'_runtime_profile':runtime_profile}
 else:need(gpu.is_relative_to(project/'state')and gpu!=project/'state','selected isolated GPU root')
 need(0<page_size<=128 and 0<seconds<=600,'bounded original startup preparation page')
 selected_renderer=selected_renderer or environment.get('BB_GPU_PROCESS');backend_root=backend_root or component.get('backend_root')
 if not selected_renderer or not backend_root:return dict(status='unavailable',reason='selected renderer/packaged load-edge root unavailable',geometry_resolver=None)
 capabilities={}
 identity=coherent_component(component,gpu=gpu,selected_renderer=selected_renderer,backend_root=backend_root,resolver=identity_resolver,capability_runner=capability_runner,runtime_profile=runtime_profile,capability_sink=capabilities.update)
 need(len(cohort)==64 and all(x in'0123456789abcdef'for x in cohort),'compiler cohort identity')
 layout=component['native_layout'];catalog=json.loads(checked_bytes(Path(static_context['catalog']),limit=32*1024*1024)[0]);need(Path(catalog['game_root'])==Path(static_context['game_root']),'actual final game source root')
 table=lookup_table(list(rows(Path(static_context['index']))));need(len(caches)<=128,'selected cache count budget')
 renderer=identity.get('renderer_provenance',identity)
 compiler=compiler_identity(component,renderer['library_sha256'],layout,cohort)
 auto=gpu/'automatic-game-inputs';auto.mkdir(mode=0o700,exist_ok=True);directory(auto);root=auto/compiler;root.mkdir(mode=0o700,exist_ok=True);directory(root)
 nonce_path=root/'nonce';
 if not nonce_path.exists():nonce_path.write_text(secrets.token_hex(32))
 nonce=checked_bytes(nonce_path,limit=64)[0].decode();need(len(nonce)==64 and all(x in'0123456789abcdef'for x in nonce),'owned preparation nonce')
 index_path=root/'index.json';index=json.loads(checked_bytes(index_path,limit=32*1024*1024)[0])if index_path.exists()else dict(schema=1,compiler_identity=compiler,modules={},geometry={},rejected={})
 need(index.get('schema')==1 and index.get('compiler_identity')==compiler,'same complete producer identity')
 provenance=dict(schema=1,source_identity=static_context['identity'],game_root=str(static_context['game_root']),
  catalog=dict(path=str(static_context['catalog']),sha256=file_sha(static_context['catalog'])),
  index=dict(path=str(static_context['index']),sha256=file_sha(static_context['index'])))
 source_record=root/('source-selection-'+digest(provenance)+'.json')
 encoded=json.dumps(provenance,sort_keys=True,separators=(',',':')).encode()+b'\n'
 try:checked_bytes(source_record,limit=16384,expected=hashlib.sha256(encoded).hexdigest())
 except(OSError,ValueError,TypeError):
  if os.path.lexists(source_record):source_record=root/(source_record.stem+'-retry-'+secrets.token_hex(8)+'.json')
  from prepare_game_psos import new_bytes
  new_bytes(root,source_record.name,encoded)
 from module_product_schedule import ModuleProducts
 products=ModuleProducts(root=root,source=static_context['game_root'],compiler=compiler,catalog=static_context['catalog'],check=check,catalog_value=catalog)
 from module_source_products import SourceProducts
 with SourceProducts(auto/'source-products-v1',check,source_root=products.source,
        source_current=products._current_source if products.readonly_source else None) as source_products:
  products.source_products=source_products
  finished=FinishedModules(gpu=gpu,root=root,component=component,catalog=catalog,layout=layout,products=products,check=check)
  counts=collections.Counter();gaps=collections.Counter();start=time.monotonic();admitted={};visited=set();observed_static=set()
  typed_ready={};typed_report=dict(status='unavailable',reason='normal-path companion capture not configured')
  required_targets=set();target_inputs=collections.defaultdict(set);target_identity_gaps=collections.defaultdict(collections.Counter)
  if static_context.get('capture_root')is not None:
   from game_companion_modules import prepare as prepare_companions,stage_key
   profiles={}
   for cache in caches:
    path=Path(cache)/'profile.bin';_,ref=checked_bytes(path);profiles[ref['sha256']]=ref
   admit_generic,generic_coverage=_generic_target_admission(index,layout=layout,catalog=catalog,
       products=products,nonce=nonce,cohort=cohort,check=check,finished=finished)
   targets,required_code,observed_modules,association_gaps=companion_targets(
       selected_units(caches,gpu=gpu,state_root=state_root,title=catalog['game_identity']['TITLE_ID'],layout=layout,check=check,candidate_manifest=candidate_manifest),table,generic=admit_generic)
   required_targets=set(targets)
   generic={key for key,valid in generic_coverage.items()if valid}
   for key in generic:targets.pop(key,None)
   typed_report,typed_ready=prepare_companions(context=static_context,gpu=gpu,root=root,component={**component,'library':renderer['library']},identity=identity,catalog=catalog,cohort=cohort,nonce=nonce,profiles=profiles,targets=targets,index=index,index_path=index_path,check=check,deadline=start+seconds,native_runner=native_runner,
       required_only=True,required_code=required_code,observed_modules=observed_modules,validation_products=products,capabilities=capabilities)
   typed_report['static_association_gaps']=association_gaps
   typed_report.setdefault('counts',{})['unresolved_static_stage_records']=sum(association_gaps.values())
   typed_report['counts']['initial_verified_generic_target_coverage']=len(generic)
  links_path=root/('stage-links-'+str(time.time_ns())+'.jsonl');recipes_path=root/('recipe-links-'+str(time.time_ns())+'.jsonl');link_bytes=0
  def emit(stream,value):
   nonlocal link_bytes
   raw=json.dumps(value,sort_keys=True,separators=(',',':'))+'\n';link_bytes+=len(raw.encode());need(link_bytes<=64*1024*1024,'bounded automatic association ledger');stream.write(raw)
  stages_stream=links_path.open('x');recipes_stream=recipes_path.open('x')
  try:
   from game_companion_modules import progress_items
   units=selected_units(caches,gpu=gpu,state_root=state_root,title=catalog['game_identity']['TITLE_ID'],layout=layout,check=check,candidate_manifest=candidate_manifest)
   total=candidate_manifest.get('records') if isinstance(candidate_manifest,dict) else None
   for unit in progress_items('shader-modules',units,total or 0):
    check();counts['records']+=1;need(counts['records']<=MAX_RECORDS,'automatic module inventory bound')
    if unit['record_type']!='offline-pso-input':gaps[unit['reason']]+=1;continue
    stage_results={};input_ids=[]
    geometry_unit=any(s['logical_stage']=='geometry'for s in unit['stages'])
    for stage in unit['stages']:
     check();matches=table.get((stage['program_hash'],stage['hardware_stage']),[])
     if len(matches)!=1:gaps['missing-or-ambiguous-static-source']+=1;continue
     if typed_ready and not geometry_unit:
      from game_companion_modules import stage_key
      typed=typed_ready.get(stage_key(unit,stage))
      if typed is not None and stage['serialized_spec_sha256']in typed['target_spec_sha256s']and typed['facts']['code_sha256']==matches[0]['identity']['code_sha256']:
       uid=digest(dict(typed_input=typed['source_input_identity'],target_spec=stage['serialized_spec_sha256'],compiler=compiler));input_ids.append(uid);counts['typed_companion_stage_links']+=1;observed_static.add((stage['program_hash'],stage['hardware_stage']));stage_results[stage['logical_stage']]=typed
       emit(stages_stream,dict(input_id=uid,input_integrity_sha256=typed['source_input_identity'],permutation_hash=stage['permutation_hash'],program_hash=stage['program_hash'],hardware_stage=stage['hardware_stage'],logical_stage=stage['logical_stage'],recipe_blob_identity=unit['recipe_blob_identity'],typed_receipt=typed['receipt'],typed_companion_verified=True));continue
     target_key=stage_key(unit,stage)if required_targets else None
     try:uid=stage_input_identity(unit,stage,matches[0]['identity'],layout,catalog['game_identity'])
     except(ValueError,KeyError)as error:
      gaps[str(error)]+=1
      if target_key in required_targets:target_identity_gaps[target_key][str(error)]+=1
      continue
     if target_key in required_targets:target_inputs[target_key].add(uid)
     input_ids.append(uid)
     link=dict(input_id=uid,program_hash=stage['program_hash'],hardware_stage=stage['hardware_stage'],logical_stage=stage['logical_stage'],permutation_hash=stage['permutation_hash'],metadata_sha256=stage['metadata']['sha256'],profile_sha256=unit['profile']['reference']['sha256'],recipe_blob_identity=unit['recipe_blob_identity']);emit(stages_stream,link);observed_static.add((stage['program_hash'],stage['hardware_stage']))
     if uid in visited:
      counts['exact_source_reuses']+=1
      if uid in admitted:stage_results[stage['logical_stage']]=admitted[uid]
      continue
     visited.add(uid)
     try:existing,previous=indexed_stage_module(index,uid,unit,stage,matches[0]['identity'],layout,catalog['game_identity'])
     except(ValueError,OSError,KeyError,TypeError)as error:gaps[str(error)]+=1;continue
     repairing=False
     if existing is None:
      existing=finished.find(uid,unit,stage,matches[0]['identity'])
      if existing is not None:index['modules'][uid]=existing
     if existing is not None:
      try:
       if previous is not None or existing.get('input_id',uid)!=uid:verify_projection_association(uid,existing,unit,stage,matches[0]['identity'],layout,catalog['game_identity'])
       if finished.foreign(existing):finished.verify(uid,existing,unit,stage,matches[0]['identity'])
       else:verify_existing_module(uid,existing,stage,products=products,catalog=catalog,nonce=nonce,cohort=cohort)
       finished.register(uid,existing)
       if previous is not None:
        # No new native bytes: retain the old indexed product if interrupted.
        # Ordinary work/final checkpoints publish these scheduling aliases as
        # one batch, rather than rewriting the whole index for every alias.
        index['modules'][uid]=existing
        counts['legacy_projection_reuses']+=1
       stage_results[stage['logical_stage']]=admitted[uid]=existing;counts['verified_existing']+=1;continue
      except(ValueError,OSError,KeyError,TypeError)as error:
       # Preserve the previous index entry AND its untouched case directory.
       # Repair this exact required input through the original freezer/native
       # verifier; a bad old output is not a permanently rejected game input.
       repairing=True;counts['invalid_existing']+=1
       retained=dict(schema=1,input_id=uid,entry=existing,reason=str(error)[:1024])
       raw=json.dumps(retained,sort_keys=True,separators=(',',':')).encode()+b'\n'
       previous=root/('retained-module-'+uid+'-'+digest(retained)+'.json')
       try:checked_bytes(previous,limit=256*1024,expected=hashlib.sha256(raw).hexdigest())
       except(OSError,ValueError,TypeError):
        if os.path.lexists(previous):previous=root/(previous.stem+'-retry-'+secrets.token_hex(8)+'.json')
        from prepare_game_psos import new_bytes
        new_bytes(root,previous.name,raw)
     if uid in index.get('rejected',{})and not repairing:gaps['same-producer-rejected-input']+=1;continue
     if time.monotonic()-start>=seconds:gaps['bounded-total-budget-pending']+=1;continue
     if counts['native_attempts']%page_size==0:
      check();atomic_json(index_path,index);counts['pages']+=1
     # Interrupted/unpublished cases are preserved. A new owned attempt never
     # overwrites them and never turns their mere existence into readiness.
     case=root/('module-'+uid+'-'+secrets.token_hex(8));case.mkdir(mode=0o700)
     try:
      packet=freeze_stage(unit,stage,layout=layout,catalog=catalog,table=table,output=case/'input',source_products=source_products);path=case/'input/packet.json';_automatic_packet(packet,path,nonce,cohort)
      counts['native_attempts']+=1;result=native_runner(component,path,case/'output',case,gpu,nonce,cohort,check,identity)
      from complete_geometry_psos import verify_receipt
      verify_receipt(packet,result,file_sha(path))
      receipt=case/'output/result.json';spirv=case/'output/module.spv';item=dict(link,packet=str(path),packet_sha256=file_sha(path),receipt=str(receipt),receipt_sha256=file_sha(receipt),spirv=str(spirv),spirv_sha256=file_sha(spirv))
      if finished.contract is not None:item['module_compilation_contract']={**finished.contract,'producer_library_sha256':component['library_sha256']}
      admitted[uid]=item;index['modules'][uid]=item;stage_results[stage['logical_stage']]=item;counts['native_completed']+=1;atomic_json(index_path,index)
      finished.register(uid,item)
      if repairing:counts['repaired_existing']+=1
      if stage['hardware_stage']!='geometry':products.record(uid,item)
     except(ValueError,OSError,KeyError)as error:
      gaps[str(error)]+=1
      if not repairing:index.setdefault('rejected',{})[uid]=dict(reason=str(error),compiler_identity=compiler)
      atomic_json(index_path,index)
    emit(recipes_stream,dict(recipe_blob_identity=unit['recipe_blob_identity'],module_input_ids=input_ids,all_stages_verified=len(stage_results)==len(unit['stages'])))
    if any(s['logical_stage']=='geometry'for s in unit['stages'])and len(stage_results)==len(unit['stages']):
     from game_pso_geometry_adapter import freeze_recipe
     rid=geometry_recipe_identity(unit,input_ids,compiler,index['modules']);need(rid is not None,'verified geometry module dependency set')
     destination=root/('recipe-'+rid)
     if rid not in index['geometry']:
      artifact=gpu/'cache'/catalog['game_identity']['TITLE_ID']/'metal'
      artifact.mkdir(parents=True,exist_ok=True);directory(artifact)
      index['geometry'][rid]=freeze_recipe(unit,layout,stage_results,destination,cohort,artifact,check);atomic_json(index_path,index)
     counts['geometry_recipes_ready']+=1
  finally:
   stages_stream.close();recipes_stream.close()
  if required_targets:
   # Count coverage from the ORIGINAL full stage admissions above. A fresh
   # cohort had no products at the earlier typed scheduling pass; do not keep
   # that initial zero as its final generic coverage or rescan/reverify here.
   generic={key for key,inputs in target_inputs.items()if inputs and
       not target_identity_gaps[key]and inputs<=admitted.keys()}
   covered=generic|set(typed_ready);missing=required_targets-covered
   typed_counts=typed_report.setdefault('counts',{})
   typed_counts.update(required_total_target_keys=len(required_targets),
       verified_generic_target_coverage=len(generic),
       verified_required_target_coverage=len(required_targets&covered),
       unresolved_required_target_keys=len(missing))
   typed_counts['typed_only_unresolved_target_keys']=len(targets)-len(typed_ready)
   typed_report['required_target_coverage']=dict(schema=1,status='partial'if missing else'prepared',
       required_targets=len(required_targets),generic_targets=len(generic),typed_targets=len(typed_ready),
       verified_targets=len(required_targets&covered),unresolved_targets=len(missing),
       generic_products_are_not_typed_companions=True,full_final_PSO_ready=False)
   # These are reasons for remaining dynamic work, not permission to invent a
   # raw descriptor or to treat a completed PSO as a proved module input.
   reasons=collections.Counter()
   for key in missing:
    reasons.update(target_identity_gaps[key])
    if not target_identity_gaps[key]:
     reasons['required-generic-module-not-admitted']+=len(target_inputs[key]-admitted.keys())or 1
   typed_report['required_target_coverage']['remaining_reasons']=dict(reasons)
  elif static_context.get('capture_root')is not None:
   typed_report.setdefault('counts',{}).update(required_total_target_keys=0,
       verified_generic_target_coverage=0,verified_required_target_coverage=0,unresolved_required_target_keys=0,
       typed_only_unresolved_target_keys=0)
  def geometry_resolver(unit,current_layout,check):
   check();need(layout_abi_identity(current_layout)==layout_abi_identity(layout),'current recipe ABI')
   ids=[]
   for stage in unit['stages']:
    matches=table.get((stage['program_hash'],stage['hardware_stage']),[])
    if len(matches)!=1:return None
    try:ids.append(stage_input_identity(unit,stage,matches[0]['identity'],layout,catalog['game_identity']))
    except(ValueError,KeyError):return None
   return index['geometry'].get(geometry_recipe_identity(unit,ids,compiler,index['modules']))
  if geometry_only:
   # The delta caller handles static variants for the entire admitted batch.
   # Never publish a partial inventory as the full module report.
   need(counts['geometry_recipes_ready']==candidate_manifest['records'] and not gaps,'selected GS stages not verified')
   atomic_json(index_path,index)
   return dict(geometry_resolver=geometry_resolver,cache_root=root)
  from launcher_static_variants import prepare as prepare_static_variants
  static_variants=prepare_static_variants(records=[row for values in table.values()for row in values],
   units=selected_units(caches,gpu=gpu,state_root=state_root,title=catalog['game_identity']['TITLE_ID'],layout=layout,check=check,candidate_manifest=candidate_manifest),
   layout=layout,catalog=catalog,table=table,component=component,identity=identity,root=root,gpu=gpu,
   nonce=nonce,cohort=cohort,check=check,native_runner=native_runner,index=index,index_path=index_path,
   atomic_json=atomic_json,capabilities=capabilities,source_products=source_products,seconds=max(0,min(120,seconds-(time.monotonic()-start))))
  report=dict(schema=1,status='prepared'if not gaps and static_variants.get('status')not in('partial','deferred')else'partial',counts=dict(counts),gaps=dict(gaps),typed_companions=typed_report,static_variants=static_variants,compiler_identity=compiler,module_index=str(index_path),stage_links=dict(path=str(links_path),sha256=file_sha(links_path)),recipe_links=dict(path=str(recipes_path),sha256=file_sha(recipes_path)),static_identities=sum(map(len,table.values())),observed_static_identities=len(observed_static),static_without_observed_inputs=sum(map(len,table.values()))-len(observed_static),full_final_PSO_ready=False,runtime_cache_import_allowed=False,game_started=False,GPU_started=False)
  atomic_json(index_path,index)
  report['source_validated_module_reuses']=products.hits
  report['selected_source_leaf_reuses']=products.leaf_hits
  report['native_validation_reuses']=products.native_hits
  report['module_validation_compatibility']=dict(ledger_reads=products.compatible_reads,
      native_hits=products.compatible_hits,unique_native_proofs=len(products.native_verified),
      format=products.binding['schema'])
  report['finished_module_pool_published']=finished.publish()
  report['finished_module_reuse']=dict(finished.counts)
  report['module_product_schedule_published']=products.publish()
  if products.source_hashes is not None:report['selected_source_leaf_hashes']=products.source_hashes.report()
  report['source_selection_record']=str(source_record)
  report['source_decoder_products']=source_products.report()
  atomic_json(root/'report.json',report)
  return dict(report,geometry_resolver=geometry_resolver,cache_root=root,report_path=str(root/'report.json'))
