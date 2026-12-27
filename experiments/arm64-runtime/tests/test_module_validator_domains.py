"""Generic versus typed validator scopes and read-only schema3 migration."""
from pathlib import Path
import hashlib,json,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import module_product_schedule as s
import test_module_product_schedule as fixture
import test_module_admission_domains as historical

class Domains(unittest.TestCase):
 setUp=fixture.Products.setUp
 tearDown=fixture.Products.tearDown
 # Only the exact historical validator set can adopt schema 3 directly.
 # Exercise the live reader separately, with no substitutions.
 legacy_reader=historical.Domains.create
 create=fixture.Products.create
 def test_live_reader_does_not_adopt_legacy_shortcuts(self):
  _,current=self.old()
  live=self.create()
  self.assertFalse(live.reuse_native('generic-module',self.entry,current))
  self.assertIsNone(live.packet(self.uid,self.entry))
 def old(self,change=None,kind='generic-module'):
  p=self.legacy_reader();current=dict(spec='authored complete spec')
  paths=[self.packet,self.case/'input/spec.bin',self.case/'output/result.json',self.case/'output/module.spv']
  attempt=p.begin_native(kind,self.entry,current,paths);self.assertTrue(p.record_native(attempt));p.record(self.uid,self.entry)
  binding=dict(schema=3,compiler=p.binding['compiler'],validators={**s.PREVIOUS_V4_VALIDATORS,
   'module_product_schedule.py':s.LEGACY_V3_READER_SHA256,'game_companion_modules.py':'a'*64})
  if change:change(binding)
  body=dict(binding=binding,verified=p.verified,native_verified=p.native_verified)
  path=p.root.parent/('module-products-'+p.binding['compiler']+'-'+s.digest(binding)+'.json')
  path.write_text(json.dumps(dict(body=body,sha256=s.digest(body))));path.chmod(0o600)
  return path,current
 def test_known_legacy_generic_read_set_migrates_only_after_current_checks(self):
  path,current=self.old();before=path.read_bytes();stamp=path.stat()
  p=self.legacy_reader();self.assertTrue(p.reuse_native('generic-module',self.entry,current));self.assertEqual(p.legacy_reads,1)
  self.assertTrue(p.publish());self.assertEqual(path.read_bytes(),before);self.assertEqual(path.stat(),stamp)
  q=self.legacy_reader()
  with patch.object(Path,'glob',side_effect=AssertionError('ordinary hit must not scan historical ledgers')):
   self.assertTrue(q.reuse_native('generic-module',self.entry,current))
  self.assertFalse(q.legacy_loaded)
 def test_legacy_source_packet_proof_retains_frozen_input_validation(self):
  path,_=self.old();before=path.read_bytes();p=self.legacy_reader();self.assertIsNotNone(p.packet(self.uid,self.entry))
  (self.case/'input/spec.bin').write_bytes(b'damaged')
  with self.assertRaises(ValueError):self.legacy_reader().packet(self.uid,self.entry)
  self.assertEqual(path.read_bytes(),before)
 def test_each_actual_semantic_validator_change_refuses_legacy(self):
  for name in s.PREVIOUS_V4_VALIDATORS:
   self.old(lambda b:b['validators'].__setitem__(name,'0'*64))
   p=self.legacy_reader();self.assertFalse(p.reuse_native('generic-module',self.entry,dict(spec='authored complete spec')))
   self.assertEqual(p.legacy_reads,0)
 def test_unknown_reader_and_protocol_and_damaged_envelope_refuse_legacy(self):
  path,current=self.old(lambda b:b['validators'].__setitem__('module_product_schedule.py','0'*64))
  self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current));path.unlink()
  path,current=self.old()
  with patch.object(s,'READER_PROTOCOL','author-unknown-protocol'):
   self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current))
  saved=json.loads(path.read_text());saved['sha256']='0'*64;path.write_text(json.dumps(saved));path.chmod(0o600)
  self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current))
 def test_changed_native_file_or_source_epoch_still_refuses_legacy(self):
  path,current=self.old();before=path.read_bytes();(self.case/'output/module.spv').write_bytes(b'damaged')
  self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current));self.assertEqual(path.read_bytes(),before)
  path.unlink();self.old();self.history=False
  self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current))
 def test_typed_and_inventory_rows_never_reuse_generic_legacy_domain(self):
  for kind in ('typed-module','typed-inventory'):
   self.old(kind=kind);p=self.legacy_reader()
   self.assertFalse(p.reuse_native(kind,self.entry,dict(spec='authored complete spec')))
   self.assertFalse(p.legacy_loaded)
 def test_missing_or_partial_legacy_body_and_byte_budget_do_not_register_success(self):
  path,current=self.old();body=json.loads(path.read_text())['body'];body.pop('verified')
  path.write_text(json.dumps(dict(body=body,sha256=s.digest(body))));path.chmod(0o600)
  p=self.legacy_reader();self.assertFalse(p.reuse_native('generic-module',self.entry,current));self.assertFalse(p.publish())
  path.unlink();path,current=self.old()
  with patch.object(s,'MAX_RECEIPT',path.stat().st_size-1):
   self.assertFalse(self.legacy_reader().reuse_native('generic-module',self.entry,current))
 def test_typed_source_edit_preserves_generic_namespace_and_rechecks_typed(self):
  p=self.create();current=dict(spec='current');paths=[self.packet,self.case/'output/result.json']
  for kind in ('generic-module','typed-module','typed-inventory'):
   self.assertTrue(p.record_native(p.begin_native(kind,self.entry,current,paths)))
  self.assertTrue(p.publish());actual=s.file_sha
  def changed(path,*args,**kw):return ('f'*64,None)if Path(path).name=='game_companion_modules.py'else actual(path,*args,**kw)
  with patch.object(s,'file_sha',side_effect=changed):
   q=self.create();self.assertEqual(p.path,q.path);self.assertEqual(p.binding,q.binding)
   self.assertTrue(q.reuse_native('generic-module',self.entry,current))
   self.assertFalse(q.reuse_native('typed-module',self.entry,current));self.assertFalse(q.reuse_native('typed-inventory',self.entry,current))
   self.assertTrue(q.publish());body=json.loads(q.path.read_text())['body']
   self.assertEqual(len(body['native_verified']),1);self.assertEqual(body['producer']['typed_validator_sha256'],'f'*64)
 def test_reader_reporting_source_is_provenance_not_a_validator(self):
  p=self.create();actual=s.file_sha
  def changed(path,*args,**kw):return ('f'*64,None)if Path(path).name=='module_product_schedule.py'else actual(path,*args,**kw)
  with patch.object(s,'file_sha',side_effect=changed):
   q=self.create();self.assertEqual(p.binding,q.binding);self.assertNotEqual(p.producer,q.producer)

if __name__=='__main__':unittest.main()
