"""Owned-source replay boundary controls; authored data, no native/game execution."""
from pathlib import Path
import hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import game_companion_modules as c
from complete_pipeline_inputs import file_sha

class CurrentTargets(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name).resolve();self.case=self.root/'case';(self.case/'input').mkdir(parents=True)
  self.spec=b'authored complete specialization\x00\xff';self.sha=hashlib.sha256(self.spec).hexdigest()
  self.raw=b'authored metadata prefix'+self.spec+b'untouched metadata tail';self.meta=self.root/'current.meta';self.meta.write_bytes(self.raw)
  self.target={self.sha:dict(path=str(self.meta),sha256=file_sha(self.meta))}
  self.decoded=({},dict(specialization=dict(offset=len(b'authored metadata prefix'),bytes=len(self.spec),sha256=self.sha)))
 def freeze(self,target=None):
  with patch.object(c,'metadata_sections',return_value=self.decoded):
   return c.freeze_target_specs(self.target if target is None else target,self.case,dict(native_layout={}))
 def test_current_complete_spec_is_copied_without_rewriting_source(self):
  refs=self.freeze();self.assertEqual(len(refs),1);self.assertEqual(Path(refs[0]['path']).read_bytes(),self.spec)
  self.assertEqual(refs[0]['sha256'],self.sha);self.assertEqual(self.meta.read_bytes(),self.raw)
 def test_changed_actual_metadata_does_not_reuse_declared_target_identity(self):
  self.meta.write_bytes(self.raw+b'changed')
  with self.assertRaises(ValueError):self.freeze()
  self.assertEqual(list((self.case/'input').iterdir()),[])
 def test_decoded_full_spec_identity_is_required_before_publication(self):
  with self.assertRaisesRegex(ValueError,'exact target spec'):self.freeze({'f'*64:next(iter(self.target.values()))})
  self.assertEqual(list((self.case/'input').iterdir()),[])
 def test_target_budget_precedes_any_metadata_read(self):
  with patch.object(c,'checked_bytes',side_effect=AssertionError('over-budget reads')):
   with self.assertRaisesRegex(ValueError,'bounded exact target'):self.freeze({f'{n:064x}':{}for n in range(65)})

class NativePublication(unittest.TestCase):
 def test_original_packet_and_receipt_remain_immutable_in_index(self):
  with tempfile.TemporaryDirectory()as tmp:
   case=Path(tmp).resolve();(case/'input').mkdir();(case/'output').mkdir()
   packet=case/'input/packet.json';packet.write_bytes(b'{"authored":"original native packet"}\n')
   receipt=case/'output/result.json';receipt.write_bytes(b'{"authored":"native receipt"}\n')
   spv=case/'output/module.spv';spv.write_bytes(b'authored current compiled output')
   before=(packet.read_bytes(),receipt.read_bytes());facts=dict(input_integrity_sha256='1'*64)
   result=dict(spirv_sha256=file_sha(spv),target_spec_sha256s=['2'*64])
   entry=c.completed_entry(packet,case,result,facts,dict(library_sha256='3'*64))
   self.assertEqual(entry['packet_sha256'],file_sha(packet));self.assertEqual(entry['receipt_sha256'],file_sha(receipt))
   self.assertEqual((packet.read_bytes(),receipt.read_bytes()),before);self.assertNotIn('compilation_contract',entry)
   self.assertEqual(entry['source_input_identity'],facts['input_integrity_sha256'])


# Reuse the authored target fixture; native execution below is a strict test
# double and never loads a compiler, DSO, game or old QA binary.
import test_game_companion_modules as authored
import collections,copy,time

