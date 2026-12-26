"""Full compatible products cross scope; actual authored files, zero native compile."""
from pathlib import Path
import copy,hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import game_companion_modules as c
import test_game_companion_modules as fixtures
import test_typed_companion_compilation_domains as domains
from complete_pipeline_inputs import file_sha

class CompatibleProducts(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.RequiredProductLookup();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.domain_fixture=domains.TypedCompilationDomains();self.domain_fixture.f=self.f
  self.component=self.domain_fixture.component()
  def query(roots,previous=None,**kw):return {str(root):[[str(p),file_sha(p)]for p in sorted(Path(root).rglob('*'))if p.is_file()]for root in roots}
  def unchanged(token,roots,**kw):return token is not None and token==query(roots)
  for name,fn in [('query',query),('unchanged',unchanged)]:
   p=patch.object(c,name,side_effect=fn);p.start();self.addCleanup(p.stop)
  report,ready=self.f.prepare(component=self.component,capabilities=dict(companion_replay_schema=1))
  self.assertIn(self.f.key,ready);self.assertEqual(self.f.calls,[])
  self.before={name:Path(self.f.e[name]).read_bytes()for name in('packet','receipt','spirv')}
  self.before_contract=copy.deepcopy(self.f.e['compilation_contract'])
  self.current_root=self.f.auto/('9'*64);self.current_root.mkdir(mode=0o700)
  self.current_capture=self.f.auto/('runtime-'+'e'*64);self.current_capture.mkdir(mode=0o700)
  self.current_index=dict(companions={})
 def run_current(self,**changes):
  values=dict(component=self.component,root=self.current_root,index=self.current_index,index_path=self.current_root/'index.json',
   cohort='e'*64,nonce='f'*64,context=dict(game_root=self.f.sources[1],capture_root=self.current_capture),capabilities=dict(companion_replay_schema=1))
  values.update(changes);return self.f.prepare(**values)
 def second_product(self):
  case=self.f.store/('companion-module-'+'3'*64+'-'+'4'*16);case.mkdir(mode=0o700)
  packet,entry,args=self.f.entry(case)
  packet['game_root']=str(self.f.sources[0])
  packet['expected']['permutation_hash']='89abcdef'
  packet_path=Path(entry['packet']);packet_path.write_text(json.dumps(packet));entry['packet_sha256']=file_sha(packet_path)
  receipt=Path(entry['receipt']);result=json.loads(receipt.read_text())
  result.update(input_packet_sha256=entry['packet_sha256'],association=packet['expected'])
  receipt.write_text(json.dumps(result));entry['receipt_sha256']=file_sha(receipt)
  c.verified_entry(entry,profile_sha=self.f.profile['sha256'],component=self.component,
   nonce=args['nonce'],cohort=args['cohort'],game_root=self.f.sources[0])
  key=c.association_key(entry['facts'],self.f.profile['sha256'])
  self.assertNotEqual(key,self.f.key)
  root,registry,writable=c._registry_store(self.f.gpu)
  c._register_complete_products(registry,{key:entry},self.component)
  self.assertTrue(c._publish_registry(root,registry,writable))
  return key,dict(targets={**self.f.targets,key:self.f.targets[self.f.key]},
   required_code={k:entry['facts']['code_sha256']for k in (self.f.key,key)},
   observed_modules={k:self.f.spv for k in (self.f.key,key)})
 def test_two_complete_original_cases_share_one_history_round_trip(self):
  second,inputs=self.second_product()
  with patch.object(c,'query',wraps=c.query)as before,patch.object(c,'unchanged',wraps=c.unchanged)as after:
   report,ready=self.run_current(**inputs)
  self.assertEqual(set(ready),{self.f.key,second})
  self.assertEqual(report['counts']['compatible_product_reuses'],2)
  self.assertEqual(before.call_count,1);self.assertEqual(after.call_count,1)
  self.assertEqual(set(before.call_args.args[0]),{self.f.store,self.f.sources[1]})
  self.assertEqual(self.f.calls,[])
 def test_unrelated_namespace_write_retries_both_exact_case_proofs(self):
  second,inputs=self.second_product()
  stamp=c._stamp;unrelated=self.f.store/'unrelated.log'
  def write_during_final_pin(path):
   pin=stamp(path)
   if verify.call_count==2 and not unrelated.exists():unrelated.write_text('outside the selected cases')
   return pin
  with patch.object(c,'verified_entry',wraps=c.verified_entry)as verify,\
       patch.object(c,'_stamp',side_effect=write_during_final_pin),patch.object(c,'query',wraps=c.query)as before:
   report,ready=self.run_current(**inputs)
  self.assertEqual(set(ready),{self.f.key,second})
  self.assertEqual(report['counts']['compatible_product_reuses'],2)
  self.assertEqual(before.call_count,3)
  self.assertTrue(all(self.f.store not in call.args[0] for call in before.call_args_list[1:]))
  self.assertEqual(self.f.calls,[])
 def test_one_changed_original_pin_does_not_hide_an_untouched_neighbour(self):
  second,inputs=self.second_product()
  verify=c.verified_entry
  original=Path(self.f.e['packet']);replaced=False
  def replace_once(*args,**kwargs):
   nonlocal replaced
   entry=verify(*args,**kwargs)
   if Path(entry['packet'])==original and not replaced:
    temporary=original.with_name('same-bytes');temporary.write_bytes(original.read_bytes());temporary.replace(original)
    replaced=True
   return entry
  with patch.object(c,'verified_entry',side_effect=replace_once):
   report,ready=self.run_current(**inputs)
  self.assertTrue(replaced)
  self.assertEqual(set(ready),{second})
  self.assertEqual(report['counts']['compatible_product_reuses'],1)
 def test_original_scope_and_view_change_reuses_complete_data_without_native_attempt(self):
  report,ready=self.run_current();self.assertIn(self.f.key,ready);self.assertEqual(report['counts']['compatible_product_reuses'],1)
  self.assertEqual(self.f.calls,[]);self.assertIs(ready[self.f.key]['facts'],self.current_index['companions'][next(iter(self.current_index['companions']))]['facts'])
  self.assertEqual({name:Path(self.f.e[name]).read_bytes()for name in self.before},self.before)
  self.assertEqual(self.f.e['compilation_contract'],self.before_contract)
  packet=json.loads(Path(ready[self.f.key]['packet']).read_text());self.assertEqual(packet['automatic_preparation'],self.f.p['automatic_preparation'])
  self.assertEqual(packet['game_root'],str(self.f.sources[0]));self.assertFalse((self.current_root/'native-output').exists())
 def test_compatible_signature_does_not_rewrite_original_compiler(self):
  component=self.domain_fixture.component(library='7'*64,consumer='8'*64)
  report,ready=self.run_current(component=component);self.assertIn(self.f.key,ready);self.assertEqual(self.f.calls,[])
  self.assertEqual(Path(ready[self.f.key]['packet']).read_bytes(),self.before['packet'])
 def test_real_module_or_ABI_change_never_reuses_original_product(self):
  variants=[self.domain_fixture.component(module='7'*64),self.domain_fixture.component(layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['typed'],extra_size=16))]
  for component in variants:
   report,ready=self.run_current(component=component,index=dict(companions={}));self.assertFalse(ready)
   self.assertEqual(report['counts']['compatible_product_reuses'],0)
 def test_current_program_code_change_refuses_product(self):
  report,ready=self.run_current(required_code={self.f.key:'f'*64});self.assertFalse(ready)
 def test_current_raw_profile_change_refuses_product(self):
  p=Path(self.f.profile['path']);p.write_bytes(b'different actual profile')
  changed=dict(self.f.profile,sha256=file_sha(p))
  report,ready=self.run_current(profiles={self.f.profile['sha256']:changed});self.assertFalse(ready)
 def test_current_observed_spirv_change_refuses_product(self):
  p=Path(self.f.spv['path']);p.write_bytes(b'different current SPIR-V');changed=dict(self.f.spv,sha256=file_sha(p))
  report,ready=self.run_current(observed_modules={self.f.key:changed});self.assertFalse(ready)
 def test_complete_current_spec_change_refuses_product(self):
  p=Path(self.f.meta['path']);p.write_bytes(b'different complete current Spec');changed=dict(self.f.meta,sha256=file_sha(p))
  report,ready=self.run_current(targets={self.f.key:{next(iter(self.f.targets[self.f.key])):changed}});self.assertFalse(ready)
 def test_added_required_spec_is_not_covered_by_old_target_subset(self):
  target=dict(self.f.targets[self.f.key]);target['f'*64]=self.f.meta
  report,ready=self.run_current(targets={self.f.key:target});self.assertFalse(ready)
 def test_corrupt_original_packet_receipt_spirv_or_canonical_spec_refuses_product(self):
  for path in [Path(self.f.e[k])for k in('packet','receipt','spirv')]+[Path(self.f.e['spirv']).parent/'canonical-spec.bin']:
   original=path.read_bytes();path.write_bytes(b'corrupt original full product')
   try:
    report,ready=self.run_current(index=dict(companions={}));self.assertFalse(ready)
   finally:path.write_bytes(original)
 def test_original_contract_declaration_cannot_be_forged_to_new_producer(self):
  path=self.f.auto/'owned-companion-sources-v1/index.json';registry=json.loads(path.read_text())
  row=next(iter(registry['products'].values()))[0];row['entry']['compilation_contract']['producer_library_sha256']='7'*64;row['identity']=c.digest(row['entry']);path.write_text(json.dumps(registry));path.chmod(0o600)
  report,ready=self.run_current();self.assertFalse(ready)
 def test_unregistered_old_producer_is_not_promoted_across_actual_code(self):
  path=self.f.auto/'owned-companion-sources-v1/index.json';registry=json.loads(path.read_text());row=next(iter(registry['products'].values()))[0]
  del row['entry']['compilation_contract'];row['identity']=c.digest(row['entry']);path.write_text(json.dumps(registry));path.chmod(0o600)
  report,ready=self.run_current(component=self.domain_fixture.component(library='7'*64,consumer='8'*64));self.assertFalse(ready)
 def test_no_complete_history_proof_cannot_publish_cross_scope_ready(self):
  with patch.object(c,'query',return_value=None):report,ready=self.run_current()
  self.assertFalse(ready);self.assertEqual(report['counts']['compatible_product_reuses'],0)
 def test_same_bytes_replacement_during_full_validation_does_not_refresh_BEFORE(self):
  verify=c.verified_entry
  def replace_after(*args,**kwargs):
   value=verify(*args,**kwargs);path=Path(value['receipt']);temp=path.with_name('replacement');temp.write_bytes(path.read_bytes());temp.replace(path);return value
  with patch.object(c,'verified_entry',side_effect=replace_after):report,ready=self.run_current()
  self.assertFalse(ready);self.assertEqual(report['counts']['compatible_product_reuses'],0)
 def test_current_readonly_source_scope_and_original_file_links_remain_required(self):
  self.f.sources[1].chmod(0o700);report,ready=self.run_current();self.assertFalse(ready);self.f.sources[1].chmod(0o500)
  path=Path(self.f.e['spirv']);link=path.with_name('unexpected-link');link.hardlink_to(path)
  report,ready=self.run_current(index=dict(companions={}));self.assertFalse(ready)
 def test_origin_entry_outside_registered_compiler_namespace_cannot_be_used(self):
  path=self.f.auto/'owned-companion-sources-v1/index.json';registry=json.loads(path.read_text());row=next(iter(registry['products'].values()))[0]
  row['entry']['packet']=str(self.f.base/'elsewhere/input/packet.json');row['identity']=c.digest(row['entry']);path.write_text(json.dumps(registry));path.chmod(0o600)
  report,ready=self.run_current();self.assertFalse(ready)

 def test_retired_old_view_is_provenance_not_a_consumed_compiler_input(self):
  source=self.f.sources[0];moved=source.with_name('retired-original-view');source.rename(moved)
  try:
   report,ready=self.run_current();self.assertIn(self.f.key,ready);self.assertEqual(report['counts']['native_attempts'],0)
   self.assertEqual(report['counts']['compatible_product_reuses'],1);self.assertEqual(self.f.calls,[])
   self.assertEqual({name:Path(self.f.e[name]).read_bytes()for name in self.before},self.before)
  finally:moved.rename(source)
 def test_original_view_still_needs_normalized_source_provenance_role(self):
  path=Path(self.f.e['packet']);packet=json.loads(path.read_text());packet['game_root']='/unregistered/old-view';path.write_text(json.dumps(packet))
  receipt=Path(self.f.e['receipt']);result=json.loads(receipt.read_text());result['input_packet_sha256']=file_sha(path);receipt.write_text(json.dumps(result))
  registry_path=self.f.auto/'owned-companion-sources-v1/index.json';registry=json.loads(registry_path.read_text());row=next(iter(registry['products'].values()))[0]
  row['entry'].update(packet_sha256=file_sha(path),receipt_sha256=file_sha(receipt));row['identity']=c.digest(row['entry']);registry_path.write_text(json.dumps(registry));registry_path.chmod(0o600)
  report,ready=self.run_current();self.assertFalse(ready);self.assertEqual(report['counts']['compatible_product_reuses'],0)

 def test_fully_local_ready_keeps_global_registry_inode_and_mtime_without_serialization(self):
  path=self.f.auto/'owned-companion-sources-v1/index.json';before=path.stat();raw=path.read_bytes();encode=c.json.dumps
  def guard(value,*args,**kwargs):
   if isinstance(value,c._SourceRegistry):raise AssertionError('unchanged registry serialized')
   return encode(value,*args,**kwargs)
  with patch.object(c.json,'dumps',side_effect=guard):
   report,ready=self.f.prepare(component=self.component,capabilities=dict(companion_replay_schema=1))
  self.assertIn(self.f.key,ready);after=path.stat()
  self.assertEqual((before.st_ino,before.st_mtime_ns,before.st_ctime_ns),(after.st_ino,after.st_mtime_ns,after.st_ctime_ns))
  self.assertEqual(path.read_bytes(),raw)
 def test_new_complete_native_product_updates_registry_once_then_stays_stable(self):
  case=self.f.store/('companion-module-'+'3'*64+'-'+'4'*16);case.mkdir(mode=0o700)
  packet,entry,args=self.f.entry(case);packet['game_root']=str(self.f.sources[0]);path=Path(entry['packet']);path.write_text(json.dumps(packet));entry['packet_sha256']=file_sha(path)
  receipt=Path(entry['receipt']);result=json.loads(receipt.read_text());result['input_packet_sha256']=file_sha(path);receipt.write_text(json.dumps(result));entry['receipt_sha256']=file_sha(receipt)
  c.verified_entry(entry,profile_sha=self.f.profile['sha256'],component=self.component,nonce=args['nonce'],cohort=args['cohort'],game_root=self.f.sources[0])
  root,registry,writable=c._registry_store(self.f.gpu);index=root/'index.json';before=index.stat()
  c._register_complete_products(registry,{self.f.key:entry},self.component);self.assertTrue(c._publish_registry(root,registry,writable))
  after=index.stat();self.assertNotEqual(before.st_ino,after.st_ino)
  self.assertEqual(len(next(iter(json.loads(index.read_text())['products'].values()))),2)
  self.assertFalse(c._publish_registry(root,registry,writable));self.assertEqual(index.stat().st_ino,after.st_ino)

 def test_full_64_target_product_with_replay_input_is_compatible(self):
  entry=self.f.e;path=Path(entry['packet']);packet=json.loads(path.read_text());packet['target_specs']=[];targets={}
  for n in range(64):
   spec=self.f.spec[:-4]+n.to_bytes(4,'little');original=path.parent/('full-target-'+str(n)+'.bin');original.write_bytes(spec)
   current=Path(self.f.meta['path']).with_name('full-current-'+str(n)+'.meta');current.write_bytes(spec)
   sha=file_sha(original);packet['target_specs'].append(dict(path=str(original),sha256=sha));targets[sha]=dict(path=str(current),sha256=file_sha(current))
  observed=path.parent/'current-observed.spv';observed.write_bytes(Path(entry['spirv']).read_bytes())
  packet['current_observed_spirv']=dict(path=str(observed),sha256=file_sha(observed),bytes=observed.stat().st_size)
  packet['packet_schema']=2
  packet['source_replay']=dict(schema=1,producer_receipt_sha256='c'*64,producer_compiler_sha256='b'*64,current_companion_root=str(self.f.auto/('runtime-'+self.f.a['cohort'])),current_receipt_sha256='d'*64)
  path.write_text(json.dumps(packet));entry['packet_sha256']=file_sha(path)
  receipt=Path(entry['receipt']);result=json.loads(receipt.read_text());result.update(input_packet_sha256=file_sha(path),target_spec_sha256s=[r['sha256']for r in packet['target_specs']],source_replay_schema=1,source_producer_compiler_sha256='b'*64,source_receipt_sha256='c'*64,current_receipt_sha256='d'*64,source_abi_sha256='e'*64,profile_canonical_sha256='f'*64,source_game_sha256='a'*64,current_source_game_sha256='b'*64,current_program_registry_verified=True)
  receipt.write_text(json.dumps(result));entry.update(receipt_sha256=file_sha(receipt),target_spec_sha256s=result['target_spec_sha256s'])
  registry_path=self.f.auto/'owned-companion-sources-v1/index.json';registry=json.loads(registry_path.read_text());row=next(iter(registry['products'].values()))[0];row['entry']=entry;row['identity']=c.digest(entry);registry_path.write_text(json.dumps(registry));registry_path.chmod(0o600)
  report,ready=self.run_current(targets={self.f.key:targets});self.assertIn(self.f.key,ready)
  self.assertEqual(report['counts']['compatible_product_reuses'],1);self.assertEqual(report['counts']['native_attempts'],0);self.assertEqual(self.f.calls,[])
 def test_schema1_registry_migration_keeps_original_complete_product_native_zero(self):
  path=self.f.auto/'owned-companion-sources-v1/index.json';value=json.loads(path.read_text())
  old={key:value[key]for key in('schema','discovery','roots','inventories','owned_sources','products')};old['schema']=1
  original_products=copy.deepcopy(old['products']);path.write_text(json.dumps(old));path.chmod(0o600)
  report,ready=self.run_current();self.assertIn(self.f.key,ready)
  self.assertEqual(report['counts']['compatible_product_reuses'],1);self.assertEqual(report['counts']['native_attempts'],0)
  self.assertEqual(report['counts']['source_replay_attempts'],0);self.assertEqual(self.f.calls,[])
  saved=json.loads(path.read_text());self.assertEqual(saved['schema'],2);self.assertEqual(saved['products'],original_products)
  self.assertEqual({name:Path(self.f.e[name]).read_bytes()for name in self.before},self.before)

 def test_fence_stat_does_not_override_original_role_read_limits(self):
  path=Path(self.f.meta['path']);path.write_bytes(b'x'*(2*1024*1024+1))
  packet=json.loads(Path(self.f.e['packet']).read_text())
  # Stat pinning has no invented byte cap; original checked_bytes metadata
  # admission below still rejects this over-limit actual file.
  fence=c._product_fence(self.f.e,packet,self.f.gpu,[self.f.profile,self.f.spv,self.f.meta],self.f.sources[1])
  c._close_product_fence(fence)
  report,ready=self.run_current();self.assertFalse(ready)

if __name__=='__main__':unittest.main()
