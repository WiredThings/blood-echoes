"""Original extraction equivalence, portable stage keys and local failure recovery."""
from pathlib import Path
import ast,hashlib,json,os,shutil,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools'),str(Path(__file__).resolve().parent)]
import game_module_inputs as m
import module_source_products as s
from test_game_module_inputs import ModuleInputs
from run_game_module_contracts import canonical_packet
from test_pipeline_input_completion import layout

class Sources(unittest.TestCase):
 setUp=ModuleInputs.setUp
 def tearDown(self):
  for p in self.game.rglob('*'):
   if p.is_dir():p.chmod(0o700)
  self.game.chmod(0o700);self.tmp.cleanup()
 unit=ModuleInputs.unit
 def store(self,**kw):return s.SourceProducts(self.p/'products',**kw)
 def call(self,store,**kw):
  return m.source_code(kw.get('game',self.game),kw.get('catalog',self.catalog),kw.get('identity',self.identity),kw.get('evidence',self.ev),source_products=store)
 def seed(self):
  with self.store()as store:
   result=self.call(store);self.assertEqual(store.published,1);self.assertEqual(store.decoded,1)
  return result
 def test_reopen_and_unchanged_other_source_view_reuse_original_output(self):
  expected=self.seed();other=self.p/'other-view';shutil.copytree(self.game,other)
  with self.store()as store,patch.object(m,'_decode_source',side_effect=AssertionError('repeated decompression')):
   self.assertEqual(self.call(store),expected);self.assertEqual(self.call(store,game=other),expected)
   self.assertEqual(store.hits,2);self.assertEqual(store.decoded,0);self.assertEqual(store.source_reads,4)
   self.assertGreater(store.source_bytes,0);self.assertFalse(store.report()['native_artifact_authority'])
 def test_actual_container_and_SFO_changes_checked_before_lookup(self):
  self.seed();path=self.game/self.rel;raw=path.read_bytes();stamp=path.stat();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]));os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
  with self.store()as store:
   with self.assertRaises(ValueError):self.call(store)
   self.assertEqual(store.hits,0)
  path.write_bytes(raw);sfo=self.game/'sce_sys/param.sfo';sfo.write_bytes(sfo.read_bytes()+b'changed')
  with self.store()as store:
   with self.assertRaises(ValueError):self.call(store)
   self.assertEqual(store.hits,0)
 def test_other_entry_program_code_or_offset_never_uses_unrelated_row(self):
  self.seed()
  cases=[dict(evidence=dict(self.ev,code_offset=4)),dict(evidence=dict(self.ev,entry='Absent.vpo')),
   dict(evidence=dict(self.ev,source_sha256='f'*64)),dict(identity=dict(self.identity,program_hash='000000000000ffff')),
   dict(identity=dict(self.identity,code_sha256='0'*64))]
  with self.store()as store:
   for case in cases:
    with self.assertRaises(ValueError):self.call(store,**case)
   self.assertEqual(store.hits,0);self.assertEqual(store.published,0)
 def test_changed_decoder_identity_reextracts_without_erasing_previous(self):
  expected=self.seed()
  with self.store(parser='f'*64)as store:
   self.assertEqual(self.call(store),expected);self.assertEqual(store.hits,0);self.assertEqual(store.decoded,1);self.assertEqual(store.count,2)
  with self.store()as store,patch.object(m,'_decode_source',side_effect=AssertionError('old parser product erased')):self.assertEqual(self.call(store),expected)
 def test_corrupt_code_row_recovers_locally_and_preserves_bad_row(self):
  expected=self.seed()
  with self.store()as store:
   store.db.execute("UPDATE sources SET code=?",(b'wrong source',));store.db.commit()
   self.assertEqual(self.call(store),expected);self.assertEqual(store.rejected,1);self.assertEqual(store.decoded,1);self.assertEqual(store.count,2)
   self.assertEqual(store.db.execute('SELECT code FROM sources ORDER BY id').fetchone()[0],b'wrong source')
   self.assertEqual(self.call(store),expected);self.assertEqual(store.hits,1)
 def test_matching_record_checksum_does_not_replace_input_provenance(self):
  expected=self.seed()
  with self.store()as store:
   header,code=store.db.execute('SELECT header,code FROM sources').fetchone();d=json.loads(header);d['proof']['code_offset']=4;raw=s.encoded(d)
   store.db.execute('UPDATE sources SET header=?,sha=?',(raw,hashlib.sha256(raw+code).hexdigest()));store.db.commit()
   self.assertEqual(self.call(store),expected);self.assertEqual(store.rejected,1);self.assertEqual(store.decoded,1)
 def test_matching_record_checksum_still_requires_exact_code_SHA(self):
  expected=self.seed()
  with self.store()as store:
   header,code=store.db.execute('SELECT header,code FROM sources').fetchone();code=code[:-4]+b'xxxx'
   store.db.execute('UPDATE sources SET code=?,sha=?',(code,hashlib.sha256(header+code).hexdigest()));store.db.commit()
   self.assertEqual(self.call(store),expected);self.assertEqual(store.rejected,1);self.assertEqual(store.decoded,1)
 def test_broken_database_is_preserved_and_original_reader_remains_available(self):
  expected=self.seed();path=self.p/'products/source-v1.sqlite';bad=b'broken private database';path.write_bytes(bad)
  with self.store()as store:self.assertEqual(self.call(store),expected);self.assertIsNotNone(store.unavailable)
  self.assertEqual(path.read_bytes(),bad)
 def test_linked_database_and_linked_root_do_not_redirect_writes(self):
  expected=self.seed();root=self.p/'products';path=root/'source-v1.sqlite';saved=root/'preserved.sqlite';path.rename(saved);before=saved.read_bytes();path.symlink_to(saved)
  with self.store()as store:self.assertEqual(self.call(store),expected);self.assertIsNotNone(store.unavailable)
  self.assertEqual(saved.read_bytes(),before);path.unlink();path.symlink_to(root/'missing')
  with self.store()as store:self.assertEqual(self.call(store),expected);self.assertIsNotNone(store.unavailable)
  self.assertFalse((root/'missing').exists())
 def test_replaced_database_during_lookup_refuses_and_uses_original(self):
  expected=self.seed()
  with self.store()as store:
   saved=store.path.with_suffix('.preserved');store.path.rename(saved);store.path.write_bytes(b'replaced')
   self.assertEqual(self.call(store),expected);self.assertIsNotNone(store.unavailable);self.assertEqual(store.path.read_bytes(),b'replaced')
 def test_row_budget_only_disables_publication_not_preparation(self):
  with patch.object(s,'MAX_ROWS',0),self.store()as store:
   self.call(store);self.assertEqual(store.published,0);self.assertEqual(store.decoded,1)
 def test_original_frozen_input_checks_remain_after_source_stage_hit(self):
  self.seed();unit=self.unit();out=self.p/'frozen'
  with self.store()as store,patch.object(m,'_decode_source',side_effect=AssertionError('repeated source extraction')):
   packet=m.freeze_module(stage=unit['stages'][0],profile_reference=unit['profile']['reference'],layout=layout(),game_root=self.game,catalog=self.catalog,static_identity=self.identity,evidence=self.ev,output=out,source_products=store)
   self.assertEqual(canonical_packet(out/'packet.json',self.catalog,source_products=store),packet)
   (out/'spec.bin').write_bytes(b'damaged frozen compiler input')
   with self.assertRaises(ValueError):canonical_packet(out/'packet.json',self.catalog,source_products=store)
 def test_guard_exception_propagates_and_context_closes(self):
  self.seed();calls=[]
  def check():
   calls.append(True)
   if len(calls)>1:raise RuntimeError('original continuous QA stop')
  store=self.store(check=check)
  with self.assertRaisesRegex(RuntimeError,'original continuous'):
   with store:self.call(store)
  self.assertIsNone(store.db)
 def test_parser_identity_excludes_freezer_reporting_and_compiler_plumbing(self):
  before=s.decoder_identity();actual=Path.read_text
  def text(path,*args,**kw):
   result=actual(path,*args,**kw)
   if path.name=='game_module_inputs.py':result=result.replace('def module_constraints(meta):','def module_constraints(meta):\n    unused_reporting_value=42')
   return result
  with patch.object(Path,'read_text',text):self.assertEqual(s.decoder_identity(),before)
  def changed(path,*args,**kw):
   result=actual(path,*args,**kw)
   if path.name=='game_module_inputs.py':result=result.replace("    if package['kind']=='embedded':","    need(True, 'changed decoder gate')\n    if package['kind']=='embedded':")
   return result
  with patch.object(Path,'read_text',changed):self.assertNotEqual(s.decoder_identity(),before)
 def verifier(self):
  from module_product_schedule import ModuleProducts
  for p in self.game.rglob('*'):
   if p.is_file():p.chmod(0o400)
  self.game.chmod(0o500);catalog=self.p/'catalog.json';catalog.write_text(json.dumps(self.catalog));root=self.p/'automatic'/'compiler-A';root.mkdir(parents=True,exist_ok=True)
  return ModuleProducts(root=root,source=self.game,compiler='a'*64,catalog=catalog,check=lambda:None,catalog_value=self.catalog)
 def test_original_readonly_leaf_verifier_removes_repeated_whole_source_reads(self):
  expected=self.seed();verifier=self.verifier()
  with self.store(source_root=self.game,source_current=verifier._current_source)as store,patch.object(m,'checked_bytes',side_effect=AssertionError('duplicate full source read')),patch.object(m,'_decode_source',side_effect=AssertionError('duplicate source decode')):
   for _ in range(9):self.assertEqual(self.call(store),expected)
   self.assertEqual(store.hits,9);self.assertEqual(store.source_reads,0);self.assertEqual(verifier.source_hashes.hashed_files,2)
   self.assertEqual(len(verifier.source_hashes.seen),2)
 def test_leaf_verifier_does_not_hide_same_size_source_mutation_or_other_root(self):
  expected=self.seed();verifier=self.verifier();other=self.p/'other';shutil.copytree(self.game,other)
  with self.store(source_root=self.game,source_current=verifier._current_source)as store:
   self.assertEqual(self.call(store),expected)
   # An unrelated caller root must take original byte checks, even though its
   # old proven decoder output is compatible after those checks succeed.
   with patch.object(store,'source_current',side_effect=AssertionError('wrong source proof root')):self.assertEqual(self.call(store,game=other),expected)
   self.assertEqual(store.source_reads,2)
   p=self.game/self.rel;stamp=p.stat();raw=p.read_bytes();p.chmod(0o600);p.write_bytes(raw[:-1]+bytes([raw[-1]^1]));p.chmod(0o400);os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
   with self.assertRaises(ValueError):self.call(store)
 def two_programs(self):
  from test_game_shader_catalog import shader,binder,wrap
  first=shader();second=shader(0x9876,fill=2);self.raw=first+second;package=wrap(binder(self.raw));(self.game/self.rel).write_bytes(package)
  self.catalog['packages'][0]['sha256']=hashlib.sha256(package).hexdigest();self.ev['source_sha256']=hashlib.sha256(self.raw).hexdigest()
  return dict(identity=dict(self.identity,program_hash='0000000000009876',code_sha256=hashlib.sha256(second[:16]).hexdigest()),evidence=dict(self.ev,code_offset=len(first)))
 def test_one_original_entry_scan_prepares_other_unique_source_without_redecode(self):
  other=self.two_programs();expected=m.source_code(self.game,self.catalog,other['identity'],other['evidence'])
  with self.store()as store:
   self.call(store);self.assertEqual(store.published,2);self.assertEqual(store.decoded,1)
   with patch.object(m,'_decode_source',side_effect=AssertionError('same entry decoded twice')):self.assertEqual(self.call(store,**other),expected)
   self.assertEqual(store.hits,1)
 def test_bulk_candidates_keep_ambiguity_and_source_bounds(self):
  self.two_programs();code,proof=self.call(None);package=self.catalog['packages'][0]
  inputs=m._source_product_inputs(self.catalog['game_identity'],package,(self.game/self.rel).stat().st_size,self.identity,self.ev)
  records=m.orb_metadata(self.raw)['records'];rows=list(s._source_candidates(inputs,self.raw,records+[records[0]],proof))
  self.assertEqual(len(rows),1);self.assertEqual(rows[0][0]['program_hash'],'0000000000009876')
  invalid=[dict(records[0],code_bytes=m.MAX_CODE+4),dict(records[1],code_offset=len(self.raw)+4)]
  self.assertEqual(list(s._source_candidates(inputs,self.raw,invalid,proof)),[])
 def test_interrupted_entry_transaction_cannot_publish_partial_success(self):
  self.two_programs();code,proof=self.call(None);package=self.catalog['packages'][0]
  inputs=m._source_product_inputs(self.catalog['game_identity'],package,(self.game/self.rel).stat().st_size,self.identity,self.ev)
  store=self.store()
  with self.assertRaisesRegex(RuntimeError,'original stop'):
   with store,patch.object(store,'check',side_effect=[None,RuntimeError('original stop')]):store.publish_entry(inputs,self.raw,m.orb_metadata(self.raw)['records'],proof)
  self.assertIsNone(store.db)
  with self.store()as fresh:self.assertEqual(fresh.count,0)
 def test_bulk_budget_retains_original_fallback_and_existing_source(self):
  other=self.two_programs();expected=m.source_code(self.game,self.catalog,other['identity'],other['evidence'])
  with patch.object(s,'MAX_ROWS',1),self.store()as store:
   self.call(store);self.assertEqual(store.published,1)
   self.assertEqual(self.call(store,**other),expected);self.assertGreater(store.bounded_skips,0);self.assertEqual(store.count,1)
 def test_process_container_reuse_binds_full_input_digest_and_evicts_with_bound(self):
  from test_game_shader_catalog import shader,binder,wrap
  raw=wrap(binder(shader()));other=wrap(binder(shader(fill=2)));reference=lambda b:dict(sha256=hashlib.sha256(b).hexdigest())
  with self.store()as store:
   first=store.container(raw,reference(raw),m.dcx,m.bnd4)
   def forbidden(*args):raise AssertionError('confirmed container decoded twice')
   self.assertEqual(store.container(raw,reference(raw),forbidden,forbidden),first);self.assertEqual(store.container_hits,1)
   with patch.object(s,'MAX_LIVE_PAYLOAD',len(first[0])):
    second=store.container(other,reference(other),m.dcx,m.bnd4);self.assertNotEqual(second[0],first[0])
    self.assertEqual(len(store.containers),1);self.assertLessEqual(store.container_bytes,s.MAX_LIVE_PAYLOAD)
    store.container(raw,reference(raw),m.dcx,m.bnd4);self.assertEqual(store.container_decodes,3)
  self.assertEqual(store.container_bytes,0);self.assertEqual(len(store.containers),0)
 def test_bad_container_never_populates_live_decode_cache(self):
  with self.store()as store:
   with self.assertRaises(ValueError):store.container(b'bad',dict(sha256='a'*64),m.dcx,m.bnd4)
   self.assertEqual(store.container_decodes,0);self.assertEqual(len(store.containers),0)
 def test_python_minor_AST_fields_and_docstrings_are_not_decoder_changes(self):
  first=ast.parse('def reader():\n "description one"\n return 1').body[0];second=ast.parse('def reader():\n "description two"\n return 1').body[0]
  self.assertEqual(s._syntax(first),s._syntax(second))
  second.type_params=[];self.assertEqual(s._syntax(first),s._syntax(second))
  changed=ast.parse('def reader():\n return 2').body[0];self.assertNotEqual(s._syntax(first),s._syntax(changed))

if __name__=='__main__':unittest.main()