class CrossCohortReplay(unittest.TestCase):
 fixture=authored.RequiredProductLookup.fixture
 entry=authored.RequiredProductLookup.entry
 prepare=authored.RequiredProductLookup.prepare
 tearDown=authored.RequiredProductLookup.tearDown
 def setUp(self):
  authored.RequiredProductLookup.setUp(self);self.index=dict(companions={});self.kinds=[];self.native_fault=None;self.reject_source=False
  self.oldroot=self.auto/('runtime-'+'2'*64);self.oldroot.mkdir(mode=0o700)
  current=self.auto/('runtime-'+self.a['cohort']);self.capture.rename(current);self.capture=current
  self.capture.chmod(0o700);self._receipt(self.oldroot,'b'*64);self._receipt(self.capture,'6'*64)
  self.compound=self.oldroot/'fetch-compiler-companions-v1'/(self.e['facts']['companion_key']+'.befetchc')
  self.compound.parent.mkdir(mode=0o700);self.compound.write_bytes(b'authored self-contained native owned source');self.compound.chmod(0o600)
  self.original_compound=self.compound.read_bytes();self.original_receipt=(self.oldroot/'fetch-producer.receipt').read_bytes()
  self.histories={};self.inventory_change=False
  def query(roots,previous=None,**kw):
   return {str(root):[[str(p),file_sha(p)]for p in sorted(Path(root).rglob('*'))if p.is_file()]for root in roots}
  def unchanged(token,roots,**kw):return token is not None and token==query(roots)
  for name,fn in [('query',query),('unchanged',unchanged)]:
   p=patch.object(c,name,side_effect=fn);p.start();self.addCleanup(p.stop)
 def _receipt(self,root,compiler):
  marker=root/'fetch-register-development.marker';marker.write_bytes(c.SOURCE_MARKER);marker.chmod(0o600)
  raw=b'BEFPROD1'+(1).to_bytes(4,'little')+(1).to_bytes(4,'little')+bytes.fromhex('a'*64)+bytes.fromhex(compiler)+b'\0'*80+b'\0'*48
  self.assertEqual(len(raw),208);p=root/'fetch-producer.receipt';p.write_bytes(raw);p.chmod(0o600)
 def native(self,component,path,out,*args):
  p=json.loads(Path(path).read_text());self.kinds.append(p['kind']);out.mkdir()
  replay=p.get('source_replay');inventory=p['kind']=='owned-fetch-companion-inventory'
  facts=copy.deepcopy(self.e['facts'])
  result=dict(candidate_only=True,companion_contract_schema=1,input_packet_sha256=file_sha(path),source_compiler_sha256=p['selected_backend_sha256'])
  for k in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read','full_final_pso_ready'):result[k]=False
  if replay:
   result.update(source_replay_schema=1,source_producer_compiler_sha256=replay['producer_compiler_sha256'],source_receipt_sha256=replay['producer_receipt_sha256'],current_receipt_sha256=replay['current_receipt_sha256'],source_abi_sha256='c'*64,profile_canonical_sha256='d'*64,source_game_sha256='a'*64,current_source_game_sha256='e'*64,current_program_registry_verified=True)
  if inventory:
   rows=[]if not replay or self.reject_source else[facts]
   result.update(status='inventoried',native_module_compiled=False,accepted=len(rows),rejected=0)
   if replay:result['source_inventory_current_target_filtered']=False
   if rows:(out/'inventory.jsonl').write_text(''.join(json.dumps(row)+'\n'for row in rows))
   if self.inventory_change:(self.oldroot/'new-native-record').write_bytes(b'capture changed during inventory')
  else:
   source=Path(p['companion_root'])/'fetch-compiler-companions-v1'/(facts['companion_key']+'.befetchc')
   if source.read_bytes()!=self.original_compound:raise ValueError('authored native rejects damaged source')
   result.update(status='completed',association=p['expected'],spirv_sha256=facts['observed_spirv_sha256'],spirv_bytes=facts['observed_spirv_bytes'],target_spec_sha256s=[r['sha256']for r in p['target_specs']])
   for k in('native_module_compiled','expected_spirv_equal','runtime_after_equal','canonical_specialization_equal','program_base_from_owned_snapshot','current_generated_srt_verified','target_canonical_specs_verified'):result[k]=True
   (out/'module.spv').write_bytes(Path(self.e['spirv']).read_bytes());(out/'canonical-spec.bin').write_bytes(b'authored typed canonical')
  if self.native_fault and replay:result[self.native_fault]='f'*64
  (out/'result.json').write_text(json.dumps(result));c.validate_call(0,result,out,p)
  return result
 def replay(self,**changes):
  changes.setdefault('capabilities',dict(companion_replay_schema=1))
  changes.setdefault('component',dict(self.a['component'],native_layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['typed'])))
  freeze=c.freeze_target_specs
  def current_targets(target,case,component):
   with patch.object(c,'metadata_sections',return_value=({},dict(specialization=dict(offset=0,bytes=len(self.spec),sha256=file_sha(Path(self.meta['path'])))))):
    return freeze(target,case,component)
  with patch.object(c,'freeze_target_specs',side_effect=current_targets):return self.prepare(**changes)
 def test_other_cohort_source_produces_new_current_packet_and_preserves_old_bytes(self):
  report,ready=self.replay();self.assertIn(self.key,ready);self.assertEqual(report['counts']['source_replay_completed'],1)
  entry=ready[self.key];packet=json.loads(Path(entry['packet']).read_text())
  self.assertEqual(packet['automatic_preparation'],dict(schema=1,nonce=self.a['nonce'],cohort=self.a['cohort']))
  self.assertEqual(packet['packet_schema'],2)
  self.assertEqual(packet['source_replay']['producer_compiler_sha256'],'b'*64)
  self.assertEqual(Path(packet['source_replay']['current_companion_root']).name,'runtime-'+self.a['cohort'])
  receipt=json.loads(Path(entry['receipt']).read_text());self.assertNotEqual(receipt['source_game_sha256'],receipt['current_source_game_sha256'])
  self.assertTrue(receipt['current_program_registry_verified'])
  self.assertEqual(Path(packet['companion_root']).parent,self.auto/'owned-companion-sources-v1')
  self.assertNotEqual(Path(packet['companion_root']),self.oldroot)
  self.assertEqual(self.compound.read_bytes(),self.original_compound);self.assertEqual((self.oldroot/'fetch-producer.receipt').read_bytes(),self.original_receipt)
  self.assertEqual(self.kinds,['owned-fetch-companion-inventory','owned-fetch-companion-module-input'])
  self.assertTrue(Path(packet['current_observed_spirv']['path']).is_relative_to(Path(entry['packet']).parent))
 def test_existing_current_product_does_not_rediscover_source_namespaces(self):
  self.replay();self.kinds.clear()
  with patch.object(c,'_source_roots',side_effect=AssertionError('no registry work for existing targets')):
   report,ready=self.replay()
  self.assertIn(self.key,ready);self.assertEqual(self.kinds,[])
 def test_old_capability_cannot_enter_replay_registry(self):
  with patch.object(c,'_registry_store',side_effect=AssertionError('no replay without native capability')):
   report,ready=self.prepare()
  self.assertFalse(ready);self.assertEqual(self.kinds,['owned-fetch-companion-inventory'])
 def test_same_profile_code_and_observed_key_are_required_before_replay(self):
  report,ready=self.replay(required_code={self.key:'f'*64});self.assertFalse(ready)
  self.assertNotIn('owned-fetch-companion-module-input',self.kinds)
  self.assertEqual(report['counts']['source_inventory_attempts'],1)
 def test_missing_current_replay_proof_uses_only_current_inventory(self):
  for changes in (dict(required_code={}),dict(observed_modules={}),dict(targets={self.key:{}})):
   with self.subTest(changes=changes),patch.object(c,'_source_inventories',side_effect=AssertionError('ineligible historical query')):
    self.kinds.clear()
    report,ready=self.replay(**changes)
    self.assertFalse(ready)
    self.assertEqual(self.kinds,['owned-fetch-companion-inventory'])
    self.assertEqual(report['counts']['historical_replay_ineligible_targets'],1)
    self.assertEqual(report['counts']['source_inventory_attempts'],0)
    self.assertEqual(report['counts']['inventory_profiles'],1)
    self.assertEqual(report['counts']['current_inventory_native_attempts'],1)
    self.assertEqual(report['counts']['current_inventory_native_completed'],1)
    self.assertEqual(report['gaps']['required-targets-unresolved'],1)
 def test_ineligible_target_does_not_block_eligible_replay(self):
  ineligible=self.key[:-1]+('f'*64,)
  report,ready=self.replay(targets={**self.targets,ineligible:{}})
  self.assertEqual(set(ready),{self.key})
  self.assertEqual(report['counts']['source_inventory_attempts'],1)
  self.assertEqual(report['counts']['source_replay_completed'],1)
  self.assertEqual(report['counts']['historical_replay_ineligible_targets'],1)
  self.assertEqual(report['gaps']['required-targets-unresolved'],1)
 def test_missing_native_replay_receipt_gate_cannot_publish_module(self):
  self.native_fault='source_receipt_sha256';report,ready=self.replay();self.assertFalse(ready)
  self.assertEqual(report['counts']['source_replay_completed'],0);self.assertFalse(self.index['companions'])
 def test_source_rejected_by_current_native_registry_is_not_transplanted(self):
  self.reject_source=True;report,ready=self.replay();self.assertFalse(ready)
  self.assertNotIn('owned-fetch-companion-module-input',self.kinds)
 def test_changed_source_during_inventory_is_not_registered(self):
  self.inventory_change=True;report,ready=self.replay();self.assertFalse(ready)
  self.assertEqual(report['gaps']['source-changed-during-registration'],1)
  self.assertFalse(json.loads((self.auto/'owned-companion-sources-v1/index.json').read_text())['inventories'])
 def test_bad_original_compound_never_becomes_admitted_product(self):
  self.compound.write_bytes(b'damaged old source');report,ready=self.replay();self.assertFalse(ready)
  self.assertFalse(self.index['companions']);self.assertEqual(self.compound.read_bytes(),b'damaged old source')
 def test_damaged_current_observed_target_blocks_native_replay(self):
  Path(self.spv['path']).write_bytes(b'damaged current observed module');report,ready=self.replay();self.assertFalse(ready)
  self.assertNotIn('owned-fetch-companion-module-input',self.kinds)
 def test_unchanged_registry_facts_do_not_repeat_source_inventory(self):
  self.replay();self.index=dict(companions={});self.kinds.clear();report,ready=self.replay()
  self.assertIn(self.key,ready);self.assertEqual(report['counts']['portable_source_candidates'],1)
  self.assertEqual(self.kinds,['owned-fetch-companion-module-input'])
 def test_new_source_root_is_discovered_after_initial_registration(self):
  self.reject_source=True;self.replay();self.reject_source=False
  other=self.auto/('runtime-'+'3'*64);other.mkdir(mode=0o700);self._receipt(other,'d'*64)
  comp=other/'fetch-compiler-companions-v1';comp.mkdir(mode=0o700);p=comp/self.compound.name;p.write_bytes(self.original_compound);p.chmod(0o600)
  report,ready=self.replay();self.assertIn(self.key,ready);self.assertEqual(report['counts']['source_namespace_discoveries'],1)
 def test_bad_registry_is_preserved_and_native_proof_still_required(self):
  store=self.auto/'owned-companion-sources-v1';store.mkdir(mode=0o700);index=store/'index.json';index.write_bytes(b'bad original registry');index.chmod(0o600)
  report,ready=self.replay();self.assertIn(self.key,ready);self.assertEqual(index.read_bytes(),b'bad original registry')

 def test_current_receipt_only_change_reuses_source_facts_without_native_inventory(self):
  self.replay(required_code={self.key:'f'*64});self.kinds.clear()
  receipt=self.capture/'fetch-producer.receipt';raw=bytearray(receipt.read_bytes());raw[80]^=1;receipt.write_bytes(raw)
  report,ready=self.replay();self.assertIn(self.key,ready)
  self.assertEqual(report['counts']['source_inventory_hint_reuses'],1)
  self.assertEqual(self.kinds,['owned-fetch-companion-module-input'])
 def test_carried_source_survives_old_root_move_without_historical_discovery(self):
  self.replay();self.index=dict(companions={});self.kinds.clear();self.oldroot.rename(self.auto/'moved-original-source')
  current=self.auto/('runtime-'+'f'*64);current.mkdir(mode=0o700);self._receipt(current,'6'*64)
  with patch.object(c,'_source_roots',side_effect=AssertionError('carried source needs no old namespace scan')):
   report,ready=self.replay(context=dict(capture_root=current,game_root=self.sources[1]),cohort='f'*64,nonce='e'*64)
  self.assertIn(self.key,ready);self.assertEqual(self.kinds,['owned-fetch-companion-module-input'])
 def test_false_current_program_registry_gate_is_not_ready(self):
  self.native_fault='current_program_registry_verified';report,ready=self.replay();self.assertFalse(ready)
 def test_candidate_inventory_cannot_claim_current_target_filtering(self):
  self.native_fault='source_inventory_current_target_filtered';report,ready=self.replay();self.assertFalse(ready)
 def test_bad_carried_copy_repairs_only_from_independent_original_and_retains_bad_bytes(self):
  _,ready=self.replay();packet=json.loads(Path(ready[self.key]['packet']).read_text())
  carried=Path(packet['companion_root'])/'fetch-compiler-companions-v1'/self.compound.name
  carried.write_bytes(b'damaged carried source');self.index=dict(companions={});self.kinds.clear()
  report,ready=self.replay();self.assertIn(self.key,ready);self.assertEqual(carried.read_bytes(),self.original_compound)
  retained=list((self.auto/'owned-companion-sources-v1').glob('retained-*/fetch-compiler-companions-v1/'+self.compound.name))
  self.assertEqual([p.read_bytes()for p in retained],[b'damaged carried source'])
 def test_original_and_carried_both_bad_cannot_manufacture_ready(self):
  _,ready=self.replay();packet=json.loads(Path(ready[self.key]['packet']).read_text())
  carried=Path(packet['companion_root'])/'fetch-compiler-companions-v1'/self.compound.name
  carried.write_bytes(b'bad carried source');self.compound.write_bytes(b'bad original source');self.index=dict(companions={})
  report,ready=self.replay();self.assertFalse(ready)

 def test_source_replay_schema1_is_rejected_even_with_successful_complete_receipt(self):
  _,ready=self.replay();module=Path(ready[self.key]['packet']).parent.parent
  inventory=next(self.store.glob('companion-source-inventory-*'))
  for case in(module,inventory):
   path=case/'input/packet.json';packet=json.loads(path.read_text());self.assertEqual(packet['packet_schema'],2)
   packet['packet_schema']=1;path.write_text(json.dumps(packet));result=json.loads((case/'output/result.json').read_text());result['input_packet_sha256']=file_sha(path)
   with self.subTest(kind=packet['kind']),self.assertRaisesRegex(ValueError,'packet schema'):c.validate_call(0,result,case/'output',packet)

