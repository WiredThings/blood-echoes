"""Producer scheduling upgrades keep actual code identity and normal recovery."""
from pathlib import Path
import json,subprocess,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_component as component
import fex_launch as launch
import test_fex_launch as fixture

class Policy(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 prepare=fixture.Launch.prepare
 def child(self,argv,**kwargs):
  result=fixture.Launch.child(self,argv,**kwargs)
  # The shared fixture echoes the declaration. Model the actual worker
  # independently, including a legacy producer that only implements v1.
  if 'BB_FEX_PREPARE_PLAN'in kwargs['env']:
   value=json.loads(result.stdout);value['preparation_policy']=getattr(self,'native_policy',1);result.stdout=json.dumps(value)+'\n'
  return result
 def declaration(self,value):
  self.doc['preparation_policy']=value;(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
 def test_policy_upgrade_runs_native_once_without_export_or_scan_or_new_key(self):
  _,_,old=self.prepare();self.declaration(2);self.native_policy=2
  _,_,new=self.prepare();self.assertEqual(old['generation'],new['generation'])
  self.assertEqual(new['processes'],dict(export=0,scanner=0,compiler=1));self.assertEqual(new['producer']['preparation_policy'],2)
  _,_,again=self.prepare();self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0))
 def test_policy2_to3_reclaims_redundant_rows_once_without_new_static_plan(self):
  self.declaration(2);self.native_policy=2;_,_,old=self.prepare();self.declaration(3);self.native_policy=3
  _,_,new=self.prepare();self.assertEqual(old['generation'],new['generation']);self.assertEqual(new['processes'],dict(export=0,scanner=0,compiler=1))
  _,_,repeat=self.prepare();self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0))
 def test_F3_cannot_skip_an_uncompleted_producer_policy_upgrade(self):
  self.prepare();self.declaration(2);self.native_policy=2
  _,_,value=launch.prepare(self.stage/'bb-game-arm64',self.arguments,self.env,stage=self.stage,project=self.project,runner=self.child,reuse_session=True)
  self.assertEqual(value['processes']['compiler'],1);self.assertFalse(value['capture_deferred'])
 def test_compatible_older_producer_can_keep_newer_completed_policy(self):
  self.declaration(2);self.native_policy=2;self.prepare();self.declaration(1);self.native_policy=1
  _,_,value=self.prepare();self.assertEqual(value['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertEqual(value['producer']['preparation_policy'],2)
 def test_misdeclared_old_native_producer_cannot_publish_policy2_ready(self):
  _,_,old=self.prepare();ready=Path(old['generation'])/'ready.json';before=ready.read_bytes();self.declaration(2)
  with self.assertRaisesRegex(ValueError,'producer policy differs'):self.prepare()
  self.assertEqual(ready.read_bytes(),before)
 def test_unknown_and_boolean_policies_refuse_before_native_work(self):
  for value in (True,0,4,'2'):
   self.declaration(value)
   with self.assertRaisesRegex(ValueError,'unsupported FEX preparation policy'):self.prepare()
  self.assertFalse(self.calls)
 def test_compatible_CPU_artifact_change_keeps_completed_policy_and_native_cache(self):
  self.declaration(2);self.native_policy=2;self.prepare();cpu=self.stage/'bb-game-arm64';cpu.write_bytes(b'authored reporting-only change')
  self.doc['cpu']['sha256']=launch.sha(cpu);(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  native=json.loads((self.stage/'NATIVE-METAL.json').read_text());native['frozen_runtime']['bb-game-arm64']=self.doc['cpu']['sha256'];(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
  _,_,value=self.prepare();self.assertEqual(value['processes'],dict(export=1,scanner=0,compiler=0))

class Marker(unittest.TestCase):
 def policy(self,output,code=0):
  def runner(argv,**kwargs):
   self.assertEqual(argv[:2],['/usr/bin/nm','-jU']);return subprocess.CompletedProcess(argv,code,output,'')
  return component.preparation_policy('/not-executed',runner=runner)
 def test_legacy_without_marker_and_real_policy2_symbol(self):
  self.assertEqual(self.policy('_main\n'),1);self.assertEqual(self.policy('_main\n_bb_fex_preparation_policy_2\n'),2);self.assertEqual(self.policy('_bb_fex_preparation_policy_3\n'),3)
 def test_unknown_conflicting_or_unreadable_marker_refuses(self):
  for output,code in [('_bb_fex_preparation_policy_4\n',0),('_bb_fex_preparation_policy_1\n_bb_fex_preparation_policy_2\n',0),('',1)]:
   with self.assertRaises(ValueError):self.policy(output,code)
 def test_storage_capability_is_independent_of_producer_policy(self):
  for output,want in [('_main\n',dict(preparation_policy=1,storage_schema=0)),('_bb_fex_preparation_policy_3\n_bb_fex_storage_schema_1\n',dict(preparation_policy=3,storage_schema=1)),('_bb_fex_storage_schema_1\n',dict(preparation_policy=1,storage_schema=1))]:
   calls=[]
   def runner(argv,**kwargs):calls.append(argv);return subprocess.CompletedProcess(argv,0,output,'')
   self.assertEqual(component.capabilities('/not-executed',runner=runner),want);self.assertEqual(len(calls),1)
 def test_unknown_or_conflicting_storage_marker_refuses(self):
  for output in ('_bb_fex_storage_schema_2\n','_bb_fex_storage_schema_0\n_bb_fex_storage_schema_1\n'):
   with self.assertRaisesRegex(ValueError,'storage schema marker'):self.policy(output)

if __name__=='__main__':unittest.main()
