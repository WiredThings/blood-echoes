from pathlib import Path
import json,tempfile,unittest
from types import SimpleNamespace
from unittest.mock import patch
import launcher_local_aot as idle
from launcher_game_catalog import digest,write_json

class Idle(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory()
  self.addCleanup(tmp.cleanup)
  self.root=Path(tmp.name).resolve()
  self.stage=self.root/'engine'
  self.profile=SimpleNamespace(data_root=self.root,work_root=self.root,
   environment=dict,bundle=SimpleNamespace(stage=self.stage))
  self.file=self.root/'idle-fex.json'
  self.key='a'*64
  self.generation=self.root/'fex-preparation/products-v2'/self.key
 def remember(self):
  idle._remember_fex(self.profile,dict(BB_THD_TOKEN='PRIVATE',BB_THD_ONLINE_ID='PRIVATE',BB_ONLINE='1',
   BB_ARM_EXTRA_HEAPS='1',BB_ARM_HW_TSO='PRIVATE'),dict(generation=str(self.generation)))
  self.assertNotIn('PRIVATE',self.file.read_text())
 def run_fex(self):
  return idle._idle_fex(self.profile,'cpu',[],{},lambda:None)
 def test_environment_and_missing_selection(self):
  env=idle._idle_environment(self.stage,dict(BB_DATA_DIR=str(self.root),BB_THD_TOKEN='PRIVATE',
   BB_AUTH_FILE='PRIVATE',BB_MTL_LOCAL_AOT_BUILD_ID='PRIVATE',BB_MTL_SHADER_CAPTURE='1',BB_MTL_RELAXED_MATH='1'))
  self.assertNotIn('PRIVATE',env.values())
  self.assertNotIn('BB_MTL_SHADER_CAPTURE',env)
  self.assertEqual(env['BB_MTL_RELAXED_MATH'],'1')
  self.assertEqual(self.run_fex()['status'],'no-selection')
 def test_corrupt_or_injected_selection(self):
  self.remember()
  job=json.loads(self.file.read_text())['body']
  job['flags']['BB_THD_TOKEN']='1'
  write_json(self.file,dict(body=job,sha256=digest(job)))
  with self.assertRaises(ValueError):self.run_fex()
 def test_idle_extension_continues_only_pending_batches(self):
  self.remember()
  responses=[(None,None,dict(processes=dict(compiler=1),capture_inventory=dict(pending_entries=n)))for n in (3,0)]
  with patch('fex_launch.prepare',side_effect=responses)as run:
   self.assertEqual(self.run_fex(),dict(status='ready',batches=2))
   self.assertEqual(run.call_count,2)
   self.assertEqual(run.call_args.kwargs['idle_key'],self.key)
   self.assertNotIn('BB_THD_TOKEN',run.call_args.args[2])
 def test_idle_capacity_stops_immediately(self):
  self.remember()
  with patch('fex_launch.prepare',return_value=(None,None,dict(processes=dict(compiler=1),capture_inventory=dict(capacity={})))) as run:
   self.assertEqual(self.run_fex()['status'],'capacity')
   self.assertEqual(run.call_count,1)

 def test_budget_stable_warning_lock_escalation_and_swap(self):
  budget=idle._IdleBudget()
  def pause(now,pressure,swap=100,locked=False):
   return budget.pause(dict(pressure=pressure,swap_mib=swap,locked=locked),now)
  self.assertFalse(pause(0,2))
  self.assertTrue(pause(1,2,228))
  self.assertFalse(pause(7,1,400))
  self.assertTrue(pause(8,2,400))
  self.assertTrue(pause(9,4))
  self.assertTrue(pause(10,1,locked=True))
  self.assertTrue(pause(11,1,356))
 def test_idle_legacy_discovery_yields_without_claiming_ready(self):
  self.remember()
  with patch('fex_launch.prepare',return_value=(None,None,dict(processes=dict(compiler=0),capture_inventory=dict(pending_legacy=['x'])))):
   self.assertEqual(self.run_fex()['status'],'partial')

 def test_failed_or_corrupt_worker_state_restores_regular_repair(self):
  from quick_restart_preparation import allow_idle_handoff as allow
  path=self.root/'idle-maintenance.json'
  self.assertTrue(allow(self.profile,'gpu'))
  write_json(path,dict(schema=1,gpu=[dict(status='unavailable')],fex=dict(status='ready')))
  self.assertFalse(allow(self.profile,'gpu'))
  self.assertTrue(allow(self.profile,'fex'))
  write_json(path,dict(schema=1,gpu=[dict(status='partial')],fex=dict(status='deferred')))
  self.assertTrue(allow(self.profile,'gpu'))
  self.assertFalse(allow(self.profile,'fex'))
  path.write_text('{')
  for role in ('gpu','fex'):self.assertFalse(allow(self.profile,role))
