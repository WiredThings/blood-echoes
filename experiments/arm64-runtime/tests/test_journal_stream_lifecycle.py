"""Native stream completion/failure controls; all callbacks remain real ctypes."""
from pathlib import Path
from types import SimpleNamespace
import ctypes as C,itertools,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import startup_change_journal as journal

class Function:
 def __init__(self,fn):self.fn=fn
 def __call__(self,*args):return self.fn(*args)

class Native:
 def __init__(self,*,fail_start=None,missing_history=None,flush_flag=None,event_limit=False):
  self.objects={};self.streams={};self.next_id=100;self.log=[];self.fail_start=fail_start;self.missing_history=missing_history;self.flush_flag=flush_flag;self.event_limit=event_limit
  self.cf=SimpleNamespace();self.fs=SimpleNamespace()
  def bind(lib,name,fn):setattr(lib,name,Function(fn))
  bind(self.cf,'CFStringCreateWithCString',lambda _,raw,encoding:self.object(bytes(raw)))
  bind(self.cf,'CFStringGetCString',self.string);bind(self.cf,'CFUUIDCreateString',lambda _,uuid:self.object(b'AUTHORED-VOLUME'))
  bind(self.cf,'CFArrayCreate',lambda _,values,n,callbacks:self.object([int(values[i])for i in range(n)]))
  bind(self.cf,'CFRelease',lambda value:self.objects.pop(value))
  bind(self.cf,'CFRunLoopGetCurrent',lambda:1);bind(self.cf,'CFRunLoopRunInMode',self.poll)
  bind(self.fs,'FSEventsGetCurrentEventId',lambda:1000);bind(self.fs,'FSEventsCopyUUIDForDevice',lambda dev:self.object(b'uuid'))
  bind(self.fs,'FSEventStreamCreateRelativeToDevice',self.create)
  bind(self.fs,'FSEventStreamScheduleWithRunLoop',lambda stream,loop,mode:None)
  bind(self.fs,'FSEventStreamStart',self.start)
  bind(self.fs,'FSEventStreamFlushSync',self.flush)
  for name in ('Stop','Invalidate','Release'):
   bind(self.fs,'FSEventStream'+name,lambda stream,name=name:self.log.append((name,stream)))
 def object(self,value):self.next_id+=1;self.objects[self.next_id]=value;return self.next_id
 def string(self,obj,buffer,size,encoding):buffer.value=self.objects[obj];return True
 def create(self,allocator,callback,context,device,array,cursor,latency,flags):
  self.next_id+=1;stream=self.next_id;self.streams[stream]=dict(callback=callback,device=device,history=False,started=False,array=array);self.log.append(('create',stream));return stream
 def start(self,stream):
  self.log.append(('start',stream));row=self.streams[stream]
  if len([x for x in self.log if x[0]=='start'])==self.fail_start:return False
  row['started']=True;return True
 def emit(self,stream,flag,identifier=1001):
  names=(C.c_char_p*1)(b'/authored/change');flags=(C.c_uint32*1)(flag);ids=(C.c_uint64*1)(identifier)
  self.streams[stream]['callback'](None,None,1,C.cast(names,C.c_void_p),flags,ids)
 def poll(self,mode,interval,one):
  self.log.append(('poll',None))
  # Deliver the last stream first to expose accidentally shared history state.
  for index,(stream,row)in reversed(list(enumerate(self.streams.items(),1))):
   if row['started']and not row['history']and index!=self.missing_history:
    self.emit(stream,0x10);row['history']=True;break
  return 0
 def flush(self,stream):
  self.log.append(('flush',stream))
  if self.flush_flag is not None:self.emit(stream,self.flush_flag)
  # Events on a different stream can be dispatched during this stream's flush.
  other=next(iter(self.streams));self.emit(other,0x100,999)
 def library(self,path):return self.cf if 'CoreFoundation' in path else self.fs

class StreamLifecycle(unittest.TestCase):
 def setUp(self):
  t=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(t.cleanup);self.root=Path(t.name).resolve();self.roots=[]
  for name in ('one','two','three'):
   p=self.root/name;p.mkdir();self.roots.append(str(p))
 def run_native(self,native):
  with patch('ctypes.CDLL',side_effect=native.library),patch.object(journal.sys,'platform','darwin'),patch('time.monotonic',side_effect=itertools.count(0,.25)):
   return journal._native(self.roots,None)
 def test_long_replay_can_finish_but_still_requires_every_history(self):
  previous=self.run_native(Native())
  for missing in (None,2):
   n=Native();n.missing_history=missing
   with patch('ctypes.CDLL',side_effect=n.library),patch.object(journal.sys,'platform','darwin'),patch('time.monotonic',side_effect=itertools.count(0,1.25)):
    if missing:
     with self.assertRaisesRegex(ValueError,'history incomplete'):journal._native(self.roots,previous)
    else:self.assertTrue(journal._native(self.roots,previous)['complete'])
   self.assert_released(n)
 def test_delayed_event_cannot_report_unchanged_root_after_entry_creation(self):
  previous=journal.checkpoint(self.run_native(Native()))
  def replay():
   n=Native()
   with patch('ctypes.CDLL',side_effect=n.library),patch.object(journal.sys,'platform','darwin'):
    return journal._native(self.roots,previous)
  self.assertTrue(replay()['unchanged'])
  (Path(self.roots[0])/'new').write_bytes(b'new')
  with self.assertRaisesRegex(ValueError,'directory changed'):replay()
  previous.pop('root_mtimes')
  self.assertTrue(replay()['complete'])  # pre-upgrade token remains readable
 def assert_released(self,native):
  for stream,row in native.streams.items():
   self.assertEqual(native.log.count(('Stop',stream)),int(row['started']))
   self.assertEqual(native.log.count(('Invalidate',stream)),1);self.assertEqual(native.log.count(('Release',stream)),1)
  self.assertEqual(native.objects,{})
 def test_all_streams_start_before_wait_and_each_history_flush_is_required(self):
  n=Native();v=self.run_native(n);self.assertTrue(v['complete']);self.assertEqual(set(v['pins']),set(self.roots));self.assertEqual(len(journal.event_rows(v)),3)
  first_poll=next(i for i,row in enumerate(n.log)if row[0]=='poll');self.assertEqual(sum(row[0]=='start'for row in n.log[:first_poll]),3)
  self.assertEqual(sum(row[0]=='flush'for row in n.log),3);self.assert_released(n)
 def test_one_incomplete_stream_cannot_borrow_other_stream_history(self):
  n=Native(missing_history=1)
  with self.assertRaisesRegex(ValueError,'history incomplete'):self.run_native(n)
  self.assertFalse(any(row[0]=='flush'for row in n.log));self.assert_released(n)
 def test_start_failure_releases_started_and_unstarted_native_objects(self):
  n=Native(fail_start=2)
  with self.assertRaisesRegex(ValueError,'stream refused'):self.run_native(n)
  self.assertEqual(len(n.streams),2);self.assert_released(n)
 def test_unsafe_event_during_flush_never_returns_clean_history(self):
  for flag in (1,2,4,8,0x20,0x40,0x80):
   with self.subTest(flag=flag):
    n=Native(flush_flag=flag)
    with self.assertRaisesRegex(ValueError,'continuity unavailable'):self.run_native(n)
    self.assert_released(n)
 def test_shared_event_bound_is_not_multiplied_by_number_of_streams(self):
  n=Native()
  with patch.object(journal,'MAX_EVENTS',2):
   with self.assertRaisesRegex(ValueError,'continuity unavailable'):self.run_native(n)
  self.assert_released(n)

if __name__=='__main__':unittest.main()
