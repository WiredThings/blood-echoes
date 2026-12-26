"""F3's original small context does not inherit ordinary warm publication rows."""
from pathlib import Path
import copy,json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import quick_restart_preparation as quick
import startup_change_journal as journal
import test_quick_restart_preparation as restart
import test_warm_preparation as warm


def large_records():
 # Model the actual observed 21-row, ~29 KiB warm publication declaration.
 # The rows are scheduling metadata here; no native producer/reader executes.
 return dict(schema=1,kind='verified-static-runtime-records',records=[dict(
  source_packet='/authored/normal/module/'+str(i)+'/'+'a'*900,
  native_key='b'*64,receipt_sha256='c'*64,layout_sha256='d'*64,
  provenance='complete original static runtime publication '+'d'*250)for i in range(21)])

class F3ContextProjection(unittest.TestCase):
 def setUp(self):
  self.f=restart.Restart();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.original=copy.deepcopy(self.f.context)
  self.f.context={**self.f.context,'static_runtime_records':large_records()}
  self.assertEqual(len(self.f.context['static_runtime_records']['records']),21)
  self.assertGreater(len(json.dumps(self.f.context,separators=(',',':')).encode()),29000)
 def test_large_warm_context_publishes_original_five_keys_and_both_readers_resume(self):
  local=self.f.local_env()
  with patch.object(journal,'query',return_value=dict(schema=1,author='accepted local artifact journal')),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(self.f.publish(local_environment=local))
   path=quick._path(self.f.gpu,self.f.bound());saved=json.loads(path.read_text())
   self.assertEqual(saved['context'],self.original)
   self.assertEqual(set(saved['context']),set(quick._STATIC_CONTEXT_FIELDS))
   self.assertLessEqual(path.stat().st_size,16384)
   with patch.object(quick,'checked_bytes',wraps=quick.checked_bytes)as reads:
    self.assertEqual(self.f.early(),local)
    result=self.f.resume();self.assertEqual(result['status'],'same-supervisor-f3-schedule-reused')
   hint_reads=[call for call in reads.call_args_list if Path(call.args[0])==path]
   self.assertEqual(len(hint_reads),2)
   self.assertTrue(all(call.kwargs['limit']==16384 for call in hint_reads))
  self.assertIn('static_runtime_records',self.f.context)
  self.assertEqual(len(self.f.context['static_runtime_records']['records']),21)
 def test_missing_or_damaged_consumed_fields_cannot_publish_a_hint(self):
  full=copy.deepcopy(self.f.context)
  for field in quick._STATIC_CONTEXT_FIELDS:
   with self.subTest(missing=field):
    self.f.context={k:v for k,v in full.items()if k!=field}
    self.assertFalse(self.f.publish())
   with self.subTest(damaged=field):
    self.f.context={**full,field:str(self.f.root/'missing')if field in('generation','game_root')else'0'*64}
    self.assertFalse(self.f.publish())
  self.assertFalse(quick._path(self.f.gpu,self.f.bound()).exists())
 def test_corrupt_static_context_after_publication_still_rejects_actual_f3_resume(self):
  self.assertTrue(self.f.publish());path=quick._path(self.f.gpu,self.f.bound());saved=json.loads(path.read_text())
  for field in quick._STATIC_CONTEXT_FIELDS:
   for missing in(True,False):
    changed=copy.deepcopy(saved)
    if missing:del changed['context'][field]
    else:changed['context'][field]=str(self.f.root/'missing')if field in('generation','game_root')else'0'*64
    path.write_text(json.dumps(changed))
    with self.subTest(field=field,missing=missing):self.assertIsNone(self.f.resume())
  self.assertEqual(self.f.calls,[])
 def test_ordinary_warm_schedule_keeps_complete_publication_records(self):
  w=warm.Warm();w.setUp();self.addCleanup(w.doCleanups)
  context={**w.f.context,'static_runtime_records':large_records()};before=copy.deepcopy(context)
  self.assertTrue(w.publish(context=context));loaded=w.load();self.assertIsNotNone(loaded)
  self.assertEqual(loaded['context'],before)
  self.assertIsNotNone(w.resume(loaded));self.assertEqual(loaded['context'],before)
  disk=json.loads(quick._warm_path(w.f.gpu,quick.warm_binding(w.bound)).read_text())['body']
  self.assertEqual(disk['context'],before)

if __name__=='__main__':unittest.main()
