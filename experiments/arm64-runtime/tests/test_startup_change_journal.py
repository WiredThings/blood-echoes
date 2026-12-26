from pathlib import Path
import base64,copy,hashlib,json,os,subprocess,sys,tempfile,time,unittest,zlib
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import startup_change_journal as journal
from incremental_file_hashes import Hashes,stat_stamp
from launcher_game_catalog import file_sha

class QueryBoundary(unittest.TestCase):
 def test_root_union_keeps_siblings_and_path_component_boundaries(self):
  self.assertEqual(journal.stream_roots(dict.fromkeys(['/a','/a/b','/a/b/c','/ab','/other'],1)),['/a','/ab','/other'])
  self.assertEqual(journal.stream_roots({'/a':1,'/a/b':2,'/a/b/c':2,'/ab':1}),['/a','/a/b','/ab'])
 def test_failure_timeout_incomplete_and_oversize_are_not_clean(self):
  for result in [subprocess.CompletedProcess([],65,b''),subprocess.CompletedProcess([],0,b'{}'),subprocess.CompletedProcess([],0,b'X'),subprocess.CompletedProcess([],0,b'X'*(journal.MAX_MESSAGE+1))]:
   with patch.object(journal.subprocess,'run',return_value=result):self.assertIsNone(journal.query(['/private/tmp']))
  with patch.object(journal.subprocess,'run',side_effect=subprocess.TimeoutExpired('native',5)):self.assertIsNone(journal.query(['/private/tmp']))
  self.assertFalse(journal.unchanged(None,['/private/tmp']))
 def test_no_clean_claim_without_explicit_native_result(self):
  with patch.object(journal,'query',return_value=dict(schema=1,complete=True,unchanged=False)):
   self.assertFalse(journal.unchanged({},['/private/tmp']))
 def test_token_must_not_bypass_hint_digest(self):
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp).resolve();src=root/'data';src.write_bytes(b'content');hint=root/'h.json'
   h=Hashes(hint,'scope',hasher=file_sha);h.get(src);h.publish()
   row=json.loads(hint.read_text());row['body']['journal']={'tampered':True};hint.write_text(json.dumps(row))
   with patch.object(journal,'unchanged',return_value=True):h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[root])
   self.assertFalse(h.journal_valid);self.assertEqual(h.receipt_status,'invalid')

class CompleteHistoryEncoding(unittest.TestCase):
 def rows(self,count=57702):
  prefix='Users/Shared/authored-prototype/state/gpu/automatic-game-inputs/source-views/'+('a'*64)+'/view/dvdroot_ps4/map/m29_20_00_00/'
  return [[7,100000+i,0x410000,prefix+f'm29_{i%28851:05d}_00.nva.dcx']for i in range(count)]
 def token(self,rows=None):
  schema,events=journal.stored_events(self.rows()if rows is None else rows)
  return dict(schema=schema,complete=True,pins={},cursor=1,next_cursor=999999,events=events,code_roots=False)
 def test_real_scale_retains_every_distinct_old_id_and_path_in_order_within_wire_budget(self):
  rows=self.rows();token=self.token(rows)
  self.assertEqual(token['schema'],2);self.assertGreater(len(json.dumps(rows)),journal.MAX_MESSAGE)
  self.assertLess(len(json.dumps(token)),journal.MAX_MESSAGE)
  self.assertEqual(journal.event_rows(json.loads(json.dumps(token))),rows)
  self.assertEqual(len({tuple(row)for row in journal.event_rows(token)}),57702)
  self.assertEqual(rows[0][3],rows[28851][3]);self.assertNotEqual(rows[0][1],rows[28851][1])
 def test_old_small_schema_and_encoded_checkpoint_preserve_exact_overlap(self):
  rows=self.rows(2);token=self.token(rows);self.assertEqual(token['schema'],1);self.assertEqual(token['events'],rows)
  token=self.token();before=copy.deepcopy(token);saved=journal.checkpoint(token)
  self.assertEqual(token,before);self.assertEqual(saved['cursor'],token['next_cursor'])
  self.assertEqual(saved['schema'],2);self.assertEqual(saved['events'],token['events'])
  self.assertEqual(journal.event_rows(saved),journal.event_rows(token))
 def test_corrupt_truncated_trailing_and_misdeclared_encoded_histories_are_rejected(self):
  token=self.token(self.rows(1000));variants=[]
  for field,value in [('count',False),('count',1001),('bytes',False),('bytes',journal.MAX_EVENT_JSON_BYTES+1),('sha256','0'*64),('data','!'),('encoding','future-codec')]:
   t=copy.deepcopy(token);t['events'][field]=value;variants.append(t)
  compressed=base64.b64decode(token['events']['data'])
  for blob in(compressed[:-1],compressed+b'trailing',b'not-zlib'):
   t=copy.deepcopy(token);t['events']['data']=base64.b64encode(blob).decode();variants.append(t)
  t=copy.deepcopy(token);t['events']['unknown']='extension';variants.append(t)
  for value in variants:
   with self.subTest(value=str(value['events'])[:80]):
    with self.assertRaises((ValueError,TypeError)):journal.event_rows(value)
    self.assertIsNone(journal.checkpoint(value))
 def test_expansion_is_bounded_before_json_and_count_or_path_overflow_is_not_truncated(self):
  token=self.token(self.rows(1000));raw=b' '*1000000
  token['events'].update(bytes=2,sha256=hashlib.sha256(raw).hexdigest(),data=base64.b64encode(zlib.compress(raw)).decode())
  with self.assertRaises(ValueError):journal.event_rows(token)
  with self.assertRaises(ValueError):journal.stored_events([[7,1,0,'x']]*(journal.MAX_EVENTS+1))
  with self.assertRaises(ValueError):journal.stored_events([[7,1,0,'x'*16385]])
  with patch.object(journal,'MAX_PATH_BYTES',10):
   with self.assertRaises(ValueError):journal.stored_events([[7,1,0,'x'*11]])
 def test_non_ascii_and_surrogate_paths_roundtrip_without_normalization(self):
  rows=[[7,i+1,0x410000,'/authored/汉化/é/'+chr(0xdcff)+str(i)]for i in range(1000)]
  self.assertEqual(journal.event_rows(self.token(rows)),rows)
 def test_query_validates_encoded_payload_before_accepting_native_unchanged(self):
  token=self.token(self.rows(1000));token['unchanged']=True
  def run(value):return subprocess.CompletedProcess([],0,json.dumps(value).encode())
  with patch.object(journal.subprocess,'run',return_value=run(token)):
   self.assertEqual(journal.query(['/private/tmp']),token)
  token['events']['sha256']='0'*64
  with patch.object(journal.subprocess,'run',return_value=run(token)):
   self.assertIsNone(journal.query(['/private/tmp']));self.assertFalse(journal.unchanged({},['/private/tmp']))

