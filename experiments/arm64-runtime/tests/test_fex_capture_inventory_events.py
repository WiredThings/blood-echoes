"""Capture-name discovery changes locally; no compiled artifact authority."""
from pathlib import Path
import copy,json,os,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_launch as f

class CaptureEvents(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='fex-capture-events-',dir='/private/tmp');self.base=Path(self.temp.name);self.root=self.base/('ab'*32);self.root.mkdir();self.memos=self.base/'memos';self.memos.mkdir();self.events=[]
  self.old=self.root/'cpu-code-old.map';self.old.write_bytes(b'authored discovery input, never compiler code')
  for i in range(25):(self.root/('payload-'+str(i)+'.fexshard')).write_bytes(b'not a capture')
  self.memo=self.memos/(self.root.name+'.json')
 def tearDown(self):self.temp.cleanup()
 def stats(self):return dict(metadata_reuses=0,event_reuses=0,full_scans=0,entries_scanned=0,changed_capture_names=0,registered_name_checks=0,journal_queries=0,journal_seconds=0.0)
 def query(self,roots,previous=None):
  self.assertEqual(roots,[self.root]);s=self.root.stat();pins={str(self.root):[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'authored-volume','/']}
  known=[]if previous is None else previous['events']
  return dict(schema=1,complete=True,pins=pins,cursor=100,next_cursor=100,events=copy.deepcopy(self.events),unchanged=previous is not None and all(e in known for e in self.events),code_roots=False)
 def event(self,path,identity=1):self.events.append([self.root.stat().st_dev,identity,0x100,str(path)])
 def call(self,no_scan=False):
  work=self.stats()
  with patch.object(f.capture_journal,'query',side_effect=self.query):
   if no_scan:
    with patch.object(f.os,'scandir',side_effect=AssertionError('whole native payload enumeration')):names=f.capture_inventory(self.root,self.memos,work)
   else:names=f.capture_inventory(self.root,self.memos,work)
  return names,work
 def test_first_full_inventory_then_metadata_repeat(self):
  names,first=self.call();self.assertEqual(names,[self.old]);self.assertEqual(first['entries_scanned'],26);self.assertEqual(first['full_scans'],1)
  _,repeat=self.call(no_scan=True);self.assertEqual(repeat['metadata_reuses'],1);self.assertEqual(repeat['journal_queries'],0)
 def test_new_capture_updates_names_without_reading_payload_directory(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new capture');self.event(p)
  names,work=self.call(no_scan=True);self.assertEqual(set(names),{self.old,p});self.assertEqual(work['entries_scanned'],0);self.assertEqual(work['event_reuses'],1);self.assertEqual(work['changed_capture_names'],1)
  self.assertEqual(work['journal_queries'],2)
  self.assertEqual(json.loads(self.memo.read_text())['journal']['events'],self.events)
 def test_rename_and_remove_are_actual_current_names_not_old_ids(self):
  self.event(self.old);self.call();new=self.root/'cpu-code-renamed.map';self.old.rename(new);self.event(new,identity=1)
  names,work=self.call(no_scan=True);self.assertEqual(names,[new]);self.assertEqual(work['event_reuses'],1)
  new.unlink();self.event(new,identity=1);self.events[-1][2]=0x200
  names,work=self.call(no_scan=True);self.assertEqual(names,[]);self.assertEqual(work['entries_scanned'],0)
 def test_non_capture_payload_change_does_not_affect_name_inventory(self):
  self.call();p=self.root/'new-native-payload.fexshard';p.write_bytes(b'native format is checked elsewhere');self.event(p)
  names,work=self.call(no_scan=True);self.assertEqual(names,[self.old]);self.assertEqual(work['event_reuses'],1);self.assertEqual(work['changed_capture_names'],0)
 def test_unknown_rename_destination_requires_discovery(self):
  self.call();new=self.root/'cpu-code-new-name.map';self.old.rename(new);self.event(self.old);self.events[-1][2]=0x800
  names,work=self.call();self.assertEqual(names,[new]);self.assertEqual(work['full_scans'],1)
 def test_lost_history_falls_back_and_unavailable_repeat_is_not_polled(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new')
  with patch.object(f.capture_journal,'query',return_value=None):
   work=self.stats();names=f.capture_inventory(self.root,self.memos,work)
  self.assertEqual(set(names),{self.old,p});self.assertEqual(work['full_scans'],1)
  _,repeat=self.call(no_scan=True);self.assertEqual(repeat['journal_queries'],0)
 def test_ambiguous_root_event_requires_full_discovery(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new');self.event(self.root)
  names,work=self.call();self.assertEqual(set(names),{self.old,p});self.assertEqual(work['full_scans'],1)
 def test_root_inode_metadata_does_not_hide_new_capture_or_force_payload_scan(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new')
  self.event(self.root);self.events[-1][2]=0x20400;self.event(p,identity=2)
  names,work=self.call(no_scan=True)
  self.assertEqual(set(names),{self.old,p});self.assertEqual(work['root_metadata_events'],1)
  self.assertEqual(work['full_scans'],0);self.assertEqual(work['entries_scanned'],0)
  self.assertEqual(work['event_reuses'],1);self.assertEqual(work['changed_capture_names'],1)
 def test_only_root_inode_metadata_can_reuse_existing_capture_names(self):
  self.call();s=self.root.stat();os.utime(self.root,ns=(s.st_atime_ns,s.st_mtime_ns+1000000))
  self.event(self.root);self.events[-1][2]=0x20400
  names,work=self.call(no_scan=True)
  self.assertEqual(names,[self.old]);self.assertEqual(work['root_metadata_events'],1)
  self.assertEqual(work['event_reuses'],1);self.assertEqual(work['changed_capture_names'],0)
 def test_root_rename_loss_or_extra_flag_still_requires_full_discovery(self):
  self.call()
  for i,flags in enumerate((0x20800,0x20401,0x20402,0x20404,0x20408,0x20420,0x20200,0x20000)):
   with self.subTest(flags=hex(flags)):
    p=self.root/('cpu-code-new-'+str(i)+'.map');p.write_bytes(b'new')
    self.event(self.root,identity=i+1);self.events[-1][2]=flags
    names,work=self.call()
    self.assertIn(p,names);self.assertEqual(work['full_scans'],1)
 def test_root_identity_or_permissions_change_still_requires_discovery(self):
  self.call();self.root.chmod(0o700 if self.root.stat().st_mode&0o777!=0o700 else 0o750)
  p=self.root/'cpu-code-new.map';p.write_bytes(b'new');self.event(self.root);self.events[-1][2]=0x20400
  names,work=self.call()
  self.assertIn(p,names);self.assertEqual(work['full_scans'],1)
 def test_root_metadata_with_incomplete_current_history_is_not_accepted(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new')
  self.event(self.root);self.events[-1][2]=0x20400;original=self.query;calls=0
  def query(*args,**kw):
   nonlocal calls
   calls+=1;result=original(*args,**kw)
   if calls==1:result['complete']=False
   return result
  with patch.object(self,'query',side_effect=query):names,work=self.call()
  self.assertIn(p,names);self.assertEqual(work['full_scans'],1)
 def test_uncertain_registered_name_is_not_silently_removed_on_root_metadata(self):
  self.call();p=self.root/'cpu-code-new.map';p.write_bytes(b'new')
  self.event(self.root);self.events[-1][2]=0x20400;original=f.os.lstat
  def uncertain(path,*args,**kw):
   if Path(path)==self.old:raise PermissionError('authored inaccessible capture name')
   return original(path,*args,**kw)
  with patch.object(f.os,'lstat',side_effect=uncertain):names,work=self.call()
  self.assertEqual(set(names),{self.old,p});self.assertEqual(work['full_scans'],1)
 def test_corrupt_checksum_cannot_hide_capture(self):
  self.call();saved=json.loads(self.memo.read_text());saved['names']=[];self.memo.write_text(json.dumps(saved))
  names,work=self.call();self.assertEqual(names,[self.old]);self.assertEqual(work['full_scans'],1)
 def test_legacy_promotion_needs_no_new_full_scan(self):
  self.call();saved=json.loads(self.memo.read_text());self.memo.write_text(json.dumps(dict(schema=1,directory=saved['directory'],names=saved['names'])))
  names,work=self.call(no_scan=True);self.assertEqual(names,[self.old]);self.assertEqual(work['full_scans'],0);self.assertEqual(json.loads(self.memo.read_text())['schema'],2)
 def test_concurrent_name_change_does_not_publish_stale_hint(self):
  self.call();p=self.root/'cpu-code-first.map';p.write_bytes(b'new');self.event(p);before=self.memo.read_bytes();original=self.query;count=0
  def query(*args,**kw):
   nonlocal count
   count+=1
   if count==2:(self.root/'cpu-code-concurrent.map').write_bytes(b'raced')
   return original(*args,**kw)
  with patch.object(f.capture_journal,'query',side_effect=query):names=f.capture_inventory(self.root,self.memos)
  self.assertEqual(self.memo.read_bytes(),before);self.assertIn(self.root/'cpu-code-concurrent.map',names)

if __name__=='__main__':unittest.main()
