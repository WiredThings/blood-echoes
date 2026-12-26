"""Authored subprocess output and cleanup, no CPU compiler/game invocation."""
from pathlib import Path
import contextlib,io,json,os,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from bbcpu_launch import stream_cpu_command

class Stream(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
 def run_child(self,source,timeout=5):
  self.log=self.root/'compiler.log';self.pid=self.root/'child.pid';self.visible=io.StringIO()
  with contextlib.redirect_stdout(self.visible):
   return stream_cpu_command([sys.executable,'-B','-c',source,str(self.pid)],environment=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'),log=self.log,timeout=timeout)
 def assert_reaped(self):
  with self.assertRaises(ProcessLookupError):os.kill(int(self.pid.read_text()),0)
 def test_whole_game_diagnostics_over_old_limit_are_kept_on_disk_not_returned(self):
  source='''import os,sys,json
block=(b'x'*1023+b'\\n')*64
print(json.dumps(dict(event='compile-progress',entries=1)),flush=True)
for _ in range(17*16):sys.stdout.buffer.write(block)
print(json.dumps(dict(event='compile-progress',entries=2)),flush=True)
print(json.dumps(dict(event='done',backend='fex',guest_executed=False)),flush=True)
'''
  result=self.run_child(source);self.assertEqual(result.returncode,0)
  self.assertEqual([json.loads(line)['event']for line in result.stdout.splitlines()],['done'])
  self.assertEqual(self.visible.getvalue().count('CPU preparation progress: '),2)
  expected=[dict(event='compile-progress',entries=1),dict(event='compile-progress',entries=2),dict(event='done',backend='fex',guest_executed=False)]
  self.assertEqual(self.log.stat().st_size,17*1024*1024+sum(len(json.dumps(row))+1 for row in expected))
  with self.log.open('rb')as stream:
   self.assertEqual(stream.readline(),(json.dumps(expected[0])+'\n').encode())
   self.assertEqual(stream.read(1024),b'x'*1023+b'\n')
 def test_final_completion_without_newline_is_not_lost(self):
  result=self.run_child("import sys;sys.stdout.write('{\"event\":\"done\",\"backend\":\"fex\"}')")
  self.assertEqual(json.loads(result.stdout),dict(event='done',backend='fex'))
 def test_nonzero_status_and_merged_diagnostic_are_preserved(self):
  result=self.run_child("import sys;sys.stderr.write('actual diagnostic\\n');print('{\"event\":\"done\"}');sys.exit(7)")
  self.assertEqual(result.returncode,7);self.assertIn(b'actual diagnostic\n',self.log.read_bytes())
  self.assertEqual(json.loads(result.stdout),dict(event='done'))
 def test_duplicate_completion_remains_visible_to_original_caller_refusal(self):
  result=self.run_child("print('{\"event\":\"done\"}');print('{\"event\":\"done\"}')")
  self.assertEqual(len(result.stdout.splitlines()),2)
 def test_line_bound_still_reaps_only_the_owned_child(self):
  source="import os,pathlib,sys,time;pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));sys.stdout.buffer.write(b'x'*(2*1024*1024));sys.stdout.flush();time.sleep(30)"
  with self.assertRaisesRegex(ValueError,'line bound'):self.run_child(source)
  self.assert_reaped()
 def test_timeout_still_reaps_owned_child(self):
  source="import os,pathlib,sys,time;pathlib.Path(sys.argv[1]).write_text(str(os.getpid()));time.sleep(30)"
  with self.assertRaises(TimeoutError):self.run_child(source,timeout=.1)
  self.assert_reaped()

if __name__=='__main__':unittest.main()
