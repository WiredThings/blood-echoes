"""Bounded history maintenance, never a replacement for product admission."""
from pathlib import Path
import copy,hashlib,json,os,sys,tempfile,unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import quick_restart_preparation as q
import startup_change_journal as journal
import test_warm_preparation as fixtures

def token(**changes):
 return dict(dict(schema=1,complete=True,pins={'root':[1,2,3,4,5,'volume','/']},
     cursor=10,next_cursor=20,events=[[1,11,0,'old'],[1,20,0,'boundary'],[1,21,0,'racing']],code_roots=False),**changes)

class Checkpoint(unittest.TestCase):
 def test_keep_boundary_and_racing_events_without_mutating_original(self):
  old=token();before=copy.deepcopy(old);new=journal.checkpoint(old)
  self.assertEqual(new['cursor'],20);self.assertEqual(new['events'],old['events']);self.assertNotIn('next_cursor',new);self.assertEqual(old,before)
 def test_legacy_missing_incomplete_or_malformed_query_cannot_advance(self):
  for value in (None,{},token(schema=True),token(complete=False),token(pins=None),token(next_cursor=None),token(next_cursor=9),token(next_cursor=True),token(events=[{}]),token(events=[[1,0,0,'invalid']])):
   self.assertIsNone(journal.checkpoint(value),value)
 def test_exact_journal_dispatch_change_keeps_compilation_contract(self):
  current=hashlib.sha256(Path(journal.__file__).read_bytes()).hexdigest()
  self.assertIn(current,q.REVIEWED_JOURNAL_SCHEDULE_ALIASES)
  old=q.REVIEWED_JOURNAL_SCHEDULE_ALIASES[current]
  self.assertEqual(q._gpu_tool_identity('startup_change_journal.py',current),old)
  self.assertEqual(q._gpu_tool_identity('startup_change_journal.py','e'*64),'e'*64)
  self.assertEqual(q._gpu_tool_identity('compiler.py',current),current)

class PrivateHistory(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.tmp.cleanup);self.gpu=Path(self.tmp.name).resolve();(self.gpu/'automatic-game-inputs').mkdir(mode=0o700)
  value={'authored':'binding'};self.binding=dict(value=value,identity=q.digest(value))
  self.saved=dict(binding=self.binding,products=dict(scope=dict(roots=['/authored']),files={'/authored/input':['file','authored']},journal=token()))
  self.sha='a'*64;self.path=q._history_path(self.gpu,self.saved)
 def remember(self):return q._remember_product_history(self.gpu,self.saved,self.sha)
 def restore(self,**changes):
  saved=copy.deepcopy(self.saved);saved.update(changes);q._restore_product_history(self.gpu,saved,self.sha);return saved
 def write_body(self,body):q.write_json(self.path,dict(body=body,sha256=q.digest(body)))
 def test_small_checkpoint_does_not_rewrite_inventory_and_unchanged_hint_is_not_rewritten(self):
  original=q._warm_path(self.gpu,self.binding);original.write_text('authored inventory');before=original.stat().st_mtime_ns
  self.assertTrue(self.remember());self.assertLess(self.path.stat().st_size,4096);stamp=self.path.stat().st_mtime_ns
  self.assertTrue(self.remember());self.assertEqual(self.path.stat().st_mtime_ns,stamp);self.assertEqual(original.stat().st_mtime_ns,before)
  restored=self.restore();self.assertEqual(restored['products']['journal']['cursor'],20)
 def test_bad_checksum_missing_symlink_or_public_hint_does_not_replace_original_proof(self):
  original=self.saved['products']['journal']
  self.assertEqual(self.restore()['products']['journal'],original)
  self.assertTrue(self.remember());self.path.write_text('{}');self.assertEqual(self.restore()['products']['journal'],original)
  self.path.unlink();target=self.gpu/'target';target.write_text('preserved');self.path.symlink_to(target)
  self.assertFalse(self.remember());self.assertEqual(self.restore()['products']['journal'],original);self.assertEqual(target.read_text(),'preserved')
  self.path.unlink();self.assertTrue(self.remember());self.path.chmod(0o644);self.assertEqual(self.restore()['products']['journal'],original)
 def test_reference_scope_schema_policy_pins_and_regressing_cursor_cannot_replace_proof(self):
  self.assertTrue(self.remember());body=json.loads(self.path.read_text())['body'];original=self.saved['products']['journal']
  variants=[dict(body,inventory='b'*64),dict(body,scope='b'*64),dict(body,schema=True),dict(body,kind='unknown')]
  variants += [dict(body,journal=dict(body['journal'],**change))for change in ({'pins':{}},{'cursor':9},{'code_roots':True},{'events':None})]
  for variant in variants:
   self.write_body(variant);self.assertEqual(self.restore()['products']['journal'],original,variant)
 def test_other_nominal_selection_shares_exact_product_inventory_confirmation(self):
  self.assertTrue(self.remember());other=copy.deepcopy(self.saved);other['binding']=dict(value={'different':'Mod recipe'},identity='b'*64)
  self.assertEqual(q._history_path(self.gpu,other),self.path)
  q._restore_product_history(self.gpu,other,'c'*64);self.assertEqual(other['products']['journal']['cursor'],20)
  other=copy.deepcopy(self.saved);other['products']['files']['/authored/input']=['file','different immutable inventory']
  self.assertNotEqual(q._history_path(self.gpu,other),self.path)
  q._restore_product_history(self.gpu,other,self.sha);self.assertEqual(other['products']['journal']['cursor'],10)
 def test_no_watermark_or_invalid_digest_cannot_publish(self):
  self.saved['products']['journal'].pop('next_cursor');self.assertFalse(self.remember());self.assertFalse(self.path.exists())
  self.saved['products']['journal']=token();self.assertFalse(q._remember_product_history(self.gpu,self.saved,'invalid'));self.assertFalse(self.path.exists())