class OrdinaryPacketSchemas(unittest.TestCase):
 def test_schema2_or_boolean_without_explicit_replay_is_not_ordinary_schema1(self):
  for schema in(2,True):
   with tempfile.TemporaryDirectory()as tmp:
    p,r,out=authored.TypedContracts().fixture(Path(tmp).resolve());p['packet_schema']=schema
    packet=Path(p['profile']['path']).parent/'packet.json';packet.write_text(json.dumps(p));r['input_packet_sha256']=file_sha(packet)
    with self.subTest(schema=schema),self.assertRaisesRegex(ValueError,'packet schema'):c.validate_call(0,r,out,p)


class PeerReceiptRouting(unittest.TestCase):
 """Old product metadata locates bytes; only current native can admit them."""
 def setUp(self):
  f=self.f=CrossCohortReplay();f.setUp();self.addCleanup(f.tearDown);self.addCleanup(f.doCleanups)
  f._receipt(f.oldroot,'a'*64)
  self.peer=f.auto/('runtime-'+'3'*64);self.peer.mkdir(mode=0o700);f._receipt(self.peer,'b'*64)
  self.canonical_profile=hashlib.sha256(b'P'*74).hexdigest()
  payload=bytes.fromhex('b'*64)+bytes.fromhex('b'*64)+bytes.fromhex('c'*64)+bytes.fromhex('d'*64)+b'P'*74+b'authored opaque native-owned payload'
  self.blob=b'BEFCOMP1'+(1).to_bytes(4,'little')+bytes(4)+len(payload).to_bytes(8,'little')+hashlib.sha256(payload).digest()+payload
  f.compound.write_bytes(self.blob);f.original_compound=self.blob
  legacy=f.auto/('7'*64);legacy.mkdir(mode=0o700);case=legacy/('companion-module-'+'8'*64+'-'+'9'*16);case.mkdir(mode=0o700)
  packet,entry,_=f.entry(case);packet.update(companion_root=str(f.oldroot),selected_backend_sha256='b'*64,game_root=str(f.sources[0]))
  pp=Path(entry['packet']);pp.write_text(json.dumps(packet));entry['packet_sha256']=file_sha(pp)
  rp=Path(entry['receipt']);result=json.loads(rp.read_text());result.update(input_packet_sha256=file_sha(pp),source_compiler_sha256='b'*64,source_game_sha256='b'*64,source_abi_sha256='c'*64,profile_canonical_sha256=self.canonical_profile);rp.write_text(json.dumps(result));entry['receipt_sha256']=file_sha(rp)
  self.legacy_index=legacy/'index.json';self.legacy_index.write_text(json.dumps(dict(schema=1,compiler_identity=legacy.name,companions={'original':entry})));self.legacy_index.chmod(0o600)
  self.originals={p:p.read_bytes()for p in(f.compound,f.oldroot/'fetch-producer.receipt',self.peer/'fetch-producer.receipt',pp,rp,self.legacy_index)}
  self.reject_spec=False;self.module_packets=[];f.native=self.native
 def native(self,component,path,out,*args):
  f=self.f;p=json.loads(Path(path).read_text());f.kinds.append(p['kind']);out.mkdir()
  replay=p.get('source_replay');inventory=p['kind']=='owned-fetch-companion-inventory'
  result=dict(candidate_only=True,companion_contract_schema=1,input_packet_sha256=file_sha(path),source_compiler_sha256=p['selected_backend_sha256'])
  for key in('runtime_cache_import_allowed','gpu_started','native_info_srt_deserialized','old_walker_executed','guest_memory_read','full_final_pso_ready'):result[key]=False
  if replay:
   producer=replay['producer_compiler_sha256']
   result.update(source_replay_schema=1,source_producer_compiler_sha256=producer,source_receipt_sha256=replay['producer_receipt_sha256'],current_receipt_sha256=replay['current_receipt_sha256'],source_abi_sha256='c'*64,profile_canonical_sha256=self.canonical_profile,source_game_sha256=producer,current_source_game_sha256='e'*64,current_program_registry_verified=True)
  if inventory:
   result.update(status='inventoried',native_module_compiled=False,accepted=0,rejected=int(bool(replay)and Path(p['companion_root'])==f.oldroot))
   if replay:result['source_inventory_current_target_filtered']=False
  else:
   self.module_packets.append(p)
   if self.reject_spec:raise ValueError('current native rejects complete target specialization')
   if not replay or replay['producer_compiler_sha256']!='b'*64:raise ValueError('native original producer does not match compound')
   source=Path(p['companion_root']);raw=(source/'fetch-compiler-companions-v1'/f.compound.name).read_bytes()
   if raw!=self.blob or (source/'fetch-producer.receipt').read_bytes()!=self.originals[self.peer/'fetch-producer.receipt']:raise ValueError('native rejects copied source/receipt bytes')
   facts=p['expected'];result.update(status='completed',association=facts,spirv_sha256=facts['observed_spirv_sha256'],spirv_bytes=facts['observed_spirv_bytes'],target_spec_sha256s=[ref['sha256']for ref in p['target_specs']])
   for key in('native_module_compiled','expected_spirv_equal','runtime_after_equal','canonical_specialization_equal','program_base_from_owned_snapshot','current_generated_srt_verified','target_canonical_specs_verified'):result[key]=True
   (out/'module.spv').write_bytes(Path(f.e['spirv']).read_bytes());(out/'canonical-spec.bin').write_bytes(b'authored typed canonical')
  (out/'result.json').write_text(json.dumps(result));c.validate_call(0,result,out,p);return result
 def test_no_matching_peer_skips_per_target_history_queries(self):
  self.peer.rename(self.f.base/'absent-peer')
  with patch.object(c,'_compound_route',side_effect=AssertionError('no eligible peer')):
   report,ready=self.f.replay()
  self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_changed_legacy_index_during_routing_prevents_freeze(self):
  original=c._compound_route
  def changed(path,counts):
   result=original(path,counts);self.legacy_index.write_bytes(b'changed');return result
  with patch.object(c,'_compound_route',side_effect=changed):report,ready=self.f.replay()
  self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_empty_peer_native_receipt_pairs_original_compound_without_rewriting_sources(self):
  report,ready=self.f.replay();self.assertIn(self.f.key,ready,report)
  self.assertEqual(report['counts']['source_peer_receipt_matches'],1);self.assertEqual(report['counts']['source_peer_replay_attempts'],1);self.assertEqual(report['counts']['source_peer_replay_completed'],1)
  self.assertEqual(report['counts']['source_replay_completed'],1);self.assertEqual(len(self.module_packets),1)
  self.assertEqual(ready[self.f.key]['source_receipt_peer']['peer_receipt_root'],str(self.peer))
  for path,raw in self.originals.items():self.assertEqual(path.read_bytes(),raw)
  registry=json.loads((self.f.auto/'owned-companion-sources-v1/index.json').read_text())
  observations={name:row for bucket in registry['inventories'].values()for name,row in bucket.items()}
  self.assertEqual(observations[str(self.f.oldroot)]['native_rejected'],1)
  self.assertEqual(observations[str(self.peer)]['facts'],[]);self.assertEqual(observations[str(self.peer)]['source_identity']['source_game_sha256'],'b'*64)
 def test_missing_or_bad_unconsumed_local_receipt_does_not_block_independent_peer(self):
  for path in(self.f.oldroot/'fetch-producer.receipt',self.f.oldroot/'fetch-register-development.marker'):path.unlink()
  report,ready=self.f.replay();self.assertIn(self.f.key,ready,report)
  self.assertGreater(report['counts']['source_peer_local_receipt_unavailable'],0)
  self.assertEqual(report['counts']['source_peer_replay_completed'],1)
 def test_bad_local_receipt_is_diagnostic_not_original_peer_authority(self):
  (self.f.oldroot/'fetch-producer.receipt').write_bytes(b'bad unused local receipt')
  report,ready=self.f.replay();self.assertIn(self.f.key,ready,report)
  self.assertEqual(self.module_packets[0]['source_replay']['producer_compiler_sha256'],'b'*64)
 def test_current_capture_receipt_remains_required(self):
  (self.f.capture/'fetch-producer.receipt').unlink();report,ready=self.f.replay();self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_current_more_complete_specs_can_reach_native_without_old_product_subset_gate(self):
  extra=b'additional current full specialization';path=Path(self.f.meta['path']).with_name('extra.meta');path.write_bytes(extra);sha=file_sha(path)
  self.f.targets[self.f.key][sha]=dict(path=str(path),sha256=sha)
  freeze=c.freeze_target_specs
  def specs(target,case,component):
   def decode(raw,layout):return {},dict(specialization=dict(offset=0,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest()))
   with patch.object(c,'metadata_sections',side_effect=decode):return freeze(target,case,component)
  with patch.object(c,'freeze_target_specs',side_effect=specs):report,ready=self.f.prepare(capabilities=dict(companion_replay_schema=1),component=dict(self.f.a['component'],native_layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['typed'])))
  self.assertIn(self.f.key,ready,report);self.assertEqual(len(self.module_packets[0]['target_specs']),2)
 def test_native_rejected_current_full_spec_never_becomes_ready(self):
  self.reject_spec=True;report,ready=self.f.replay();self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],1);self.assertEqual(report['counts']['source_peer_replay_completed'],0)
  self.assertEqual(report['counts']['source_replay_completed'],0)
 def test_missing_original_peer_receipt_cannot_borrow_current_local_receipt(self):
  (self.peer/'fetch-producer.receipt').unlink();report,ready=self.f.replay();self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_different_original_peer_receipts_for_same_route_are_ambiguous(self):
  other=self.f.auto/('runtime-'+'4'*64);other.mkdir(mode=0o700);self.f._receipt(other,'b'*64)
  path=other/'fetch-producer.receipt';raw=bytearray(path.read_bytes());raw[-1]=1;path.write_bytes(raw)
  report,ready=self.f.replay();self.assertFalse(ready);self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_corrupt_routing_prefix_is_not_a_candidate_even_with_old_product_metadata(self):
  self.f.compound.write_bytes(b'badmagic'+self.blob[8:]);report,ready=self.f.replay();self.assertFalse(ready)
  self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_source_change_after_route_read_is_not_frozen(self):
  original=c._compound_route
  def changed(path,counts):
   result=original(path,counts);Path(path).write_bytes(self.blob+b'changed');return result
  with patch.object(c,'_compound_route',side_effect=changed):report,ready=self.f.replay()
  self.assertFalse(ready);self.assertEqual(report['counts']['source_peer_replay_attempts'],0)
 def test_missing_source_history_does_not_freeze_peer_candidate(self):
  original=c.unchanged
  def missing(token,roots,**kwargs):
   if roots==[self.f.oldroot]:return False
   return original(token,roots,**kwargs)
  with patch.object(c,'unchanged',side_effect=missing):report,ready=self.f.replay()
  self.assertFalse(ready);self.assertEqual(report['counts']['source_peer_replay_completed'],0)
 def test_changed_registered_old_index_is_re_read_and_bad_metadata_not_admitted(self):
  root,registry,writable=c._registry_store(self.f.gpu);counts=collections.Counter()
  c._register_legacy_source_hints(self.f.gpu,self.f.store,registry,counts,lambda:None)
  self.assertTrue(any(registry['source_products'].values()));self.legacy_index.write_bytes(b'bad original index, retained')
  counts.clear();c._register_legacy_source_hints(self.f.gpu,self.f.store,registry,counts,lambda:None)
  self.assertEqual(counts['source_peer_index_reads'],1);self.assertEqual(counts['source_peer_index_refusals'],1)
  self.assertFalse(any(registry['source_products'].values()));self.assertEqual(self.legacy_index.read_bytes(),b'bad original index, retained')

 def test_unchanged_current_product_never_repeats_peer_discovery_or_native(self):
  _,ready=self.f.replay();self.assertIn(self.f.key,ready);self.f.kinds.clear()
  with patch.object(c,'_register_legacy_source_hints',side_effect=AssertionError('no missing target discovery')):report,ready=self.f.replay()
  self.assertIn(self.f.key,ready);self.assertEqual(self.f.kinds,[])
 def test_native_inventory_observation_tamper_cannot_select_peer_receipt(self):
  proof=c._inventory_identity_proof
  def tamper(case,*args):
   identity,pins,rejected=proof(case,*args)
   receipt=Path(case)/'output/result.json';receipt.write_bytes(receipt.read_bytes()+b' ')
   return identity,pins,rejected
  with patch.object(c,'_inventory_identity_proof',side_effect=tamper):report,ready=self.f.replay()
  self.assertFalse(ready);self.assertEqual(report['counts']['source_peer_replay_attempts'],0)

