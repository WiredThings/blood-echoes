"""Receipt replacement author controls only: no native compiler/game/build."""
from pathlib import Path
import concurrent.futures,hashlib,json,os,stat,sys,tempfile,threading,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tools'))
import prepare_fetch_capture_receipt as p
from test_fetch_compile_producer import fixture

class ReceiptRetention(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='fetch-receipt-retention-',dir='/private/tmp');self.root=Path(self.temp.name).resolve();self.backend=self.root/'backend';self.backend.write_bytes(b'A actual authored backend');self.args=fixture(self.root,self.backend);self.a=p.receipt(**self.args)[0]
  self.backend.write_bytes(b'B actual authored backend');self.b=p.receipt(**self.args)[0];self.backend.write_bytes(b'C actual authored backend');self.c=p.receipt(**self.args)[0]
  self.qa=self.root/('runtime-'+'a'*64);self.qa.mkdir(mode=0o700);p.publish(self.qa,self.a)
 def tearDown(self):self.temp.cleanup()
 def history(self,raw):return self.root/('runtime-'+hashlib.sha256(b'BE-FETCH-RECEIPT-ORIGIN-1\0'+p.MARKER+raw).hexdigest())
 def origins(self):return {path for path in self.root.glob('runtime-*')if path!=self.qa}
 def inventory(self):
  return {str(path.relative_to(self.root)):(path.lstat().st_ino,path.lstat().st_mode,path.lstat().st_size,path.lstat().st_mtime_ns,path.lstat().st_ctime_ns)for path in [self.root,*self.root.rglob('*')]}
 def test_unchanged_has_no_stage_mkdir_chmod_lockfile_replace_or_write(self):
  before=self.inventory()
  def fail(*a,**k):raise AssertionError('unchanged publication wrote')
  with patch.object(p,'_write_at',side_effect=fail),patch.object(p.os,'mkdir',side_effect=fail),patch.object(p.os,'chmod',side_effect=fail),patch.object(p.os,'replace',side_effect=fail),patch.object(p.os,'rename',side_effect=fail),patch.object(p.os,'fsync',side_effect=fail):self.assertEqual(p.publish(self.qa,self.a),self.qa/p.RECEIPT)
  self.assertEqual(self.inventory(),before);self.assertFalse(self.origins());self.assertFalse((self.qa/'.lock').exists())
 def test_replacement_retains_exact_original_pair_identity_and_source_only_origin(self):
  before={name:(self.qa/name).read_bytes()for name in(p.RECEIPT,p.MARKER_NAME)};p.publish(self.qa,self.b);old=self.history(self.a)
  self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.b)
  for name,raw in before.items():self.assertEqual((old/name).read_bytes(),raw);self.assertEqual((old/name).stat().st_nlink,1);self.assertEqual(stat.S_IMODE((old/name).stat().st_mode),0o600)
  self.assertEqual((old/p.RECEIPT).read_bytes()[:160],self.a[:160]);origin=json.loads((old/p.ORIGIN).read_bytes());self.assertEqual(origin['role'],'source-only');self.assertEqual(origin['kind'],p.ORIGIN_KIND);self.assertEqual(origin['receipt_sha256'],hashlib.sha256(self.a).hexdigest());self.assertEqual(origin['original_root'],str(self.qa));self.assertNotIn('ready',origin);self.assertNotIn('facts',origin)
  child=old/'fetch-compiler-companions-v1';self.assertEqual(stat.S_IMODE(child.stat().st_mode),0o700);self.assertEqual([x.name for x in child.iterdir()],['.lock']);self.assertEqual((child/'.lock').read_bytes(),b'');self.assertEqual(stat.S_IMODE((child/'.lock').stat().st_mode),0o600)
 def test_cycle_reuses_immutable_exact_source_without_rewriting_first_origin(self):
  p.publish(self.qa,self.b);old=self.history(self.a);before={name:((old/name).read_bytes(),(old/name).stat().st_ino,(old/name).stat().st_mtime_ns)for name in(p.RECEIPT,p.MARKER_NAME,p.ORIGIN)}
  p.publish(self.qa,self.a);p.publish(self.qa,self.c)
  self.assertEqual(self.origins(),{self.history(self.a),self.history(self.b)})
  self.assertEqual({name:((old/name).read_bytes(),(old/name).stat().st_ino,(old/name).stat().st_mtime_ns)for name in before},before)
 def test_source_peer_reader_accepts_original_pair_but_not_product_readiness(self):
  from game_companion_modules import _source_receipt
  p.publish(self.qa,self.b);row=_source_receipt(self.history(self.a));self.assertEqual(row['receipt_sha256'],hashlib.sha256(self.a).hexdigest());self.assertEqual(row['producer_compiler_sha256'],self.a[48:80].hex());self.assertEqual(set(row),{'path','receipt_sha256','producer_compiler_sha256','receipt_stamp','marker_stamp'})
 def test_original_compounds_and_metadata_remain_in_original_root_not_copied(self):
  child=self.qa/'fetch-compiler-companions-v1';child.mkdir(mode=0o700);artifact=child/('d'*64+'.befetchc');artifact.write_bytes(b'authored original compound sentinel');artifact.chmod(0o600)
  p.publish(self.qa,self.b);self.assertEqual(artifact.read_bytes(),b'authored original compound sentinel');self.assertFalse((self.history(self.a)/'fetch-compiler-companions-v1'/artifact.name).exists())
 def test_missing_original_marker_is_not_fabricated(self):
  (self.qa/p.MARKER_NAME).unlink()
  with self.assertRaisesRegex(ValueError,'marker missing'):p.publish(self.qa,self.b)
  self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a);self.assertFalse((self.qa/p.MARKER_NAME).exists());self.assertFalse(self.origins())
 def test_bad_original_receipt_or_marker_refuses_and_preserves(self):
  for name,bad in [(p.RECEIPT,b'broken original receipt'),(p.MARKER_NAME,b'broken original marker')]:
   with self.subTest(name=name):
    (self.qa/p.RECEIPT).write_bytes(self.a);(self.qa/p.MARKER_NAME).write_bytes(p.MARKER);(self.qa/name).write_bytes(bad)
    with self.assertRaises(ValueError):p.publish(self.qa,self.b)
    self.assertEqual((self.qa/name).read_bytes(),bad);self.assertFalse(self.origins())
 def test_unsafe_original_file_does_not_change_or_follow_link(self):
  target=self.qa/p.RECEIPT;outside=self.root/'outside';outside.write_bytes(b'preserve outside');target.unlink();target.symlink_to(outside)
  with self.assertRaises(ValueError):p.publish(self.qa,self.b)
  self.assertTrue(target.is_symlink());self.assertEqual(outside.read_bytes(),b'preserve outside');self.assertFalse(self.origins())
 def test_hardlinked_or_wrong_mode_original_is_not_relabelled(self):
  target=self.qa/p.RECEIPT;link=self.root/'linked';os.link(target,link)
  with self.assertRaises(ValueError):p.publish(self.qa,self.b)
  self.assertEqual(target.read_bytes(),self.a);self.assertEqual(link.read_bytes(),self.a);link.unlink();target.chmod(0o644)
  with self.assertRaises(ValueError):p.publish(self.qa,self.b)
  self.assertEqual(target.read_bytes(),self.a);self.assertEqual(stat.S_IMODE(target.stat().st_mode),0o644)
 def test_unsafe_parent_or_root_mode_refuses_without_changes(self):
  for path,mode in [(self.root,0o777),(self.qa,0o755)]:
   with self.subTest(path=path):
    path.chmod(mode)
    with self.assertRaises(ValueError):p.publish(self.qa,self.b)
    self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a);path.chmod(0o700)
 def test_interruption_before_history_commit_does_not_publish_partial_source(self):
  rename=p.os.rename
  def fail(source,*a,**k):
   if str(source).startswith('.fetch-receipt-source-pending-'):raise OSError('authored interruption before origin commit')
   return rename(source,*a,**k)
  with patch.object(p.os,'rename',side_effect=fail),self.assertRaisesRegex(p.PublicationRefused,'authored interruption'):p.publish(self.qa,self.b)
  self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a);self.assertFalse(self.origins());self.assertFalse(list(self.root.glob('.fetch-receipt-source-pending-*')))
 def test_interruption_after_history_commit_preserves_both_and_retry_reuses(self):
  with patch.object(p.os,'replace',side_effect=OSError('authored interruption before current commit')),self.assertRaises(p.PublicationRefused):p.publish(self.qa,self.b)
  old=self.history(self.a);inode=(old/p.RECEIPT).stat().st_ino;self.assertEqual((old/p.RECEIPT).read_bytes(),self.a);self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a)
  p.publish(self.qa,self.b);self.assertEqual((old/p.RECEIPT).stat().st_ino,inode);self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.b)
 def test_bad_or_unsafe_existing_history_is_not_overwritten(self):
  old=self.history(self.a);old.mkdir(mode=0o700);sentinel=old/p.RECEIPT;sentinel.write_bytes(b'bad original evidence');sentinel.chmod(0o600)
  with self.assertRaises((ValueError,OSError)):p.publish(self.qa,self.b)
  self.assertEqual(sentinel.read_bytes(),b'bad original evidence');self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a)
 def test_retained_source_root_cannot_become_mutable_current_root(self):
  p.publish(self.qa,self.b);old=self.history(self.a)
  with self.assertRaisesRegex(ValueError,'immutable'):p.publish(old,self.c)
  self.assertEqual((old/p.RECEIPT).read_bytes(),self.a)
 def test_original_changed_during_snapshot_refuses_current_replace(self):
  writer=p._write_at;changed=self.c
  def mutate(fd,name,data):
   result=writer(fd,name,data)
   if name==p.ORIGIN:(self.qa/p.RECEIPT).write_bytes(changed)
   return result
  with patch.object(p,'_write_at',side_effect=mutate),self.assertRaisesRegex(ValueError,'changed before source'):p.publish(self.qa,self.b)
  self.assertEqual((self.qa/p.RECEIPT).read_bytes(),changed);self.assertFalse(self.origins())
 def test_replaced_root_is_refused_before_any_snapshot_write(self):
  reader=p._read_at;moved=self.root/'moved-original';sentinel=b'preserve replacement'
  def replace(fd,name,limit,**kw):
   value=reader(fd,name,limit,**kw)
   if name==p.RECEIPT:
    self.qa.rename(moved);self.qa.mkdir(mode=0o700);(self.qa/'sentinel').write_bytes(sentinel)
   return value
  with patch.object(p,'_read_at',side_effect=replace),self.assertRaisesRegex(p.PublicationRefused,'directory replaced'):p.publish(self.qa,self.b)
  self.assertEqual((moved/p.RECEIPT).read_bytes(),self.a);self.assertEqual((self.qa/'sentinel').read_bytes(),sentinel);self.assertFalse(self.history(self.a).exists())
 def test_invalid_new_serialized_input_remains_a_real_validation_error(self):
  with self.assertRaises(ValueError)as caught:p.publish(self.qa,b'invalid new source')
  self.assertNotIsInstance(caught.exception,p.PublicationRefused);self.assertEqual((self.qa/p.RECEIPT).read_bytes(),self.a)
 def test_concurrent_overwrites_retain_every_actually_committed_intermediate(self):
  original=p.os.replace;commits=[];start=threading.Barrier(2)
  def record(source,target,**kwargs):
   fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=kwargs['src_dir_fd'])
   with os.fdopen(fd,'rb')as stream:raw=stream.read()
   out=original(source,target,**kwargs);commits.append(raw);return out
  def publish(raw):start.wait(timeout=3);return p.publish(self.qa,raw)
  with patch.object(p.os,'replace',side_effect=record),concurrent.futures.ThreadPoolExecutor(2)as pool:
   futures=[pool.submit(publish,raw)for raw in(self.b,self.c)]
   for future in futures:future.result(timeout=10)
  self.assertEqual(len(commits),2);self.assertEqual(set(commits),{self.b,self.c});self.assertEqual((self.qa/p.RECEIPT).read_bytes(),commits[-1]);self.assertEqual((self.history(self.a)/p.RECEIPT).read_bytes(),self.a);self.assertEqual((self.history(commits[0])/p.RECEIPT).read_bytes(),commits[0]);self.assertEqual(len(self.origins()),2)
if __name__=='__main__':unittest.main()
