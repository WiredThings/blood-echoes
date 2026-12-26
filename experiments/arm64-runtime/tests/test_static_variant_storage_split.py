"""Storage-only compatibility, retaining real module/input/wire admission."""
from pathlib import Path
import hashlib,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import prepare_local_aot_stage as writer
import launcher_static_variants as variants
import static_variant_store as store
import test_static_runtime_record_publication as fixtures
import test_source_code_closure as authored

TOOLS=Path(__file__).resolve().parents[1]/'tools'
NAMES=('launcher_game_catalog.py','launcher_source_view.py','static_variant_store.py')


class StorageContract(unittest.TestCase):
 def setUp(self):self.files={n:(TOOLS/n).read_bytes()for n in NAMES}
 def test_real_store_declares_schema2_without_reclassifying_compiler_module(self):
  value=writer.gpu_preparation_code_contracts(self.files)
  self.assertEqual(value['schema'],2);self.assertEqual(set(value['tools']),set(NAMES))
  row=value['tools']['static_variant_store.py']
  self.assertEqual(row,dict(kind='verified-native-static-record-storage-v1',source_sha256=hashlib.sha256(self.files['static_variant_store.py']).hexdigest()))
  self.assertNotIn('launcher_static_variants.py',value['tools'])
  self.assertEqual(len(writer.TOOLS),71);self.assertIn('static_variant_store.py',writer.TOOLS)
 def test_storage_implementation_change_preserves_kind_not_actual_byte_identity(self):
  before=writer.gpu_preparation_code_contracts(self.files)
  changed=self.files['static_variant_store.py'].replace(b'range(4)',b'range(5)',1)
  self.assertNotEqual(changed,self.files['static_variant_store.py'])
  after=writer.gpu_preparation_code_contracts({**self.files,'static_variant_store.py':changed})
  self.assertEqual(before['tools']['static_variant_store.py']['kind'],after['tools']['static_variant_store.py']['kind'])
  self.assertNotEqual(before['tools']['static_variant_store.py']['source_sha256'],after['tools']['static_variant_store.py']['source_sha256'])
  for n in NAMES[:2]:self.assertEqual(before['tools'][n],after['tools'][n])
 def test_unknown_readers_or_missing_required_validation_do_not_get_storage_protocol(self):
  raw=self.files['static_variant_store.py']
  unknown=[b'# dummy\n',raw+b'\ndef new_reader(): return 1\n',raw+b'\nWIRE=224\n',raw+b'\nimport struct\n',
           raw.replace(b'verify_data(data)',b'unknown_reader(data)',1),
           raw.replace(b'    verify_data(data)\n',b'',1),
           raw.replace(b'    verify_data(data)\n',b'    verify_data(data)\n    data=b"changed native bytes"\n',1),
           raw.replace(b'write(temporary.parent,temporary.name,data)',b'write(temporary.parent,temporary.name,data[:4])',1),
           raw.replace(b'*,verify_data,verify_record,write,need',b'*,verify_data=None,verify_record=None,write=None,need=None',1)]
  for changed in unknown:
   with self.subTest(sha=hashlib.sha256(changed).hexdigest()):
    self.assertIsNone(writer.static_variant_storage_contract(changed))
    manifest=writer.gpu_preparation_code_contracts({**self.files,'static_variant_store.py':changed})
    self.assertEqual(manifest['schema'],1);self.assertNotIn('static_variant_store.py',manifest['tools'])
 def test_decoder_source_contract_record_and_ABI_remain_raw_compiler_dependencies(self):
  raw=(TOOLS/'launcher_static_variants.py').read_bytes()
  changes=[raw.replace(b"b'BBSVAR01'",b"b'BBSVAR02'",1),
           raw.replace(b"'same witnessed native variant compiler and serialization ABI required'",b"'changed admission semantics'",1),
           raw.replace(b'MAX_RECORD=224+1536*1024',b'MAX_RECORD=224+1537*1024',1)]
  for changed in changes:
   self.assertNotEqual(hashlib.sha256(raw).hexdigest(),hashlib.sha256(changed).hexdigest())
   # There is deliberately no semantic alias for this actual input/reader module.
   value=writer.gpu_preparation_code_contracts({**self.files,'launcher_static_variants.py':changed})
   self.assertNotIn('launcher_static_variants.py',value['tools'])
 def test_code_closure_publishes_store_byte_binding_with_existing_original_scope(self):
  f=authored.SourceClosure();f.setUp();self.addCleanup(f.doCleanups)
  for n,raw in self.files.items():f.put(f.tools/n,raw)
  # Also carry the real importer: source closure checks its new transitive role.
  f.put(f.tools/'launcher_static_variants.py',(TOOLS/'launcher_static_variants.py').read_bytes())
  result=f.build();value=result['manifest']['gpu_preparation_code_contracts']
  self.assertEqual(value['schema'],2)
  self.assertEqual(value['tools']['static_variant_store.py']['source_sha256'],result['manifest']['runtime_tools']['static_variant_store.py'])
  self.assertEqual((f.output/'native-runtime-tools/static_variant_store.py').read_bytes(),self.files['static_variant_store.py'])
  self.assertFalse(result['native_components_included']);self.assertFalse(result['parity']['previous_stage_read'])


