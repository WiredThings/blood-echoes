"""Inventory scheduling on authored captures; no compiler, game or GPU."""
from pathlib import Path
import hashlib,json,sys,tempfile,time,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import game_companion_modules as c
from module_product_schedule import ModuleProducts
from complete_pipeline_inputs import file_sha

class Inventories(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.base=Path(self.tmp.name).resolve()
  self.gpu=self.base/'gpu';self.auto=self.gpu/'automatic-game-inputs';self.store=self.auto/('a'*64);self.store.mkdir(parents=True)
  self.source=self.auto/'source-views/source/view';self.source.mkdir(parents=True);(self.source/'source.bin').write_bytes(b'authored immutable source');self.source.chmod(0o500)
  self.addCleanup(self.source.chmod,0o700)
  self.capture=self.auto/'capture';self.capture.mkdir();(self.capture/'capture.bin').write_bytes(b'authored captured input')
  self.profile=self.gpu/'cache/CUSA-authored/profile.bin';self.profile.parent.mkdir(parents=True);self.profile.write_bytes(b'authored profile')
  self.catalog=self.store/'catalog.json';self.catalog.write_text('{}');self.index=dict(companions={});self.calls=0;self.accepted=1;self.fail=False;self.change_during_inventory=False
  self.component=dict(library='/not-executed/lib.dylib',library_sha256='b'*64,module_consumer_sha256='c'*64)
  self.continuous=True
  def query(roots,previous=None,**kw):
   return {str(p):file_sha(p) for root in roots for p in Path(root).rglob('*')if p.is_file()}
  self.query=query
  def unchanged(token,roots,**kw):return self.continuous and token is not None and token==query(roots)
  for module in ('module_product_schedule','game_companion_modules'):
   for name,fn in [('query',query),('unchanged',unchanged)]:
    p=patch(module+'.'+name,side_effect=fn);p.start();self.addCleanup(p.stop)
 def native(self,component,path,output,*args):
  self.calls+=1
  if self.fail:raise ValueError('authored native unavailable')
  p=json.loads(Path(path).read_text());self.assertEqual(p['kind'],'owned-fetch-companion-inventory');output.mkdir()
  if self.change_during_inventory:(self.capture/'new.bin').write_bytes(str(self.calls).encode())
  facts=dict(companion_key='1'*64,input_integrity_sha256='2'*64,program_hash='3'*16,hardware_stage='vertex',logical_stage='vertex',permutation=0,permutation_hash='4'*16,reference_origin=1,canonical_spec_sha256='5'*64,code_sha256='6'*64,observed_spirv_sha256='7'*64,observed_spirv_bytes=20)
  result=dict(accepted=self.accepted,rejected=0,status='inventoried')
  (output/'result.json').write_text(json.dumps(result))
  if self.accepted:(output/'inventory.jsonl').write_text(json.dumps(facts)+'\n')
  return result
 def run_prepare(self,**changes):
  products=ModuleProducts(root=self.store,source=self.source,compiler='a'*64,catalog=self.catalog,check=lambda:None)
  profile_sha=file_sha(self.profile)
  unresolved=('8'*16,'vertex','vertex','4'*16,'7'*64,profile_sha)
  values=dict(context=dict(capture_root=self.capture,game_root=self.source),gpu=self.gpu,root=self.store,
   component=self.component,identity={},catalog={},cohort='d'*64,nonce='e'*64,
   profiles={profile_sha:dict(path=str(self.profile),sha256=profile_sha)},targets={unresolved:{}},
   index=self.index,index_path=self.store/'index.json',check=lambda:None,deadline=time.monotonic()+20,
   native_runner=self.native,required_only=True,validation_products=products)
  values.update(changes);result=c.prepare(**values);products.publish();return result
 def saved(self):return self.index['companion_inventories'][file_sha(self.profile)]
 def test_unresolved_targets_reuse_inventory_but_keep_gap_and_visit_new_targets(self):
  first,_=self.run_prepare();second,_=self.run_prepare()
  self.assertEqual(self.calls,1);self.assertEqual(second['counts']['inventory_process_reuses'],1)
  self.assertEqual(first['gaps'],second['gaps']);self.assertEqual(second['gaps'],{'required-targets-unresolved':1})
  another=('9'*16,'vertex','vertex','4'*16,'7'*64,file_sha(self.profile))
  self.run_prepare(targets={another:{}});self.assertEqual(self.calls,1)
 def test_empty_inventory_is_reusable_without_manufacturing_output(self):
  self.accepted=0;self.run_prepare();entry=self.saved()['entry'];self.run_prepare()
  self.assertEqual(self.calls,1);self.assertFalse((Path(entry['receipt']).parent/'inventory.jsonl').exists())
 def test_new_matching_target_is_processed_from_reused_inventory(self):
  self.run_prepare();key=('3'*16,'vertex','vertex','4'*16,'7'*64,file_sha(self.profile));kinds=[]
  def native(component,path,*args):
   kinds.append(json.loads(Path(path).read_text())['kind']);raise ValueError('authored new target visited')
  result,_=self.run_prepare(targets={key:{}},native_runner=native)
  self.assertEqual(self.calls,1);self.assertEqual(kinds,['owned-fetch-companion-module-input'])
  self.assertEqual(result['counts']['inventory_process_reuses'],1);self.assertIn('authored new target visited',result['gaps'])
 def test_capture_addition_modification_deletion_or_lost_history_requests_native(self):
  self.run_prepare();(self.capture/'new.bin').write_bytes(b'new');self.run_prepare();self.assertEqual(self.calls,2)
  (self.capture/'new.bin').write_bytes(b'changed');self.run_prepare();self.assertEqual(self.calls,3)
  (self.capture/'new.bin').unlink();self.run_prepare();self.assertEqual(self.calls,4)
  self.continuous=False;self.run_prepare();self.assertEqual(self.calls,5)
 def test_changed_source_profile_compiler_nonce_and_cohort_request_native(self):
  self.run_prepare();(self.source/'source.bin').write_bytes(b'changed source');self.run_prepare();self.assertEqual(self.calls,2)
  self.profile.write_bytes(b'changed profile');self.run_prepare();self.assertEqual(self.calls,3)
  for changes in ({'component':dict(self.component,module_consumer_sha256='f'*64)},
                  {'component':dict(self.component,library_sha256='f'*64)},
                  {'nonce':'f'*64},{'cohort':'f'*64}):
   self.run_prepare(**changes)
  self.assertEqual(self.calls,7)
  self.catalog.write_text('{"changed":"catalog"}');self.run_prepare();self.assertEqual(self.calls,8)
 def test_same_library_bytes_at_new_path_do_not_repeat_inventory(self):
  self.run_prepare();report,_=self.run_prepare(component=dict(self.component,library='/other/same-library.dylib'))
  self.assertEqual(self.calls,1);self.assertEqual(report['counts']['inventory_process_reuses'],1)
 def test_damaged_or_missing_read_set_falls_back_without_modifying_old_product(self):
  self.run_prepare()
  for relative in ('output/inventory.jsonl','output/result.json','input/profile.bin','input/packet.json'):
   case=Path(self.saved()['entry']['packet']).parent.parent;p=case/relative;p.write_bytes(b'damaged')
   before=self.calls;self.run_prepare();self.assertEqual(self.calls,before+1);self.assertEqual(p.read_bytes(),b'damaged')
  case=Path(self.saved()['entry']['packet']).parent.parent;(case/'output/inventory.jsonl').unlink()
  before=self.calls;self.run_prepare();self.assertEqual(self.calls,before+1)
 def test_native_failure_is_not_remembered_as_empty_or_complete(self):
  self.fail=True;self.run_prepare();self.run_prepare();self.assertEqual(self.calls,2)
  self.assertNotIn('companion_inventories',self.index)
 def test_changed_capture_during_full_inventory_cannot_register(self):
  self.change_during_inventory=True;self.run_prepare();self.run_prepare();self.assertEqual(self.calls,2)
  self.assertNotIn('companion_inventories',self.index)
 def test_unknown_or_damaged_hint_uses_original_native_path(self):
  self.index['companion_inventories']={file_sha(self.profile):{'entry':{'packet':'bad'}}}
  self.run_prepare();self.assertEqual(self.calls,1)

if __name__=='__main__':unittest.main()
