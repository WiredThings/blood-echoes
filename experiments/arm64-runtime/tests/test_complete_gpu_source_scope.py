"""Normal GPU role reuse follows its source graph, not unrelated FEX bodies."""
from pathlib import Path
import sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).parents[1]/'tools'))
import prepare_complete_local_install as package
import normal_cpu_source_reuse as provenance

class NormalGPUSourceScope(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name);self.actual=self.root/'normal';self.repository=self.root/'current'
  self.names=['src/renderer_frontend.mm','vendor/compiler/decoder.h']
  for name in self.names+['src/fex_disk_loader.h']:
   for base in (self.actual,self.repository/'experiments/arm64-runtime'):
    p=base/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('original '+name)
 def confirm(self):
  names={'experiments/arm64-runtime/'+name for name in self.names}
  with patch.object(provenance,'dependency_inputs',return_value=(names,4)):
   return package.confirm_normal_GPU_source_inputs(self.root/'build',self.actual,self.repository)
 def test_unrelated_loader_change_does_not_reject_unchanged_actual_gpu_inputs(self):
  (self.repository/'experiments/arm64-runtime/src/fex_disk_loader.h').write_text('new selected admission')
  self.assertEqual(self.confirm(),dict(records=4,source_inputs=2))
 def test_frontend_source_change_requires_current_gpu_build(self):
  (self.repository/'experiments/arm64-runtime/src/renderer_frontend.mm').write_text('new behavior')
  with self.assertRaisesRegex(ValueError,'role source differs'):self.confirm()
 def test_unknown_compiler_reader_change_is_not_excluded(self):
  (self.repository/'experiments/arm64-runtime/vendor/compiler/decoder.h').write_text('new decode')
  with self.assertRaisesRegex(ValueError,'role source differs'):self.confirm()

if __name__=='__main__':unittest.main()
