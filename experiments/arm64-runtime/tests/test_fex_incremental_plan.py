"""Real launch scheduling with authored captures; no native/game execution."""
from pathlib import Path
import json,struct,unittest
from unittest.mock import patch
from test_fex_launch import Launch
import fex_launch as launch

class IncrementalPlan(Launch):
 def extension_base(self):
  self.doc['preparation_policy']=3
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  for k in launch.EXTEND_PROOF_ENV:self.env[k]='foreign'
  _,env,cold=self.prepare()
  for k in launch.EXTEND_PROOF_ENV:
   self.assertNotIn(k,env)
   self.assertTrue(all(k not in e for _,e in self.calls))
  root=Path(cold['generation']);self.capture(root,[0x200])
  return root,launch.read(root/'ready.json')
 def schedule_fixture(self,root,old,slots):
  # Header and extent only, no native admission or executable contents.
  count=launch.MAX_SHARDS-slots
  index=root/'directory.bin'
  with index.open('wb')as fp:
   fp.write(struct.pack('<8sQ32sQQQ',b'BFXDIR03',4096,bytes.fromhex(old['key']),count,2,1))
   fp.truncate(104+128*count+32+48)
  old['index']=launch.product(index)
  (root/'ready.json').write_text(json.dumps(old))
  return index
 def test_bound_new_producers_and_retain_remainder(self):
  root,old=self.extension_base()
  counts={}
  with patch.object(launch,'capture_entries',return_value=list(range(1024,1152))):
   raw=launch.incremental_plan(root,old,old['static_plan_identity'],{},[],counts=counts,bounded=True)
  self.assertEqual(counts,{'added':64,'pending':64})
  prior=(root/('plan-'+old['plan_sha256']+'.bin')).read_bytes()
  self.assertEqual(len(raw),len(prior)+64*8)
  self.assertEqual(launch.read(root/'ready.json'),old)
 def test_full_capacity_defers_without_acknowledging_capture(self):
  root,old=self.extension_base()
  index=self.schedule_fixture(root,old,0)
  before=set(root.glob('plan-*.bin'))
  for _ in range(2):
   _,env,done=self.prepare()
   self.assertEqual(done['preparation_state'],'capacity-pending')
   self.assertEqual(done['processes']['compiler'],0)
   self.assertTrue(done['capture_deferred'])
   self.assertEqual(done['capture_inventory']['capacity']['added'],1)
   self.assertEqual(launch.read(root/'ready.json'),old)
   self.assertEqual(set(root.glob('plan-*.bin')),before)
   self.assertTrue(all(k not in env for k in launch.EXTEND_PROOF_ENV))
  (root/'repair-requests.bin').write_bytes(bytes(8))
  self.assertEqual(self.prepare()[2]['processes']['compiler'],1)
 def test_worst_case_slots_and_actual_pin(self):
  root,old=self.extension_base()
  for remaining,added,pending in [(80,64,False),(80,65,True),(1,1,False),(1,2,True),(200,65,False)]:
   index=self.schedule_fixture(root,old,remaining)
   self.assertEqual(launch.extension_capacity(index,old,added)is not None,pending)
  index.write_bytes(b'changed')
  with self.assertRaisesRegex(ValueError,'changed'):launch.extension_capacity(index,old,1)
 def test_real_prior_proofs_only_for_exact_extension(self):
  root,old=self.extension_base()
  _,env,done=self.prepare()
  proof=self.calls[-1][1]
  self.assertEqual([proof[k] for k in launch.EXTEND_PROOF_ENV],[old['plan_sha256'],old['index']['sha256']])
  self.assertTrue(all(k not in env for k in launch.EXTEND_PROOF_ENV))
  self.assertEqual(done['processes']['compiler'],1)
 def test_pending_repair_or_index_corruption_excludes_extension(self):
  root,old=self.extension_base()
  (root/'repair-requests.bin').write_bytes(bytes(8))
  self.prepare()
  self.assertTrue(all(k not in self.calls[-1][1]for k in launch.EXTEND_PROOF_ENV))
  self.capture(root,[0x208]);(root/'directory.bin').write_bytes(b'bad')
  self.prepare()
  self.assertTrue(all(k not in self.calls[-1][1]for k in launch.EXTEND_PROOF_ENV))
 def test_mismatched_extension_completion_preserves_original_ready(self):
  root,old=self.extension_base()
  child=self.child
  def mismatch(*args,**kw):
   result=child(*args,**kw)
   result.stdout=json.dumps(dict(json.loads(result.stdout),extension_only=True,base_plan_sha256='0'*64))
   return result
  self.child=mismatch
  with self.assertRaisesRegex(ValueError,'incremental completion'):self.prepare()
  self.assertEqual(launch.read(root/'ready.json'),old)
 def capture(self,root,blocks):
  effective=next((self.data/'fex-preparation/effective').glob('*/cpu-code-manifest.json'))
  manifest=json.loads(effective.read_text());ident=int(manifest['file_id'],16)
  raw=struct.pack('<QIQ',2**64-1,2**32-1,ident)+manifest['source'].encode()+b'\0'
  raw+=b'\0'*((-len(raw))%4)
  raw+=b''.join(struct.pack('<QI',ident,b)for b in blocks)
  path=root/'cpu-code-777.map';path.write_bytes(raw);return path
 def test_known_capture_does_not_reparse_static_catalog_or_run_producer(self):
  _,_,first=self.prepare();root=Path(first['generation']);self.capture(root,[0,8,0x1000])
  with patch.object(launch,'catalog',side_effect=AssertionError('static catalogue reparsed')):
   _,_,result=self.prepare()
  self.assertEqual(result['processes'],dict(export=0,scanner=0,compiler=0))
 def test_new_capture_extends_plan_then_removed_capture_keeps_coverage(self):
  _,_,first=self.prepare();root=Path(first['generation']);capture=self.capture(root,[0x200])
  with patch.object(launch,'catalog',side_effect=AssertionError('static catalogue reparsed')):
   _,_,result=self.prepare();self.assertEqual(result['processes']['compiler'],1)
   record=launch.read(root/'ready.json');plan=root/('plan-'+record['plan_sha256']+'.bin');raw=plan.read_bytes()
   self.assertIn(0x200,struct.unpack('<'+'Q'*((len(raw)-16)//8),raw[16:]))
   capture.unlink();_,_,again=self.prepare()
   self.assertEqual(again['processes']['compiler'],0)
   self.assertEqual(launch.read(root/'ready.json')['plan_sha256'],record['plan_sha256'])
 def test_capture_sidecar_changes_are_not_hidden_by_unchanged_map(self):
  _,_,first=self.prepare();root=Path(first['generation']);capture=self.capture(root,[0])
  self.prepare();capture.with_suffix('.json').write_text('{}')
  with patch.object(launch,'capture_entries',wraps=launch.capture_entries)as parsed:
   self.prepare();self.assertEqual(parsed.call_count,1)
 def test_scanner_change_rechecks_output_without_rebuilding_unchanged_static_plan(self):
  self.prepare();scanner=self.stage/'bbcpu-scan';scanner.write_bytes(b'updated scanner')
  self.doc['scanner']['sha256']=launch.sha(scanner)
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc));native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime']['bbcpu-scan']=self.doc['scanner']['sha256'];(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:
   _,_,result=self.prepare();self.assertEqual(rebuilt.call_count,0);self.assertEqual(result['processes']['scanner'],1);self.assertEqual(result['processes']['compiler'],0)
 def test_corrupt_prior_plan_cannot_be_incrementally_adopted(self):
  _,_,first=self.prepare();root=Path(first['generation']);record=launch.read(root/'ready.json')
  plan=root/('plan-'+record['plan_sha256']+'.bin');plan.write_bytes(b'corrupt')
  self.assertIsNone(launch.incremental_plan(root,record,record['static_plan_identity'],{},[]))
 def test_changed_exclusions_rebuild_plan_even_with_same_native_key(self):
  _,_,first=self.prepare();root=Path(first['generation']);original=self.child
  def changed(argv,**kw):
   result=original(argv,**kw)
   if 'BB_FEX_EXPORT_ROOT'in kw['env']:
    p=Path(kw['env']['BB_FEX_EXPORT_ROOT'])/'effective-input.json';d=json.loads(p.read_text());d['excluded_code_slots']=[[0x1000,32]];p.write_text(json.dumps(d))
   return result
  self.child=changed;self.env['FEX_CHANGED_TEST_INPUT']='1'
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:
   _,_,result=self.prepare();self.assertEqual(rebuilt.call_count,1);self.assertEqual(result['processes']['compiler'],1)
  record=launch.read(root/'ready.json');raw=(root/('plan-'+record['plan_sha256']+'.bin')).read_bytes()
  self.assertEqual(struct.unpack('<QQ',raw[16:]),(0,8))

if __name__=='__main__':unittest.main()
