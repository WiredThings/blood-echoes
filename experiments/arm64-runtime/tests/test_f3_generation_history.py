"""Publication/F3 complete-generation proof transport, no native game work.

The journal backend uses real authored file memberships/bytes plus the native
wire shape; its extra author_states lets deterministic controls replay changes.
It never replaces production journal parsing, dropping or root-pin behavior.
"""
from pathlib import Path
import ast,copy,hashlib,json,os,stat,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_quick_restart_preparation as fixture
import test_launcher_source_view as source_fixture
from test_launcher_game_catalog import authored_capture_ready
import launcher_game_catalog as catalog
import launcher_source_view as source
import quick_restart_preparation as quick
import startup_change_journal as journal


class Journal:
 def __init__(self):self.calls=[];self.sequence=10;self.states={}
 def key(self,root,pin,cursor,events):return json.dumps([root,pin,cursor,events],sort_keys=True)
 def query(self,roots,previous=None,**kw):
  names=list(map(str,roots));self.calls.append((names,copy.deepcopy(previous)))
  pins={};states={}
  for name in names:
   root=Path(name);s=root.lstat();pins[name]=[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'author-volume','/']
   for p in [root,*root.rglob('*')]:
    st=p.lstat();states[str(p)]=[st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns,
     hashlib.sha256(p.read_bytes()).hexdigest()if p.is_file()else sorted(x.name for x in p.iterdir())]
  old={}
  if previous is not None:
   for name in names:
    retained=previous.get('author_states')
    if retained is None:retained=self.states[self.key(name,previous['pins'][name],previous['cursor'],previous['events'])]
    old.update({k:v for k,v in retained.items()if Path(k)==Path(name)or Path(k).is_relative_to(name)})
  events=[]if previous is None else list(previous['events'])
  changed={k for k in old.keys()|states.keys()if old.get(k)!=states.get(k)}
  if previous is not None:
   for name in sorted(changed):
    identity=int(hashlib.sha256(json.dumps([name,states.get(name)],sort_keys=True).encode()).hexdigest()[:15],16)+1
    events.append([Path(names[0]).stat().st_dev,identity,256,name.lstrip('/')])
  self.sequence+=1;cursor=previous['cursor']if previous is not None else self.sequence
  value=dict(schema=1,complete=True,pins=pins,cursor=cursor,next_cursor=self.sequence,events=events,code_roots=False,
    unchanged=previous is not None and previous['pins']==pins and not changed,author_states=states)
  for name in names:
   for position in (cursor,self.sequence):self.states[self.key(name,pins[name],position,events)]=states
  return value
 def unchanged(self,token,roots,**kw):
  try:return self.query(roots,token,**kw)['unchanged']
  except(OSError,ValueError,KeyError,TypeError):return False