@unittest.skipUnless(sys.platform=='darwin','Darwin FSEvents integration')
class NativeChanges(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()/'source';self.root.mkdir();self.source=self.root/'file';self.source.write_bytes(b'content')
 def token(self):
  result=journal.query([self.root]);self.assertIsNotNone(result,'native history/volume must be available in this test');return result
 def test_stable_and_immediate_same_size_rewrite_with_restored_mtime(self):
  token=self.token();self.assertTrue(journal.unchanged(token,[self.root]));before=self.source.stat();self.source.write_bytes(b'CONTENT');os.utime(self.source,ns=(before.st_atime_ns,before.st_mtime_ns));self.assertFalse(journal.unchanged(token,[self.root]))
 def test_nested_addition_and_removal(self):
  folder=self.root/'nested';folder.mkdir();token=self.token();(folder/'new').write_bytes(b'new');self.assertFalse(journal.unchanged(token,[self.root]));token=self.token();(folder/'new').unlink();self.assertFalse(journal.unchanged(token,[self.root]))
 def test_root_inode_replacement_and_symlink_are_not_clean(self):
  token=self.token();other=self.root/'elsewhere';other.mkdir();link=self.root/'alias';link.symlink_to(other,target_is_directory=True);self.assertFalse(journal.unchanged(token,[link]))
  original=self.root/'original';original.mkdir();token=journal.query([original]);self.assertIsNotNone(token);original.rename(self.root/'old');original.mkdir();self.assertFalse(journal.unchanged(token,[original]))
 def test_multiple_roots_detect_changes_in_each(self):
  other=self.root.parent/'other';other.mkdir();roots=[self.root,other];token=journal.query(roots);self.assertIsNotNone(token);self.assertTrue(journal.unchanged(token,roots));(other/'new').write_bytes(b'new');self.assertFalse(journal.unchanged(token,roots));token=journal.query(roots);self.assertIsNotNone(token);self.source.write_bytes(b'changed');self.assertFalse(journal.unchanged(token,roots))
 def test_four_sibling_streams_detect_each_root_and_reject_last_root_replacement(self):
  roots=[self.root]
  for name in ('two','three','four'):
   p=self.root.parent/name;p.mkdir();roots.append(p)
  token=journal.query(roots);self.assertIsNotNone(token)
  for i,root in enumerate(roots):
   (root/'leaf').write_bytes(str(i).encode());self.assertFalse(journal.unchanged(token,roots))
   token=journal.query(roots);self.assertIsNotNone(token)
  last=roots[-1];last.rename(self.root.parent/'retained-four');last.mkdir()
  self.assertFalse(journal.unchanged(token,roots))
 def test_nested_roots_keep_independent_pins_and_detect_each_change(self):
  child=self.root/'nested';child.mkdir();leaf=child/'file';leaf.write_bytes(b'child');roots=[self.root,child]
  token=journal.query(roots);self.assertIsNotNone(token);self.assertEqual(set(token['pins']),{str(p)for p in roots});self.assertTrue(journal.unchanged(token,roots))
  leaf.write_bytes(b'CHILD');self.assertFalse(journal.unchanged(token,roots))
  token=journal.query(roots);self.assertIsNotNone(token);self.source.write_bytes(b'CONTENT');self.assertFalse(journal.unchanged(token,roots))
  token=journal.query(roots);self.assertIsNotNone(token);child.rename(self.root/'old');child.mkdir();self.assertFalse(journal.unchanged(token,roots))
 def test_nested_root_tokens_work_with_original_separate_streams(self):
  child=self.root/'nested';child.mkdir();leaf=child/'file';leaf.write_bytes(b'child');roots=[str(self.root),str(child)]
  with patch.object(journal,'stream_roots',side_effect=lambda devices:list(devices)):
   original=journal._native(roots,None)
   # A fast empty replay can finish before fixture creation reaches fseventsd.
   # Require BOTH authored file creations AND writes to be acknowledged, then a clean
   # interval. Never turn a not-yet-delivered write into an unchanged fixture.
   expected={str(p).lstrip('/')for p in (self.source,leaf)}
   deadline=time.monotonic()+3
   while time.monotonic()<deadline:
    original=journal._native(roots,original)
    if original['unchanged']and expected<={row[3]for row in journal.event_rows(original)if row[2]&0x1100==0x1100}:break
   self.assertTrue(original['unchanged'],'original fixture history did not settle')
   self.assertLessEqual(expected,{row[3]for row in journal.event_rows(original)if row[2]&0x1100==0x1100},'fixture create/modify events not yet acknowledged')
  current=journal.query(roots,original);self.assertIsNotNone(current);self.assertTrue(current['unchanged'], repr(dict(old=journal.event_rows(original),new=journal.event_rows(current))));self.assertEqual(current['pins'],original['pins'])
  with patch.object(journal,'stream_roots',side_effect=lambda devices:list(devices)):
   self.assertTrue(journal._native(roots,current)['unchanged'])
  leaf.write_bytes(b'CHILD');self.assertFalse(journal.unchanged(original,roots))
  with patch.object(journal,'stream_roots',side_effect=lambda devices:list(devices)):
   self.assertFalse(journal._native(roots,current)['unchanged'])
 def test_code_root_policy_is_explicit_and_not_reusable_as_data_proof(self):
  token=journal.query([self.root],code_roots=True);self.assertIsNotNone(token);self.assertTrue(token['code_roots']);self.assertTrue(journal.unchanged(token,[self.root],code_roots=True));self.assertFalse(journal.unchanged(token,[self.root]))
 def test_root_owned_code_supported_without_relaxing_data_roots(self):
  root=Path('/usr/bin').resolve();self.assertEqual(root.stat().st_uid,0);self.assertIsNone(journal.query([root]));token=journal.query([root],code_roots=True);self.assertIsNotNone(token);self.assertTrue(journal.unchanged(token,[root],code_roots=True))
 def test_warm_get_and_verify_do_not_stat_each_source(self):
  hint=self.root.parent/(self.root.name+'-hint.json');self.addCleanup(lambda:hint.unlink(missing_ok=True))
  h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root]);want=h.get(self.source);h.publish();h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root]);self.assertTrue(h.journal_valid)
  with patch('incremental_file_hashes.stamp',side_effect=AssertionError('per-file stat on unchanged journal')):
   self.assertEqual(h.get(self.source),want);h.verify()
 def test_change_between_lookup_and_use_forces_original_stamp_check(self):
  hint=self.root.parent/(self.root.name+'-hint.json');self.addCleanup(lambda:hint.unlink(missing_ok=True))
  h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root]);h.get(self.source);h.publish();h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root]);self.assertTrue(h.journal_valid);h.get(self.source);self.source.write_bytes(b'CHANGED')
  with self.assertRaisesRegex(ValueError,'changed during'):h.verify()
 def test_cloning_known_source_rechecks_only_its_metadata_without_reading_bytes(self):
  from launcher_source_view import clone
  hint=self.root.parent/'hashes.json';h=Hashes(hint,'clone-source',hasher=file_sha,watch_roots=[self.root]);want=h.get(self.source);h.publish();before=stat_stamp(self.source.stat())
  clone(self.source,self.root.parent/'outside-clone');self.assertEqual(stat_stamp(self.source.stat()),before)
  changed=journal.query([self.root],h.journal_token);self.assertIsNotNone(changed);self.assertFalse(changed['unchanged'])
  h=Hashes(hint,'clone-source',hasher=lambda *_:self.fail('registered clone source rehashed'),watch_roots=[self.root],recheck_events=True)
  self.assertTrue(h.journal_valid);self.assertEqual(h.get(self.source),want);h.verify();self.assertEqual(h.report()['journal_rechecked_files'],1)
 def test_registered_event_recheck_does_not_admit_new_nodes_or_changed_source(self):
  hint=self.root.parent/'hashes.json';h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root]);h.get(self.source);h.publish()
  unknown=self.root/'new';unknown.write_bytes(b'new input')
  h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root],recheck_events=True);self.assertFalse(h.journal_valid)
  unknown.unlink();before=self.source.stat();self.source.write_bytes(b'CONTENT');os.utime(self.source,ns=(before.st_atime_ns,before.st_mtime_ns))
  h=Hashes(hint,'scope',hasher=file_sha,watch_roots=[self.root],recheck_events=True);self.assertFalse(h.journal_valid)

if __name__=='__main__':unittest.main()
