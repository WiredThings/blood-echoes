"""Compile identity and legacy-product association controls; authored inputs.

Only the metadata decoder, source-container extractor, freezer and native worker
are fixture adapters. Actual identity, controller, file/receipt/SPIR-V validators
and legacy-association checks run unchanged. No GPU or guest compiler starts.
"""
from pathlib import Path
import copy,hashlib,json,sys,tempfile,unittest
from contextlib import ExitStack
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import launcher_game_modules as m

def sha(raw):return hashlib.sha256(raw).hexdigest()

class FetchModuleReuse(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
  self.gpu=self.root/'state/gpu';self.cache=self.gpu/'cache/CUSA03173-metal-authored';self.cache.mkdir(parents=True)
  self.code=b'authored code';self.spec=b'authored spec';self.profile=b'authored profile';self.spirv=b'authored reference SPIR-V'
  self.proof=dict(code_sha256=sha(self.code),container_path='authored.shaderbnd',entry_name='shader',entry_sha256=sha(self.code),code_offset=0)
  self.static=dict(program_hash='a'*16,hardware_stage='vertex',code_sha256=sha(self.code))
  self.layout=dict(pointer_bytes=8,little_endian=True,profile_fields=[])
  self.catalog=self.root/'catalog.json';self.catalog.write_text(json.dumps(dict(game_root=str(self.root),game_identity=dict(TITLE_ID='CUSA03173'))))
  self.index=self.root/'static.jsonl';self.index.write_text('{}\n')
  self.meta_file=self.cache/'module.meta';self.meta_file.write_bytes(b'authored metadata')
  self.stage=dict(metadata=dict(path=str(self.meta_file),sha256=sha(self.meta_file.read_bytes()),bytes=self.meta_file.stat().st_size),spirv=dict(sha256=sha(self.spirv),bytes=len(self.spirv)),program_hash='a'*16,hardware_stage='vertex',logical_stage='vertex',permutation_hash='b'*16,cache_local_permutation=1,serialized_spec_sha256=sha(self.spec))
  self.meta=dict(fetch=dict(code_size=32,vertex_sgpr_offset=-1,instance_sgpr_offset=-1,attributes=[dict(raw_hex=bytes([0,4,3,2,0,0,0,0,0]).hex())]),vertex_attributes=[dict(divisor=0,num_class=0,dst_select=0x01060504)],context=dict(step_rates=dict(step_rate_0=2,step_rate_1=3)))
  self.units=[self.unit('c'),self.unit('d')];self.calls=[]
  self.stack=ExitStack();self.addCleanup(self.stack.close)
  self.stack.enter_context(patch.object(m,'metadata_sections',return_value=(self.meta,{})))
  self.stack.enter_context(patch('game_module_admission.metadata_sections',return_value=(self.meta,{})))
  self.stack.enter_context(patch.object(m,'coherent_component',return_value=dict(library_sha256='e'*64)))
  self.stack.enter_context(patch.object(m,'rows',return_value=[]))
  self.stack.enter_context(patch.object(m,'lookup_table',return_value={('a'*16,'vertex'):[dict(identity=self.static)]}))
  self.stack.enter_context(patch.object(m,'selected_units',side_effect=lambda *a,**k:iter(self.units)))
  self.stack.enter_context(patch.object(m,'freeze_stage',side_effect=self.freeze))
  self.stack.enter_context(patch('game_module_admission.source_code',return_value=(self.code,self.proof)))
 def unit(self,key):
  return dict(record_type='offline-pso-input',recipe_blob_identity=key*64,profile=dict(reference=dict(sha256=sha(self.profile),bytes=len(self.profile))),key=dict(reference=dict(sha256=key*64,bytes=400),decoded=dict(kind='graphics',stages=dict(vertex='b'*16),raw_key_sha256=key*64,vertex_formats=[37]+[0]*31,vertex_attributes=[])),stages=[copy.deepcopy(self.stage)])
 def identity(self,unit,legacy=False):return m.stage_input_identity(unit,unit['stages'][0],self.static,self.layout,dict(TITLE_ID='CUSA03173'),legacy)
 def freeze(self,unit,stage,*,output,**kw):
  output.mkdir()
  def ref(name,raw):
   p=output/name;p.write_bytes(raw);return dict(path=str(p),name=name,sha256=sha(raw),bytes=len(raw))
  p=dict(kind='owned-gcn-fetch-projection-module-input',program_hash='a'*16,hardware_stage='vertex',logical_stage='vertex',source_provenance=self.proof,source_metadata=dict(sha256=stage['metadata']['sha256']),fetch_projection=m.project(m.projection_row(unit,stage,self.meta,self.static)),walker=None,walker_bytes=0)
  for name,raw in (('code',self.code),('spec',self.spec),('profile',self.profile),('expected_spirv',self.spirv),('flat',b'\0'*64)):p[name]=ref(name+'.bin',raw)
  (output/'packet.json').write_text(json.dumps(p));return p
 def native(self,component,packet,output,*args):
  self.calls.append(str(packet));p=json.loads(packet.read_text());output.mkdir();(output/'module.spv').write_bytes(self.spirv)
  result=dict(status='completed',candidate_only=True,module_retranslation_schema=1,full_final_pso_ready=False,
   input_packet_sha256=sha(packet.read_bytes()),input_code_sha256=p['code']['sha256'],input_spec_sha256=p['spec']['sha256'],input_profile_sha256=p['profile']['sha256'],spirv_sha256=p['expected_spirv']['sha256'],spirv_bytes=len(self.spirv),program_hash=p['program_hash'],hardware_stage=p['hardware_stage'],logical_stage=p['logical_stage'],source_provenance=p['source_provenance'])
  result.update({k:False for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read')})
  result.update({k:True for k in('expected_spirv_equal','current_generated_srt_verified','unknown_program_base_rejected_before_use')})
  (output/'result.json').write_text(json.dumps(result));return result
 def prepare(self):
  return m.prepare(dict(catalog=self.catalog,index=self.index,game_root=self.root,identity='f'*64,gpu_root=self.gpu),project=self.root,caches=[self.cache],component=dict(coherent_renderer=True,diagnostic_only=False,native_layout=self.layout,module_consumer_sha256='1'*64,backend_root=self.root),cohort='2'*64,selected_renderer='/authored',native_runner=self.native)
 def seed_legacy(self):
  original=m.stage_input_identity
  with patch.object(m,'stage_input_identity',side_effect=lambda u,s,t,l,g,*a:original(u,s,t,l,g,True)):result=self.prepare()
  self.assertEqual(len(self.calls),len(self.units));self.calls.clear();return result
 def test_complete_compile_identity_ignores_only_unrelated_key_fields(self):
  a,b=self.units;self.assertEqual(self.identity(a),self.identity(b));self.assertNotEqual(self.identity(a,True),self.identity(b,True))
  for field in('metadata','spirv'):
   changed=copy.deepcopy(a);changed['stages'][0][field]['sha256']='3'*64
   if field=='metadata':
    # Keep actual byte validation: an alleged metadata SHA cannot be trusted.
    with self.assertRaises(ValueError):self.identity(changed)
   else:self.assertNotEqual(self.identity(a),self.identity(changed))
  changed=copy.deepcopy(a);changed['profile']['reference']['sha256']='4'*64;self.assertNotEqual(self.identity(a),self.identity(changed))
  changed=copy.deepcopy(a);changed['key']['decoded']['vertex_formats'][0]=91;self.assertNotEqual(self.identity(a),self.identity(changed))
  changed=copy.deepcopy(a);changed['key']['decoded']['vertex_formats'][31]=91;self.assertEqual(self.identity(a),self.identity(changed))
 def test_cold_identical_module_for_two_full_PSO_keys_compiles_once(self):
  result=self.prepare();self.assertEqual(result['counts']['native_attempts'],1);self.assertEqual(len(self.calls),1);self.assertEqual(result['counts']['exact_source_reuses'],1)
 def test_code_ABI_and_plain_stage_identities_remain_separate(self):
  unit=self.units[0];stage=unit['stages'][0];args=(unit,stage,self.static,self.layout,dict(TITLE_ID='CUSA03173'));uid=m.stage_input_identity(*args)
  self.assertNotEqual(uid,m.stage_input_identity(unit,stage,dict(self.static,code_sha256='6'*64),self.layout,args[-1]))
  with self.assertRaisesRegex(ValueError,'supported numeric ABI'):m.stage_input_identity(unit,stage,self.static,dict(self.layout,little_endian=False),args[-1])
  with patch.object(m,'metadata_sections',return_value=(dict(fetch=None),{})),patch('game_module_admission.metadata_sections',return_value=(dict(fetch=None),{})):
   self.assertEqual(m.stage_input_identity(*args),m.stage_input_identity(*args,True))
 def test_generic_coverage_validates_same_complete_projection_once(self):
  from module_product_schedule import ModuleProducts
  seeded=self.seed_legacy();path=Path(seeded['module_index']);index=json.loads(path.read_text());catalog=json.loads(self.catalog.read_text())
  products=ModuleProducts(root=path.parent,source=self.root,compiler=index['compiler_identity'],catalog=self.catalog,check=lambda:None,catalog_value=catalog)
  with patch.object(m,'verify_existing_module',wraps=m.verify_existing_module)as gate:
   covered=m.prepared_generic_targets(self.units,{('a'*16,'vertex'):[dict(identity=self.static)]},index,layout=self.layout,catalog=catalog,products=products,nonce=(path.parent/'nonce').read_text(),cohort='2'*64,check=lambda:None)
  self.assertEqual(len(covered),1);self.assertEqual(gate.call_count,1);self.assertNotIn(self.identity(self.units[0]),index['modules'])
 def test_complete_pipeline_recipe_still_keeps_different_PSO_keys(self):
  result=self.prepare();index=json.loads(Path(result['module_index']).read_text());uid=self.identity(self.units[0])
  self.assertNotEqual(m.geometry_recipe_identity(self.units[0],[uid],'compiler',index['modules']),m.geometry_recipe_identity(self.units[1],[uid],'compiler',index['modules']))
 def test_legacy_module_reuses_original_files_and_keeps_old_index_keys(self):
  seeded=self.seed_legacy();path=Path(seeded['module_index']);before=json.loads(path.read_text())['modules'];pins={str(p):p.read_bytes()for e in before.values()for p in map(Path,(e['packet'],e['receipt'],e['spirv']))}
  result=self.prepare();after=json.loads(path.read_text())['modules'];uid=self.identity(self.units[0])
  self.assertEqual(self.calls,[]);self.assertEqual(result['counts']['legacy_projection_reuses'],1);self.assertEqual(after[uid],before[self.identity(self.units[0],True)])
  self.assertTrue(all(after[k]==v for k,v in before.items()));self.assertTrue(all(Path(p).read_bytes()==raw for p,raw in pins.items()))
  again=self.prepare();self.assertEqual(self.calls,[]);self.assertEqual(again['counts']['verified_existing'],1)
 def test_corrupt_legacy_receipt_repairs_exact_semantic_input(self):
  self.units=self.units[:1];self.prepare();self.calls.clear();uid=self.identity(self.units[0]);path=Path(self.prepare()['module_index']);index=json.loads(path.read_text());entry=index['modules'].pop(uid);entry['input_id']=self.identity(self.units[0],True);index['modules'][entry['input_id']]=entry;path.write_text(json.dumps(index));old=Path(entry['receipt']);old.write_bytes(b'corrupt receipt')
  result=self.prepare();self.assertEqual(len(self.calls),1);self.assertEqual(result['counts']['repaired_existing'],1);self.assertEqual(old.read_bytes(),b'corrupt receipt');self.assertNotIn(uid,json.loads(path.read_text())['rejected'])
 def test_alias_publish_error_is_fatal_without_starting_native_repair(self):
  seeded=self.seed_legacy();path=Path(seeded['module_index']);before=path.read_bytes();uid=self.identity(self.units[0]);atomic=m.atomic_json
  def fail(p,value):
   if Path(p)==path and uid in value['modules']:raise OSError('authored publication error')
   return atomic(p,value)
  with patch.object(m,'atomic_json',side_effect=fail),self.assertRaisesRegex(OSError,'authored publication error'):self.prepare()
  self.assertEqual(self.calls,[]);self.assertEqual(path.read_bytes(),before)
 def test_multiple_legacy_associations_use_one_final_index_checkpoint(self):
  for name in('e','f'):
   unit=self.unit(name);unit['key']['decoded']['vertex_formats'][0]=91;self.units.append(unit)
  seeded=self.seed_legacy();path=Path(seeded['module_index']);writes=[];atomic=m.atomic_json
  def observe(p,value):
   if Path(p)==path:writes.append(1)
   return atomic(p,value)
  with patch.object(m,'atomic_json',side_effect=observe):result=self.prepare()
  self.assertEqual(self.calls,[]);self.assertEqual(result['counts']['legacy_projection_reuses'],2);self.assertEqual(len(writes),1)
 def test_swapped_legacy_packet_or_projection_is_not_admitted_as_target(self):
  seeded=self.seed_legacy();index=json.loads(Path(seeded['module_index']).read_text());uid=self.identity(self.units[0]);entry=index['modules'][self.identity(self.units[0],True)]
  m.verify_projection_association(uid,entry,self.units[0],self.units[0]['stages'][0],self.static,self.layout,dict(TITLE_ID='CUSA03173'))
  for field in('metadata_sha256','profile_sha256','spirv_sha256','program_hash'):
   bad=dict(entry,**{field:'5'*64})
   with self.subTest(field=field),self.assertRaises(ValueError):m.verify_projection_association(uid,bad,self.units[0],self.units[0]['stages'][0],self.static,self.layout,dict(TITLE_ID='CUSA03173'))
  p=Path(entry['packet']);packet=json.loads(p.read_text());packet['fetch_projection']['attributes'][0]['proof']['backend_formats']=[91];p.write_text(json.dumps(packet));bad=dict(entry,packet_sha256=sha(p.read_bytes()))
  with self.assertRaisesRegex(ValueError,'compilation projection'):m.verify_projection_association(uid,bad,self.units[0],self.units[0]['stages'][0],self.static,self.layout,dict(TITLE_ID='CUSA03173'))

if __name__=='__main__':unittest.main()
