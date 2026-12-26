"""Existing aggregate recipe counts retain the exact original local-repair queue."""
from pathlib import Path
import copy,hashlib,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import launcher_game_pso as launcher
import quick_restart_preparation as quick
import test_launcher_game_pso_automatic as automatic
import test_required_artifact_recovery as recovery

class RequiredManifest(unittest.TestCase):
 def setUp(self):
  self.f=automatic.Entry();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.f.component.update(automatic_capture_schema=1,worker=self.f.stage/'worker',worker_sha256='a'*64,layout=self.f.stage/'layout',layout_sha256='b'*64)
  self.context=self.f.completed_static_context()
  self.report=dict(status='unchanged-schedule-reused',completed=1,persistent_schedule_reused=True,
   previous_actual_native_verification=True,runtime_full_key_and_artifact_checks_retained=True,
   full_manifest_preparation_verified=False,native_verification_invoked_this_call=False)
 def run_prepare(self,report=None,changed_manifest=False):
  def candidates(**kw):
   result=self.f.candidates(**kw);kw['output'].write_bytes(b'authored required recipe\n')
   result.update(eligible=1,manifest_sha256=hashlib.sha256(kw['output'].read_bytes()).hexdigest());return result
  def runner(config):
   self.manifest=Path(config['manifest'])
   if changed_manifest:self.manifest.write_bytes(b'changed after verified candidate summary\n')
   return copy.deepcopy(self.report if report is None else report)
  return self.f.prepare(prepared_inputs=self.context,restart_binding=dict(authored=True),capture_configure=self.f.configured_capture,candidate_builder=candidates,runner=runner)
 def test_original_unchanged_completed_count_preserves_exact_manifest_reference(self):
  result=self.run_prepare();ref=result['_restart_context']['required_manifest']
  self.assertEqual(ref,dict(schema=1,path=str(self.manifest),sha256=hashlib.sha256(self.manifest.read_bytes()).hexdigest(),required=1))
  self.assertNotIn('unique_units',result['preparation']);self.assertNotIn('completion_coverage',result['preparation'])
  self.assertFalse(result['preparation']['full_manifest_preparation_verified'])
 def test_bad_bool_zero_or_missing_count_cannot_publish_a_repair_reference(self):
  for value in(True,False,0,-1,'1',None):
   report={**self.report,'completed':value}
   with self.subTest(count=value):self.assertNotIn('required_manifest',self.run_prepare(report)['_restart_context'])
  report={k:v for k,v in self.report.items()if k!='completed'}
  self.assertNotIn('required_manifest',self.run_prepare(report)['_restart_context'])
 def test_unverified_schedule_flags_cannot_borrow_completed_count(self):
  for key in ('persistent_schedule_reused','previous_actual_native_verification','runtime_full_key_and_artifact_checks_retained'):
   with self.subTest(flag=key):self.assertNotIn('_restart_context',self.run_prepare({**self.report,key:False}))
 def test_explicit_unique_units_remains_authoritative_and_manifest_digest_still_closes(self):
  self.assertEqual(self.run_prepare({**self.report,'unique_units':3})['_restart_context']['required_manifest']['required'],3)
  self.assertNotIn('required_manifest',self.run_prepare({**self.report,'unique_units':True})['_restart_context'])
  self.assertNotIn('required_manifest',self.run_prepare(changed_manifest=True)['_restart_context'])
 def test_missing_registered_output_still_repairs_original_queue_without_catalogue(self):
  r=recovery.Recovery();r.setUp();self.addCleanup(r.doCleanups)
  schedule=r.schedule();r.archive.unlink();report=recovery.completed(schedule['context']['required_manifest']['sha256'])
  def runner(**kw):
   self.assertEqual(kw['manifest'],r.manifest)
   new=r.publish(b'repaired missing archive',11)
   r.events['events']+=[[1,2,0,str(r.folder/(r.key+'.json')).lstrip('/')],[1,3,0,str(new).lstrip('/')]]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner)as original,patch.object(quick,'_inventory',side_effect=AssertionError('full catalogue/input inventory')):
   result=r.repair(schedule,None)
  original.assert_called_once();self.assertEqual(result['status'],'required-artifacts-repaired')
  self.assertTrue(result['native_recovery']['original_required_queue_reused'])
  self.assertFalse(result['native_recovery']['source_catalogue_modules_rescanned'])

if __name__=='__main__':unittest.main()
