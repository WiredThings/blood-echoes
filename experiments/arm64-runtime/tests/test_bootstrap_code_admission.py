"""Actual generated bootstrap, authored formal roles, no native or game launch."""
from pathlib import Path
import json,os,subprocess,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_formal_runtime_profile as fixture
import launcher_runtime_profile as profile
import prepare_local_aot_stage as stage_tool
import image_preparation_products as images

class BootstrapAdmission(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Formal();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.stage=self.f.stage;self.tools=self.stage/'native-runtime-tools'
  self.output=self.f.root/'result.json';self.imported=self.f.root/'imported'
  # No OS event service or native process is required for these byte-admission
  # controls. Unknown history deliberately exercises the existing complete read.
  self.replace('startup_change_journal.py','def query(*args,**kwargs):return None\ndef unchanged(*args,**kwargs):return False\n')
  self.replace('image_preparation_products.py', '''from pathlib import Path
import json,os
from launcher_runtime_profile import checked_bundle
Path(os.environ['AUTHOR_IMPORTED']).write_text('image-imported-after-admission')
def main(*,admitted=None):
 stage=Path(__file__).resolve().parents[1];checked_bundle(admitted,stage)
 Path(os.environ['AUTHOR_OUTPUT']).write_text(json.dumps(dict(image=True,stage=str(stage),closure=admitted.validation_work)))
''')
  self.replace('local_metal_builder.py','PROJECT=None\n')
  self.replace('local_aot_policy.py','P=None\n')
  self.replace('launcher_local_aot.py','''from pathlib import Path
import json,os
Path(os.environ['AUTHOR_IMPORTED']).write_text('cli-imported-after-admission')
def cli(*,project=None,execution_root=None,runtime_profile=None):
 Path(os.environ['AUTHOR_OUTPUT']).write_text(json.dumps(dict(image=False,stage=str(execution_root),closure=runtime_profile.bundle.validation_work)))
''')
  self.startup=self.stage/'tools/macos/local_metal_startup.py';self.startup.write_text(stage_tool.bootstrap(self.f.root/'unused-QA-project'))
  self.f.manifest['startup_bootstrap_sha256']=stage_tool.sha(self.startup);self.f.write_manifests()
 def replace(self,name,text):
  (self.tools/name).write_text(text);self.f.manifest['runtime_tools'][name]=stage_tool.sha(self.tools/name)
 def run_bootstrap(self,image=False):
  args=['--prepare-images',str(self.f.game),'--out',str(self.f.data/'out')]if image else[str(self.stage/'bin/bb-probe-metal'),*self.f.args]
  return subprocess.run([sys.executable,'-B',str(self.startup),*args],env={**os.environ,**self.f.env,'AUTHOR_OUTPUT':str(self.output),'AUTHOR_IMPORTED':str(self.imported)},capture_output=True,text=True,timeout=10)
 def reject(self,result):
  self.assertEqual(result.returncode,74,result.stdout+result.stderr);self.assertFalse(self.imported.exists());self.assertFalse(self.output.exists())
 def test_both_entries_hash_only_trusted_roots_then_admit_the_complete_closure(self):
  for image in(False,True):
   result=self.run_bootstrap(image);self.assertEqual(result.returncode,0,result.stderr)
   observed=json.loads(self.output.read_text());self.assertEqual(observed['image'],image);self.assertEqual(observed['stage'],str(self.stage))
   work=json.loads(next(line.split(': ',1)[1]for line in result.stdout.splitlines()if line.startswith('Package bootstrap verification: ')))
   self.assertEqual(work['hash_files'],len(stage_tool.BOOTSTRAP_TOOLS));self.assertEqual(work['hash_files'],4)
   # The four direct reads replace the old 71-file loop; all frozen roles are
   # still admitted by the original Closure before the first entry import.
   self.assertGreaterEqual(work['complete_closure']['hashed_files'],len(stage_tool.TOOLS)+len(stage_tool.SUPPORT))
   self.output.unlink();self.imported.unlink()
 def test_each_trusted_root_is_refused_before_import(self):
  for name in stage_tool.BOOTSTRAP_TOOLS:
   path=self.tools/name;old=path.read_bytes();path.write_bytes(old+b'\n# changed trusted root\n')
   try:
    result=self.run_bootstrap(True);self.reject(result);self.assertIn('runtime tool identity changed: '+name,result.stderr)
   finally:path.write_bytes(old)
 def test_nonbootstrap_tool_is_still_refused_before_image_import(self):
  (self.tools/'warm_archive_manifest.py').write_text('raise RuntimeError("must never execute")\n')
  result=self.run_bootstrap(True);self.reject(result);self.assertIn('bundled code identity changed',result.stderr)
 def test_original_parser_support_is_still_refused_before_entry_import(self):
  (self.stage/'vendor/blood_echoes/loader/prepare.py').write_text('changed original support')
  result=self.run_bootstrap();self.reject(result);self.assertIn('bundled code identity changed',result.stderr)
 def test_manifest_cannot_omit_an_unused_tool_or_replace_a_native_digest(self):
  path=self.stage/'ARM64-LOCAL-PREPARATION.json';old=path.read_bytes();doc=json.loads(old);doc['runtime_tools'].pop('fex_container.py');path.write_text(json.dumps(doc))
  result=self.run_bootstrap(True);self.reject(result);self.assertIn('incomplete runtime tool closure',result.stderr)
  path.write_bytes(old);native=self.stage/'NATIVE-METAL.json';doc=json.loads(native.read_text());doc['frozen_runtime']['bin/gpu-metal-arm64/libbbgpu.dylib']='0'*64;native.write_text(json.dumps(doc))
  result=self.run_bootstrap(True);self.reject(result);self.assertIn('bundled code identity changed',result.stderr)
 def test_admitted_bundle_is_same_process_capability_and_not_a_saved_claim(self):
  admitted=profile.code_bundle(self.stage,self.f.env);self.assertIsNotNone(admitted)
  with patch.object(images,'bundle',side_effect=AssertionError('duplicate admission')):
   current,work=images.admitted_stage(self.stage,self.f.data,admitted=admitted);self.assertIs(current,admitted)
  with patch.object(profile,'bundle',side_effect=AssertionError('duplicate admission')):
   scoped=profile.derive(self.stage,self.f.args,self.f.env,executable=self.stage/'bin/bb-probe-metal',admitted=admitted)
   self.assertIs(scoped.bundle,admitted)
  unverified=profile.Bundle(admitted.stage,admitted.app,admitted.native,admitted.local)
  for fake in(unverified,dict(stage=str(self.stage),app=str(admitted.app))):
   with self.subTest(fake=type(fake)),self.assertRaisesRegex(ValueError,'same-process admitted'):
    images.admitted_stage(self.stage,self.f.data,admitted=fake)
  other=self.f.root/'other';other.mkdir()
  with self.assertRaisesRegex(ValueError,'same-process admitted'):images.admitted_stage(other,self.f.data,admitted=admitted)
