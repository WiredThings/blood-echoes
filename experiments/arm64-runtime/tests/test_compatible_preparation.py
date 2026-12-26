"""Current original-source proof permits another recipe's completed schedule.

Authored files and deterministic journal only; real package/Mod and gameplay
acceptance are separate. No compiler, GPU process or guest is launched here.
"""
from pathlib import Path
import copy,json,os,sys,unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import quick_restart_preparation as q
from test_warm_preparation import Warm

class Compatible(unittest.TestCase):
 def setUp(self):
  self.h=Warm();self.h.setUp();self.addCleanup(self.h.doCleanups)
  self.h.install_manifest(self.h.tool_manifest());self.h.bound=self.h.f.bound();self.old=q.warm_binding(self.h.bound)
  self.assertTrue(self.h.publish());self.current=self.h.f.bound(environment={**self.h.f.env,'BB_MODS_ENABLED':'0'})
  self.key=q.compatible_binding(q.warm_binding(self.current),self.h.f.context['game_root'],self.h.f.context['snapshot_ready_sha256'])
  self.index=q._compatible_path(self.h.f.gpu,self.key)
 def proof(self,bound=None):
  bound=bound or self.current
  return dict(source=q.warm_anchor(bound),snapshot=dict(roots=[str(self.h.f.view)],journal=self.h.query([self.h.f.view])),game_root=str(self.h.f.view),snapshot_ready_sha256=self.h.f.context['snapshot_ready_sha256'])
 def load(self,**overrides):
  options=dict(bound=self.current,source_prepare=lambda:self.proof());options.update(overrides)
  return self.h.load(**options)
 def test_new_recipe_adopts_only_after_current_source_and_skips_full_inventory(self):
  source=Mock(side_effect=self.proof);diagnostic={}
  with patch.object(q,'_inventory',side_effect=AssertionError('full product inventory')):
   saved=self.load(source_prepare=source,diagnostic=diagnostic);self.assertIsNotNone(saved);result=self.h.resume(saved)
  self.assertEqual(source.call_count,1);self.assertTrue(diagnostic['compatible_selection_adopted']);self.assertEqual(result['status'],'unchanged-preparation-schedule-reused')
  self.assertFalse(result['artifact_authority']);self.assertTrue(result['runtime_full_key_checks_retained'])
  self.assertEqual(saved['context'],self.h.f.context)
  current=q._warm_path(self.h.f.gpu,q.warm_binding(self.current));self.assertTrue(current.exists());self.assertTrue(q._warm_path(self.h.f.gpu,self.old).exists())
  self.assertFalse(q.WARM_INTERNAL&set(json.loads(current.read_text())['body']))
  self.assertIsNotNone(self.load(source_prepare=lambda:(_ for _ in()).throw(AssertionError('duplicate source preparation'))))
 def test_normal_exact_warm_never_prepares_sources_and_index_write_is_stable(self):
  before=self.index.read_bytes();stamp=self.index.stat().st_mtime_ns
  for _ in range(2):
   saved=self.load(bound=self.h.bound,source_prepare=lambda:(_ for _ in()).throw(AssertionError('normal warm source work')));self.assertIsNotNone(saved);self.assertIsNotNone(self.h.resume(saved))
  self.assertEqual(before,self.index.read_bytes());self.assertEqual(stamp,self.index.stat().st_mtime_ns)
 def test_healthy_old_record_seeds_index_without_replaying_preparation(self):
  self.index.unlink()
  with patch.object(q,'_inventory',side_effect=AssertionError('index initialization full audit')):
   saved=self.h.load();self.assertIsNotNone(saved);self.assertIsNotNone(self.h.resume(saved))
  self.assertTrue(self.index.exists());self.assertIsNotNone(self.load())
 def test_index_is_not_authority_without_original_current_source_callback(self):
  self.assertIsNone(self.load(source_prepare=None));self.assertIsNone(self.load(source_prepare=lambda:None))
 def test_snapshot_or_ready_or_current_binding_mismatch_rejects(self):
  for key,value in [('snapshot_ready_sha256','f'*64),('game_root',str(self.h.f.game))]:
   proof=self.proof();proof[key]=value;self.assertIsNone(self.load(source_prepare=lambda:proof),key)
  proof=self.proof();proof['source']['binding']=self.old;self.assertIsNone(self.load(source_prepare=lambda:proof))
 def test_changed_sources_after_original_proof_cannot_be_adopted(self):
  proof=self.proof();(self.h.f.game/'new-shader.bin').write_bytes(b'new actual input')
  self.assertIsNone(self.load(source_prepare=lambda:proof))
 def test_changed_snapshot_after_original_proof_cannot_be_adopted(self):
  proof=self.proof();self.h.f.view.chmod(0o700);(self.h.f.view/'changed').write_bytes(b'bad');self.h.f.view.chmod(0o500)
  self.assertIsNone(self.load(source_prepare=lambda:proof))
 def test_real_final_inputs_arguments_component_or_cohort_changes_keep_dependency(self):
  for group,key,value in [('final_inputs','settings',dict(sha256='0'*64,bytes=12)),('component_files','GAME-PSO-COMPONENT.json','0'*64)]:
   changed=copy.deepcopy(self.current);changed['value'][group][key]=value;changed['identity']=q.digest(changed['value'])
   self.assertIsNone(self.load(bound=changed,source_prepare=lambda:self.proof(changed)))
  changed=copy.deepcopy(self.current);changed['value']['arguments'].append('--different-descriptor-setting');changed['identity']=q.digest(changed['value'])
  self.assertIsNone(self.load(bound=changed,source_prepare=lambda:self.proof(changed)))
  changed=self.h.f.bound(cohort='b'*64,environment={**self.h.f.env,'BB_MODS_ENABLED':'0'})
  self.assertIsNone(self.load(bound=changed,source_prepare=lambda:self.proof(changed)))
 def test_corrupt_or_missing_index_and_referenced_record_fall_back(self):
  original=self.index.read_bytes();self.index.write_text('{broken');self.assertIsNone(self.load());self.index.write_bytes(original)
  self.index.unlink();self.assertIsNone(self.load());self.index.write_bytes(original)
  warm=q._warm_path(self.h.f.gpu,self.old);raw=warm.read_bytes();warm.write_text('{broken');self.assertIsNone(self.load());warm.write_bytes(raw)
  warm.unlink();self.assertIsNone(self.load())
 def test_private_link_and_mode_constraints_are_preserved(self):
  self.index.chmod(0o644);self.assertIsNone(self.load());self.index.chmod(0o600)
  raw=self.index.read_bytes();self.index.unlink();other=self.h.f.root/'untrusted-hint';other.write_bytes(raw);other.chmod(0o600);self.index.symlink_to(other)
  self.assertIsNone(self.load());self.index.unlink();os.link(other,self.index);self.assertIsNone(self.load())
 def test_index_cannot_redirect_to_different_snapshot_or_unbounded_path(self):
  original=json.loads(self.index.read_text())['body']
  for field,value in [('warm','../foreign'),('warm_sha256','0'*64),('schema',True),('kind','unknown')]:
   body={**original,field:value};q.write_json(self.index,dict(body=body,sha256=q.digest(body)));self.assertIsNone(self.load(),field)
 def test_structurally_corrupt_but_checksummed_documents_fall_back(self):
  for body in ([],1,'invalid'):
   q.write_json(self.index,dict(body=body,sha256=q.digest(body)));self.assertIsNone(self.load())
 def test_pure_dispatch_revision_preserves_GPU_contract_but_unknown_reader_does_not(self):
  # Historical and new dispatcher bytes are package admission inputs; they do
  # not change the native shader decoder, module code or serialized ABI.
  current,previous=next(iter(q.REVIEWED_ENTRY_SCHEDULE_ALIASES.items()))
  manifest=self.h.tool_manifest();manifest['runtime_tools']['launcher_local_aot.py']=previous;old=q.gpu_preparation_contract(manifest)
  manifest['runtime_tools']['launcher_local_aot.py']=current;self.assertEqual(q.gpu_preparation_contract(manifest),old)
  manifest['runtime_tools']['launcher_local_aot.py']='f'*64;self.assertEqual(q.gpu_preparation_contract(manifest),old)
  manifest['runtime_tools']['unknown_shader_reader.py']='f'*64;self.assertNotEqual(q.gpu_preparation_contract(manifest),old)
 def test_original_product_and_actual_tool_environment_checks_remain(self):
  self.assertIsNone(self.load(tool_check=lambda *args:False))
  (self.h.cache/'pso.bin').write_bytes(b'damaged actual product');self.assertIsNone(self.load())
 def test_QA_protection_propagates_and_F3_never_uses_compatible_lookup(self):
  def stop(*args,**kwargs):raise RuntimeError('original protection stop')
  with self.assertRaisesRegex(RuntimeError,'protection'):self.load(source_prepare=stop)
  with self.assertRaisesRegex(RuntimeError,'protection'):self.load(check=stop)
  self.assertIsNone(self.load(environment={**self.h.f.env,'BB_QUICKLOAD_PENDING':'1'},source_prepare=stop))
 def integration(self,*,index_present):
  import launcher_local_aot as local
  if not index_present:self.index.unlink()
  calls=[];batches=[]
  def source(**kwargs):
   calls.append(kwargs);return dict(game_root=self.h.f.view,_snapshot_history=dict(roots=[str(self.h.f.view)],journal=self.h.query([self.h.f.view])))
  def libraries(**kwargs):batches.append('libraries');return self.h.local,dict(status='prepared',builder_invoked=False)
  def helpers(**kwargs):batches.append('helpers');return {},dict(status='completed')
  def game(**kwargs):
   if index_present:
    self.assertTrue(kwargs['resume_only']);return self.h.resume(kwargs['warm_schedule'])
   self.assertFalse(kwargs.get('resume_only',False));chosen=kwargs['source_view_prepare'](check=lambda:None);self.assertEqual(chosen['game_root'],self.h.f.view);return dict(status='completed')
  actual=q.prepared_warm
  with patch.object(q,'binding',return_value=self.current),patch.object(q,'prepared_warm',side_effect=lambda **kwargs:actual(tool_check=lambda *_:True,**kwargs)),patch.object(q,'publish',return_value=True):
   _,report=local._prepared(str(self.h.f.cpu),self.h.f.args,{**self.h.f.env,'BB_MODS_ENABLED':'0','BB_GPU_PROCESS':str(self.h.f.stage/'gpu')},self.h.f.root,{}, {},'auto',
    lambda **kwargs:({},dict(token=self.h.f.cohort,**self.h.f.archive)),libraries,lambda:dict(locked=False,pressure=1,swap_mib=0),self.h.f.stage,self.h.f.stage,game,helpers,source_view_prepare=source)
  self.assertEqual(len(calls),1)
  if index_present:self.assertEqual(batches,[]);self.assertTrue(report['local']['unchanged_schedule_reused'])
  else:self.assertEqual(batches,['libraries','helpers'])
 def test_real_launcher_dispatch_skips_all_batches_after_source_compatible_hit(self):self.integration(index_present=True)
 def test_real_launcher_dispatch_consumes_source_once_when_index_missing(self):self.integration(index_present=False)

if __name__=='__main__':unittest.main()
