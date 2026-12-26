"""PACKAGING-01: publish complete declarations only after original admission."""
from pathlib import Path
import copy,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import prepare_complete_local_install as installer


class CompletePreparationFlags(unittest.TestCase):
 def setUp(self):
  self.local=dict(schema=1,production=True,portable_installer=True,code_closure_only=True,
      native_components_included=False,final_component_verified=False,
      default_game_pso_preparation='when-final-component-verified',
      runtime_tools={'actual.py':'a'*64},gpu_preparation_code_contracts={'schema':1,'tools':{'original':'unchanged'}})
  self.before=copy.deepcopy(self.local)
  self.engine=Path('/authored/not-executed/component');self.build=Path('/authored/not-executed/build')
  self.candidate={'candidate_schema':1,'component_published':False};self.caps=object()
 def finish(self):
  installer.finalize_complete_preparation(self.engine,self.candidate,self.local,
      admission_root=self.build,runtime_profile=self.caps)
 def test_full_flags_only_after_actual_finalizer_and_component_load_succeed(self):
  events=[]
  def publish(*args,**kwargs):
   self.assertEqual(self.local,self.before);events.append('publish')
  def load(*args,**kwargs):
   self.assertEqual(self.local,self.before);events.append('actual-load');return {'enabled':True,'production':True}
  with patch.object(installer,'finalize_inputs',side_effect=publish)as finalizer,patch.object(installer,'load_component',side_effect=load)as loader:
   self.finish()
  finalizer.assert_called_once_with(self.engine,self.candidate,admission_root=self.build,runtime_profile=self.caps,production=True)
  loader.assert_called_once_with(self.engine,runtime_profile=self.caps)
  self.assertEqual(events,['publish','actual-load'])
  self.assertEqual(self.local,{**self.before,'code_closure_only':False,'native_components_included':True,
                              'final_component_verified':True,'default_game_pso_preparation':True})
 def test_original_finalizer_failure_does_not_promote_declaration_or_skip_failure(self):
  with patch.object(installer,'finalize_inputs',side_effect=ValueError('worker capability missing')),patch.object(installer,'load_component')as loader:
   with self.assertRaisesRegex(ValueError,'worker capability missing'):self.finish()
  loader.assert_not_called();self.assertEqual(self.local,self.before)
 def test_original_component_admission_failure_does_not_promote_declaration(self):
  with patch.object(installer,'finalize_inputs'),patch.object(installer,'load_component',side_effect=ValueError('actual role ABI changed')):
   with self.assertRaisesRegex(ValueError,'actual role ABI changed'):self.finish()
  self.assertEqual(self.local,self.before)
 def test_absent_final_component_cannot_claim_native_features(self):
  with patch.object(installer,'finalize_inputs'),patch.object(installer,'load_component',return_value=None):
   with self.assertRaisesRegex(ValueError,'complete final GPU component required'):self.finish()
  self.assertEqual(self.local,self.before)


if __name__=='__main__':unittest.main()
