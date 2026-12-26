"""Storage transport changes do not invalidate admitted shader preparation."""
from pathlib import Path
import copy,sys,unittest
sys.path[:0]=[str(Path(__file__).parent),str(Path(__file__).parents[1]/'tools')]
import test_source_code_compilation_contracts as fixture
import quick_restart_preparation as quick


def manifest():
 value=fixture.manifest();value['runtime_tools'].update({'launcher_static_variants.py':'a'*64,'static_variant_store.py':'b'*64})
 value['gpu_preparation_code_contracts']['schema']=2
 value['gpu_preparation_code_contracts']['tools']['static_variant_store.py']=dict(kind='verified-native-static-record-storage-v1',source_sha256='b'*64)
 return value


class StoragePreparationContract(unittest.TestCase):
 def test_only_current_storage_bytes_change_keeps_preparation_identity(self):
  before=manifest();after=copy.deepcopy(before)
  after['runtime_tools']['static_variant_store.py']='c'*64
  after['gpu_preparation_code_contracts']['tools']['static_variant_store.py']['source_sha256']='c'*64
  old=quick.gpu_preparation_contract(before);self.assertIsNotNone(old)
  self.assertEqual(old,quick.gpu_preparation_contract(after));self.assertNotEqual(before,after)
 def test_static_compiler_readers_unknown_tools_and_required_capabilities_stay_bound(self):
  before=manifest();old=quick.gpu_preparation_contract(before);self.assertIsNotNone(old)
  for name in ('launcher_static_variants.py','game_shader_catalog.py','gnm_shader_metadata.py','unknown-future-reader.py'):
   after=copy.deepcopy(before);after['runtime_tools'][name]='c'*64
   with self.subTest(name=name):self.assertNotEqual(old,quick.gpu_preparation_contract(after))
  after=copy.deepcopy(before);after['new_required_store_abi']=2
  self.assertNotEqual(old,quick.gpu_preparation_contract(after))
 def test_current_storage_declaration_must_match_actual_admitted_hash_and_kind(self):
  before=manifest();variants=[]
  after=copy.deepcopy(before);after['runtime_tools']['static_variant_store.py']='c'*64;variants.append(after)
  after=copy.deepcopy(before);after['gpu_preparation_code_contracts']['tools']['static_variant_store.py']['kind']='other-reader-v2';variants.append(after)
  after=copy.deepcopy(before);after['gpu_preparation_code_contracts']['tools']['static_variant_store.py']['compiler_identity']='c'*64;variants.append(after)
  after=copy.deepcopy(before);after['gpu_preparation_code_contracts']['schema']=True;variants.append(after)
  after=copy.deepcopy(before);after['gpu_preparation_code_contracts']['tools'].pop('static_variant_store.py');variants.append(after)
  for after in variants:
   with self.subTest(after=after):self.assertIsNone(quick.gpu_preparation_contract(after))
 def test_legacy_without_storage_declaration_keeps_unknown_storage_byte_bound(self):
  before=manifest();before['gpu_preparation_code_contracts']['schema']=1
  before['gpu_preparation_code_contracts']['tools'].pop('static_variant_store.py')
  old=quick.gpu_preparation_contract(before);self.assertIsNotNone(old)
  after=copy.deepcopy(before);after['runtime_tools']['static_variant_store.py']='c'*64
  self.assertNotEqual(old,quick.gpu_preparation_contract(after))
 def test_projection_keeps_all_actual_admission_bytes_unchanged(self):
  before=manifest();original=copy.deepcopy(before);out=quick._gpu_compilation_manifest(before)
  self.assertIsNotNone(out);self.assertEqual(before,original)
  self.assertEqual(out['runtime_tools']['launcher_static_variants.py'],before['runtime_tools']['launcher_static_variants.py'])
  self.assertNotEqual(out['runtime_tools']['static_variant_store.py'],before['runtime_tools']['static_variant_store.py'])

if __name__=='__main__':unittest.main()
