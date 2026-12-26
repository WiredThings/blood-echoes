"""Same-process static history handoff; authored inputs, no native/game work."""
from pathlib import Path
import json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_warm_preparation as fixture
import test_required_artifact_recovery as recovery
import quick_restart_preparation as quick
import launcher_game_catalog as catalog
import launcher_game_pso as launcher
import startup_change_journal as journal

class StaticContext(unittest.TestCase):
 def setUp(self):
  self.w=fixture.Warm();self.w.setUp();self.addCleanup(self.w.doCleanups);self.f=self.w.f
 def saved(self):
  self.assertTrue(self.w.publish());saved=self.w.load();self.assertIsNotNone(saved);return saved
 def test_accepted_warm_skips_full_catalogue_and_keeps_exact_json_projection(self):
  saved=self.saved();self.assertIsInstance(saved,dict)
  self.assertNotIn('_static_context_proof',json.dumps(saved))
  self.assertEqual(json.loads(json.dumps(saved)),dict(saved))
  with patch.object(quick,'read_ready',side_effect=AssertionError('repeated catalogue verification')),patch.object(catalog,'output_receipt',side_effect=AssertionError('catalogue enumeration')):
   self.assertEqual(self.w.resume(saved)['status'],'unchanged-preparation-schedule-reused')
 def test_plain_or_deserialized_schedule_keeps_original_full_fallback(self):
  saved=json.loads(json.dumps(self.saved()))
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertIsNotNone(self.w.resume(saved));self.assertEqual(full.call_count,1)
 def test_bool_or_json_cannot_supply_a_static_handoff(self):
  saved=self.saved()
  for forged in(True,False,{},json.loads(json.dumps(saved))):
   with self.subTest(proof=type(forged)),self.assertRaisesRegex(ValueError,'proof does not match'):
    quick._context(saved['context'],self.f.gpu,lambda:None,static_proof=forged)
  with self.assertRaisesRegex(ValueError,'private static context authority'):
   quick._StaticContextProof(object(),gpu=self.f.gpu,context=saved['context'],products=saved['products'])
 def test_static_proof_is_scoped_to_generation_gpu_and_identity(self):
  saved=self.saved();proof=saved._static_context_proof
  for key,value in [('identity','0'*64),('ready_sha256','0'*64),('snapshot_ready_sha256','0'*64)]:
   context={**saved['context'],key:value}
   with self.subTest(field=key),self.assertRaises(ValueError):quick._context(context,self.f.gpu,lambda:None,static_proof=proof)
  other=self.f.cache/'other';other.mkdir()
  with self.assertRaises(ValueError):quick._context({**saved['context'],'generation':str(other)},self.f.gpu,lambda:None,static_proof=proof)
  foreign=self.f.root/'other-gpu';(foreign/'automatic-game-inputs').mkdir(parents=True)
  with self.assertRaises(ValueError):quick._context(saved['context'],foreign,lambda:None,static_proof=proof)
 def test_changed_catalogue_is_rejected_by_history_without_full_scan(self):
  saved=self.saved();(self.f.generation/'catalog.json').write_bytes(b'actual changed catalogue')
  with patch.object(quick,'read_ready',side_effect=AssertionError('full catalogue fallback')):
   self.assertIsNone(self.w.resume(saved));self.assertEqual(self.f.calls,[])
 def test_missing_catalogue_and_lost_history_refuse_before_capture(self):
  saved=self.saved();catalogue=self.f.generation/'catalog.json';original=catalogue.read_bytes();catalogue.unlink()
  self.assertIsNone(self.w.resume(saved));self.assertEqual(self.f.calls,[]);catalogue.write_bytes(original)
  saved=self.saved()
  with patch.object(journal,'unchanged',return_value=False):self.assertIsNone(self.w.resume(saved))
  self.assertEqual(self.f.calls,[])
 def test_small_ready_snapshot_and_readonly_constraints_are_not_skipped(self):
  saved=self.saved();ready=self.f.generation/'READY.json';original=ready.read_bytes()
  ready.write_bytes(b'{}');self.assertIsNone(self.w.resume(saved));ready.write_bytes(original)
  snapshot=self.f.view.parent/'READY.json';original=snapshot.read_bytes()
  snapshot.write_bytes(b'{}');self.assertIsNone(self.w.resume(saved));snapshot.write_bytes(original)
  self.f.view.chmod(0o700);self.assertIsNone(self.w.resume(saved));self.f.view.chmod(0o500)
  self.assertEqual(self.f.calls,[])
 def test_ready_schema_and_identity_still_checked_independently(self):
  saved=self.saved();ready=self.f.generation/'READY.json';original=json.loads(ready.read_text())
  for change in(dict(schema=True),dict(schema=2),dict(identity='0'*64)):
   ready.write_text(json.dumps({**original,**change}));context={**saved['context'],'ready_sha256':quick.file_sha(ready)[0]}
   # Exercise metadata guard independently of the previous valid history. No
   # consumer can construct this private proof from a saved JSON document.
   products={**saved['products'],'journal':self.w.query(saved['products']['scope']['roots'])}
   proof=quick._confirmed_static_context(context,self.f.gpu,products)
   with self.subTest(change=change),self.assertRaisesRegex(ValueError,'receipt identity changed'):
    quick._context(context,self.f.gpu,lambda:None,static_proof=proof)
 def test_catalogue_mutation_during_ready_read_is_rejected_before_capture(self):
  saved=self.saved();actual=quick.checked_bytes
  def changed(path,**kw):
   result=actual(path,**kw)
   if Path(path)==self.f.generation/'READY.json':(self.f.generation/'catalog.json').write_bytes(b'mutated during ready read')
   return result
  with patch.object(quick,'checked_bytes',side_effect=changed):self.assertIsNone(self.w.resume(saved))
  self.assertEqual(self.f.calls,[])
 def test_source_and_product_changes_after_capture_still_close_interval(self):
  for source in(True,False):
   with self.subTest(source=source):
    saved=self.saved();path=self.f.game/'new-source'if source else self.w.cache/'pso.bin';old=path.read_bytes()if path.exists()else None
    def capture(**kw):
     result=self.f.capture(**kw);path.write_bytes(b'changed after capture');return result
    self.assertIsNone(self.w.resume(saved,configure_capture=capture))
    if old is None:path.unlink()
    else:path.write_bytes(old)
 def test_unrelated_static_runtime_projection_does_not_invalidate_proof(self):
  saved=self.saved();saved['context']={**saved['context'],'static_runtime_records':dict(author='unrelated in this authored component')}
  with patch.object(quick,'read_ready',side_effect=AssertionError('unrelated metadata forced full scan')):self.assertIsNotNone(self.w.resume(saved))
 def test_f3_and_hint_publication_keep_full_validation(self):
  self.saved()
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertTrue(self.f.publish());self.assertEqual(full.call_count,1)
   self.assertEqual(self.f.resume()['status'],'same-supervisor-f3-schedule-reused');self.assertEqual(full.call_count,2)