class History(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Restart();self.f.setUp();self.addCleanup(self.f.tearDown);self.j=Journal()
  for p in [patch.object(journal,'query',side_effect=self.j.query),patch.object(journal,'unchanged',side_effect=self.j.unchanged)]:p.start();self.addCleanup(p.stop)
 def saved(self):return json.loads(quick._path(self.f.gpu,self.f.bound()).read_text())
 def sidecar(self,saved=None):
  saved=saved or self.saved();ref=saved['static_history']
  return self.f.cache/('f3-static-history-'+self.f.bound()['identity']+'-'+ref['sha256']+'.json')
 def no_full(self):return patch.object(quick,'read_ready',side_effect=AssertionError('full catalogue reread'))
 def library_delta_fixture(self, *, disk_inventory=False):
  local = self.f.local_env()
  bound = self.f.bound()
  cache = self.f.gpu / 'cache'
  cache.mkdir()
  if disk_inventory:
   for n in range(256):
    (cache / f'product-{n}').write_bytes(b'authored product')
  self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(bound), context=self.f.context,
                                     gpu=self.f.gpu, local_environment=local))
  requests, artifacts = quick._local_delta_roles(local)
  key = 'ab' * 32
  shard = requests / key[:2]
  shard.mkdir()
  inputs = [shard / (key + suffix) for suffix in ('.json', '.metal')]
  for path in inputs:
   path.write_text('authored request input')
  outputs = [artifacts / (key + suffix) for suffix in ('.json', '.metallib')]
  return local, bound, cache, key, inputs, outputs

 def library_delta_result(self, inputs, outputs):
  for path in outputs:
   path.write_text('authored verified output')
  rows = {}
  for path in inputs + outputs:
   pin = path.stat()
   rows[str(path)] = ['file', *catalog.file_sha(path), pin.st_mode, pin.st_uid, pin.st_gid]
  return dict(status='passed', requests=1, built=1, request_tree_scans=0, added_rows=rows)

 def test_new_library_events_publish_only_added_rows_and_next_play_reuses(self):
  local, bound, _, key, inputs, outputs = self.library_delta_fixture(disk_inventory=True)
  warm_path = quick._warm_path(self.f.gpu, quick.warm_binding(bound))
  before = json.loads(warm_path.read_text())['body']['products']
  self.assertEqual(before['files']['storage'], 'sqlite-v1')
  diagnostic = {}
  def build(selected, keys):
   self.assertEqual((selected, keys), (local, (key,)))
   return self.library_delta_result(inputs, outputs)
  with patch.object(quick, '_inventory', side_effect=AssertionError('whole inventory republished')):
   schedule = quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                                  prepare_library_delta=build, diagnostic=diagnostic)
   self.assertIsNotNone(schedule, diagnostic)
   self.assertEqual(schedule['_warm_library_delta']['requests'], 1)
   self.assertEqual(diagnostic['local_library_delta_requests'], 1)
   self.assertEqual(diagnostic['inventory_full_checks'], 1)
   self.assertEqual(diagnostic['inventory_verified_bytes'], before['files']['bytes'])
   post = diagnostic['local_library_delta_postcheck']
   self.assertEqual((post['inventory_full_checks'], post['inventory_verified_bytes']), (0, 0))
   result = quick.resume_warm(schedule=schedule, gpu=self.f.gpu, component=self.f.component,
                              backend=self.f.stage/'library', cohort=self.f.cohort,
                              check=lambda:None, configure_capture=self.f.capture)
   self.assertEqual(result['status'], 'unchanged-preparation-schedule-reused')
   after = json.loads(warm_path.read_text())['body']['products']
   self.assertEqual(before['files'], after['files'])
   self.assertEqual(set(after['local_additions']), {str(path) for path in inputs + outputs + [inputs[0].parent]})
   def unexpected(*_):
    self.fail('repeated delta build on unchanged history')
   again = quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                               tool_check=lambda *_:True, prepare_library_delta=unexpected)
   self.assertIsNotNone(again)
   self.assertNotIn('_warm_library_delta', again)
   outputs[1].write_text('damaged checked library')
   self.assertIsNone(quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                                         tool_check=lambda *_:True, prepare_library_delta=unexpected))

 def test_new_library_events_do_not_hide_new_pipeline_inputs_or_races(self):
  _, bound, cache, _, inputs, outputs = self.library_delta_fixture()
  warm_path = quick._warm_path(self.f.gpu, quick.warm_binding(bound))
  before = warm_path.read_bytes()
  changed = cache / 'new-pipeline.key'
  changed.write_text('actual new PSO input')
  def unexpected(*_):
   self.fail('unknown PSO input reached delta compiler')
  self.assertIsNone(quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                                        prepare_library_delta=unexpected))
  changed.unlink()
  def race(*_):
   result = self.library_delta_result(inputs, outputs)
   changed.write_text('concurrent new PSO input')
   return result
  self.assertIsNone(quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                                        prepare_library_delta=race))
  self.assertEqual(warm_path.read_bytes(), before)

 def test_same_byte_inventory_replacement_during_build_refuses_shared_replay(self):
  _, bound, _, _, inputs, outputs = self.library_delta_fixture(disk_inventory=True)
  warm_path = quick._warm_path(self.f.gpu, quick.warm_binding(bound))
  before = warm_path.read_bytes()
  index = Path(json.loads(before)['body']['products']['files']['path'])
  def replace_inventory(*_):
   result = self.library_delta_result(inputs, outputs)
   replacement = index.with_name('replacing.sqlite')
   replacement.write_bytes(index.read_bytes())
   replacement.chmod(0o600)
   replacement.replace(index)
   return result
  diagnostic = {}
  self.assertIsNone(quick.prepared_warm(bound=bound, environment=self.f.env, gpu=self.f.gpu,
                                       prepare_library_delta=replace_inventory, diagnostic=diagnostic))
  self.assertEqual(diagnostic['inventory_full_checks'], 1)
  self.assertEqual(warm_path.read_bytes(), before)

 def test_new_capture_files_are_pending_and_unknown_or_changed_inputs_require_discovery(self):
  local=self.f.local_env()
  bound=self.f.bound()
  capture=self.f.gpu/'cache/CUSA03173-metal-authored'
  capture.mkdir(parents=True)
  original=capture/'g_0x1.key';original.write_bytes(b'original key')
  self.f.context['required_manifest']={'required':1}
  self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(bound),context=self.f.context,
                                    gpu=self.f.gpu,local_environment=local))
  warm_path=quick._warm_path(self.f.gpu,quick.warm_binding(bound))
  before=warm_path.read_bytes()
  new=capture/'g_0x2.key';new.write_bytes(b'new key')
  def prepare(**kw):
   return quick.prepared_warm(bound=bound,environment=self.f.env,gpu=self.f.gpu,
                              tool_check=lambda *_:True,**kw)
  self.assertIsNone(prepare())
  pending=prepare(allow_pso_delta=True)
  self.assertEqual(pending['_warm_pso_delta'],(str(new),))
  self.assertIsNone(quick.resume_warm(schedule=pending,gpu=self.f.gpu,component=self.f.component,
                                    backend=self.f.stage/'library',cohort=self.f.cohort,
                                    check=lambda:None,configure_capture=self.f.capture))
  meta=capture/'0x0000000000000001.meta';meta.write_bytes(b'new stage')
  pending=prepare(allow_pso_delta=True)
  self.assertEqual(set(pending['_warm_pso_captures']),{str(meta),str(new)})
  self.assertIsNone(quick.resume_warm(schedule=pending,gpu=self.f.gpu,component=self.f.component,
                                    backend=self.f.stage/'library',cohort=self.f.cohort,
                                    check=lambda:None,configure_capture=self.f.capture))
  unknown=capture/'unrelated.dat';unknown.write_bytes(b'unknown required file')
  self.assertIsNone(prepare(allow_pso_delta=True));unknown.unlink()
  meta.unlink()
  requests,_=quick._local_delta_roles(local)
  request_key='a'*64
  shard=requests/request_key[:2];shard.mkdir()
  for suffix in ('.json','.metal'):(shard/(request_key+suffix)).write_bytes(b'new request')
  def build_early(*_):self.fail('must prove selected PSO inputs before building a mixed batch')
  pending=prepare(allow_pso_delta=True,prepare_library_delta=build_early)
  self.assertEqual(pending['_warm_pso_delta'],(str(new),))
  self.assertTrue(pending['_warm_pso_library_pending'])
  original.write_bytes(b'replaced old key')
  self.assertIsNone(prepare(allow_pso_delta=True,prepare_library_delta=build_early))
  self.assertEqual(warm_path.read_bytes(),before)

 def test_first_legacy_admission_once_then_f3_cross_json_needs_no_full_catalogue(self):
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertTrue(self.f.publish());self.assertEqual(full.call_count,1)
  saved=self.saved();self.assertIn('static_history',saved);self.assertLess(quick._path(self.f.gpu,self.f.bound()).stat().st_size,16384)
  with self.no_full():self.assertEqual(self.f.resume()['status'],'same-supervisor-f3-schedule-reused')
 def test_legacy_hint_without_history_uses_full_then_updates_in_place(self):
  self.assertTrue(self.f.publish());path=quick._path(self.f.gpu,self.f.bound());saved=self.saved();saved.pop('static_history');quick.write_json(path,saved)
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
  self.assertIn('static_history',self.saved())
  with self.no_full():self.assertIsNotNone(self.f.resume())
 def test_sidecar_larger_than_hint_keeps_16KiB_budget_and_root_tokens_unchanged(self):
  original=self.j.query
  def large(roots,previous=None,**kw):
   value=original(roots,previous,**kw)
   if previous is None:value['events']=[[1,i+1,256,'authored/overlap/'+str(i)]for i in range(800)]
   return value
  with patch.object(journal,'query',side_effect=large):self.assertTrue(self.f.publish())
  self.assertGreater(self.sidecar().stat().st_size,16384);self.assertLess(quick._path(self.f.gpu,self.f.bound()).stat().st_size,16384)
  with self.no_full():self.assertIsNotNone(self.f.resume())
 def test_missing_or_corrupt_sidecar_keeps_strict_legacy_validation(self):
  for corrupt in(False,True):
   with self.subTest(corrupt=corrupt):
    self.assertTrue(self.f.publish());path=self.sidecar()
    if corrupt:path.write_bytes(b'bad persisted proof')
    else:path.unlink()
    with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
     result=self.f.resume();self.assertEqual(full.call_count,1)
    # A damaged content-addressed proof is retained rather than overwritten;
    # the strict preparation result remains usable, without its fast proof.
    self.assertIsNotNone(result)
    if corrupt:self.assertEqual(path.read_bytes(),b'bad persisted proof')
 def forged(self,edit):
  saved=self.saved();body=json.loads(self.sidecar(saved).read_text());edit(body)
  raw=(json.dumps(body,sort_keys=True,separators=(',',':'))+'\n').encode();sha=hashlib.sha256(raw).hexdigest()
  path=self.f.cache/('f3-static-history-'+self.f.bound()['identity']+'-'+sha+'.json');quick.write_json(path,body)
  saved['static_history']=dict(schema=1,sha256=sha,bytes=len(raw));quick.write_json(quick._path(self.f.gpu,self.f.bound()),saved)
 def test_bool_wrong_generation_binding_scope_and_unparseable_events_never_supply_fast_proof(self):
  edits=[lambda b:b.update(histories=True),lambda b:b['context'].update(identity='0'*64),lambda b:b.update(binding='0'*64),
   lambda b:b['histories'][0].update(roots=[str(self.f.root)]),lambda b:b['histories'][0].update(journal=True),
   lambda b:b['histories'][0]['journal'].update(events={'ready':True})]
  for edit in edits:
   with self.subTest(edit=edits.index(edit)):
    self.assertTrue(self.f.publish());self.forged(edit)
    with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
 def test_changed_catalogue_missing_file_new_member_or_bad_ready_rejects_before_capture(self):
  paths=[self.f.generation/'catalog.json',self.f.generation/'static-program-index.jsonl',self.f.generation/'READY.json']
  for p in paths:
   self.assertTrue(self.f.publish());old=p.read_bytes();p.write_bytes(b'actual corruption')
   self.assertIsNone(self.f.resume());p.write_bytes(old)
  self.assertTrue(self.f.publish());new=self.f.generation/'unexpected.bin';new.write_bytes(b'unregistered output')
  self.assertIsNone(self.f.resume());new.unlink()
  self.assertEqual(self.f.calls,[])
 def test_same_bytes_inode_change_full_revalidates_then_fast_again(self):
  self.assertTrue(self.f.publish());p=self.f.generation/'catalog.json';tmp=p.with_suffix('.new');tmp.write_bytes(p.read_bytes());tmp.replace(p)
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
  with self.no_full():self.assertIsNotNone(self.f.resume())
 def test_source_ready_and_readonly_mode_still_rejected(self):
  self.assertTrue(self.f.publish());p=self.f.view.parent/'READY.json';old=p.read_bytes();p.write_bytes(b'{}');self.assertIsNone(self.f.resume());p.write_bytes(old)
  self.assertTrue(self.f.publish());self.f.view.chmod(0o700);self.assertIsNone(self.f.resume());self.f.view.chmod(0o500)
 def test_capture_mutations_close_history_without_full_revalidation(self):
  for p in (self.f.generation/'catalog.json',self.f.view.parent/'READY.json'):
   self.assertTrue(self.f.publish());old=p.read_bytes()
   def capture(**kw):
    result=self.f.capture(**kw);p.write_bytes(b'changed during capture');return result
   with self.no_full():self.assertIsNone(self.f.resume(configure_capture=capture))
   p.write_bytes(old)
 def test_lost_history_cannot_skip_strict_validation(self):
  self.assertTrue(self.f.publish())
  with patch.object(journal,'unchanged',return_value=False),patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertIsNone(self.f.resume());self.assertEqual(full.call_count,1)
 def test_nonce_supervisor_code_cohort_or_abi_binding_cannot_use_previous_history(self):
  self.assertTrue(self.f.publish())
  for name,value in [('BB_ARM_SESSION_NONCE','3'*32),('BB_ARM_RESTART_NONCE','4'*32),('BB_ONLINE','1')]:
   self.assertIsNone(self.f.resume(environment={**self.f.env,'BB_QUICKLOAD_PENDING':'1',name:value}))
  self.f.owner['start']='new supervisor';self.assertIsNone(self.f.resume());self.f.owner['start']='Tue Oct 27 01:02:03 2026'
  self.assertIsNone(self.f.resume(cohort='b'*64));(self.f.stage/'GAME-PSO-COMPONENT.json').write_text('{"abi":"changed"}')
  self.assertIsNone(self.f.resume())
 def test_warm_opaque_context_publishes_f3_without_full_reread_and_projects_only_existing_pins(self):
  local=self.f.local_env();cache=self.f.gpu/'cache';cache.mkdir();(cache/'pso.bin').write_bytes(b'authored native output')
  self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(self.f.bound()),context=self.f.context,gpu=self.f.gpu,local_environment=local))
  schedule=quick.prepared_warm(bound=self.f.bound(),environment=self.f.env,gpu=self.f.gpu,tool_check=lambda *a:True)
  self.assertIsNotNone(schedule)
  with self.no_full():
   self.assertTrue(quick.publish(bound=self.f.bound(),context=schedule['context'],gpu=self.f.gpu,probe=self.f.probe,cwd_probe=self.f.cwd_probe))
   self.assertIsNotNone(self.f.resume())
  interval=json.loads(self.sidecar().read_text())['histories'][0];original=schedule['products']['journal']
  self.assertEqual(interval['journal']['events'],original['events']);self.assertEqual(interval['journal']['cursor'],original['cursor'])
  self.assertEqual(interval['journal']['pins'],{n:original['pins'][n]for n in interval['roots']})
  self.assertEqual(set(interval['roots']),{str(self.f.generation),str(self.f.view)})
 def test_sidecar_links_or_world_writable_proof_never_skip_original_full(self):
  self.assertTrue(self.f.publish());p=self.sidecar();p.chmod(0o644)
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
  self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o644)
 def test_unavailable_initial_history_preserves_full_fallback_then_recovers_when_observable(self):
  with patch.object(journal,'query',return_value=None):self.assertTrue(self.f.publish())
  self.assertNotIn('static_history',self.saved())
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
  self.assertIn('static_history',self.saved())
  with self.no_full():self.assertIsNotNone(self.f.resume())
 def test_history_hash_tamper_cannot_enter_fast_path_and_bad_evidence_is_preserved(self):
  self.assertTrue(self.f.publish());path=self.sidecar();raw=path.read_bytes();path.write_bytes(raw+b' ')
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
  self.assertEqual(path.read_bytes(),raw+b' ')
 def test_foreign_volume_or_pin_cannot_supply_unchanged_history(self):
  def foreign(body):
   interval=body['histories'][0];root=interval['roots'][0];interval['journal']['pins'][root][-2]='other-volume'
  self.assertTrue(self.f.publish());self.forged(foreign)
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
 def test_missing_before_cursor_or_incomplete_token_cannot_supply_fast_proof(self):
  for field,value in [('cursor',None),('complete',False)]:
   self.assertTrue(self.f.publish());self.forged(lambda b:b['histories'][0]['journal'].update({field:value}))
   with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:self.assertIsNotNone(self.f.resume());self.assertEqual(full.call_count,1)
 def test_publication_metadata_mutation_after_sidecar_is_fenced(self):
  original=quick.write_json
  def changed(path,value):
   original(path,value)
   if Path(path).name.startswith('f3-static-history-'):(self.f.generation/'catalog.json').write_bytes(b'mutated during publication')
  with patch.object(quick,'write_json',side_effect=changed):self.assertFalse(self.f.publish())
  self.assertFalse(quick._path(self.f.gpu,self.f.bound()).exists())
 def test_legacy_resume_fences_mutation_during_history_upgrade(self):
  self.assertTrue(self.f.publish());saved=self.saved();saved.pop('static_history');quick.write_json(quick._path(self.f.gpu,self.f.bound()),saved)
  original=quick.write_json
  def changed(path,value):
   original(path,value)
   if Path(path).name.startswith('f3-static-history-'):(self.f.generation/'catalog.json').write_bytes(b'mutated during upgrade')
  with patch.object(quick,'write_json',side_effect=changed):self.assertIsNone(self.f.resume())
 def test_sidecar_write_is_outside_confirmed_generation_and_snapshot_roots(self):
  self.assertTrue(self.f.publish());body=json.loads(self.sidecar().read_text())
  for interval in body['histories']:
   self.assertFalse(any(self.sidecar().is_relative_to(root)for root in interval['roots']))
   self.assertTrue(self.j.unchanged(interval['journal'],interval['roots']))
 def test_after_capture_source_snapshot_addition_is_fenced(self):
  self.assertTrue(self.f.publish())
  def changed(**kw):
   result=self.f.capture(**kw);self.f.view.chmod(0o700);(self.f.view/'unexpected').write_bytes(b'new source');self.f.view.chmod(0o500);return result
  with self.no_full():self.assertIsNone(self.f.resume(configure_capture=changed))
 def test_json_roundtrip_warm_context_cannot_masquerade_as_opaque_handoff(self):
  local=self.f.local_env();self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(self.f.bound()),context=self.f.context,gpu=self.f.gpu,local_environment=local))
  schedule=quick.prepared_warm(bound=self.f.bound(),environment=self.f.env,gpu=self.f.gpu,tool_check=lambda *a:True)
  plain=json.loads(json.dumps(schedule['context']))
  with patch.object(quick,'read_ready',wraps=quick.read_ready)as full:
   self.assertTrue(quick.publish(bound=self.f.bound(),context=plain,gpu=self.f.gpu,probe=self.f.probe,cwd_probe=self.f.cwd_probe));self.assertEqual(full.call_count,1)
 def test_completed_warm_resume_keeps_proof_for_existing_local_publication_call(self):
  local=self.f.local_env();self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(self.f.bound()),context=self.f.context,gpu=self.f.gpu,local_environment=local))
  schedule=quick.prepared_warm(bound=self.f.bound(),environment=self.f.env,gpu=self.f.gpu,tool_check=lambda *a:True)
  with self.no_full():
   result=quick.resume_warm(schedule=schedule,gpu=self.f.gpu,component=self.f.component,backend=self.f.stage/'library',cohort=self.f.cohort,check=lambda:None,configure_capture=self.f.capture)
   self.assertIsNotNone(result)
   self.assertTrue(quick.publish(bound=self.f.bound(),context=schedule['context'],gpu=self.f.gpu,probe=self.f.probe,cwd_probe=self.f.cwd_probe))
 def test_repair_shallow_copy_refreshes_original_context_for_publication_without_full_reread(self):
  from types import SimpleNamespace
  import test_warm_preparation as warm_fixture
  import test_required_artifact_recovery as recovery
  import launcher_game_pso as launcher
  local=self.f.local_env();cache=self.f.gpu/'cache';cache.mkdir()
  folder,key,_,publish=warm_fixture.Warm.native_output(SimpleNamespace(cache=cache))
  archive=publish(b'original native archive',10)
  queue=self.f.root/'state/game-pso-launch-123';queue.mkdir(parents=True);manifest=queue/'candidates-owned.jsonl';manifest.write_text('{"authored":"queue"}\n')
  context={**self.f.context,'required_manifest':dict(schema=1,path=str(manifest),sha256=quick.file_sha(manifest)[0],required=1)}
  self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(self.f.bound()),context=context,gpu=self.f.gpu,local_environment=local))
  archive.write_bytes(b'BAD')
  schedule=quick.prepared_warm(bound=self.f.bound(),environment=self.f.env,gpu=self.f.gpu,tool_check=lambda *a:True)
  self.assertEqual(schedule['_warm_native_recovery'],[str(archive)]);original_context=schedule['context']
  report=recovery.completed(context['required_manifest']['sha256'])
  def repaired(**kw):publish(b'naturally repaired exact target',11);return report
  with self.no_full(),patch.object(quick,'registered_local',return_value=True),patch.object(launcher,'_run_required_queue',side_effect=repaired):
   result=launcher._repair_required_queue(schedule=schedule,project=self.f.root,runtime_profile=None,component=self.f.component,gpu=self.f.gpu,cohort=self.f.cohort,environment=self.f.env,options={},check=lambda **kw:None,runner=None,backend=self.f.stage/'library',configure_capture=self.f.capture)
   self.assertEqual(result['status'],'required-artifacts-repaired');self.assertIs(schedule['context'],original_context)
   self.assertTrue(quick.publish(bound=self.f.bound(),context=schedule['context'],gpu=self.f.gpu,probe=self.f.probe,cwd_probe=self.f.cwd_probe))
 def test_F3_one_interval_has_only_before_read_and_after_capture_gateway_queries(self):
  self.assertTrue(self.f.publish());self.j.calls.clear()
  with self.no_full():self.assertIsNotNone(self.f.resume())
  self.assertEqual(len(self.j.calls),2)
  expected={str(self.f.generation),str(self.f.view)}
  self.assertEqual([set(roots)for roots,previous in self.j.calls],[expected,expected])
  self.assertTrue(all(previous is not None for roots,previous in self.j.calls))
 def test_same_call_history_handoff_is_private_single_use_and_scoped(self):
  self.assertTrue(self.f.publish());saved=self.saved();bound=self.f.bound()
  handoff=quick._static_history(saved,bound,self.f.gpu,lambda:None);proof=handoff._proof
  for fake in(True,{},json.loads(json.dumps(saved))):
   with self.assertRaisesRegex(ValueError,'private static history handoff'):
    quick._context(saved['context'],self.f.gpu,lambda:None,static_proof=proof,history_handoff=fake)
  with self.assertRaisesRegex(ValueError,'private static history handoff authority'):
   quick._StaticHistoryHandoff(object(),proof)
  with self.assertRaisesRegex(ValueError,'handoff differs'):
   quick._context({**saved['context'],'identity':'0'*64},self.f.gpu,lambda:None,static_proof=proof,history_handoff=handoff)
  quick._context(saved['context'],self.f.gpu,lambda:None,static_proof=proof,history_handoff=handoff)
  with self.assertRaisesRegex(ValueError,'handoff differs'):
   quick._context(saved['context'],self.f.gpu,lambda:None,static_proof=proof,history_handoff=handoff)
 def test_F3_metadata_read_mutation_is_caught_by_final_fence_without_middle_query(self):
  self.assertTrue(self.f.publish());actual=quick.checked_bytes
  def changed(path,**kw):
   result=actual(path,**kw)
   if Path(path)==self.f.generation/'READY.json':(self.f.generation/'catalog.json').write_bytes(b'changed between BEFORE check and capture')
   return result
  self.j.calls.clear()
  with self.no_full(),patch.object(quick,'checked_bytes',side_effect=changed):self.assertIsNone(self.f.resume())
  self.assertEqual(len(self.j.calls),2);self.assertEqual(len(self.f.calls),1)
 def test_payload_scope_root_or_context_change_cannot_relabel_accepted_proof(self):
  self.assertTrue(self.f.publish());saved=self.saved();saved['context']['identity']='0'*64;quick.write_json(quick._path(self.f.gpu,self.f.bound()),saved)
  self.assertIsNone(self.f.resume());self.assertEqual(self.f.calls,[])


