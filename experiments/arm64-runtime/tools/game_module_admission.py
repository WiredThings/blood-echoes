"""Actual ordinary module admission, independent of discovery and runners.

Original predicates and read sets are retained; only their module ownership and
imports change. Proofs are scheduling hints, never runtime import authority.
"""
from pathlib import Path
import hashlib,json,os,re,stat,struct
from game_module_inputs import need,source_code
from game_pso_owned_audit import checked_bytes,metadata_sections
from game_pso_progress_identity import layout_abi_identity
from geometry_packet_admission import digest
from fetch_projection_inputs import project,FIELDS

def directory(p):
 p=Path(p).absolute();s=p.lstat();need(p==p.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid(),'owned canonical candidate directory');return p

def file_sha(path):
 with Path(path).open('rb')as f:return hashlib.file_digest(f,'sha256').hexdigest()

def program_marker_equivalent(expected, actual, source, target):
    """Only the emitter's one OpString(program hash) may differ.

    Neither binary is modified. All semantic instructions, other debug data,
    result IDs and module header words must remain byte exact.
    """
    if (len(expected) % 4 or len(actual) % 4 or min(len(expected), len(actual)) < 20 or
            len(expected) > 512 * 1024 or len(actual) > 512 * 1024 or source == target):
        return False
    a = struct.unpack('<' + 'I' * (len(expected) // 4), expected)
    b = struct.unpack('<' + 'I' * (len(actual) // 4), actual)
    if a[:5] != b[:5] or a[0] != 0x07230203:
        return False
    def marker(words):
        if len(words) < 3 or words[0] & 65535 != 7:
            return None
        raw = struct.pack('<' + 'I' * (len(words) - 2), *words[2:])
        end = raw.find(b'\0')
        if end < 0 or any(raw[end:]):
            return None
        return raw[:end]
    old = f'0x{int(source, 16):x}'.encode(); new = f'0x{int(target, 16):x}'.encode()
    i = j = 5; changed = 0
    while i < len(a) and j < len(b):
        na, nb = a[i] >> 16, b[j] >> 16
        if not na or not nb or na > len(a)-i or nb > len(b)-j:
            return False
        x, y = a[i:i+na], b[j:j+nb]
        if marker(x) == old and marker(y) == new:
            if x[1] != y[1]:
                return False
            changed += 1
        elif x != y:
            return False
        i += na; j += nb
    return i == len(a) and j == len(b) and changed == 1

def validate_call(exit_code,result,output,packet,expected_rejection=False,rejected_diagnostic=None,*,read=checked_bytes):
 need(all(result.get(k)is False for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read')),'native ownership flags')
 need(result.get('candidate_only')is True,'candidate result only')
 if expected_rejection:
  need(exit_code==65 and result.get('status')=='rejected','clean bounded rejection required')
  if rejected_diagnostic is None:need(not list(output.iterdir()),'clean bounded rejection required')
  else:
   need(result.get('error')=='retranslated SPIR-V differs from observed module'and set(p.name for p in output.iterdir())=={'rejected-generated.spv'},'only explicit rejected diagnostic allowed')
   raw,_=checked_bytes(output/'rejected-generated.spv',expected=rejected_diagnostic['sha256']);need(len(raw)==rejected_diagnostic['bytes'],'rejected diagnostic matches unmodified control')
  return
 need(exit_code==0 and result.get('status')=='completed','native compilation did not complete')
 need(all(result.get(k)is True for k in('current_generated_srt_verified','unknown_program_base_rejected_before_use')),'all native equivalence gates required')
 need(result.get('full_final_pso_ready')is False and result.get('program_hash')==packet['program_hash'],'module identity only, not PSO')
 if 'static_derivation'in packet:
  publication=result.get('static_variant_publication',{})
  need(publication.get('schema')==1 and publication.get('permutation_index')==0 and
       publication.get('only_program_source_marker_differs')is True and result.get('expected_spirv_equal')is False,
       'static variant explicit source marker scope')
  actual,_=checked_bytes(output/'module.spv',limit=512*1024,expected=result['spirv_sha256'])
  expected,_=checked_bytes(Path(packet['expected_spirv']['path']),expected=packet['expected_spirv']['sha256'])
  need(len(actual)==result['spirv_bytes']and program_marker_equivalent(expected,actual,
       packet['static_derivation']['template_program_hash'],packet['program_hash']),
       'independent complete SPIR-V program marker proof')
  metadata,_=checked_bytes(output/'module.meta',limit=1024*1024,expected=publication['metadata_sha256'])
  need(len(metadata)==publication['metadata_bytes']and set(p.name for p in output.iterdir())==
       {'module.spv','module.meta','result.json'},'only exact static variant outputs')
  return
 need(result.get('expected_spirv_equal')is True,'original module byte equality required')
 actual,_=read(output/'module.spv',expected=packet['expected_spirv']['sha256'])
 need(len(actual)==packet['expected_spirv']['bytes'] and result.get('spirv_bytes')==len(actual)and result.get('spirv_sha256')==packet['expected_spirv']['sha256'],'observed SPIR-V byte equality')
 need(set(p.name for p in output.iterdir())=={'module.spv','result.json'},'only exact module outputs')
 return actual

def same_selected_source(original,current):
 # The actual compiler receives the selected code, profile/spec and metadata,
 # not the enclosing shader archive's unrelated entries. A CURRENT complete
 # source extraction below must still prove the same inner entry, offset,
 # length, code bytes and game identity. Never rewrite the old native packet.
 if original==current:return True
 if not isinstance(original,dict)or not isinstance(current,dict)or set(original)!=set(current):return False
 old=original.get('container_sha256');new=current.get('container_sha256')
 if not all(isinstance(v,str)and re.fullmatch('[0-9a-f]{64}',v)for v in(old,new)):return False
 return {**original,'container_sha256':new}==current

def canonical_packet(packet_path,catalog,*,source_products=None):
 packet_path=Path(packet_path);directory(packet_path.parent);raw,_=checked_bytes(packet_path,limit=256*1024);p=json.loads(raw)
 _read_module_inputs(packet_path, p, catalog, source_products=source_products)
 return p


def _read_module_inputs(packet_path, p, catalog, *, source_products=None, read=checked_bytes):
 """Verify the complete frozen inputs of a packet already read by this caller."""
 proof=p['source_provenance'];identity=dict(program_hash=p['program_hash'],hardware_stage=p['hardware_stage'],code_sha256=proof['code_sha256'])
 evidence=dict(package=proof['container_path'],entry=proof['entry_name'],entry_sha256=proof['entry_sha256'],code_offset=proof['code_offset'])
 source,verified=source_code(catalog['game_root'],catalog,identity,evidence,**({'source_products':source_products}if source_products is not None else{}))
 need(same_selected_source(proof,verified),'independent original-source provenance changed')
 total=0;held={}
 for key in('code','profile','spec','flat','expected_spirv','walker'):
  r=p[key]
  if r is None:
   need(key=='walker'and p['walker_bytes']==0,'only empty walker can be null');continue
  path=Path(r['path']);need(path.parent==packet_path.parent and path.name==r['name'],'one frozen input root')
  data,_=read(path,expected=r['sha256']);need(len(data)==r['bytes'],'frozen byte length');total+=len(data);held[key]=data
  if key=='code':need(data==source,'raw GCN equals independently re-read source')
 need(total<=2*1024*1024,'whole module input budget');return held

def verify_existing_module(uid,existing,stage,*,products,catalog,nonce,cohort):
 """Same complete admission for scheduling coverage and actual stage use."""
 from geometry_packet_admission import verify_receipt
 reader=canonical_packet
 if stage['hardware_stage']=='geometry':
  from run_owned_geometry_contracts import canonical_geometry_packet
  reader=canonical_geometry_packet
 native_context=dict(input_id=uid,hardware_stage=stage['hardware_stage'],nonce=nonce,cohort=cohort)
 attempt=None
 if stage['hardware_stage']!='geometry':
  if products.reuse_native('generic-module',existing,native_context):return existing
  frozen=json.loads(checked_bytes(Path(existing['packet']),limit=256*1024,expected=existing['packet_sha256'])[0])
  paths=[existing['packet'],existing['receipt'],existing['spirv']]
  paths.extend(ref['path']for name in('code','profile','spec','flat','expected_spirv','walker')if(ref:=frozen.get(name))is not None)
  attempt=products.begin_native('generic-module',existing,native_context,paths,source_proof=frozen.get('source_provenance'))
 p=products.packet(uid,existing)if stage['hardware_stage']!='geometry'else None
 if p is None:p=reader(Path(existing['packet']),catalog,**({'source_products':products.source_products}if getattr(products,'source_products',None)is not None else{}))
 receipt=json.loads(checked_bytes(Path(existing['receipt']),limit=256*1024,expected=existing['receipt_sha256'])[0])
 need(file_sha(existing['packet'])==existing['packet_sha256'],'indexed exact packet SHA')
 validate_call(0,receipt,Path(existing['spirv']).parent,p);verify_receipt(p,receipt,existing['packet_sha256'])
 need(p.get('automatic_preparation')==dict(schema=1,nonce=nonce,cohort=cohort),'indexed automatic admission')
 if stage['hardware_stage']!='geometry':
  products.record(uid,existing);products.record_native(attempt)
 return existing


def _ref_identity(ref):return dict(sha256=ref['sha256'],bytes=ref['bytes'])

def compiler_identity(component,library_sha256,layout,cohort):
 # Source catalogues select required inputs; they do not change this compiler.
 # Every module still carries its complete source/metadata/profile/spec identity.
 domains=component.get('native_compilation_domains')
 if domains is not None:
  from compilation_domains import native_domains
  native_domains(domains,library=library_sha256,worker=component['worker_sha256'],
   module=component['module_consumer_sha256'],abi=layout_abi_identity(layout))
  return digest(dict(schema=3,recipe='module-compilation-compatibility',native_module_domain=domains['module'],
   layout=layout_abi_identity(layout),cohort=cohort))
 return digest(dict(schema=2,recipe='module-compilation-compatibility',
  consumer=component['module_consumer_sha256'],library=library_sha256,
  layout=layout_abi_identity(layout),cohort=cohort))

def module_input_identity(unit,stage,static_identity,layout,game_identity,projection_proof=None):
 """Entire observed source identity; deliberately different from runtime perm_hash."""
 return digest(dict(schema=1,recipe='automatic-owned-module-v1',game=game_identity,
  static_identity=static_identity,profile=_ref_identity(unit['profile']['reference']),
  metadata=_ref_identity(stage['metadata']),observed_spirv=_ref_identity(stage['spirv']),
  fetch_key_proof=projection_proof,logical_stage=stage['logical_stage'],
  permutation_hash=stage['permutation_hash'],abi=layout_abi_identity(layout)))

def stage_input_identity(unit,stage,static_identity,layout,game_identity,legacy_key=False):
 raw,_=checked_bytes(Path(stage['metadata']['path']),expected=stage['metadata']['sha256']);meta,_=metadata_sections(raw,layout)
 return _stage_input_identity(unit,stage,static_identity,layout,game_identity,meta,legacy_key)


def _stage_input_identity(unit,stage,static_identity,layout,game_identity,meta,legacy_key=False):
 proof=None
 if meta['fetch']is not None:
  row=projection_row(unit,stage,meta,static_identity);projection=project(row)
  proof=dict(key=_ref_identity(unit['key']['reference']),projection=projection)if legacy_key else dict(schema=2,projection=projection)
 return module_input_identity(unit,stage,static_identity,layout,game_identity,proof)

def indexed_stage_module(index,uid,unit,stage,static_identity,layout,game_identity):
 """Exact current entry, or the one previous full-key entry for this input.

 Never search arbitrary stores or rewrite a packet/receipt. The caller must
 validate the original product before publishing a new scheduling association.
 """
 entry=index['modules'].get(uid)
 if entry is not None or stage['logical_stage']!='vertex':return entry,None
 previous=stage_input_identity(unit,stage,static_identity,layout,game_identity,True)
 return (index['modules'].get(previous),previous)if previous!=uid else(None,None)

def verify_projection_association(uid,entry,unit,stage,static_identity,layout,game_identity):
 """A retained packet must prove this COMPLETE current compile projection."""
 from geometry_packet_admission import verify_stage_binding
 raw,_=checked_bytes(Path(entry['packet']),limit=256*1024,expected=entry['packet_sha256']);packet=json.loads(raw)
 for name,value in dict(metadata_sha256=stage['metadata']['sha256'],profile_sha256=unit['profile']['reference']['sha256'],
   spirv_sha256=stage['spirv']['sha256'],program_hash=stage['program_hash'],hardware_stage=stage['hardware_stage'],
   logical_stage=stage['logical_stage'],permutation_hash=stage['permutation_hash']).items():need(entry.get(name)==value,'retained fetch module association: '+name)
 verify_stage_binding(unit,stage,packet)
 need(packet.get('kind')=='owned-gcn-fetch-projection-module-input'and packet['code']['sha256']==static_identity['code_sha256'],'retained fetch module exact code identity')
 proof=dict(schema=2,projection=packet['fetch_projection'])
 need(module_input_identity(unit,stage,static_identity,layout,game_identity,proof)==uid,'retained fetch module exact compilation projection')

def projection_row(unit,stage,meta,static_identity):
 """Reconstitute facts directly from canonical current bytes, not a CLI sidecar.

 One exact original PSO key is a sufficient conversion proof for that input.
 The complete compile projection is the identity. Unrelated PSO key fields
 remain bound by the final pipeline recipe, rather than splitting this module.
 """
 fetch=meta['fetch'];need(fetch is not None and stage['logical_stage']=='vertex','vertex fetch only')
 need(len(fetch['attributes'])==len(meta['vertex_attributes']),'fetch/spec shape')
 attrs=[]
 for a,v in zip(fetch['attributes'],meta['vertex_attributes']):
  raw=bytes.fromhex(a['raw_hex']);need(len(raw)==9,'canonical nine fetch bytes')
  attrs.append(dict(fields=dict(zip(FIELDS,raw)),vertex_specialization=v))
 key=unit['key'];decoded=key['decoded'];need(decoded['kind']=='graphics'and decoded['stages']['vertex']==stage['permutation_hash'],'actual key vertex permutation')
 return dict(schema=1,static_identity=static_identity,observed=dict(metadata=stage['metadata'],permutation=stage['cache_local_permutation'],permutation_hash=stage['permutation_hash'],serialized_spec_sha256=stage['serialized_spec_sha256']),fetch=dict(code_size=fetch['code_size'],vertex_sgpr_offset=fetch['vertex_sgpr_offset'],instance_sgpr_offset=fetch['instance_sgpr_offset'],attributes=attrs),step_rates=meta.get('context',{}).get('step_rates'),pipeline_key_vertex_inputs=[dict(source_reference=key['reference'],raw_key_sha256=decoded['raw_key_sha256'],vertex_formats=decoded['vertex_formats'],vertex_attributes=decoded['vertex_attributes'])])
