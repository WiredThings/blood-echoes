"""Typed compiler compatibility keeps original native authority and read windows.

Uses authored packet/output files; no native worker, game or system watcher.
"""
from pathlib import Path
import copy,json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_game_companion_modules as fixtures
import game_companion_modules as typed
from compilation_domains import NATIVE_DOMAINS_KIND
from game_pso_progress_identity import layout_abi_identity
from module_product_schedule import ModuleProducts
from complete_pipeline_inputs import file_sha


class TypedCompilationDomains(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.RequiredProductLookup();self.f.setUp();self.addCleanup(self.f.tearDown)
 def component(self,library='6'*64,consumer='e'*64,module='1'*64,layout=None):
  layout=layout or dict(pointer_bytes=8,little_endian=True,profile_fields=['typed'])
  domains=dict(schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='2'*64,module=module,
   serialization_abi=layout_abi_identity(layout),library_sha256=library,worker_sha256='3'*64,
   module_consumer_sha256=consumer,source_witness_sha256='4'*64)
  return dict(self.f.a['component'],library_sha256=library,module_consumer_sha256=consumer,
   worker_sha256='3'*64,native_layout=layout,native_compilation_domains=domains)
 def validate(self,component,entry=None,**changes):
  values=dict(self.f.a,component=component,game_root=self.f.sources[0]);values.update(changes)
  return typed.verified_entry(self.f.e if entry is None else entry,**values)
 def bytes(self):
  return {name:Path(self.f.e[name]).read_bytes()for name in('packet','receipt','spirv')}
 def products(self):
  catalog=self.f.base/'typed-catalog.json'
  if not catalog.exists():catalog.write_text('{"authored":"fixed selected source"}')
  return ModuleProducts(root=self.f.store,source=self.f.sources[0],compiler='a'*64,catalog=catalog,check=lambda:None)
 def history(self):
  import contextlib
  stack=contextlib.ExitStack();stack.enter_context(patch('module_product_schedule.query',return_value={'author':'continuous'}))
  stack.enter_context(patch('module_product_schedule.unchanged',return_value=True));return stack
 def test_registration_and_signature_consumer_reuse_keep_original_packet_receipt_and_uid(self):
  before=self.bytes();entry=self.validate(self.component());source_id=entry['source_input_identity']
  contract=copy.deepcopy(entry['compilation_contract'])
  current=self.validate(self.component(library='7'*64,consumer='8'*64))
  self.assertIs(current,entry);self.assertEqual(self.bytes(),before)
  self.assertEqual(current['source_input_identity'],source_id);self.assertEqual(current['compilation_contract'],contract)
  packet=json.loads(before['packet']);receipt=json.loads(before['receipt'])
  self.assertEqual(packet['selected_backend_sha256'],'6'*64)
  self.assertEqual(receipt['source_compiler_sha256'],'6'*64)
  self.assertEqual(contract['producer_library_sha256'],'6'*64)
 def test_unregistered_old_producer_cannot_acquire_contract_through_different_code(self):
  before=self.bytes()
  with self.assertRaisesRegex(ValueError,'same actual typed compiler'):
   self.validate(self.component(library='7'*64,consumer='8'*64))
  self.assertNotIn('compilation_contract',self.f.e);self.assertEqual(self.bytes(),before)
 def test_real_module_or_serialization_ABI_change_refuses_old_native_output(self):
  self.validate(self.component());before=self.bytes()
  for component in (self.component(library='7'*64,module='9'*64),
      self.component(library='7'*64,layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['typed'],**{'InfoPersistent.size':64}))):
   with self.subTest(component=component),self.assertRaisesRegex(ValueError,'serialization ABI'):
    self.validate(component)
  self.assertEqual(self.bytes(),before)
 def test_actual_code_mismatch_or_false_ABI_declaration_cannot_register(self):
  for field in ('library_sha256','module_consumer_sha256','serialization_abi'):
   component=self.component();component['native_compilation_domains'][field]='0'*64
   with self.subTest(field=field),self.assertRaises(ValueError):self.validate(component)
  self.assertNotIn('compilation_contract',self.f.e)
 def test_malformed_or_different_producer_contract_is_not_a_compatibility_alias(self):
  self.validate(self.component());original=copy.deepcopy(self.f.e)
  for fields in ({'schema':True},{'producer_library_sha256':'7'*64},{'unexpected':True}):
   entry=copy.deepcopy(original);entry['compilation_contract'].update(fields)
   with self.subTest(fields=fields),self.assertRaises(ValueError):self.validate(self.component(library='7'*64),entry)
 def test_registered_contract_does_not_hide_corrupt_native_packet_receipt_or_spirv(self):
  self.validate(self.component())
  for name in ('packet','receipt','spirv'):
   path=Path(self.f.e[name]);before=path.read_bytes();path.write_bytes(b'corrupt original native authority')
   try:
    with self.subTest(name=name),self.assertRaises(ValueError):self.validate(self.component(library='7'*64))
   finally:path.write_bytes(before)
 def test_rechecks_original_producer_receipt_even_if_forged_receipt_has_current_compiler(self):
  self.validate(self.component());path=Path(self.f.e['receipt']);receipt=json.loads(path.read_text())
  receipt['source_compiler_sha256']='7'*64;path.write_text(json.dumps(receipt));entry=dict(self.f.e,receipt_sha256=file_sha(path))
  with self.assertRaisesRegex(ValueError,'actual selected compiler'):
   self.validate(self.component(library='7'*64),entry)
 def test_compiler_contract_cannot_upgrade_a_failed_full_translation_gate(self):
  self.validate(self.component());path=Path(self.f.e['receipt']);receipt=json.loads(path.read_text())
  receipt['current_generated_srt_verified']=False;path.write_text(json.dumps(receipt));entry=dict(self.f.e,receipt_sha256=file_sha(path))
  with self.assertRaisesRegex(ValueError,'full owned translation gates'):
   self.validate(self.component(library='7'*64),entry)
 def test_nonce_target_profile_and_source_scope_remain_exact(self):
  self.validate(self.component());component=self.component(library='7'*64)
  for fields in ({'nonce':'f'*64},{'cohort':'f'*64},{'profile_sha':'f'*64},{'game_root':self.f.sources[1]}):
   with self.subTest(fields=fields),self.assertRaises(ValueError):self.validate(component,**fields)
  for fields in ({'target_spec_sha256s':[]},{'source_input_identity':'f'*64}):
   with self.subTest(fields=fields),self.assertRaises(ValueError):self.validate(component,dict(self.f.e,**fields))
  target=Path(self.f.p['target_specs'][0]['path']);target.write_bytes(b'different actual target')
  with self.assertRaises(ValueError):self.validate(component)
 def test_legacy_without_normal_declaration_retains_actual_compiler_and_path_behavior(self):
  legacy=copy.deepcopy(self.f.a['component']);self.validate(legacy)
  self.assertNotIn('compilation_contract',self.f.e)
  self.validate(dict(legacy,library='/different/location/same/actual/compiler'))
  with self.assertRaises(ValueError):self.validate(dict(legacy,library_sha256='7'*64))
  self.assertNotEqual(typed.compiler_inputs(legacy),typed.compiler_inputs(dict(legacy,module_consumer_sha256='8'*64)))
 def test_required_lookup_registers_then_reuses_different_actual_code_without_inventory(self):
  before=self.bytes();first,ready=self.f.prepare(component=self.component());self.assertEqual(self.f.calls,[])
  self.assertTrue(first['historical_capture_inventory_skipped']);self.assertIn(self.f.key,ready)
  second,ready=self.f.prepare(component=self.component(library='7'*64,consumer='8'*64))
  self.assertTrue(second['historical_capture_inventory_skipped']);self.assertEqual(self.f.calls,[])
  self.assertIn(self.f.key,ready);self.assertEqual(self.bytes(),before)
  self.assertEqual(set(self.f.index['companions']),{'original-owned-source'})
 def test_registered_target_native_proof_uses_new_key_and_reuses_across_compatible_signatures(self):
  with self.history():
   first=self.products();report,ready=self.f.prepare(component=self.component(),validation_products=first)
   self.assertIn(self.f.key,ready);self.assertEqual(len(first.native_verified),1);self.assertTrue(first.publish())
   second=self.products()
   with patch.object(typed,'verified_entry',side_effect=AssertionError('complete typed native authority redundantly reread')):
    report,ready=self.f.prepare(component=self.component(library='7'*64,consumer='8'*64),validation_products=second)
   self.assertIn(self.f.key,ready);self.assertEqual(report['counts']['native_validation_reuses'],1)
   self.assertEqual(self.f.calls,[])
 def test_registration_does_not_refresh_BEFORE_pins_after_semantic_validation(self):
  actual=typed.verified_entry;before=self.bytes();seen=[]
  def change_after_validation(*args,**kwargs):
   result=actual(*args,**kwargs);path=Path(result['receipt'])
   # Same bytes, different metadata: only the original BEFORE pin closes the
   # validation window. A re-grab after this mutation would falsely accept it.
   path.write_bytes(path.read_bytes());seen.append(path);return result
  with self.history():
   products=self.products()
   with patch.object(typed,'verified_entry',side_effect=change_after_validation):
    report,ready=self.f.prepare(component=self.component(),validation_products=products)
   self.assertTrue(seen);self.assertIn(self.f.key,ready)
   self.assertEqual(products.native_verified,{});self.assertFalse(products.publish())
   self.assertEqual(self.bytes(),before)
   # No successful hint was published; a new phase must do the full contract.
   following=self.products()
   with patch.object(typed,'verified_entry',wraps=actual)as verify:
    report,ready=self.f.prepare(component=self.component(),validation_products=following)
   self.assertEqual(verify.call_count,1);self.assertEqual(len(following.native_verified),1)

if __name__=='__main__':unittest.main()
