"""Build-only source equivalence: unused GPU edits vs real CPU/header changes."""
from pathlib import Path
import hashlib,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from normal_cpu_source_reuse import CPU_PRODUCTS,verify

class Reuse(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
  self.rev='1'*40;self.target='2'*40;self.changed=['experiments/arm64-runtime/vendor/metal_api/shadps4/shader_recompiler/info.h'];self.membership='';self.state='VALID'
  self.configuration='experiments/arm64-runtime/targets.cmake';self.removed='';self.references=''
  products={}
  for name in CPU_PRODUCTS:
   p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(name.encode());products[name]=hashlib.sha256(p.read_bytes()).hexdigest()
  self.receipt=self.root/'result.json';self.receipt.write_text(json.dumps(dict(status='normal-current-FEX-and-BBCPU-hosts-built',normal_build=True,source_revision=self.rev,actual_CPU_native_source_revision=self.rev,products_sha256=products)))
  self.sha=hashlib.sha256(self.receipt.read_bytes()).hexdigest()
  for role in ('cpu','bbcpu'):
   p=self.root/role;(p/'CMakeCache.txt').write_text('CMAKE_MAKE_PROGRAM:FILEPATH=/usr/bin/true\n');(p/'.ninja_deps').write_bytes(b'authored Ninja log, runner injected');(p/'build.ninja').write_bytes(b'authored Ninja graph')
 def runner(self,args,**kw):
  if args[0]=='git':
   if args[1]=='grep':return self.references
   if '--diff-filter=D'in args:return self.removed
   return self.membership if '--diff-filter=AD'in args else '\n'.join(self.changed)
  if args[-1]=='deps':return 'obj.o: #deps 2, deps mtime 1 ('+self.state+')\n    '+str(self.root/'source/experiments/arm64-runtime/src/native.cpp')+'\n    '+str(self.root/'source/experiments/arm64-runtime/src/bridge.h')+'\n'
  return str(self.root/'source'/self.configuration)+'\n'
 def call(self):return verify(self.root,source_revision=self.rev,target_revision=self.target,receipt_sha256=self.sha,repository=self.root,runner=self.runner)
 def test_unread_GPU_change_preserves_actual_CPU_identity_and_all_products(self):
  before={p:p.read_bytes()for p in self.root.rglob('*')if p.is_file()};d=self.call();self.assertEqual(d['actual_source_revision'],self.rev);self.assertFalse(d['compiler_invoked']);self.assertEqual(d['affected_CPU_inputs'],[]);self.assertEqual(before,{p:p.read_bytes()for p in before})
 def test_actual_CPU_source_header_or_configuration_change_refuses_reuse(self):
  for name in ('src/native.cpp','src/bridge.h','targets.cmake'):
   with self.subTest(name=name):
    self.changed=['experiments/arm64-runtime/'+name]
    with self.assertRaisesRegex(ValueError,'CPU source/header/configuration changed'):self.call()
 def test_unknown_source_membership_and_stale_graph_require_current_configuration(self):
  self.membership='new source\n'
  with self.assertRaisesRegex(ValueError,'membership changed'):self.call()
  self.membership='';self.state='STALE'
  with self.assertRaisesRegex(ValueError,'stale'):self.call()
 def test_only_renderer_membership_can_skip_CPU_configuration(self):
  name='experiments/arm64-runtime/vendor/metal_api/shadps4/video_core/pipeline_wire.cpp'
  self.membership=name;self.changed=[name]
  self.assertEqual(self.call()['renderer_only_membership'],[name])
  self.configuration='experiments/arm64-runtime/vendor/metal_api/CMakeLists.txt'
  with self.assertRaisesRegex(ValueError,'CPU graph reads renderer'):self.call()
 def test_new_private_header_must_be_novel_to_CPU(self):
  name='experiments/arm64-runtime/vendor/metal_api/shadps4/video_core/private_wire.h'
  self.membership=name;self.changed=[name]
  self.assertEqual(self.call()['renderer_only_membership'],[name])
  self.removed=name
  with self.assertRaisesRegex(ValueError,'header removal'):self.call()
  self.removed='';self.references='prior:targets.cmake'
  with self.assertRaisesRegex(ValueError,'previously referenced'):self.call()
  self.references='';self.membership=name.replace('private_wire.h','BRIDGE.h')
  with self.assertRaisesRegex(ValueError,'shadow an original CPU input'):self.call()
 def test_changed_receipt_or_actual_product_is_not_a_source_only_alias(self):
  p=self.root/CPU_PRODUCTS[0];p.write_bytes(b'changed executable')
  with self.assertRaisesRegex(ValueError,'product changed'):self.call()
  self.receipt.write_text('{}')
  with self.assertRaisesRegex(ValueError,'receipt changed'):self.call()

if __name__=='__main__':unittest.main()