class RepairStaticContext(unittest.TestCase):
 def setUp(self):
  self.r=recovery.Recovery();self.r.setUp();self.addCleanup(self.r.doCleanups)
 def test_repair_context_and_resumed_context_need_no_full_catalogue_rehash(self):
  r=self.r;schedule=r.schedule();report=recovery.completed(schedule['context']['required_manifest']['sha256'])
  def runner(**kw):
   new=r.publish(b'repaired archive',11)
   r.events['events']+=[[1,2,0,str(r.folder/(r.key+'.json')).lstrip('/')],[1,3,0,str(new).lstrip('/')]]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner),patch.object(quick,'read_ready',side_effect=AssertionError('repeated repair catalogue check')):
   result=r.repair(schedule,None)
  self.assertEqual(result['status'],'required-artifacts-repaired')
  self.assertTrue(result['native_recovery']['original_required_queue_reused'])
 def test_generation_change_is_never_classified_as_native_output_repair(self):
  r=self.r;schedule=r.schedule();path=r.f.generation/'catalog.json';path.write_bytes(b'changed static input')
  r.events['events'].append([1,100,0,str(path).lstrip('/')])
  with patch.object(launcher,'_run_required_queue',side_effect=AssertionError('changed static input ran repair')):
   self.assertIsNone(r.repair(schedule,None))

if __name__=='__main__':unittest.main()
