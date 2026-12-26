"""Current-code static wire publication from retained normal compiler proofs.

Author-owned codec fixtures only; no Metal objects or guest processes.
"""
from pathlib import Path
import copy,hashlib,json,shutil,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_launcher_static_variants as fixture
import launcher_static_variants as tool
from game_module_admission import compiler_identity


class RuntimePublication(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Controller();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.cohort='c'*64;component=self.component()
  root=self.f.gpu/'automatic-game-inputs'/compiler_identity(component,component['library_sha256'],self.f.layout,self.cohort)
  root.mkdir(parents=True);self.f.root=root
  self.report=self.f.prepare(component=component)
  self.saved=self.report['runtime_records'];self.source,self.entry=self.f.entry()
  self.original=self.source.read_bytes();self.packet=Path(self.entry['packet']);self.packet_before=self.packet.read_bytes()
  self.pipeline=Path(self.entry['pipeline_input']);self.pipeline_before=self.pipeline.read_bytes()
 def component(self,library='f'*64,module='2'*64):
  return dict(self.f.component(library,module),library='/never-executed',library_sha256=library,native_layout=self.f.layout)
 def resume(self,saved=None,component=None,cohort=None,check=lambda:None):
  return tool.resume_runtime_records(self.saved if saved is None else saved,gpu=self.f.gpu,
   component=component or self.component('e'*64),cohort=cohort or self.cohort,check=check)
 def current(self,library='e'*64):
  return self.f.gpu/'automatic-game-inputs/static-native-variants'/library/self.saved['records'][0]['filename']
 def test_prepare_returns_exact_original_runtime_record_and_native_input_scope(self):
  self.assertEqual(self.saved['root'],str(self.f.root));self.assertEqual(self.saved['nonce'],'a'*64)
  self.assertEqual(len(self.saved['records']),1);ref=self.saved['records'][0]
  self.assertEqual(ref['packet'],str(self.packet));self.assertEqual(ref['packet_sha256'],hashlib.sha256(self.packet_before).hexdigest())
  self.assertEqual(ref['compilation_contract']['producer_library_sha256'],'f'*64)
  self.assertEqual(ref['compilation_contract']['record_sha256'],hashlib.sha256(self.original).hexdigest())
 def test_changed_actual_library_rebinds_only_wire_digest_and_keeps_original_native_data(self):
  updated,report=self.resume();wire=self.current().read_bytes()
  self.assertEqual(wire[:192],self.original[:192]);self.assertEqual(wire[224:],self.original[224:])
  self.assertEqual(wire[192:224],bytes.fromhex('e'*64));self.assertFalse(report['native_compiler_invoked'])
  self.assertEqual(report['records'],1);self.assertEqual(updated,{**self.saved,'library_sha256':'e'*64})
  self.assertEqual(self.source.read_bytes(),self.original);self.assertEqual(self.packet.read_bytes(),self.packet_before)
  self.assertEqual(self.pipeline.read_bytes(),self.pipeline_before);self.assertEqual(self.f.calls,1)
 def copied_gpu(self,*,move_original=False):
  old=self.f.gpu;copied=old.with_name('copied-gpu');shutil.copytree(old,copied)
  current_root=copied/self.f.root.relative_to(old);self.f.index=copy.deepcopy(self.f.index)
  if move_original:old.rename(old.with_name('retained-original-gpu'))
  self.f.root=current_root;self.f.gpu=copied
  return old
 def local_prepare(self,old):
  original=tool.checked_bytes
  def local(path,**kwargs):
   self.assertFalse(Path(path).is_relative_to(old),'copied preparation reopened old absolute GPU path')
   return original(path,**kwargs)
  with patch.object(tool,'checked_bytes',side_effect=local):report=self.f.prepare(component=self.component())
  self.assertEqual(report['counts']['reused'],1);self.assertEqual(report['counts']['prepared'],0)
  self.assertEqual(self.f.calls,1);self.saved=report['runtime_records']
  return self.f.root/Path(self.entry['packet']).parent.parent.name/'input/packet.json'
 def test_entire_gpu_copy_prepares_local_runtime_reference_and_publishes_new_signature(self):
  original_entry=copy.deepcopy(self.entry);old=self.copied_gpu();packet=self.local_prepare(old)
  self.assertEqual(self.saved['records'][0]['packet'],str(packet))
  self.assertEqual(next(iter(self.f.index['static_variants'].values())),original_entry)
  _,report=self.resume();self.assertEqual(report['records'],1);wire=self.current().read_bytes()
  self.assertEqual(wire,self.original[:192]+bytes.fromhex('e'*64)+self.original[224:])
  self.assertEqual(self.source.read_bytes(),self.original);self.assertEqual(self.packet.read_bytes(),self.packet_before)
  self.assertEqual(packet.read_bytes(),self.packet_before);self.assertEqual(self.f.calls,1)
 def test_copied_legacy_absolute_packet_reference_uses_current_bytes_after_original_moves(self):
  old=self.copied_gpu(move_original=True);packet=self.local_prepare(old)
  # Existing warm contexts may retain the old absolute provenance. Its case
  # and packet digest still identify the CURRENT local input after relocation.
  self.saved['records'][0]['packet']=str(self.packet)
  original=tool.checked_bytes
  def local(path,**kwargs):
   self.assertFalse(Path(path).is_relative_to(old),'warm publication reopened relocated GPU provenance')
   return original(path,**kwargs)
  with patch.object(tool,'checked_bytes',side_effect=local):_,report=self.resume()
  self.assertEqual(report['records'],1);self.assertFalse(old.exists())
  self.assertEqual(packet.read_bytes(),self.packet_before);self.assertEqual(self.current().read_bytes()[224:],self.original[224:])
 def test_damaged_copied_packet_is_rejected_even_when_original_absolute_packet_is_healthy(self):
  old=self.copied_gpu();packet=self.local_prepare(old);packet.write_bytes(b'damaged current copied native packet')
  self.saved['records'][0]['packet']=str(self.packet)
  with self.assertRaises(ValueError):self.resume()
  self.assertFalse(self.current().exists());self.assertEqual(self.packet.read_bytes(),self.packet_before)
 def test_unchanged_library_does_not_read_or_validate_every_record_again(self):
  with patch.object(tool,'verify_record',side_effect=AssertionError('unchanged warm static record reread')),patch.object(tool,'checked_bytes',side_effect=AssertionError('unchanged warm static packet reread')):
   updated,report=self.resume(component=self.component())
  self.assertIs(updated,self.saved);self.assertEqual(report,dict(status='unchanged',records=0))
 def test_missing_malformed_or_wrong_compiler_contract_refuses_publication(self):
  for value in (None,{},dict(self.saved,contract={}),dict(self.saved,schema=True),dict(self.saved,unknown=True)):
   with self.subTest(value=value),self.assertRaises((ValueError,KeyError,TypeError)):
    tool.resume_runtime_records(value,gpu=self.f.gpu,component=self.component('e'*64),cohort=self.cohort,check=lambda:None)
  with self.assertRaises(ValueError):self.resume(component=self.component('e'*64,module='9'*64))
  changed=self.component('e'*64);changed['native_compilation_domains']['serialization_abi']='0'*64
  with self.assertRaises(ValueError):self.resume(component=changed)
  self.assertFalse(self.current().exists())
 def test_different_cohort_root_or_native_packet_location_cannot_republish(self):
  for saved,cohort in ((self.saved,'d'*64),(dict(self.saved,root=str(self.f.root.parent/'other')),self.cohort)):
   with self.subTest(saved=saved,cohort=cohort),self.assertRaises(ValueError):self.resume(saved=saved,cohort=cohort)
  wrong=copy.deepcopy(self.saved);wrong['records'][0]['packet']=str(self.f.root.parent/'outside/input/packet.json')
  with self.assertRaises(ValueError):self.resume(saved=wrong)
  self.assertFalse(self.current().exists())
 def test_actual_packet_damage_or_forged_specialization_hash_is_not_compatibility(self):
  self.packet.write_bytes(b'bad original native packet')
  with self.assertRaises(ValueError):self.resume()
  packet=json.loads(self.packet_before);packet['spec']['sha256']='0'*64;self.packet.write_text(json.dumps(packet))
  altered=copy.deepcopy(self.saved);altered['records'][0]['packet_sha256']=hashlib.sha256(self.packet.read_bytes()).hexdigest()
  with self.assertRaisesRegex(ValueError,'specialization publication'):self.resume(saved=altered)
  self.assertFalse(self.current().exists())
 def test_original_native_nonce_and_target_association_are_not_weakened(self):
  for field,value in [('nonce','0'*64),('cohort','0'*64)]:
   packet=json.loads(self.packet_before);packet['automatic_preparation'][field]=value;self.packet.write_text(json.dumps(packet))
   altered=copy.deepcopy(self.saved);altered['records'][0]['packet_sha256']=hashlib.sha256(self.packet.read_bytes()).hexdigest()
   with self.subTest(field=field),self.assertRaises(ValueError):self.resume(saved=altered)
  self.packet.write_bytes(self.packet_before)
  for field,value in [('program_hash','0'*16),('code_sha256','0'*64)]:
   altered=copy.deepcopy(self.saved);altered['records'][0]['wanted'][field]=value
   with self.subTest(field=field),self.assertRaises(ValueError):self.resume(saved=altered)
  self.assertFalse(self.current().exists())
 def test_corrupt_source_record_or_changed_producer_witness_never_publishes_current_header(self):
  self.source.write_bytes(b'bad retained native source')
  immutable=tool.producer_record_path(self.source.parents[2],self.saved['records'][0]['compilation_contract'])
  immutable.write_bytes(b'bad immutable native source')
  with self.assertRaises(ValueError):self.resume()
  self.source.write_bytes(self.original);altered=copy.deepcopy(self.saved)
  altered['records'][0]['compilation_contract']['producer_library_sha256']='9'*64
  with self.assertRaises((OSError,ValueError)):self.resume(saved=altered)
  self.assertFalse(self.current().exists())
 def test_interrupted_context_update_reuses_exact_current_orphan_without_replacing_it(self):
  self.resume();path=self.current();before=(path.stat().st_ino,path.read_bytes())
  # The old context survived an interruption after publication. The retained
  # normal source independently verifies the orphan before it is reused.
  updated,report=self.resume(saved=copy.deepcopy(self.saved))
  self.assertEqual(report['existing_reused'],1);self.assertEqual(before,(path.stat().st_ino,path.read_bytes()))
  self.assertEqual(updated['library_sha256'],'e'*64);self.assertEqual(self.f.calls,1)
 def test_bad_current_orphan_is_retained_and_locally_repaired_from_original_payload(self):
  self.resume();path=self.current();good=path.read_bytes();path.write_bytes(b'corrupt current orphan')
  _,report=self.resume()
  self.assertEqual(report['retained_mismatches'],1);self.assertEqual(path.read_bytes(),good)
  self.assertEqual(next(path.parent.glob('*.retired-*')).read_bytes(),b'corrupt current orphan')
  self.assertEqual(self.source.read_bytes(),self.original);self.assertEqual(self.f.calls,1)
 def test_stop_before_publication_propagates_and_preserves_native_source(self):
  def stop():raise RuntimeError('original isolated QA stop')
  with self.assertRaisesRegex(RuntimeError,'original isolated QA stop'):self.resume(check=stop)
  self.assertFalse(self.current().exists());self.assertEqual(self.source.read_bytes(),self.original)
 def test_legacy_component_retains_old_native_path_without_compatibility_publication(self):
  component=self.component();component.pop('native_compilation_domains')
  saved,report=self.resume(component=component)
  self.assertIs(saved,self.saved);self.assertEqual(report,dict(status='legacy',records=0));self.assertFalse(self.current().exists())

if __name__=='__main__':unittest.main()