class PeerMetadataBudgets(unittest.TestCase):
 def test_actual_reader_uses_remaining_budget_after_pre_stat_replacement(self):
  with tempfile.TemporaryDirectory()as tmp:
   path=Path(tmp).resolve()/'metadata.json';path.write_bytes(b'{}\n');path.chmod(0o600)
   registry=c._SourceRegistry({});registry._metadata_bytes=c.SOURCE_REGISTRY_LIMIT-16;counts=collections.Counter();reader=c.checked_bytes;limits=[]
   def replace(path,**kw):
    limits.append(kw['limit']);path.write_bytes(b'x'*32);return reader(path,**kw)
   with patch.object(c,'checked_bytes',side_effect=replace),self.assertRaises(ValueError):c._peer_metadata(path,registry,counts)
   self.assertEqual(limits,[16]);self.assertEqual(counts['source_peer_metadata_bytes'],0)
 def test_known_schema1_migration_preserves_products_and_owned_sources_exactly(self):
  with tempfile.TemporaryDirectory()as tmp:
   gpu=Path(tmp).resolve()/'gpu';root=gpu/'automatic-game-inputs/owned-companion-sources-v1';root.mkdir(parents=True,mode=0o700)
   old=dict(schema=1,discovery={'original':'history'},roots={},inventories={},owned_sources={'original':{'unmodified':'source proof'}},products={'97-current':{'unmodified':'complete native entry'}})
   path=root/'index.json';path.write_text(json.dumps(old));path.chmod(0o600)
   _,loaded,writable=c._registry_store(gpu);self.assertTrue(writable);self.assertEqual(loaded['schema'],2)
   for key in('discovery','roots','inventories','owned_sources','products'):self.assertEqual(loaded[key],old[key])
   self.assertTrue(c._publish_registry(root,loaded,writable));written=json.loads(path.read_text())
   self.assertEqual(written['owned_sources'],old['owned_sources']);self.assertEqual(written['products'],old['products'])
 def test_unchanged_registered_legacy_metadata_does_not_read_index_again(self):
  f=PeerReceiptRouting();f.setUp();self.addCleanup(f.doCleanups)
  registry_root,registry,_=c._registry_store(f.f.gpu);counts=collections.Counter();check=lambda:None
  c._register_legacy_source_hints(f.f.gpu,f.f.store,registry,counts,check)
  self.assertGreater(counts['source_peer_index_reads'],0);counts.clear()
  with patch.object(c,'_peer_metadata',side_effect=AssertionError('unchanged old metadata')):c._register_legacy_source_hints(f.f.gpu,f.f.store,registry,counts,check)
  self.assertEqual(counts['source_peer_index_reads'],0)