class CatalogueHandoff(unittest.TestCase):
 def setUp(self):
  self.a=source_fixture.SourceView();self.a.setUp();self.addCleanup(self.a.tearDown);self.j=Journal()
  for p in [patch.object(journal,'query',side_effect=self.j.query),patch.object(journal,'unchanged',side_effect=self.j.unchanged)]:p.start();self.addCleanup(p.stop)
  self.source=self.a.base/'native';self.source.mkdir();self.runs=0
 def runner(self,path,check):
  self.runs+=1;request=json.loads(path.read_text());self.last_request=request;out=Path(request['output'])
  authored_capture_ready(out,request['identity'],game_root=request['game_root'],index='authored index')
 def prepare(self):
  view=self.a.prepare()
  with patch.object(catalog,'scanner_identity',return_value='a'*64):return catalog.prepare(project=self.a.project,gpu_root=self.a.gpu,game_root=view['game_root'],source_root=self.source,cohort='b'*64,runner=self.runner)
 def test_catalogue_original_complete_read_once_then_pending_and_two_publications_need_no_full(self):
  with patch.object(catalog,'read_ready',wraps=catalog.read_ready)as full:prepared=self.prepare();self.assertEqual(full.call_count,1)
  context=quick.pending(prepared);self.assertIsNotNone(getattr(context,'_static_context_proof',None))
  self.assertNotIn('_static_context_proof',json.dumps(context))
  with patch.object(quick,'read_ready',side_effect=AssertionError('original catalogue proof discarded')):
   for _ in range(2):self.assertEqual(quick._context(context,self.a.gpu,lambda:None)['catalog'],prepared['catalog'])
  self.assertEqual(self.runs,1)
 def test_real_catalogue_to_game_prepare_keeps_opaque_context_out_of_worker_and_public_json(self):
  import test_launcher_game_pso_automatic as entry_fixture
  f=entry_fixture.Entry();f.setUp();self.addCleanup(f.tearDown);prepared=self.prepare()
  f.project=self.a.project;f.gpu=self.a.gpu;f.env['BB_GPU_USER_DIR']=str(self.a.gpu);f.component['automatic_capture_schema']=1
  with patch.object(quick,'read_ready',side_effect=AssertionError('complete catalogue handoff discarded')):
   result=f.prepare(prepared_inputs=prepared,restart_binding=dict(authored=True),capture_configure=f.configured_capture)
   self.assertEqual(result['status'],'empty');context=result['_restart_context']
   self.assertIsInstance(context,quick._Context);quick._context(context,self.a.gpu,lambda:None)
  for value in (self.last_request,prepared['report'],result):
   encoded=json.dumps(value);self.assertNotIn('_catalogue_context_proof',encoded);self.assertNotIn('_static_context_proof',encoded)
  self.assertEqual(set(self.last_request),{'game_root','source_root','output','identity','source_files','source_journal','resource_audit'})
  self.assertIs(self.last_request['resource_audit'],False)
 def test_original_complete_catalogue_proof_reaches_both_real_publication_entries(self):
  prepared=self.prepare();context=quick.pending(prepared);f=fixture.Restart();f.setUp();self.addCleanup(f.tearDown)
  f.gpu=self.a.gpu;f.cache=self.a.gpu/'automatic-game-inputs';f.game=self.a.game
  f.env.update(BB_GPU_USER_DIR=str(f.gpu),BB_GAME_DIR=str(f.game),BB_DATA_DIR=str(self.a.base),BB_MODS_DIR=str(self.a.mods))
  local=f.local_env();bound=f.bound();(f.cache/('runtime-'+f.cohort)).mkdir()
  with patch.object(quick,'read_ready',side_effect=AssertionError('publication repeated complete catalogue')):
   self.assertTrue(quick.publish(bound=bound,context=context,gpu=f.gpu,probe=f.probe,cwd_probe=f.cwd_probe))
   self.assertTrue(quick.publish_warm(anchor=quick.warm_anchor(bound),context=context,gpu=f.gpu,local_environment=local))
   self.assertIsNotNone(f.resume())
  self.assertEqual(self.runs,1)
 def test_two_interval_F3_has_four_gateway_queries_and_pending_has_none(self):
  prepared=self.prepare();self.j.calls.clear();context=quick.pending(prepared)
  self.assertEqual(self.j.calls,[])
  f=fixture.Restart();f.setUp();self.addCleanup(f.tearDown)
  f.gpu=self.a.gpu;f.cache=self.a.gpu/'automatic-game-inputs';f.game=self.a.game
  f.env.update(BB_GPU_USER_DIR=str(f.gpu),BB_GAME_DIR=str(f.game),BB_DATA_DIR=str(self.a.base),BB_MODS_DIR=str(self.a.mods))
  (f.cache/('runtime-'+f.cohort)).mkdir();bound=f.bound()
  self.assertTrue(quick.publish(bound=bound,context=context,gpu=f.gpu,probe=f.probe,cwd_probe=f.cwd_probe))
  self.j.calls.clear()
  with patch.object(quick,'read_ready',side_effect=AssertionError('full catalogue')):self.assertIsNotNone(f.resume())
  self.assertEqual(len(self.j.calls),4)
  expected=[[str(prepared['generation'])],[str(prepared['game_root'].parent)]]
  self.assertEqual([roots for roots,previous in self.j.calls],expected+expected)
 def test_pending_transport_does_not_query_but_intervening_finalization_change_still_refuses(self):
  prepared=self.prepare();self.j.calls.clear();context=quick.pending(prepared);self.assertEqual(self.j.calls,[])
  (prepared['generation']/'catalog.json').write_bytes(b'changed while caller finalizes libraries')
  with patch.object(quick,'read_ready',side_effect=AssertionError('no hidden full fallback')):
   with self.assertRaises(ValueError):quick._context(context,self.a.gpu,lambda:None)
 def test_inflight_catalogue_change_does_not_issue_current_proof(self):
  original=catalog.read_ready
  def changed(path,identity):
   result=original(path,identity)
   if result is not None:(Path(path)/'catalog.json').write_bytes(b'changed after complete validation')
   return result
  with patch.object(catalog,'read_ready',side_effect=changed):prepared=self.prepare()
  self.assertIsNone(prepared['_catalogue_context_proof'])
  with self.assertRaises(ValueError):quick._context(quick.pending(prepared),self.a.gpu,lambda:None)
 def test_counterfeit_json_or_foreign_pending_tuple_cannot_supply_opaque_proof(self):
  prepared=self.prepare();proof=prepared['_catalogue_context_proof'];self.assertIsNotNone(proof)
  fake={**prepared,'_catalogue_context_proof':dict(ready=True)};self.assertIsNone(getattr(quick.pending(fake),'_static_context_proof',None))
  with self.assertRaisesRegex(ValueError,'handoff differs'):quick.pending({**prepared,'identity':'0'*64})
  with self.assertRaisesRegex(ValueError,'private catalogue'):catalog._CatalogueContextProof(object(),self.a.gpu,proof.context,proof.histories)