class CommitBoundary(unittest.TestCase):
 def setUp(self):
  self.h=fixtures.Warm();self.h.setUp();self.addCleanup(self.h.doCleanups);self.assertTrue(self.h.publish());self.saved=self.h.load();self.assertIsNotNone(self.saved)
 def test_checkpoint_published_only_after_original_resume_success(self):
  with patch.object(q,'_remember_product_history',return_value=True)as remember:
   self.assertIsNotNone(self.h.resume(self.saved));remember.assert_called_once()
 def test_capture_failure_product_change_or_protection_never_publishes_checkpoint(self):
  with patch.object(q,'_remember_product_history')as remember:
   self.assertIsNone(self.h.resume(self.saved,configure_capture=lambda **kw:dict(capture_environment={})));remember.assert_not_called()
   (self.h.cache/'pso.bin').write_bytes(b'changed actual product');self.assertIsNone(self.h.resume(self.saved));remember.assert_not_called()
   with self.assertRaisesRegex(RuntimeError,'original protection'):
    self.h.resume(self.saved,check=lambda:(_ for _ in()).throw(RuntimeError('original protection')))
   remember.assert_not_called()

@unittest.skipUnless(sys.platform=='darwin','real Darwin journal')
class NativeCheckpoint(unittest.TestCase):
 def test_repeated_changed_and_unchanged_intervals_keep_later_rewrites_visible(self):
  with tempfile.TemporaryDirectory(dir='/private/tmp')as tmp:
   root=Path(tmp).resolve();source=root/'file';source.write_bytes(b'initial');old=journal.query([root]);self.assertIsNotNone(old)
   for index in range(5):
    source.write_bytes(str(index).encode());current=journal.query([root],old);self.assertIsNotNone(current);self.assertFalse(current['unchanged'])
    # This fixture explicitly accepts its own authored write, as the original
    # product verifier must do before calling checkpoint in production.
    compact=journal.checkpoint(current);self.assertIsNotNone(compact);self.assertGreaterEqual(compact['cursor'],old['cursor'])
    stable=journal.query([root],compact);self.assertIsNotNone(stable)
    # A delayed event is conservatively a change, never a false clean claim.
    old=journal.checkpoint(stable);self.assertIsNotNone(old)
   before=source.stat();source.write_bytes(b'different');os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns))
   self.assertFalse(journal.unchanged(old,[root]))

if __name__=='__main__':unittest.main()
