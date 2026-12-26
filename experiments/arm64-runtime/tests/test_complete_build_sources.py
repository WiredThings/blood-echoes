"""Independent normal native/GUI products; no app installation or game data."""
from pathlib import Path
import copy,hashlib,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import prepare_complete_local_install as stage
from unittest.mock import patch

class NormalBuildSources(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name).resolve()
  self.gui='1'*40;self.native='2'*40;self.path=self.root/'NORMAL-BUILD-SOURCES.json'
  products={}
  for name in stage.NORMAL_PRODUCTS:
   p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(('authored '+name).encode());products[name]=hashlib.sha256(p.read_bytes()).hexdigest()
  self.value=dict(schema=1,native_revision=self.native,GUI_revision=self.gui,products=products)
 def write(self,value=None):self.path.write_text(json.dumps(self.value if value is None else value))
 def test_new_complete_packages_cannot_silently_omit_native_domains(self):
  import inspect
  self.assertIs(inspect.signature(stage.stage_complete).parameters['normal_gpu_build'].default,inspect.Parameter.empty)
  with self.assertRaisesRegex(TypeError,'normal_gpu_build'):
   stage.stage_complete(qa_app=None,baseline=None,output=None,build=None,revision=None)
 def test_original_single_revision_build_remains_supported(self):
  self.assertEqual(stage.normal_build_sources(self.root,self.gui),dict(native_revision=self.gui,GUI_revision=self.gui))
 def test_distinct_actual_native_and_GUI_builds_keep_their_identities(self):
  self.write();self.assertEqual(stage.normal_build_sources(self.root,self.gui),self.value)
 def test_three_component_sources_require_actual_CPU_readset_review(self):
  value=dict(self.value,schema=2,CPU_revision='3'*40,CPU_build='/authored/not-executed',CPU_build_receipt_sha256='4'*64)
  self.write(value)
  with patch('normal_cpu_source_reuse.verify',return_value={'status':'normal-CPU-inputs-unchanged'})as verify:
   self.assertEqual(stage.normal_build_sources(self.root,self.gui,revision='5'*40),value)
   self.assertEqual(verify.call_args.kwargs['source_revision'],'3'*40)
   self.assertEqual(verify.call_args.kwargs['target_revision'],'5'*40)
  with patch('normal_cpu_source_reuse.verify',side_effect=ValueError('CPU consumed header changed')):
   with self.assertRaisesRegex(ValueError,'consumed header'):stage.normal_build_sources(self.root,self.gui,revision='5'*40)
  with self.assertRaises(ValueError):stage.normal_build_sources(self.root,self.gui)
 def test_missing_unknown_malformed_and_changed_products_are_rejected(self):
  variants=[]
  for name in ('native_revision','GUI_revision'):
   v=copy.deepcopy(self.value);v[name]='not-a-revision';variants.append(v)
  v=copy.deepcopy(self.value);v['products'].pop(stage.NORMAL_PRODUCTS[0]);variants.append(v)
  v=copy.deepcopy(self.value);v['products']['../unrelated']='0'*64;variants.append(v)
  v=copy.deepcopy(self.value);v['products'][stage.NORMAL_PRODUCTS[0]]='0'*64;variants.append(v)
  v=copy.deepcopy(self.value);v['schema']=True;variants.append(v)
  for v in variants:
   self.write(v)
   with self.assertRaises(ValueError):stage.normal_build_sources(self.root,self.gui)
  self.write();target=self.root/stage.NORMAL_PRODUCTS[0];target.write_bytes(b'changed native product')
  with self.assertRaises(ValueError):stage.normal_build_sources(self.root,self.gui)

 def test_GUI_retagging_and_linked_receipts_or_products_are_rejected(self):
  self.write()
  with self.assertRaisesRegex(ValueError,'GUI source differs'):stage.normal_build_sources(self.root,'3'*40)
  original=self.root/'original.json';self.path.rename(original);self.path.symlink_to(original)
  with self.assertRaises(ValueError):stage.normal_build_sources(self.root,self.gui)
  self.path.unlink();original.rename(self.path)
  target=self.root/stage.NORMAL_PRODUCTS[0];other=target.with_name('original');target.rename(other);target.symlink_to(other)
  with self.assertRaises(ValueError):stage.normal_build_sources(self.root,self.gui)

class StagedSourceBytecode(unittest.TestCase):
 def test_removes_only_inherited_source_caches_and_keeps_framework_and_sources(self):
  with tempfile.TemporaryDirectory()as tmp:
   engine=Path(tmp).resolve();files=[]
   for name in ('native-runtime-tools','scripts','vendor/blood_echoes/loader','python/lib/python3.11'):
    root=engine/name;root.mkdir(parents=True);(root/'original.py').write_bytes(b'verified source')
    cache=root/'__pycache__';cache.mkdir();p=cache/'original.cpython-312.pyc';p.write_bytes(b'inherited bytecode');files.append(root/'original.py')
   removed=stage.remove_source_bytecode(engine)
   self.assertEqual(set(removed),{'native-runtime-tools/__pycache__','scripts/__pycache__','vendor/blood_echoes/loader/__pycache__'})
   self.assertTrue((engine/'python/lib/python3.11/__pycache__/original.cpython-312.pyc').exists())
   self.assertTrue(all(p.read_bytes()==b'verified source'for p in files))

if __name__=='__main__':unittest.main()