@unittest.skipUnless(sys.platform=='darwin','actual FSEvents provider is Darwin-only')
class NativeGatewayCount(unittest.TestCase):
 def test_actual_FSEvents_provider_F3_uses_two_gateway_queries(self):
  f=fixture.Restart();f.setUp();self.addCleanup(f.tearDown);actual=journal.query;calls=[]
  def counted(roots,previous=None,**kw):
   calls.append((list(map(str,roots)),previous));return actual(roots,previous,**kw)
  with patch.object(journal,'query',side_effect=counted):
   self.assertTrue(f.publish())
   if 'static_history'not in json.loads(quick._path(f.gpu,f.bound()).read_text()):self.skipTest('current native history unavailable; strict fallback still published')
   calls.clear()
   with patch.object(quick,'read_ready',side_effect=AssertionError('native history did not fast-resume')):self.assertIsNotNone(f.resume())
  self.assertEqual(len(calls),2)
  self.assertEqual([set(roots)for roots,previous in calls],[{str(f.generation),str(f.view)}]*2)

 def test_actual_FSEvents_two_intervals_use_four_gateway_queries(self):
  f=fixture.Restart();f.setUp();self.addCleanup(f.tearDown);actual=journal.query;calls=[]
  def counted(roots,previous=None,**kw):
   calls.append((list(map(str,roots)),previous));return actual(roots,previous,**kw)
  with patch.object(journal,'query',side_effect=counted):
   self.assertTrue(f.publish());hint=quick._path(f.gpu,f.bound());saved=json.loads(hint.read_text())
   if 'static_history'not in saved:self.skipTest('native history unavailable; full fallback preserved')
   ref=saved['static_history'];path=f.cache/('f3-static-history-'+f.bound()['identity']+'-'+ref['sha256']+'.json');body=json.loads(path.read_text())
   original=body['histories'][0];roots=original['roots'];token=original['journal']
   # Lossless subset projection of the SAME legitimately observed native token;
   # retain original cursor/events/volume. Only its rootpins are selected.
   body['histories']=[dict(roots=[root],journal={**token,'pins':{root:token['pins'][root]}})for root in roots]
   raw=(json.dumps(body,sort_keys=True,separators=(',',':'))+'\n').encode();sha=hashlib.sha256(raw).hexdigest()
   quick.write_json(f.cache/('f3-static-history-'+f.bound()['identity']+'-'+sha+'.json'),body)
   saved['static_history']=dict(schema=1,sha256=sha,bytes=len(raw));quick.write_json(hint,saved);calls.clear()
   with patch.object(quick,'read_ready',side_effect=AssertionError('full catalogue')):self.assertIsNotNone(f.resume())
  self.assertEqual(len(calls),4);self.assertEqual([names for names,previous in calls],[[root]for root in roots]*2)


if __name__=='__main__':unittest.main()