class CallbackBoundary(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.RuntimePublication();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.ref=self.f.saved['records'][0];self.contract=self.ref['compilation_contract']
  self.base=self.f.f.gpu/'automatic-game-inputs/static-native-variants'
 def retain(self,data=None):
  return variants.retain_producer_record(self.base,self.f.original if data is None else data,
      self.contract,self.ref['wanted'],self.ref['profile'])
 def test_wire_and_exact_data_SHA_are_checked_before_storage_mutation(self):
  with patch.object(store,'retain_producer_record',wraps=store.retain_producer_record)as save:
   with self.assertRaisesRegex(ValueError,'exact native record SHA'):self.retain(b'damaged')
  # This call entered storage, but its required first callback rejected before mutation.
  self.assertEqual(save.call_count,1)
  with patch.object(variants,'_verify_record_bytes',side_effect=ValueError('original wire refused')),patch.object(store.os,'link',side_effect=AssertionError('must not publish invalid data')):
   with self.assertRaisesRegex(ValueError,'original wire refused'):self.retain()
 def test_existing_record_reader_callback_uses_current_original_module_binding(self):
  original=variants.verify_record;calls=[]
  def verify(path,*args,**kw):calls.append(Path(path));return original(path,*args,**kw)
  with patch.object(variants,'verify_record',side_effect=verify):self.retain()
  self.assertEqual(calls,[variants.producer_record_path(self.base,self.contract)])
 def test_new_publication_writer_uses_dynamic_original_module_writer(self):
  target=variants.producer_record_path(self.base,self.contract);target.unlink()
  original=variants.new_bytes
  with patch.object(variants,'new_bytes',wraps=original)as write:self.retain()
  self.assertEqual(write.call_count,1);self.assertEqual(target.read_bytes(),self.f.original)
 def test_correct_outer_SHA_cannot_hide_invalid_native_wire_from_original_reader(self):
  data=bytearray(self.f.original);data[8:12]=(2).to_bytes(4,'little');data=bytes(data)
  source={**self.contract,'record_sha256':hashlib.sha256(data).hexdigest()}
  target=variants.producer_record_path(self.base,source)
  with patch.object(variants,'new_bytes',side_effect=AssertionError('must not write invalid wire')):
   with self.assertRaisesRegex(ValueError,'current exact native record identity'):
    variants.retain_producer_record(self.base,data,source,self.ref['wanted'],self.ref['profile'])
  self.assertFalse(target.exists());self.assertNotIn('struct',store.__dict__)


if __name__=='__main__':unittest.main()