class SourceDiscoveryPriority(unittest.TestCase):
 def setUp(self):
  self.f=f=CrossCohortReplay();f.setUp();self.addCleanup(f.tearDown);self.addCleanup(f.doCleanups)
 def test_more_than_128_preserved_receipts_do_not_evict_ordinary_capture_roots(self):
  f=self.f
  for n in range(130):
   root=f.auto/('runtime-'+f'{n+1000:064x}');root.mkdir(mode=0o700);f._receipt(root,'b'*64);(root/'fetch-producer-origin.json').write_text('{"role":"source-only"}')
  _,registry,_=c._registry_store(f.gpu);counts=collections.Counter();roots=c._source_roots(f.gpu,registry,counts,lambda:None)
  self.assertEqual(len(roots),128);self.assertIn(str(f.oldroot),roots);self.assertIn(str(f.capture),roots);self.assertEqual(counts['source_root_budget_deferred'],4)
  with patch.object(Path,'iterdir',side_effect=AssertionError('unchanged namespace scan')):again=c._source_roots(f.gpu,registry,counts,lambda:None)
  self.assertEqual(again,roots);self.assertEqual(counts['source_namespace_discovery_reuses'],1)
 def test_excess_ordinary_roots_keep_valid_bounded_registration_instead_of_global_failure(self):
  f=self.f
  for n in range(130):
   root=f.auto/('runtime-'+f'{n+1000:064x}');root.mkdir(mode=0o700);f._receipt(root,'b'*64)
  _,registry,_=c._registry_store(f.gpu);counts=collections.Counter();roots=c._source_roots(f.gpu,registry,counts,lambda:None)
  self.assertEqual(len(roots),128);self.assertEqual(counts['source_root_budget_deferred'],4)
 def test_malformed_preserved_receipt_is_never_admitted_by_priority_metadata(self):
  f=self.f;root=f.auto/('runtime-'+'f'*64);root.mkdir(mode=0o700);(root/'fetch-producer-origin.json').write_text('{"role":"source-only"}');(root/'fetch-producer.receipt').write_bytes(b'bad source receipt')
  _,registry,_=c._registry_store(f.gpu);counts=collections.Counter();roots=c._source_roots(f.gpu,registry,counts,lambda:None)
  self.assertNotIn(str(root),roots);self.assertIn(str(f.oldroot),roots)

if __name__=='__main__':unittest.main()
