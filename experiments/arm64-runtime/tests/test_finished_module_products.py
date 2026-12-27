"""Actual authored BND/SFO/metadata/packet readers; no native or game process."""
from pathlib import Path
import collections,copy,hashlib,json,os,shutil,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import launcher_game_modules as m
import test_game_module_inputs as generic
import test_owned_geometry_inputs as geometry
from game_pso_progress_identity import layout_abi_identity
from compilation_domains import NATIVE_DOMAINS_KIND
from complete_pipeline_inputs import file_sha
from game_pso_owned_audit import metadata_sections
from game_module_inputs import freeze_module
from owned_geometry_inputs import freeze_geometry
from static_program_links import lookup_table

class FinishedProducts(unittest.TestCase):
 def setUp(self):self.build(False)
 def build(self,gs):
  self.gs=gs;f=self.f=geometry.GeometryInputs()if gs else generic.ModuleInputs();f.setUp();self.addCleanup(f.tearDown)
  self.base=f.root if gs else f.p;self.gpu=self.base/'state/gpu';self.auto=self.gpu/'automatic-game-inputs';self.auto.mkdir(parents=True)
  game=f.game;old=self.auto/'source-views/old/view';old.parent.mkdir(parents=True);game.rename(old);f.game=old;f.catalog['game_root']=str(old)
  self.current=self.auto/'source-views/current/view';self.current.parent.mkdir(parents=True);shutil.copytree(old,self.current)
  self.catalog={**f.catalog,'game_root':str(self.current)};self.layout=geometry.layout()if gs else generic.layout()
  self.component=self.comp();self.old_cohort='a'*64;self.new_cohort='b'*64
  self.origin=self.auto/m.compiler_identity(self.component,self.component['library_sha256'],self.layout,self.old_cohort);self.origin.mkdir(mode=0o700)
  self.root=self.auto/m.compiler_identity(self.component,self.component['library_sha256'],self.layout,self.new_cohort);self.root.mkdir(mode=0o700)
  (self.origin/'nonce').write_text('c'*64);(self.origin/'nonce').chmod(0o600)
  if gs:
   cache=self.gpu/'cache/CUSA03173-metal-authored';cache.mkdir(parents=True)
   def move(ref):
    path=cache/Path(ref['path']).name;path.write_bytes(Path(ref['path']).read_bytes());return dict(ref,path=str(path),name=path.name)
   meta=move(f.meta_ref);spv=move(f.spv_ref);profile=move(f.profile_ref);decoded,sections=metadata_sections(Path(meta['path']).read_bytes(),self.layout)
   stage=dict(program_hash=decoded['program_hash'],hardware_stage='geometry',logical_stage='geometry',permutation_hash=decoded['permutation_hash'],cache_local_permutation=decoded['permutation'],serialized_spec_sha256=sections['specialization']['sha256'],metadata=meta,spirv=spv)
   self.unit=dict(record_type='offline-pso-input',profile=dict(reference=profile),stages=[stage]);self.static=f.index[0]['identity']
  else:
   cache=generic.fixture(self.gpu/'cache/CUSA03173-metal-authored');self.unit=next(u for u in generic.cache_records(cache,self.layout)if u['record_type']=='offline-pso-input');self.static=f.identity;stage=self.unit['stages'][0]
  self.stage=stage;self.uid=m.stage_input_identity(self.unit,stage,self.static,self.layout,self.catalog['game_identity'])
  self.case=self.origin/('module-'+self.uid+'-'+'d'*16);self.case.mkdir(mode=0o700)
  if gs:p=freeze_geometry(metadata_ref=stage['metadata'],spirv_ref=stage['spirv'],profile_ref=self.unit['profile']['reference'],layout=self.layout,game_root=f.game,catalog=f.catalog,table=lookup_table(f.index),output=self.case/'input')
  else:p=freeze_module(stage=stage,profile_reference=self.unit['profile']['reference'],layout=self.layout,game_root=f.game,catalog=f.catalog,static_identity=f.identity,evidence=f.ev,output=self.case/'input')
  p['automatic_preparation']=dict(schema=1,nonce='c'*64,cohort=self.old_cohort);self.packet=self.case/'input/packet.json';self.packet.write_text(json.dumps(p));self.p=p
  out=self.case/'output';out.mkdir(mode=0o700);(out/'module.spv').write_bytes(Path(stage['spirv']['path']).read_bytes())
  receipt=dict(module_retranslation_schema=1,status='completed',candidate_only=True,runtime_cache_import_allowed=False,gpu_started=False,native_info_srt_deserialized=False,old_walker_executed=False,guest_memory_read=False,expected_spirv_equal=True,current_generated_srt_verified=True,unknown_program_base_rejected_before_use=True,full_final_pso_ready=False,input_packet_sha256=file_sha(self.packet),input_code_sha256=p['code']['sha256'],input_spec_sha256=p['spec']['sha256'],input_profile_sha256=p['profile']['sha256'],spirv_sha256=p['expected_spirv']['sha256'],spirv_bytes=p['expected_spirv']['bytes'],program_hash=p['program_hash'],hardware_stage=p['hardware_stage'],logical_stage=p['logical_stage'],source_provenance=p['source_provenance'])
  if gs:receipt.update(owned_geometry_copy_rebound=True,geometry_copy_bytes=p['gs_copy']['code']['bytes'],gs_copy_sha256=p['gs_copy']['code']['sha256'],gs_copy_source_provenance=p['gs_copy']['source_provenance'])
  (out/'result.json').write_text(json.dumps(receipt));self.entry=dict(input_id=self.uid,packet=str(self.packet),packet_sha256=file_sha(self.packet),receipt=str(out/'result.json'),receipt_sha256=file_sha(out/'result.json'),spirv=str(out/'module.spv'),spirv_sha256=file_sha(out/'module.spv'),metadata_sha256=stage['metadata']['sha256'],profile_sha256=self.unit['profile']['reference']['sha256'],program_hash=stage['program_hash'],hardware_stage=stage['hardware_stage'],logical_stage=stage['logical_stage'],permutation_hash=stage['permutation_hash'])
  (self.origin/'index.json').write_text(json.dumps(dict(schema=1,compiler_identity=self.origin.name,modules={self.uid:self.entry})))
  self.before={p:p.read_bytes()for p in self.case.rglob('*')if p.is_file()};self.before[self.origin/'index.json']=(self.origin/'index.json').read_bytes()
  old.chmod(0o500);self.current.chmod(0o500);self.addCleanup(old.chmod,0o700);self.addCleanup(self.current.chmod,0o700)
  self.history=True
  def query(roots,*args,**kwargs):return {str(root):[[str(p),file_sha(p)]for p in sorted(Path(root).rglob('*'))if p.is_file()]for root in roots}
  def unchanged(token,roots,*args,**kwargs):return self.history and token is not None and token==query(roots)
  for name,fn in [('query',query),('unchanged',unchanged)]:
   patcher=patch('startup_change_journal.'+name,side_effect=fn);patcher.start();self.addCleanup(patcher.stop)
 def comp(self,module='1'*64,layout=None,library='2'*64,consumer='3'*64):
  l=layout or self.layout
  domains=dict(schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='4'*64,module=module,serialization_abi=layout_abi_identity(l),library_sha256=library,worker_sha256='5'*64,module_consumer_sha256=consumer,source_witness_sha256='6'*64)
  return dict(library_sha256=library,module_consumer_sha256=consumer,worker_sha256='5'*64,native_layout=l,native_compilation_domains=domains)
 def pool(self,**changes):
  args=dict(gpu=self.gpu,root=self.root,component=self.component,catalog=self.catalog,layout=self.layout,products=None,check=lambda:None);args.update(changes);return m.FinishedModules(**args)
 def find(self,pool=None,**changes):return(pool or self.pool()).find(changes.get('uid',self.uid),changes.get('unit',self.unit),changes.get('stage',self.stage),changes.get('static',self.static))
 def test_cross_cohort_math_locator_same_complete_input_preserves_original_bytes(self):
  pool=self.pool();entry=self.find(pool);self.assertEqual(entry,self.entry);self.assertTrue(pool.publish())
  self.assertEqual(pool.counts['verified_geometry'if self.gs else'verified_generic'],1);self.assertEqual(pool.counts['candidate_attempts'],1)
  self.assertEqual({p:p.read_bytes()for p in self.before},self.before);self.assertEqual(json.loads(self.packet.read_text())['automatic_preparation']['cohort'],self.old_cohort)
 def test_prefix_map_transition_requires_exact_origin_contract_and_current_bytes(self):
  from game_companion_modules import compiler_contract
  declared=dict(compiler_contract(self.component),producer_library_sha256=self.component['library_sha256'])
  entry=dict(self.entry,module_compilation_contract=declared)
  (self.origin/'index.json').write_text(json.dumps(dict(schema=1,compiler_identity=self.origin.name,modules={self.uid:entry})))
  def mapped():return self.pool(component=self.comp(module='7'*64,library='8'*64))
  self.assertIsNone(self.find(mapped()))
  with patch.multiple(m,_PRIOR_MODULE='1'*64,_PRIOR_LIBRARY='2'*64,_MAPPED_MODULE='7'*64,_MODULE_ABI=layout_abi_identity(self.layout)):
   pool=mapped()
   self.assertEqual(self.find(pool),entry);self.assertTrue(pool.publish())
   for field in ('module','serialization_abi','producer_library_sha256'):
    bad=dict(entry,module_compilation_contract=dict(declared,**{field:'9'*64}))
    with self.assertRaises(ValueError):mapped().verify(self.uid,bad,self.unit,self.stage,self.static)
   self.assertIsNone(self.find(self.pool(component=self.comp(module='9'*64))))
   self.assertIsNone(self.find(mapped(),static=dict(self.static,code_sha256='f'*64)))
   (self.origin/'nonce').write_text('e'*64);self.assertIsNone(self.find(mapped()))
   (self.origin/'nonce').write_text('c'*64)
   Path(entry['spirv']).write_bytes(b'changed');self.assertIsNone(self.find(mapped()))
 def test_actual_new_math_spirv_does_not_reuse_declared_old_product(self):
  path=Path(self.stage['spirv']['path']);path.write_bytes(path.read_bytes()+b'changed math emission');stage=copy.deepcopy(self.stage);stage['spirv'].update(sha256=file_sha(path),bytes=path.stat().st_size)
  self.assertIsNone(self.find(stage=stage))
 def test_actual_new_math_full_spec_does_not_reuse_declared_old_product(self):
  path=Path(self.stage['metadata']['path']);raw=bytearray(path.read_bytes());raw[24+12]^=1;path.write_bytes(raw);stage=copy.deepcopy(self.stage);stage['metadata'].update(sha256=file_sha(path));self.assertIsNone(self.find(stage=stage))
 def test_profile_padding_byte_is_actual_input(self):
  path=Path(self.unit['profile']['reference']['path']);raw=bytearray(path.read_bytes());raw[-1]^=1;path.write_bytes(raw);u=copy.deepcopy(self.unit);u['profile']['reference']['sha256']=file_sha(path);self.assertIsNone(self.find(unit=u))
 def test_current_code_change_cannot_reuse_original(self):
  self.assertIsNone(self.find(static=dict(self.static,code_sha256='f'*64)))
 def test_real_compiler_domain_or_ABI_change_cannot_adopt_old_same_named_hint(self):
  self.assertIsNone(self.find(pool=self.pool(component=self.comp(module='f'*64))))
  l=dict(self.layout,**{'RuntimeInfo.size':self.layout['RuntimeInfo.size']+4});self.assertIsNone(self.find(pool=self.pool(component=self.comp(layout=l),layout=l)))
 def test_signature_only_actual_same_domain_preserves_original_producer(self):
  pool=self.pool(component=self.comp(library='7'*64,consumer='8'*64));self.assertEqual(self.find(pool),self.entry);pool.publish();self.assertEqual({p:p.read_bytes()for p in self.before},self.before)
 def test_wrong_nonce_unknown_old_root_and_original_receipt_refuse(self):
  nonce=self.origin/'nonce';nonce.write_text('e'*64);self.assertIsNone(self.find());nonce.write_text('c'*64)
  bad=copy.deepcopy(self.entry);bad['packet']=str(self.auto/('f'*64)/self.case.name/'input/packet.json')
  with self.assertRaises((ValueError,OSError)):self.pool().verify(self.uid,bad,self.unit,self.stage,self.static)
  receipt=Path(self.entry['receipt']);receipt.write_bytes(b'bad original receipt');self.assertIsNone(self.find())
 def test_original_output_or_frozen_input_corruption_is_local_fallback(self):
  path=Path(self.p['flat']['path']);path.write_bytes(b'bad frozen original');self.assertIsNone(self.find())
 def test_history_gap_prevents_phase_ready_publication(self):
  pool=self.pool();self.assertIsNotNone(self.find(pool));self.history=False
  with self.assertRaisesRegex(ValueError,'history unavailable'):pool.publish()
 def test_same_bytes_replacement_after_complete_admission_prevents_publication(self):
  pool=self.pool();self.assertIsNotNone(self.find(pool));path=Path(self.entry['receipt']);tmp=path.with_name('replacement');tmp.write_bytes(path.read_bytes());tmp.replace(path)
  with self.assertRaisesRegex(ValueError,'changed before phase'):pool.publish()
 def test_unselected_old_view_can_be_retired(self):
  self.f.game.rename(self.f.game.with_name('retired'))
  try:pool=self.pool();self.assertEqual(self.find(pool),self.entry);pool.publish()
  finally:self.f.game.with_name('retired').rename(self.f.game)
 def test_current_view_unsafe_or_original_input_link_refused(self):
  self.current.chmod(0o700);self.assertIsNone(self.find());self.current.chmod(0o500)
  path=Path(self.p['code']['path']);path.with_name('extra-link').hardlink_to(path);self.assertIsNone(self.find())
 def test_existing_registry_is_not_serialized_or_replaced_without_changes(self):
  pool=self.pool();self.assertIsNotNone(self.find(pool));pool.publish();path=pool.path;before=path.stat();raw=path.read_bytes()
  again=self.pool();again._load();self.assertFalse(again.publish());after=path.stat();self.assertEqual((before.st_ino,before.st_mtime_ns),(after.st_ino,after.st_mtime_ns));self.assertEqual(path.read_bytes(),raw)
 def test_legacy_index_stamp_reuses_locators_but_selected_product_still_checks_history(self):
  from startup_change_journal import query,unchanged
  initial=self.pool();self.assertEqual(self.find(initial),self.entry);initial.publish()
  saved=json.loads(initial.path.read_text());key=str(self.origin/'index.json')
  saved['indices'][key]['history']={'legacy':'unusable'}
  initial.path.write_text(json.dumps(saved))
  query.reset_mock();unchanged.reset_mock()
  current=self.pool();current._discover()
  self.assertEqual(current.counts['index_metadata_reuses'],1)
  query.assert_not_called();unchanged.assert_not_called()
  self.assertEqual(self.find(current),self.entry);query.assert_called_once()
  self.assertFalse(current.publish());unchanged.assert_called_once()

 def test_index_replacement_refreshes_only_its_locators(self):
  initial=self.pool();self.assertEqual(self.find(initial),self.entry);initial.publish()
  index=self.origin/'index.json';replacement=self.origin/'new-index.json'
  replacement.write_text(json.dumps(dict(schema=1,compiler_identity=self.origin.name,modules={})))
  replacement.replace(index)
  current=self.pool();self.assertIsNone(self.find(current))
  self.assertEqual(current.counts['index_reads'],1)
  self.assertEqual(current.counts['candidate_attempts'],0)
  self.assertEqual(self.packet.read_bytes(),self.before[self.packet])

 def test_unrelated_current_archive_entry_change_preserves_selected_compile_bytes(self):
  from test_module_selected_source import container
  from test_game_shader_catalog import shader
  selected=self.f.main+self.f.copy if self.gs else self.f.raw
  raw=container(selected,shader(0x9999,7));rel=self.catalog['packages'][0]['path'];(self.current/rel).write_bytes(raw);self.catalog['packages'][0]['sha256']=hashlib.sha256(raw).hexdigest()
  pool=self.pool();self.assertEqual(self.find(pool),self.entry);pool.publish()
  self.assertEqual({p:p.read_bytes()for p in self.before},self.before)
 def test_current_selected_entry_change_is_not_hidden_by_outer_archive_compatibility(self):
  from test_module_selected_source import container
  from test_game_shader_catalog import shader
  selected=shader(fill=7)+(self.f.copy if self.gs else b'');raw=container(selected,shader(0x9999,8));rel=self.catalog['packages'][0]['path'];(self.current/rel).write_bytes(raw);self.catalog['packages'][0]['sha256']=hashlib.sha256(raw).hexdigest()
  self.assertIsNone(self.find())
 def test_missing_BEFORE_history_falls_back_without_poisoning_final_phase(self):
  pool=self.pool()
  with patch('startup_change_journal.query',return_value=None):self.assertIsNone(self.find(pool))
  self.assertEqual(pool.fences,{})
  # Discovery metadata may be refused, but that cannot authorize or poison a
  # successfully native-prepared replacement on the original fallback path.
  pool.publish()

 def test_nonce_replacement_after_read_never_refreshes_BEFORE_pin(self):
  pool=self.pool();read=pool._read;nonce=self.origin/'nonce'
  def replace(path,**options):
   value=read(path,**options)
   if Path(path)==nonce:
    temp=nonce.with_name('replacement-nonce');temp.write_text('e'*64);temp.chmod(0o600);temp.replace(nonce)
   return value
  with patch.object(pool,'_read',side_effect=replace),self.assertRaisesRegex(ValueError,'nonce changed during read'):
   pool.verify(self.uid,self.entry,self.unit,self.stage,self.static)
  self.assertFalse(pool.fences)
 def test_same_domain_hint_precedes_legacy_without_granting_admission(self):
  pool = self.pool()
  pool._load()
  pool.discovered = True
  declared = {**pool.contract, 'producer_library_sha256': self.component['library_sha256']}
  preferred = dict(self.entry, module_compilation_contract=declared)
  unavailable = dict(self.entry, packet=str(self.auto/('f'*64)/self.case.name/'input/packet.json'))
  incompatible = dict(self.entry, module_compilation_contract={**declared, 'module':'f'*64})
  pool.value['products'][self.uid] = [{'entry': entry} for entry in (unavailable, incompatible, preferred, self.entry)]
  self.assertEqual(self.find(pool), preferred)
  self.assertEqual(pool.counts['candidate_attempts'], 1)
  self.assertEqual(pool.counts['candidate_contract_refusals'], 1)

  # A declaration cannot hide a bad original proof or a viable legacy entry.
  second = self.pool()
  second._load()
  second.discovered = True
  bad = dict(preferred, packet_sha256='0'*64)
  second.value['products'][self.uid] = [{'entry': entry} for entry in (self.entry, bad)]
  self.assertEqual(self.find(second), self.entry)
  self.assertEqual(second.counts['candidate_attempts'], 2)
  self.assertEqual(second.counts['candidate_refusals'], 1)

 def test_packet_replacement_after_read_cannot_refresh_original_pin(self):
  pool = self.pool()
  read = pool._read
  def replace(path, **options):
   value = read(path, **options)
   if Path(path) == self.packet:
    temp = self.packet.with_name('replacement-packet')
    temp.write_bytes(value[0])
    temp.replace(self.packet)
   return value
  with patch.object(pool, '_read', side_effect=replace):
   with self.assertRaisesRegex(ValueError, 'packet changed during read'):
    pool.verify(self.uid, self.entry, self.unit, self.stage, self.static)
  self.assertFalse(pool.fences)

 def test_129_historical_indices_defer_excess_without_disabling_selected_valid_product(self):
  for n in range(128):
   root=self.auto/f'{n+10000:064x}';root.mkdir(mode=0o700);path=root/'index.json';path.write_text(json.dumps(dict(schema=1,compiler_identity=root.name,modules={})))
  index=self.origin/'index.json';stamp=max((p/'index.json').stat().st_mtime_ns for p in self.auto.iterdir()if(p/'index.json').is_file())+1000000;os.utime(index,ns=(stamp,stamp))
  pool=self.pool();self.assertEqual(self.find(pool),self.entry);self.assertEqual(pool.counts['root_budget_deferred'],1)
  self.assertEqual(len(pool.value['indices']),128);pool.publish()

 def test_current_namespace_alias_is_still_original_publication(self):
  pool=self.pool();entry=self.find(pool);index=dict(modules={self.uid:entry})
  self.assertEqual(index['modules'][self.uid],self.entry);self.assertNotEqual(Path(entry['packet']).parent.parent.parent,self.root)
  self.assertEqual(pool.verify(self.uid,entry,self.unit,self.stage,self.static),entry);self.assertEqual(pool.counts['same_phase_reuses'],1);pool.publish()

