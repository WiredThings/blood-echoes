"""Exact owned GS packet admission, independent of discovery and producers.

Predicates are extracted byte-for-byte from the reviewed v1 sources. Format,
ABI, complete read sets, source provenance and native receipt rules are intact.
This module neither discovers inputs nor freezes/compiles native products.
"""
from pathlib import Path
import hashlib,json,os,stat
from game_pso_owned_audit import checked_bytes,audit_owned_key_profile
from game_pso_progress_identity import input_identity

MAX_PACKET=256*1024
MAX_TOTAL=8*1024*1024

def need(value,message):
    if not value:raise ValueError(message)

def directory(p):
 p=Path(p).absolute();s=p.lstat();need(p==p.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid(),'owned canonical candidate directory');return p

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def source_profile_key(unit,layout):
 blobs={}
 for r in [unit['profile']['reference'],unit['key']['reference']]:
  b,_=checked_bytes(Path(r['path']),expected=r['sha256']);need(len(b)==r['bytes'],'frozen input byte count');blobs[r['path']]=b
 audit_owned_key_profile(unit,blobs[unit['key']['reference']['path']],blobs[unit['profile']['reference']['path']],layout)
 return blobs

def require_geometry(unit,layout):
 input_identity(unit);cache=Path(unit['namespace']['cache']);stages=unit['stages']
 need(unit['key']['decoded']['kind']=='graphics','GS graphics key required')
 names={s['logical_stage']for s in stages};need(names in ({'vertex','geometry'},{'vertex','geometry','fragment'}),'complete ES/GS/FS set')
 need(len(stages)==len(names),'no duplicate stage');source_profile_key(unit,layout)
 for s in stages:
  need(Path(s['metadata']['path']).parent==cache and Path(s['spirv']['path']).parent==cache,'all stages in one actual cache')
  need((s['logical_stage'],s['hardware_stage'])in(('vertex','export'),('vertex','vertex'),('geometry','geometry'),('fragment','fragment')),'supported GS stage pair')
 need(Path(unit['profile']['reference']['path']).parent==cache,'one actual profile')
 refs=[unit['profile']['reference'],unit['key']['reference']]
 for s in stages:refs.extend((s['metadata'],s['spirv']))
 need(sum(r['bytes']for r in refs)<=16*1024*1024,'bounded complete GS read set')
 canonical=[];seen=set()
 for r in refs:
  path=Path(r['path']);need(path.parent==cache and path.name==r['name']and path not in seen,'one unique actual cache read set');seen.add(path)
  raw,_=checked_bytes(path,expected=r['sha256']);need(len(raw)==r['bytes'],'complete GS input extent');canonical.append({k:r[k]for k in('path','name','bytes','sha256')})
 need(digest(canonical)==unit['execution_policy']['candidate_preparation']['frozen_input_set_identity'],'exact GS source read-set identity')

def verify_receipt(packet,receipt,packet_sha):
 need(receipt.get('module_retranslation_schema')==1 and type(receipt.get('module_retranslation_schema'))is int,'new exact module receipt required')
 need(receipt.get('status')=='completed'and receipt.get('candidate_only')is True,'successful owned module receipt')
 for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read'):need(receipt.get(k)is False,'native receipt forbidden state')
 for k in('expected_spirv_equal','current_generated_srt_verified','unknown_program_base_rejected_before_use'):need(receipt.get(k)is True,'full module equivalence proof')
 for k,v in dict(input_packet_sha256=packet_sha,input_code_sha256=packet['code']['sha256'],input_spec_sha256=packet['spec']['sha256'],input_profile_sha256=packet['profile']['sha256'],spirv_sha256=packet['expected_spirv']['sha256'],program_hash=packet['program_hash'],hardware_stage=packet['hardware_stage'],logical_stage=packet['logical_stage'],source_provenance=packet['source_provenance']).items():need(receipt.get(k)==v,'receipt exact binding: '+k)
 if packet['hardware_stage']=='geometry':
  need(receipt.get('owned_geometry_copy_rebound')is True and type(receipt.get('geometry_copy_bytes'))is int and receipt.get('geometry_copy_bytes')==packet['gs_copy']['code']['bytes']and receipt.get('gs_copy_sha256')==packet['gs_copy']['code']['sha256']and receipt.get('gs_copy_source_provenance')==packet['gs_copy']['source_provenance'],'owned copy receipt binding')

def verify_stage_binding(unit,s,m):
 need((m['program_hash'],m['hardware_stage'],m['logical_stage'],m['profile']['sha256'],m['expected_spirv']['sha256'])==(s['program_hash'],s['hardware_stage'],s['logical_stage'],unit['profile']['reference']['sha256'],s['spirv']['sha256']),'one actual cache/profile/stage module association')
 need(m['source_metadata']['sha256']==s['metadata']['sha256'],'one exact original stage metadata')
 if s['hardware_stage']=='geometry':need(m['spec_rebinding']['original_spec_sha256']==s['serialized_spec_sha256'],'one exact original GS specialization')
 else:need(m['spec']['sha256']==s['serialized_spec_sha256'],'one exact ordinary specialization')

