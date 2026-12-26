"""Real owned process teardown under repeated stop signals; no game/renderer."""
from pathlib import Path
import json,os,signal,subprocess,sys,tempfile,threading,time,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from run_qa_launch_benchmark import uninterrupted_cleanup,stop_owned_processes,stop_signal

class Cleanup(unittest.TestCase):
 def test_repeated_stop_cannot_interrupt_teardown_or_result_and_unrelated_process_survives(self):
  if not hasattr(os,'killpg'):self.skipTest('POSIX process sessions required')
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp);ready=root/'child-ready';pidfile=root/'child-pid'
   child='import pathlib,signal,sys,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);pathlib.Path(sys.argv[1]).write_text("ready");time.sleep(30)'
   parent='''import pathlib,signal,subprocess,sys,time
p=subprocess.Popen([sys.executable,'-c',sys.argv[3],sys.argv[1]])
pathlib.Path(sys.argv[2]).write_text(str(p.pid))
signal.signal(signal.SIGTERM,lambda *_:(time.sleep(.2),sys.exit(0)))
time.sleep(30)
'''
   proc=subprocess.Popen([sys.executable,'-c',parent,str(ready),str(pidfile),child],start_new_session=True)
   unrelated=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],start_new_session=True)
   timer=None;previous=signal.getsignal(signal.SIGINT)
   def live(pid):
    status=subprocess.run(['/bin/ps','-o','stat=','-p',str(pid)],capture_output=True,text=True).stdout.strip()
    return bool(status)and not status.startswith('Z')
   class Observer:
    def path(self,pid):return 'owned-'+str(pid)if live(pid)else None
   observer=Observer();tracked={}
   try:
    deadline=time.monotonic()+5
    while not(ready.exists()and pidfile.exists())and time.monotonic()<deadline:time.sleep(.01)
    self.assertTrue(ready.exists());pid=int(pidfile.read_text());tracked={proc.pid:observer.path(proc.pid),pid:observer.path(pid)}
    self.assertTrue(all(tracked.values()));delivered=threading.Event()
    def interrupt():delivered.set();os.kill(os.getpid(),signal.SIGINT)
    signal.signal(signal.SIGINT,stop_signal);timer=threading.Timer(.05,interrupt);timer.start()
    with uninterrupted_cleanup():
     stop_owned_processes(proc,tracked,observer)
     (root/'result.json').write_text(json.dumps(dict(status='incomplete',cleanup_finished=True)))
    timer.join();self.assertTrue(delivered.is_set());self.assertIs(signal.getsignal(signal.SIGINT),stop_signal)
    self.assertIsNotNone(proc.poll());deadline=time.monotonic()+2
    while live(pid)and time.monotonic()<deadline:time.sleep(.02)
    self.assertFalse(live(pid));self.assertIsNone(unrelated.poll())
    self.assertTrue(json.loads((root/'result.json').read_text())['cleanup_finished'])
   finally:
    signal.signal(signal.SIGINT,previous)
    if timer is not None:timer.cancel();timer.join()
    for pid in tracked:
     if live(pid):
      try:os.kill(pid,signal.SIGKILL)
      except ProcessLookupError:pass
    try:os.killpg(proc.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    for p in [proc,unrelated]:
     if p.poll()is None:p.kill()
     p.wait()
 def test_signal_handlers_are_restored_when_result_write_raises(self):
  before={sig:signal.getsignal(sig)for sig in [signal.SIGTERM,signal.SIGINT]}
  with self.assertRaisesRegex(ValueError,'authored write failure'):
   with uninterrupted_cleanup():raise ValueError('authored write failure')
  self.assertEqual(before,{sig:signal.getsignal(sig)for sig in before})

if __name__=='__main__':unittest.main()
