"""Authored content changes and hostile cache nodes; no game or native process."""
from pathlib import Path
import copy,hashlib,json,os,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from incremental_file_hashes import Hashes,digest,stamp
import startup_change_journal as journal
from launcher_game_catalog import file_sha

class Incremental(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve();self.source=self.root/'source';self.source.write_bytes(b'authored content');self.cache=self.root/'metadata.json';self.calls=[]
 def hash(self,path,check):self.calls.append(str(path));return file_sha(path,check)
 def index(self,**kw):return Hashes(self.cache,kw.pop('binding','authored-binding'),hasher=kw.pop('hasher',self.hash),**kw)
 def seed(self):
  h=self.index();value=h.get(self.source);self.assertTrue(h.publish());self.calls.clear();return value
 def test_warm_opens_no_content_and_keeps_digest(self):
  want=self.seed();h=self.index(hasher=lambda *_:self.fail('unchanged source was opened'));self.assertEqual(h.get(self.source),want);h.verify();h.publish();self.assertEqual(h.report()['hashed_bytes'],0);self.assertEqual(h.report()['reused_files'],1)
 def test_unchanged_publication_preserves_receipt_inode_and_bytes(self):
  want=self.seed();before=stamp(self.cache);raw=self.cache.read_bytes();h=self.index();self.assertEqual(h.get(self.source),want)
  with patch('incremental_file_hashes.tempfile.mkstemp',side_effect=AssertionError('unchanged receipt rewritten')):self.assertTrue(h.publish())
  self.assertEqual(stamp(self.cache),before);self.assertEqual(self.cache.read_bytes(),raw)
 def test_receipt_corrupted_after_lookup_is_repaired_even_with_restored_mtime(self):
  self.seed();raw=self.cache.read_bytes();s=self.cache.stat();h=self.index();h.get(self.source)
  self.cache.write_bytes(b'X'*len(raw));os.utime(self.cache,ns=(s.st_atime_ns,s.st_mtime_ns));self.assertTrue(h.publish())
  self.assertEqual(self.cache.read_bytes(),raw);self.assertEqual(self.index().receipt_status,'verified')
 def test_identical_replacement_receipt_is_republished(self):
  self.seed();before=stamp(self.cache);h=self.index();h.get(self.source);p=self.root/'replacement';p.write_bytes(self.cache.read_bytes());p.chmod(0o600);p.replace(self.cache);replacement=stamp(self.cache)
  self.assertNotEqual(before,replacement);self.assertTrue(h.publish());self.assertNotEqual(stamp(self.cache),replacement);self.assertEqual(self.index().receipt_status,'verified')
 def test_receipt_removed_after_lookup_is_republished(self):
  self.seed();h=self.index();h.get(self.source);self.cache.unlink();self.assertTrue(h.publish());self.assertEqual(self.index().receipt_status,'verified')
 def test_receipt_mode_changed_after_lookup_is_repaired(self):
  self.seed();h=self.index();h.get(self.source);self.cache.chmod(0o644);self.assertTrue(h.publish());self.assertEqual(self.cache.stat().st_mode&0o777,0o600);self.assertEqual(self.index().receipt_status,'verified')
 def test_later_receipt_symlink_or_hardlink_is_retained(self):
  for linked in('symbolic','hard'):
   with self.subTest(linked=linked):
    if self.cache.is_symlink()or self.cache.exists():self.cache.unlink()
    self.seed();h=self.index();h.get(self.source);other=self.root/linked
    if linked=='symbolic':self.cache.rename(other);self.cache.symlink_to(other)
    else:os.link(self.cache,other)
    raw=other.read_bytes();self.assertFalse(h.publish());self.assertEqual(other.read_bytes(),raw)
 def test_new_journal_cannot_keep_old_receipt(self):
  self.seed();before=stamp(self.cache);h=self.index();h.get(self.source);h.journal_token={'new':'authored journal'};self.assertTrue(h.publish())
  self.assertNotEqual(stamp(self.cache),before);self.assertEqual(json.loads(self.cache.read_text())['body']['journal'],h.journal_token)
 def test_same_size_and_restored_mtime_rewrite_is_detected(self):
  old=self.seed();s=self.source.stat();self.source.write_bytes(b'X'*s.st_size);os.utime(self.source,ns=(s.st_atime_ns,s.st_mtime_ns));h=self.index();self.assertNotEqual(h.get(self.source),old);self.assertEqual(len(self.calls),1)
 def test_replacement_inode_with_restored_mtime_is_detected(self):
  old=self.seed();s=self.source.stat();temp=self.root/'replacement';temp.write_bytes(b'Y'*s.st_size);os.utime(temp,ns=(s.st_atime_ns,s.st_mtime_ns));temp.replace(self.source);h=self.index();self.assertNotEqual(h.get(self.source),old);self.assertEqual(len(self.calls),1)
 def test_touch_same_content_reads_once_then_reuses(self):
  old=self.seed();self.source.write_bytes(self.source.read_bytes());h=self.index();self.assertEqual(h.get(self.source),old);h.publish();self.assertEqual(len(self.calls),1);self.calls.clear();h=self.index();h.get(self.source);self.assertEqual(self.calls,[])
 def test_binding_change_is_full_check(self):
  self.seed();h=self.index(binding='other');self.assertEqual(h.receipt_status,'invalid');h.get(self.source);self.assertEqual(len(self.calls),1)
 def test_corrupt_digest_is_full_check(self):
  self.seed();r=json.loads(self.cache.read_text());r['body']['files'][str(self.source)]['sha256']='a'*64;self.cache.write_text(json.dumps(r));h=self.index();self.assertEqual(h.receipt_status,'invalid');value=h.get(self.source);self.assertEqual(value[0],hashlib.sha256(self.source.read_bytes()).hexdigest());self.assertEqual(len(self.calls),1)
 def test_malformed_and_duplicate_receipt_fields_are_full_check(self):
  for raw in ('invalid','[]','{"body":{},"body":{},"sha256":"x"}'):
   self.cache.write_text(raw);self.cache.chmod(0o600);h=self.index();self.assertEqual(h.receipt_status,'invalid');h.get(self.source)
  self.assertEqual(len(self.calls),3)
 def test_bad_stamp_is_full_check(self):
  self.seed();r=json.loads(self.cache.read_text());r['body']['files'][str(self.source)]['stamp']=[0];r['sha256']=digest(r['body']);self.cache.write_text(json.dumps(r));h=self.index();self.assertEqual(h.receipt_status,'invalid');h.get(self.source);self.assertEqual(len(self.calls),1)
 def test_receipt_symlink_never_followed_or_replaced(self):
  other=self.root/'unrelated';other.write_bytes(b'keep unrelated');self.cache.symlink_to(other);h=self.index();self.assertEqual(h.receipt_status,'invalid');h.get(self.source);self.assertFalse(h.publish());self.assertTrue(self.cache.is_symlink());self.assertEqual(other.read_bytes(),b'keep unrelated')
 def test_receipt_hardlink_never_replaced(self):
  self.seed();other=self.root/'linked';os.link(self.cache,other);before=other.read_bytes();h=self.index();self.assertEqual(h.receipt_status,'invalid');h.get(self.source);self.assertFalse(h.publish());self.assertEqual(other.read_bytes(),before);self.assertEqual(self.cache.stat().st_nlink,2)
 def test_nonprivate_receipt_mode_is_full_check(self):
  self.seed();self.cache.chmod(0o644);h=self.index();self.assertEqual(h.receipt_status,'invalid');h.get(self.source);self.assertEqual(len(self.calls),1)
 def test_source_symlink_cannot_use_cached_digest(self):
  self.seed();other=self.root/'other';self.source.rename(other);self.source.symlink_to(other)
  with self.assertRaisesRegex(ValueError,'canonical'):self.index().get(self.source)
 def test_changed_during_hash_cannot_publish(self):
  def mutate(p,check):
   result=file_sha(p,check);p.write_bytes(b'changed while reading');return result
  h=self.index(hasher=mutate)
  with self.assertRaisesRegex(ValueError,'changed during'):h.get(self.source)
  self.assertFalse(self.cache.exists())
 def test_changed_after_cached_lookup_cannot_publish(self):
  self.seed();before=self.cache.read_bytes();h=self.index();h.get(self.source);self.source.write_bytes(b'changed afterwards')
  with self.assertRaisesRegex(ValueError,'changed during'):h.publish()
  self.assertEqual(self.cache.read_bytes(),before)
 def test_new_file_read_and_unselected_old_entries_pruned(self):
  self.seed();second=self.root/'new';second.write_bytes(b'new');h=self.index();h.get(second);h.publish();rows=json.loads(self.cache.read_text())['body']['files'];self.assertEqual(set(rows),{str(second)})
 def test_oversize_hint_not_read_as_content(self):
  self.cache.write_bytes(b'x'*9);self.cache.chmod(0o600)
  with patch('incremental_file_hashes.MAX_BYTES',8):h=self.index()
  self.assertEqual(h.receipt_status,'invalid')
 def test_file_count_bound(self):
  h=self.index();h.get(self.source);second=self.root/'second';second.write_bytes(b'new')
  with patch('incremental_file_hashes.MAX_FILES',1),self.assertRaisesRegex(ValueError,'file-count'):h.get(second)

class RegisteredEvents(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve();self.source=self.root/'source';self.source.mkdir();self.files=[]
  for n in range(3):
   p=self.source/str(n);p.write_bytes(('authored '+str(n)).encode());self.files.append(p)
  self.cache=self.root/'metadata.json';s=self.source.stat();self.device=s.st_dev
  self.old=dict(schema=1,complete=True,code_roots=False,cursor=1,events=[],pins={str(self.source):[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'authored-volume','/']})
  with patch.object(journal,'query',return_value=self.old),patch.object(journal,'unchanged',return_value=False):
   h=Hashes(self.cache,'registered-origin',hasher=file_sha,watch_roots=[self.source]);self.values=[h.get(p)for p in self.files];h.publish()
  self.current=copy.deepcopy(self.old);self.current.update(unchanged=False,events=[self.event(self.files[0])]);self.stats=[];self.hashes=[]
 def event(self,path,flags=0x410000,event_id=2):return[self.device,event_id,flags,str(path).lstrip('/')]
 def index(self,**options):
  def observe(path):self.stats.append(Path(path));return stamp(path)
  def hash(path,check):self.hashes.append(Path(path));return file_sha(path,check)
  return Hashes(self.cache,'registered-origin',hasher=hash,source_stamp=observe,watch_roots=[self.source],recheck_events=options.pop('recheck_events',True),**options)
 def ledger(self,*,final=True):
  from contextlib import ExitStack
  stack=ExitStack();stack.enter_context(patch.object(journal,'query',side_effect=lambda *a,**k:copy.deepcopy(self.current)))
  stack.enter_context(patch.object(journal,'unchanged',side_effect=lambda token,*a,**k:final and token==self.current))
  return stack
 def test_known_unchanged_leaf_checks_only_that_leaf_without_hashing(self):
  with self.ledger():
   h=self.index();self.assertTrue(h.journal_valid)
   self.assertEqual([h.get(p)for p in self.files],self.values);h.verify()
  self.assertEqual(self.stats,[self.files[0],self.files[0]]);self.assertEqual(self.hashes,[]);self.assertEqual(h.report()['journal_rechecked_files'],1)
 def test_exact_overlap_is_deduplicated_but_changed_flags_at_old_id_are_not(self):
  doc=json.loads(self.cache.read_text());old_event=self.event(self.files[1],0x10000,3);doc['body']['journal']['events']=[old_event];doc['sha256']=digest(doc['body']);self.cache.write_text(json.dumps(doc))
  self.current['events']=[old_event,self.event(self.files[1],0x410000,3)]
  with self.ledger():h=self.index()
  self.assertTrue(h.journal_valid);self.assertEqual(self.stats,[self.files[1],self.files[1]])
 def test_flags_alone_never_authorize_changed_bytes_or_restored_mtime(self):
  p=self.files[0];s=p.stat();p.write_bytes(b'X'*s.st_size);os.utime(p,ns=(s.st_atime_ns,s.st_mtime_ns))
  with self.ledger():h=self.index();self.assertFalse(h.journal_valid);self.assertNotEqual(h.get(p),self.values[0])
  self.assertEqual(self.hashes,[p])
 def test_replacement_deletion_mode_and_link_change_fall_back(self):
  p=self.files[0];original=p.read_bytes();saved=p.stat();p.rename(self.source/'retained');p.write_bytes(original);os.utime(p,ns=(saved.st_atime_ns,saved.st_mtime_ns))
  with self.ledger():self.assertFalse(self.index().journal_valid)
  p.unlink()
  with self.ledger():self.assertFalse(self.index().journal_valid)
  (self.source/'retained').rename(p);p.chmod(0o400)
  with self.ledger():self.assertFalse(self.index().journal_valid)
  p.chmod(0o600);p.rename(self.source/'real');p.symlink_to(self.source/'real')
  with self.ledger():self.assertFalse(self.index().journal_valid)
 def test_new_unknown_file_or_directory_cannot_reuse_membership(self):
  for path in(self.source/'new',self.source,self.source/'nested'):
   self.current['events']=[self.event(path)]
   with self.ledger():self.assertFalse(self.index().journal_valid)
 def test_lost_history_root_change_or_escaping_event_cannot_reuse(self):
  with patch.object(journal,'query',return_value=None),patch.object(journal,'unchanged',return_value=False):self.assertFalse(self.index().journal_valid)
  for event in(self.event(self.root/'outside'),self.event(self.files[0]),[self.device,2,0x410000,'../escape']):
   self.current['events']=[event]
   if event==self.event(self.files[0]):self.current['pins'][str(self.source)][1]+=1
   with self.ledger():self.assertFalse(self.index().journal_valid)
 def test_unstable_final_history_and_mutation_during_recheck_do_not_pass(self):
  with self.ledger(final=False):self.assertFalse(self.index().journal_valid)
  def last(token,*a,**k):
   if token==self.current:self.files[0].write_bytes(b'new bytes during confirmation');return True
   return False
  with patch.object(journal,'query',side_effect=lambda *a,**k:copy.deepcopy(self.current)),patch.object(journal,'unchanged',side_effect=last):self.assertFalse(self.index().journal_valid)
 def test_verify_can_recheck_a_later_known_event_and_reject_actual_mutation(self):
  with self.ledger():
   h=self.index();[h.get(p)for p in self.files]
   self.current['events'].append(self.event(self.files[1],event_id=3));h.verify();self.assertTrue(h.journal_valid)
   self.files[2].write_bytes(b'actual mutation');self.current['events'].append(self.event(self.files[2],event_id=4))
   with self.assertRaisesRegex(ValueError,'changed during'):h.verify()
 def test_default_scope_and_invalid_receipt_do_not_gain_event_reuse(self):
  with self.ledger():self.assertFalse(self.index(recheck_events=False).journal_valid)
  doc=json.loads(self.cache.read_text());doc['body']['files'][str(self.files[0])]['sha256']='0'*64;self.cache.write_text(json.dumps(doc))
  with self.ledger():h=self.index();self.assertFalse(h.journal_valid);self.assertEqual(h.receipt_status,'invalid')
 def test_new_cursor_is_accepted_only_after_old_history_and_leaves_close(self):
  anchor=copy.deepcopy(self.old);anchor.update(cursor=99,events=[])
  def query(roots,previous=None,**kw):return copy.deepcopy(anchor if previous is None else self.current)
  with patch.object(journal,'query',side_effect=query),patch.object(journal,'unchanged',side_effect=lambda token,*a,**k:token==self.current):
   h=self.index();self.assertTrue(h.journal_valid);self.assertEqual(h.journal_token,anchor)
  with patch.object(journal,'query',side_effect=query),patch.object(journal,'unchanged',return_value=False):self.assertFalse(self.index().journal_valid)

if __name__=='__main__':unittest.main()