class FinishedGeometry(FinishedProducts):
 def setUp(self):self.build(True)
 def test_owned_geometry_copy_complete_inputs_reuse(self):
  pool=self.pool();self.assertEqual(self.find(pool),self.entry);pool.publish();self.assertEqual(pool.counts['verified_geometry'],1)
 def test_default_geometry_reader_stays_strict_when_only_global_explicitly_allows_container_change(self):
  from test_module_selected_source import container
  from test_game_shader_catalog import shader
  from run_owned_geometry_contracts import canonical_geometry_packet
  raw=container(self.f.main+self.f.copy,shader(0x9999,4));rel=self.catalog['packages'][0]['path'];(self.current/rel).write_bytes(raw);self.catalog['packages'][0]['sha256']=hashlib.sha256(raw).hexdigest()
  with self.assertRaisesRegex(ValueError,'independently re-read'):canonical_geometry_packet(self.packet,self.catalog)
  self.assertEqual(canonical_geometry_packet(self.packet,self.catalog,allow_compatible_container=True),self.p)

 def test_geometry_copy_bytes_damage_or_old_retired_span_cannot_reuse(self):
  path=Path(self.p['gs_copy']['code']['path']);path.write_bytes(b'bad owned copy');self.assertIsNone(self.find())


class ActualControllerFinishedProducts(unittest.TestCase):
 def setUp(self):
  self.f=f=FinishedProducts();f.setUp();self.addCleanup(f.doCleanups)
  self.catalog=f.base/'current-catalog.json';self.catalog.write_text(json.dumps(f.catalog))
  self.static=f.base/'current-static.jsonl';row=dict(identity=f.static,variants=[dict(id='1'*64,facts={},code_bytes=16,evidence_refs=[f.f.ev])]);self.static.write_text(json.dumps(row)+'\n')
  self.component=dict(f.component,coherent_renderer=True,diagnostic_only=False,backend_root=f.base)
 def prepare(self,native=None):
  f=self.f;identity=dict(library='/authored-not-executed',library_sha256=f.component['library_sha256'])
  def forbidden(*args):raise AssertionError('compatible finished product must not invoke native compiler')
  with patch.object(m,'coherent_component',return_value=identity):
   return m.prepare(dict(catalog=self.catalog,index=self.static,game_root=f.current,identity='1'*64,gpu_root=f.gpu),project=f.base,caches=[Path(f.stage['metadata']['path']).parent],component=self.component,cohort=f.new_cohort,selected_renderer='/authored-not-executed',backend_root=f.base,native_runner=native or forbidden)
 def test_real_prepare_same_module_different_math_cohort_skips_generic_native(self):
  f=self.f;report=self.prepare();self.assertEqual(report['counts'].get('native_attempts',0),0)
  self.assertEqual(report['counts']['verified_existing'],1);self.assertEqual(report['finished_module_reuse']['verified_generic'],1)
  saved=json.loads(Path(report['module_index']).read_text());self.assertEqual(saved['modules'][f.uid],f.entry)
  self.assertEqual({p:p.read_bytes()for p in f.before},f.before)
  again=self.prepare();self.assertEqual(again['counts'].get('native_attempts',0),0)
 def test_real_prepare_changed_current_spirv_uses_original_native_fallback(self):
  f=self.f;path=Path(f.stage['spirv']['path']);raw=bytearray(path.read_bytes());raw[-1]^=1;path.write_bytes(raw);calls=[]
  def rejected(*args):calls.append(1);raise ValueError('authored current native SPIR-V equivalence rejection')
  report=self.prepare(rejected);self.assertEqual(len(calls),1);self.assertEqual(report['counts']['native_attempts'],1)
  self.assertEqual(report['status'],'partial');self.assertEqual(report['finished_module_reuse'].get('verified_products',0),0)

if __name__=='__main__':unittest.main()
