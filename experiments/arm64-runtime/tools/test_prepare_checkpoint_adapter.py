"""Actual prepare() closure/safety translation, injected author services only."""
from pathlib import Path
import hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
E=Path(__file__).resolve().parent
sys.path.insert(0,str(E))
import prepare_game_psos as p
import game_pso_queue as q
import quick_restart_preparation as quick
import startup_change_journal as journal
class BuilderStopped(RuntimeError):pass
class Observer:
 def system(self):return dict(pressure=1,locked=False,swap_mib=0)
 def close(self):pass
class Policy:
 MANIFEST={'author':True}
 def __init__(self,*args):pass
 def observe(self,*args):return None
class Anchor:
 def unchanged(self,guard):guard.check(preflight=True);return True
 def close(self):pass
class Session:
 def __init__(self,*args):self.stats={};self.direct_stop=False
 def begin_validation(self,root,cohort,guard):
  guard.check(preflight=True)
  if self.direct_stop:raise BuilderStopped('author fixed query timeout')
  return Anchor()
 def invalidate(self,*args):pass
 def close(self):pass
class Controls(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.P=Path(self.temp.name).resolve();state=self.P/'state';state.mkdir();self.gpu=state/'gpu';self.gpu.mkdir();self.artifact=self.gpu/'artifact';self.artifact.mkdir();self.run=state/'run';self.run.mkdir()
  worker=self.P/'worker';worker.write_bytes(b'AUTHOR-NOT-EXECUTED');library=self.P/'library';library.write_bytes(b'AUTHOR-NOT-LOADED');layout=state/'layout';layout.write_text('{}');manifest=state/'manifest';manifest.write_text('{}\n')
  self.session=Session();self.config=dict(project=self.P,worker=worker,library_sha256=p.sha(library.read_bytes()),manifest=manifest,layout=layout,layout_sha256=p.sha(layout.read_bytes()),source_root=self.P,cohort='a'*64,gpu_root=self.gpu,run_root=self.run,artifact_cache_dir=self.artifact,seconds=10,environment={})
  self.services=dict(require_no_games=lambda:None,resolve_identity=lambda *args:dict(library=str(library),library_sha256=p.sha(library.read_bytes())),load_layout=lambda *args:{},observer=Observer(),memory_policy=Policy,audit_stage=lambda *args:None,audit_key_profile=lambda *args:None,local_prepare=lambda **kwargs:({'BB_MTL_LOCAL_AOT_MODE':'load'},dict(status='prepared')),builder_stopped=BuilderStopped,builder_session_factory=lambda *args:self.session)
 def tearDown(self):self.temp.cleanup()
 def drive(self,checkpoint,error_type):
  def run_manifest(*args,prepare_phase,**kwargs):
   prepare_phase('prepare',lambda:None)
   if checkpoint=='verify':prepare_phase('snapshot',lambda:None)
   calls=0
   def guard():
    nonlocal calls
    calls+=1
    if calls==2:raise error_type('author protected boundary')
   try:prepare_phase(checkpoint,guard)
   except q.Stopped:return dict(status='stopped',completed=0,protection_stops=1)
   except q.Deferred:return dict(status='partial',completed=0,budget_deferred=True,protection_stops=0)
   raise AssertionError('safety exception missing')
  with patch.object(q,'run_manifest',side_effect=run_manifest):return p.prepare(self.config,services=self.services)
 def test_snapshot_memory_stop_type_preserved(self):self.assertEqual(self.drive('snapshot',q.Stopped)['status'],'stopped')
 def test_snapshot_budget_type_preserved(self):self.assertTrue(self.drive('snapshot',q.Deferred)['budget_deferred'])
 def test_verify_memory_stop_type_preserved(self):self.assertEqual(self.drive('verify',q.Stopped)['status'],'stopped')
 def test_verify_budget_type_preserved(self):self.assertTrue(self.drive('verify',q.Deferred)['budget_deferred'])
 def test_fixed_tool_query_stop_becomes_protection_not_source_fallback(self):
  self.session.direct_stop=True
  def driver(*args,prepare_phase,**kwargs):
   prepare_phase('prepare',lambda:None)
   try:prepare_phase('snapshot',lambda:None)
   except q.Stopped:return dict(status='stopped',completed=0,protection_stops=1)
   raise AssertionError('query stop missing')
  with patch.object(q,'run_manifest',side_effect=driver):r=p.prepare(self.config,services=self.services)
  self.assertEqual(r['status'],'stopped')
 def repair_environment(self,*,history=True,unchanged=True,packed=True):
  local=self.gpu/'local-metal';cohort=self.config['cohort'];build='b'*64
  roots=[local/cohort/'requests',local/cohort/'artifacts'/build]
  for root in roots:root.mkdir(parents=True)
  container=local/cohort/'library-containers-v1'/build
  if packed:container.mkdir(parents=True)
  roots.append(container if packed else local/cohort)
  env=dict(BB_MTL_LOCAL_AOT_MODE='load',BB_MTL_LOCAL_AOT_ROOT=str(local),BB_MTL_LOCAL_AOT_COHORT=cohort,
           BB_MTL_LOCAL_AOT_BUILD_ID=build,BB_MTL_LOCAL_AOT_ENVIRONMENT_ID='c'*64)
  self.config.update(phase='prepare',repair_local=env)
  def driver(*args,prepare_phase,**kwargs):
   prepare=prepare_phase('prepare',lambda:None)
   self.assertEqual(prepare.get('builder_invoked'),False if history else None)
   anchor=prepare_phase('snapshot',lambda:None)
   verified=prepare_phase('verify',lambda:None)
   self.assertEqual(anchor['environment_identity'],verified['environment_identity'])
   self.assertEqual(verified['status'],'environment-verified'if unchanged else'changed')
   return dict(status='completed'if unchanged else'partial')
  token={}if history else None
  with patch.object(journal,'query',return_value=token)as queried,patch.object(journal,'unchanged',return_value=unchanged)as checked,patch.object(quick,'registered_local',return_value=True)as tools,patch.object(q,'run_manifest',side_effect=driver),patch.dict(self.services,local_prepare=unittest.mock.Mock(wraps=self.services['local_prepare'])):
   result=p.prepare(self.config,services=self.services)
   queried.assert_called_once_with(roots)
   if history:
    self.services['local_prepare'].assert_not_called()
    checked.assert_called_once_with(token,roots)
    self.assertEqual(tools.call_count,2)
   else:
    self.services['local_prepare'].assert_called_once()
    tools.assert_not_called();checked.assert_not_called()
  self.assertEqual(result.get('repair_local_environment_reused',False),history)
  return result
 def test_repair_reuses_registered_environment_without_library_builder(self):
  self.assertEqual(self.repair_environment()['status'],'completed')
 def test_repair_rejects_environment_changed_after_native_work(self):
  self.assertEqual(self.repair_environment(unchanged=False)['status'],'partial')
 def test_repair_without_complete_history_uses_original_builder(self):
  self.assertEqual(self.repair_environment(history=False)['status'],'completed')
 def test_repair_with_loose_libraries_fences_container_creation(self):
  self.assertEqual(self.repair_environment(packed=False,unchanged=False)['status'],'partial')
if __name__=='__main__':unittest.main(verbosity=2)
