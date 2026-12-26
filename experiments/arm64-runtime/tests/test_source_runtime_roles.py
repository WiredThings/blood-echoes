"""Normal FEX component additions retain exact source role admission."""
from pathlib import Path
import hashlib,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from qa_launch_conditions import source_runtime_roles,Reader,RUNTIME_FILES
from fex_component import CPU,SCANNER
class SourceRoles(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.root=Path(self.temp.name)
  self.native=dict(production=True,game_runtime='fex-arm64',frozen_runtime={name:'a'*64 for name in RUNTIME_FILES|{CPU[1]}})
 def tearDown(self):self.temp.cleanup()
 def current(self):
  d=dict(schema=1,development_only=False,backend='fex',automatic_default=True,cpu=dict(path=CPU[0],sha256='a'*64),cpu_aliases=[dict(path=CPU[1],sha256='a'*64)],scanner=dict(path=SCANNER,sha256='b'*64),runtime_dependencies={'deps-metal-arm64/lib/libexample.dylib':'c'*64})
  raw=json.dumps(d).encode();(self.root/'FEX-COMPONENT.json').write_bytes(raw)
  self.native.update(fex_preparation='auto',fex_component_sha256=hashlib.sha256(raw).hexdigest());self.native['frozen_runtime'].update({SCANNER:'b'*64,**d['runtime_dependencies']})
 def roles(self):return source_runtime_roles(Reader(),self.root,self.native)
 def test_legacy_exact_roles_remain_accepted(self):self.assertEqual(self.roles(),set(self.native['frozen_runtime']))
 def test_current_contract_adds_only_its_actual_declared_roles(self):
  self.current();self.assertEqual(self.roles(),set(self.native['frozen_runtime']))
 def test_unknown_added_role_and_missing_original_role_refused(self):
  self.current();self.native['frozen_runtime']['bin/unadmitted']='d'*64
  with self.assertRaisesRegex(ValueError,'exact current'):self.roles()
  self.native['frozen_runtime'].pop('bin/unadmitted');self.native['frozen_runtime'].pop(CPU[0])
  with self.assertRaises(ValueError):self.roles()
 def test_changed_component_or_frozen_digest_refused(self):
  self.current();self.native['frozen_runtime'][SCANNER]='0'*64
  with self.assertRaisesRegex(ValueError,'differs'):self.roles()
  self.native['frozen_runtime'][SCANNER]='b'*64;(self.root/'FEX-COMPONENT.json').write_text('{}')
  with self.assertRaises(ValueError):self.roles()
 def dual(self):
  from test_formal_dual_cpu import DualFormal
  fixture=DualFormal('test_complete_dual_component_and_all_current_roles_admitted');fixture.setUp();self.addCleanup(fixture.tearDown)
  return fixture
 def test_current_complete_dual_source_accepts_exact_roles_and_source_kit(self):
  fixture=self.dual();native=json.loads((fixture.stage/'NATIVE-METAL.json').read_text())
  self.assertEqual(source_runtime_roles(Reader(),fixture.stage,native),set(native['frozen_runtime']))
  self.assertGreater(len(native['frozen_runtime']),64)
 def test_dual_source_changed_producer_and_headers_are_not_provenance_hints(self):
  fixture=self.dual();native=json.loads((fixture.stage/'NATIVE-METAL.json').read_text())
  for name in ('bbcpu-producer/produce.py','bbcpu-headers/abi.h'):
   path=fixture.stage/name;raw=path.read_bytes();path.write_bytes(b'changed source')
   with self.subTest(name=name),self.assertRaisesRegex(ValueError,'SHA mismatch'):source_runtime_roles(Reader(),fixture.stage,native)
   path.write_bytes(raw)
 def test_dual_source_missing_backend_and_unadmitted_runtime_role_refused(self):
  fixture=self.dual();native=json.loads((fixture.stage/'NATIVE-METAL.json').read_text());native['cpu_backends']=['fex']
  with self.assertRaises(ValueError):source_runtime_roles(Reader(),fixture.stage,native)
  native['cpu_backends']=['fex','bbcpu'];native['frozen_runtime']['bin/unadmitted']='0'*64
  with self.assertRaisesRegex(ValueError,'exact current'):source_runtime_roles(Reader(),fixture.stage,native)
if __name__=='__main__':unittest.main()
