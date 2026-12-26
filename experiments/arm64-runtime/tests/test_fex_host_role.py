"""Actual frozen host layout is a compiler input, independent of packaging shape."""
from pathlib import Path
import json,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_fex_launch as fixture
import fex_launch as launch

class Host(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 child=fixture.Launch.child
 prepare=fixture.Launch.prepare
 def host(self,name='bin/gpu-metal/libbbgpu.dylib',raw=b'authored actual host',dependency=False):
  p=self.stage/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
  native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime'][name]=launch.sha(p)
  if dependency:self.doc['runtime_dependencies'][name]=launch.sha(p)
  (self.stage/'NATIVE-METAL.json').write_text(json.dumps(native));(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc));return p
 def test_current_separate_frozen_host_is_bound_and_warm_has_no_workers(self):
  host=self.host();_,paths=launch.component(self.stage);self.assertEqual(paths['host'],host)
  self.prepare();self.assertEqual(self.prepare()[2]['processes'],dict(export=0,scanner=0,compiler=0))
 def test_admitted_host_change_reexports_but_identical_outputs_keep_downstream(self):
  self.host();self.prepare();self.host(raw=b'authored new actual host')
  self.assertEqual(self.prepare()[2]['processes'],dict(export=1,scanner=0,compiler=0))
 def test_unadmitted_host_bytes_are_rejected_before_export(self):
  host=self.host();host.write_bytes(b'damaged unknown host')
  with self.assertRaisesRegex(ValueError,'bytes changed'):self.prepare()
  self.assertFalse(self.calls)
 def test_declared_legacy_host_wins_over_separate_unused_role(self):
  self.host();legacy=self.host('fex-disk-deps/lib/libbbgpu.dylib',b'author legacy host',dependency=True)
  original=launch.role;reads=[]
  def verified(root,row):reads.append(row['path']);return original(root,row)
  with patch.object(launch,'role',side_effect=verified):_,paths=launch.component(self.stage)
  self.assertEqual(paths['host'],legacy);self.assertEqual(reads.count(str(legacy.relative_to(self.stage))),1)
 def test_multiple_declared_hosts_are_not_selected_by_search_order(self):
  self.host('fex-disk-deps/lib/libbbgpu.dylib',dependency=True);self.host('other/libbbgpu.dylib',b'other host',dependency=True)
  with self.assertRaisesRegex(ValueError,'ambiguous'):launch.component(self.stage)
 def test_unfrozen_file_does_not_become_an_execution_role(self):
  host=self.host();native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime'].pop(str(host.relative_to(self.stage)));(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
  self.assertNotIn('host',launch.component(self.stage)[1])

if __name__=='__main__':unittest.main()
