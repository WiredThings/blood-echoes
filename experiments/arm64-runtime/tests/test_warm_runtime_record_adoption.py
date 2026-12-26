"""Warm-hook integration with actual source/product journals, no native/game work.

Record declarations are opaque authored values here. Actual codec, packet and
payload publication is covered by test_static_runtime_record_publication.
"""
from pathlib import Path
import copy,json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_warm_preparation as fixture
import quick_restart_preparation as quick
import launcher_static_variants as variants
from game_pso_progress_identity import layout_abi_identity

class WarmRuntimeRecords(unittest.TestCase):
 def setUp(self):
  self.w=fixture.Warm();self.w.setUp();self.addCleanup(self.w.doCleanups)
  self.f=self.w.f;self.component=self.w.normal_component()
  layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['authored'])
  self.component['native_compilation_domains']['serialization_abi']=layout_abi_identity(layout)
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(self.component))
  self.f.archive['manifest']['native_domains']=copy.deepcopy(self.component['native_compilation_domains'])
  self.f.component={**self.f.component,**copy.deepcopy(self.component), 'native_layout':layout}
  self.w.bound=self.f.bound();self.original_bound=copy.deepcopy(self.w.bound)
  self.declaration=dict(schema=1,kind='verified-static-runtime-records',contract=dict(
   schema=1,kind='static-native-variant-compilation-v1',module='2'*64,serialization_abi=layout_abi_identity(layout)),
   root=str(self.f.cache/'authored-module-root'),nonce='8'*64,cohort=self.f.cohort,
   library_sha256=self.component['library_sha256'],records=[dict(author='opaque record tested by separate codec controls')])
  self.publications=[];self.observed_components=[]
 def hint(self):return quick._warm_path(self.f.gpu,quick.warm_binding(self.f.bound()))
 def publish(self,declaration=True):
  context=copy.deepcopy(self.f.context)
  if declaration:context['static_runtime_records']=copy.deepcopy(self.declaration)
  self.f.context=context
  self.assertTrue(self.w.publish(context=context))
  return self.hint()
 def changed_signature(self):
  current=copy.deepcopy(self.component)
  for key,value in [('library_sha256','9'*64),('worker_sha256','a'*64),('module_consumer_sha256','b'*64)]:
   current[key]=value;current['native_compilation_domains'][key]=value
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(current))
  self.f.archive['manifest']['native_domains']=copy.deepcopy(current['native_compilation_domains'])
  self.f.component={**self.f.component,**current};self.component=current
  return self.f.bound()
 def hook(self,saved,*,gpu,component,cohort,check):
  self.assertEqual(gpu,self.f.gpu);self.assertEqual(cohort,self.f.cohort);check()
  self.observed_components.append(copy.deepcopy(component))
  if not isinstance(saved,dict):raise ValueError('complete static runtime publication scope')
  if saved['library_sha256']==component['library_sha256']:return saved,dict(status='unchanged',records=0)
  current={**saved,'library_sha256':component['library_sha256']}
  self.publications.append((copy.deepcopy(saved),copy.deepcopy(current)))
  return current,dict(status='compatible-records-published',records=len(saved['records']),native_compiler_invoked=False)
 def load(self):
  saved=self.w.load(bound=self.f.bound());self.assertIsNotNone(saved);return saved
 def resume(self,saved,**extra):return self.w.resume(saved,component=self.f.component,**extra)
 def test_pending_preserves_optional_scope_without_manufacturing_legacy_declaration(self):
  original=quick.pending(self.f.context);self.assertNotIn('static_runtime_records',original)
  context={**self.f.context,'static_runtime_records':self.declaration}
  current=quick.pending(context);self.assertEqual(current,{**original,'static_runtime_records':self.declaration})
  self.assertIs(current['static_runtime_records'],self.declaration)
  self.assertEqual(quick.pending({**self.f.context,'static_runtime_records':None}),original)
 def test_normal_component_without_declaration_takes_one_normal_fallback(self):
  path=self.publish(declaration=False);old=path.read_bytes();saved=self.load()
  with patch.object(variants,'resume_runtime_records',wraps=variants.resume_runtime_records)as hook:
   self.assertIsNone(self.resume(saved));self.assertEqual(hook.call_count,1)
   self.assertIsNone(hook.call_args.args[0]);self.assertEqual(path.read_bytes(),old);self.assertEqual(self.f.calls,[])
  # The ordinary path supplies an actual completed declaration and republishes
  # the hint once. The next warm attempt needs no compatibility publication.
  self.publish();saved=self.load()
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):result=self.resume(saved)
  self.assertEqual(result['status'],'unchanged-preparation-schedule-reused')
  self.assertEqual(result['static_runtime_records'],dict(status='unchanged',records=0));self.assertEqual(self.publications,[])
 def test_signature_adoption_updates_context_and_checkpoints_once(self):
  path=self.publish();before=path.read_bytes();current=self.changed_signature();saved=self.load()
  self.assertNotEqual(current,self.original_bound);self.assertEqual(quick.warm_binding(current),quick.warm_binding(self.original_bound))
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):result=self.resume(saved)
  self.assertEqual(result['static_runtime_records']['status'],'compatible-records-published')
  self.assertFalse(result['source_revalidated']);self.assertTrue(result['source_history_checkpointed'])
  self.assertEqual(len(self.publications),1);self.assertNotEqual(path.read_bytes(),before)
  declaration=saved['context']['static_runtime_records'];self.assertEqual(declaration['library_sha256'],'9'*64)
  document=json.loads(path.read_text());self.assertEqual(document['sha256'],quick.digest(document['body']))
  self.assertEqual(document['body']['context']['static_runtime_records'],declaration)
  self.assertFalse(set(document['body'])&quick.WARM_INTERNAL)
  pin=(path.stat().st_ino,path.stat().st_mtime_ns,path.read_bytes())
  again=self.load();self.assertNotIn('_warm_runtime_records_refreshed',again)
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):second=self.resume(again)
  self.assertEqual(second['static_runtime_records'],dict(status='unchanged',records=0));self.assertEqual(len(self.publications),1)
  self.assertEqual((path.stat().st_ino,path.stat().st_mtime_ns,path.read_bytes()),pin)
  for component in self.observed_components:
   self.assertEqual(component['library_sha256'],'9'*64);self.assertEqual(component['worker_sha256'],'a'*64)
   self.assertEqual(component['module_consumer_sha256'],'b'*64)
  for key in ('artifact_authority','runtime_cache_import_allowed','actual_final_read_admission','full_final_pso_ready'):
   self.assertFalse(result[key])
 def change_after_hook(self,source):
  path=self.publish();old=path.read_bytes();self.changed_signature();saved=self.load()
  def capture(**values):
   report=self.f.capture(**values)
   if source:(self.f.game/'new-source.bin').write_bytes(b'actual new source')
   else:(self.w.cache/'pso.bin').write_bytes(b'actual damaged product')
   return report
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):self.assertIsNone(self.resume(saved,configure_capture=capture))
  self.assertEqual(len(self.publications),1);self.assertEqual(path.read_bytes(),old)
  self.assertIsNone(self.w.load(bound=self.f.bound()))
 def test_source_change_after_publication_still_rejects_and_keeps_old_hint(self):self.change_after_hook(True)
 def test_product_change_after_publication_still_rejects_and_keeps_old_hint(self):self.change_after_hook(False)
 def test_hook_failure_cannot_publish_a_completed_hint_or_call_capture(self):
  path=self.publish();old=path.read_bytes();self.changed_signature()
  for error in(ValueError('scope'),OSError('partial publication'),KeyError('record'),TypeError('shape')):
   saved=self.load()
   def fail(*args,**kwargs):
    (self.f.cache/'partial-runtime-record').write_bytes(b'authored partial publication outside product roots')
    raise error
   with self.subTest(error=type(error)),patch.object(variants,'resume_runtime_records',side_effect=fail),patch.object(quick,'write_json',side_effect=AssertionError('failed hook committed a hint')):
    self.assertIsNone(self.resume(saved));self.assertEqual(path.read_bytes(),old)
   self.assertEqual(self.f.calls,[])
 def test_failed_capture_after_hook_does_not_checkpoint_new_library_scope(self):
  path=self.publish();old=path.read_bytes();self.changed_signature();saved=self.load()
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):
   self.assertIsNone(self.resume(saved,configure_capture=lambda **kw:dict(capture_environment={})))
  self.assertEqual(len(self.publications),1);self.assertEqual(path.read_bytes(),old)
  self.assertEqual(self.load()['context']['static_runtime_records']['library_sha256'],'4'*64)
 def test_failed_hint_checkpoint_does_not_claim_persisted_new_scope(self):
  path=self.publish();old=path.read_bytes();self.changed_signature();saved=self.load()
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook),patch.object(quick,'write_json',side_effect=OSError('optional hint write refused')):
   result=self.resume(saved)
  self.assertEqual(result['status'],'unchanged-preparation-schedule-reused');self.assertFalse(result['source_history_checkpointed'])
  self.assertEqual(path.read_bytes(),old);self.assertEqual(self.load()['context']['static_runtime_records']['library_sha256'],'4'*64)
  self.assertFalse(result['artifact_authority'])
 def test_ordinary_adoption_never_migrates_full_component_or_f3_process_authority(self):
  self.publish();self.assertTrue(self.f.publish(bound=self.original_bound))
  old_f3=quick._path(self.f.gpu,self.original_bound);old_bytes=old_f3.read_bytes();current=self.changed_signature()
  with patch.object(variants,'resume_runtime_records',side_effect=self.hook):self.assertIsNotNone(self.resume(self.load()))
  self.assertEqual(old_f3.read_bytes(),old_bytes);self.assertFalse(quick._path(self.f.gpu,current).exists())
  self.assertIsNone(self.f.resume(bound=current))
  # A separately completed current launch can supply its own original F3 hint.
  self.f.context=self.load()['context'];self.assertTrue(self.f.publish(bound=current))
  self.assertEqual(self.f.resume(bound=current)['status'],'same-supervisor-f3-schedule-reused')
  self.f.owner['start']='different actual supervisor';self.assertIsNone(self.f.resume(bound=current))
  self.f.owner['start']=self.original_bound['value']['supervisor']['start']
  env={**self.f.env,'BB_QUICKLOAD_PENDING':'1','BB_ARM_RESTART_NONCE':'f'*32}
  self.assertIsNone(self.f.resume(bound=current,environment=env))