def is_geometry(unit):
 return unit.get('record_type')=='offline-pso-input'and any(s.get('logical_stage')=='geometry'for s in unit.get('stages',[]))

def read_reference(ref,root,*,limit=1024*1024):
 path=Path(ref['path']);need(path.parent==root and path.name==ref['name'],'one owned frozen packet root')
 raw,_=checked_bytes(path,limit=limit,expected=ref['sha256']);need(len(raw)==ref['bytes'],'exact frozen reference extent');return raw

def validate_packet(unit,layout,reference,cache_root,check=lambda:None):
 check();require_geometry(unit,layout);root=directory(Path(cache_root));path=Path(reference['path'])
 need(path.is_relative_to(root)and path.parent!=root,'owned indexed GS packet directory')
 base=directory(path.parent);raw=read_reference(reference,base,limit=MAX_PACKET);p=json.loads(raw)
 need(p.get('packet_schema')==2 and type(p.get('packet_schema'))is int and p.get('manifest_schema')==2 and p.get('geometry_pso_schema')==1 and p.get('kind')=='owned-gcn-geometry-pso-input','independent GS schema2 required')
 need(p.get('candidate_only')is True and p.get('runtime_cache_import_allowed')is False and p.get('native_info_srt_allowed')is False and type(p.get('walker_bytes_passed'))is int and p['walker_bytes_passed']==0,'GS candidate-only ownership contract')
 for field,value in dict(original_cache=unit['namespace']['cache'],cache_id=unit['namespace']['cache_id'],recipe_blob_identity=unit['recipe_blob_identity'],frozen_input_set_identity=unit['execution_policy']['candidate_preparation']['frozen_input_set_identity']).items():need(p.get(field)==value,'same actual GS recipe: '+field)
 expected=dict(bindings_size=layout['Backend::Bindings.size'],runtime_size=layout['RuntimeInfo.size'],graphics_key_size=layout['GraphicsPipelineKey.size']);need(p['layout']==expected,'current canonical GS layout')
 held={};total=0
 def take(ref):
  nonlocal total
  path=Path(ref['path']);need(path not in held,'unique packet file reference');b=read_reference(ref,base);total+=len(b);need(total<=MAX_TOTAL,'whole GS packet byte budget');held[path]=b;return b
 key=take(p['key']);profile=take(p['retranslation_profile']);need(p['key']['sha256']==unit['key']['reference']['sha256']and p['retranslation_profile']['sha256']==unit['profile']['reference']['sha256'],'same original key and profile')
 need(len(p['stages'])==len(unit['stages']),'all original GS stages required')
 actual={s['logical_stage']:s for s in p['stages']};need(len(actual)==len(p['stages']),'no duplicate frozen stages')
 for s in unit['stages']:
  check();r=actual[s['logical_stage']]
  need((r['hardware_stage'],r['program_hash'],r['permutation'],r['permutation_hash'])==(s['hardware_stage'],s['program_hash'],s['cache_local_permutation'],s['permutation_hash']),'exact GS stage/permutation association')
  spec=take(r['spec']);spv=take(r['spirv']);receipt=json.loads(take(r['retranslation_receipt']))
  need(r['spec'].get('source_offset')==24 and r['spec'].get('native_spec_only_reader_allowed')is True and r['spirv']['sha256']==s['spirv']['sha256'],'same exact spec-only/SPV input')
  proof=r['source_provenance'];need(proof['title_id']=='CUSA03173'and proof['app_ver']=='01.09'and proof['code_prefix_verified']is True,'source controller fixed game provenance')
  module=dict(program_hash=r['program_hash'],hardware_stage=r['hardware_stage'],logical_stage=r['logical_stage'],code=dict(sha256=proof['code_sha256']),spec=r['spec'],profile=p['retranslation_profile'],expected_spirv=r['spirv'],source_provenance=proof)
  if s['hardware_stage']=='geometry':
   rb=r['spec_rebinding'];at=layout['Backend::Bindings.size']+layout['RuntimeInfo.hw']+layout['HwGeometryRuntimeInfo.vs_copy']
   need(rb['original_spec_sha256']==s['serialized_spec_sha256']and rb['runtime_span_offset']==at and rb['bytes']==16 and rb['serialized_span_zeroed']is True and rb['retired_pointer_exported']is False and len(spec[at:at+16])==16 and not any(spec[at:at+16]),'exact original GS spec and zero retired span')
   c=r['gs_copy'];copy=take(c['code']);cp=c['source_provenance'];need(len(copy)==c['code']['bytes']and cp['code_sha256']==c['code']['sha256']and cp['container_sha256']==proof['container_sha256']and cp['entry_sha256']==proof['entry_sha256'],'same independently owned GS copy source');module['gs_copy']=c
  else:need(r['spec']['sha256']==s['serialized_spec_sha256'],'same exact ordinary stage specialization')
  verify_receipt(module,receipt,r['module_input_packet_sha256'])
 return p,held
