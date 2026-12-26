"""Single-pass work counts and mutation refusals; real Mach-O tests are separate."""
from pathlib import Path
import os,struct,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import gpu_candidate_identity as g
from warm_archive_manifest import resolve_gpu_identity_full

class SinglePass(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
  self.target=self.root/'worker';self.library=self.root/'libbbgpu.dylib'
  self.target.write_bytes(struct.pack('<4I',0xfeedfacf,0,0,2)+b'worker')
  self.library.write_bytes(b'library')
  self.meta=dict(target=str(self.target),library=str(self.library),library_sha256=g.sha(self.library))
 def tearDown(self):self.tmp.cleanup()
 def output(self,argv):
  if argv[0].endswith('lipo'):return 'arm64\n'
  return str(self.target)+':\n\t@loader_path/libbbgpu.dylib (compatibility version 1.0.0)\n'
 def signature(self,*args,**kwargs):
  from types import SimpleNamespace
  return SimpleNamespace(returncode=0)
 def test_discovery_reads_each_file_and_load_commands_once(self):
  with patch.object(g,'output',side_effect=self.output)as commands,patch.object(g.subprocess,'run',side_effect=self.signature)as signs,patch.object(g,'sha',wraps=g.sha)as reads:
   result=resolve_gpu_identity_full(self.target,self.root)
  self.assertEqual(result['library_sha256'],self.meta['library_sha256'])
  self.assertEqual([c.args[0]for c in reads.call_args_list],[self.target,self.library])
  self.assertEqual(sum(c.args[0][0].endswith('otool')for c in commands.call_args_list),1)
  self.assertEqual(signs.call_count,2)
 def test_explicit_selection_still_requires_expected_digest(self):
  with patch.object(g,'output',side_effect=self.output),self.assertRaisesRegex(ValueError,'identity changed'):
   g.verify(dict(self.meta,library_sha256='0'*64),self.root)
 def test_signature_failure_is_not_hidden_by_digest(self):
  from types import SimpleNamespace
  with patch.object(g,'output',side_effect=self.output),patch.object(g.subprocess,'run',return_value=SimpleNamespace(returncode=1,stdout='',stderr='bad signature')),self.assertRaisesRegex(ValueError,'signature rejected'):
   resolve_gpu_identity_full(self.target,self.root)
 def test_mutation_during_validation_rejected_even_with_restored_mtime(self):
  for path in(self.library,self.target):
   with self.subTest(path=path):
    changed=False
    def signature(*args,**kwargs):
     nonlocal changed
     if not changed:
      before=path.stat();path.write_bytes(path.read_bytes()+b'change');os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns));changed=True
     return self.signature()
    with patch.object(g,'output',side_effect=self.output),patch.object(g.subprocess,'run',side_effect=signature),self.assertRaisesRegex(ValueError,'changed during verification'):
     resolve_gpu_identity_full(self.target,self.root)
 def test_metadata_only_change_rechecks_bytes_without_false_refusal(self):
  changed=False
  def signature(*args,**kwargs):
   nonlocal changed
   if not changed:
    before=self.target.stat();os.utime(self.target,ns=(before.st_atime_ns,before.st_mtime_ns+1000000));changed=True
   return self.signature()
  with patch.object(g,'output',side_effect=self.output),patch.object(g.subprocess,'run',side_effect=signature),patch.object(g,'sha',wraps=g.sha)as reads:
   self.assertEqual(resolve_gpu_identity_full(self.target,self.root)['library_sha256'],self.meta['library_sha256'])
  self.assertEqual([c.args[0]for c in reads.call_args_list],[self.target,self.library,self.target])

if __name__=='__main__':unittest.main()
