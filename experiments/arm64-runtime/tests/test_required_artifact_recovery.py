"""Known output faults may reuse inputs; actual native readiness stays mandatory."""
from pathlib import Path
import copy,hashlib,json,os,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_warm_preparation as fixture
import quick_restart_preparation as quick
import launcher_game_pso as launcher
import startup_change_journal as journal
from game_pso_queue import digest,verified_completion_schedule

def completed(manifest,required=1):
 body=dict(schema=1,kind='current-verified-required-queue',manifest_sha256=manifest,job_id='1'*64,cycle_id='2'*32,context_sha256='3'*64,environment_identity='4'*64,required=required,scheduled_reused=0,native_hits=0,native_built=required,bindings_sha256='5'*64,artifact_authority=False)
 r=dict(status='completed',required_preparation_complete=True,index_complete=True,cycle_stage='done',unique_units=required,completed=required,visited=required,scheduled_reused=0,verified_artifact_hits=0,manifest_sha256=manifest,active_manifest_sha256=manifest,incoming_manifest_sha256=manifest,job_id=body['job_id'],cycle_id=body['cycle_id'],current_context_sha256=body['context_sha256'],final_environment_verification=dict(status='environment-verified',environment_identity=body['environment_identity']),completion_coverage=dict(body=body,sha256=digest(body)))
 r.update({k:0 for k in('deferred','rejected','protection_stops','index_rejected','source_late_deferred','provisional_native','not_visited')});assert verified_completion_schedule(r);return r

class QueueEntryPhases(unittest.TestCase):
 def test_incremental_record_and_repair_reach_the_actual_queue_entry(self):
  from contextlib import redirect_stdout
  from io import StringIO
  from tempfile import TemporaryDirectory
  with TemporaryDirectory(prefix='bb-pso-entry-',dir='/private/tmp') as name:
   project=Path(name);gpu=project/'state'/'gpu';(gpu/'game-pso-progress').mkdir(parents=True)
   component=dict.fromkeys(('worker','worker_sha256','library_sha256','layout','layout_sha256','source_root'),'test')
   for phase,flags,tag in (
       ('record',dict(selected=True,record=True),'record-pso-keys'),
       ('prepare',dict(repair=True),'repair-pso-keys')):
    def runner(config):
     self.assertEqual(config['phase'],phase)
     self.assertTrue(config['progress_root'].is_dir())
     self.assertEqual(config['allow_compile'],phase=='prepare')
     return config['progress_root']
    stream=StringIO()
    with redirect_stdout(stream):
     progress=launcher._run_required_queue(project=project,runtime_profile=None,component=component,
       manifest=project/'manifest',cohort='0'*64,gpu=gpu,artifact=gpu/'cache',environment={},
       options={},check=lambda **_:None,runner=runner,**flags)
    events=[json.loads(line.removeprefix('Metal preparation phase: ')) for line in stream.getvalue().splitlines()]
    self.assertEqual([(e['phase'],e['event']) for e in events],[(tag,'start'),(tag,'end')])
    self.assertEqual(progress.exists(),phase=='prepare')

class Recovery(unittest.TestCase):
 def setUp(self):
  self.w=fixture.Warm();self.w.setUp();self.addCleanup(self.w.doCleanups);self.f=self.w.f
  self.folder,self.key,_,self.publish=self.w.native_output();self.archive=self.publish(b'original archive',10)
  self.products,self.events=self.w.product_events([self.archive]);self.archive.write_bytes(b'BAD')
  self.patches=[patch.object(journal,'query',return_value=self.events),patch.object(journal,'unchanged',return_value=True)]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def current(self,**kw):return quick._products_current(self.products,self.f.context,lambda:None,**kw)
 def test_registered_missing_or_corrupt_output_is_repair_only_not_ready(self):
  for absent in(False,True):
   if absent:self.archive.unlink()
   failed=set();self.assertTrue(self.current(recoverable=failed));self.assertEqual(failed,{str(self.archive)})
   try:self.assertFalse(self.current())
   except FileNotFoundError:self.assertTrue(absent)
  self.assertIsNone(self.w.resume({'_warm_native_recovery':[str(self.archive)]}))
 def test_preference_alias_does_not_block_an_independently_witnessed_output_fault(self):
  self.archive.write_bytes(b'original archive')
  preference=self.folder/'startup-entry.json'
  prep=self.folder.name.removeprefix('native-pipeline-artifacts-v1-')
  preference.write_text(json.dumps(dict(schema=1,preparation=prep,key=self.key)))
  self.products,events=self.w.product_events([preference,self.archive])
  self.events.clear();self.events.update(events)
  original=list(self.events['events'])
  for absent in (False,True):
   if absent:self.archive.unlink()
   else:self.archive.write_bytes(b'BAD')
   failed=set()
   self.assertTrue(self.current(recoverable=failed))
   self.assertEqual(failed,{str(self.archive)})
   self.events['events']=[event for event in original if event[3]==str(preference).lstrip('/')]
   failed=set()
   self.assertTrue(self.current(recoverable=failed))
   self.assertFalse(failed)
   self.assertTrue(self.current())
   self.events['events']=original

 def test_unrelated_vertex_preference_does_not_expand_a_base_recipe_repair(self):
  from pso_startup_schedule import startup_preference
  vertex_archive=self.archive;vertex_archive.write_bytes(b'original archive')
  vertex_preference=self.folder/'startup-entry.json'
  prep=self.folder.name.removeprefix('native-pipeline-artifacts-v1-')
  quick.write_json(vertex_preference,dict(schema=1,preparation=prep,key=self.key))
  self.assertIsNotNone(startup_preference(vertex_preference,lambda:None))

  self.folder=self.folder.parent.parent/self.folder.name;self.folder.mkdir()
  self.key='e'*64
  def publish(blob,pid):
   sha=hashlib.sha256(blob).hexdigest()
   archive=self.folder/(self.key+'-'+sha+'-'+str(pid)+'-1.binaryarchive');archive.write_bytes(blob)
   quick.write_json(self.folder/(self.key+'.json'),dict(schema=1,preparation=prep,
       recipe_key=self.key,archive=archive.name,archive_sha256=sha,archive_bytes=len(blob)))
   return archive
  self.archive=publish(b'original base archive',10)
  self.products,events=self.w.product_events([vertex_preference,self.archive])
  self.events.clear();self.events.update(events)
  self.archive.write_bytes(b'damaged base')
  vertex_archive.write_bytes(b'bad unrelated target')
  self.assertIsNone(startup_preference(vertex_preference,lambda:None))
  original=list(self.events['events'])
  self.events['events']=original[:1]
  failed=set()
  self.assertTrue(self.current(recoverable=failed))
  self.assertFalse(failed) # The optional selector cannot witness a repair.
  self.assertTrue(self.current())
  self.events['events']=original+[[1,3,0,str(vertex_archive).lstrip('/')]]
  failed=set();self.assertTrue(self.current(recoverable=failed))
  self.assertEqual(failed,{str(self.archive),str(vertex_archive)}) # A real output event still matters.
  self.events['events']=original
  failed=set();diagnostic={}
  self.assertTrue(self.current(recoverable=failed,diagnostic=diagnostic))
  self.assertEqual(failed,{str(self.archive)})
  self.assertEqual(diagnostic['unrelated_startup_preference_events'],1)
  vertex_preference.chmod(0o666)
  self.assertFalse(self.current(recoverable=set()))
  vertex_preference.chmod(0o600)
  raw=vertex_preference.read_bytes();vertex_preference.write_bytes(b'malformed optional selector')
  self.assertFalse(self.current(recoverable=set()));vertex_preference.write_bytes(raw)

  schedule,line,recipe=self.indexed_schedule()
  def worker(**kw):
   self.assertTrue(kw['repair']);self.assertEqual(kw['manifest'].read_bytes(),line)
   blob=b'base repair only';new=publish(blob,11)
   self.events['events'] += [[1,10+i,0,str(p).lstrip('/')] for i,p in enumerate((self.pointer,new))]
   report=completed(hashlib.sha256(line).hexdigest())
   report['outcomes_preview']=[self.outcome(recipe,blob)]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=worker) as invoked:
   repaired=self.repair(schedule,None);invoked.assert_called_once()
  self.assertEqual(repaired['status'],'required-artifacts-repaired')
  self.assertEqual(repaired['native_recovery']['affected_recipes'],1)
  self.assertFalse(repaired['native_recovery']['full_required_queue_invoked'])
  self.assertIsNone(startup_preference(vertex_preference,lambda:None))

 def test_unknown_or_changed_real_input_never_enters_repair_path(self):
  for path in(self.w.cache/'unknown.key',self.f.view/'changed-source'):
   if path.parent==self.f.view:self.f.view.chmod(0o700)
   path.write_bytes(b'changed');self.events['events'].append([1,100,0,str(path).lstrip('/')])
   self.assertFalse(self.current(recoverable=set()));self.events['events'].pop();path.unlink()
   if path.parent==self.f.view:self.f.view.chmod(0o500)
  known=self.w.cache/'pso.bin';known.write_bytes(b'changed known input');self.events['events'].append([1,101,0,str(known).lstrip('/')]);self.assertFalse(self.current(recoverable=set()))
 def test_alias_hardlink_or_unsafe_access_is_not_an_output_only_repair(self):
  self.archive.chmod(0o666);self.assertFalse(self.current(recoverable=set()));self.archive.chmod(0o600)
  self.archive.unlink();self.archive.symlink_to(self.w.cache/'pso.bin');self.assertFalse(self.current(recoverable=set()))
  self.archive.unlink();self.archive.write_bytes(b'BAD');os.link(self.archive,self.folder/'hardlink')
  self.assertFalse(self.current(recoverable=set()))
 def test_registered_damaged_pointer_is_repair_only_and_unregistered_fault_refuses(self):
  pointer=self.folder/(self.key+'.json');self.events['events']=[[1,1,0,str(pointer).lstrip('/')]];pointer.write_bytes(b'BAD')
  failed=set();self.assertTrue(self.current(recoverable=failed));self.assertEqual(failed,{str(pointer)})
  del self.products['files'][str(pointer)]
  with self.assertRaises(ValueError):self.current(recoverable=set())
 def test_product_change_during_confirmation_refuses_recovery(self):
  with patch.object(journal,'unchanged',return_value=False):self.assertFalse(self.current(recoverable=set()))
 def test_warm_receipt_classifies_fault_without_claiming_ready_and_legacy_falls_back(self):
  context=self.schedule()['context']
  for queued in(False,True):
   selected=context if queued else self.f.context
   self.archive.write_bytes(b'original archive')
   with patch.object(journal,'query',return_value=self.products['journal']):self.assertTrue(self.w.publish(context=selected))
   self.archive.write_bytes(b'BAD');value=self.w.load()
   if queued:
    self.assertEqual(value['_warm_native_recovery'],[str(self.archive)]);self.assertIsNone(self.w.resume(value))
   else:self.assertIsNone(value)
 def schedule(self):
  folder=self.f.root/'state/game-pso-launch-1';folder.mkdir(parents=True);self.manifest=folder/'candidates-owned.jsonl';self.manifest.write_text('{"authored":"queue"}\n')
  context={**self.f.context,'required_manifest':dict(schema=1,path=str(self.manifest),sha256=hashlib.sha256(self.manifest.read_bytes()).hexdigest(),required=1)}
  return dict(schema=1,kind='unchanged-preparation-schedule',artifact_authority=False,
      binding=quick.warm_binding(self.w.bound),source=quick.warm_anchor(self.w.bound),context=context,
      products=self.products,local=self.w.local,_warm_native_recovery=[str(self.archive)])
 def repair(self,schedule,runner):
  with patch.object(quick,'registered_local',return_value=getattr(self,'same_environment',True)):
   return launcher._repair_required_queue(schedule=schedule,project=self.f.root,runtime_profile=None,component=self.f.component,gpu=self.f.gpu,cohort=self.f.cohort,environment=self.f.env,options={},check=lambda **kw:None,runner=runner,backend=self.f.stage/'library',configure_capture=self.f.capture)
 def test_original_queue_success_requires_actual_repaired_output_then_capture_admission(self):
  schedule=self.schedule();report=completed(schedule['context']['required_manifest']['sha256'])
  def runner(**kw):
   self.assertEqual(kw['manifest'],self.manifest);new=self.publish(b'repaired archive',11)
   self.events['events']+=[[1,2,0,str(self.folder/(self.key+'.json')).lstrip('/')],[1,3,0,str(new).lstrip('/')]]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner)as original,patch.object(quick,'_inventory',side_effect=AssertionError('full inventory rebuild')):
   value=self.repair(schedule,None);self.assertEqual(value['status'],'required-artifacts-repaired');self.assertTrue(value['native_recovery']['original_required_queue_reused']);self.assertFalse(value['native_recovery']['source_catalogue_modules_rescanned']);self.assertTrue(value['native_recovery']['full_required_queue_invoked']);original.assert_called_once()
 def indexed_schedule(self):
  schedule=self.schedule()
  units=[dict(record_type='offline-pso-input',recipe_blob_identity=ch*64,
      execution_policy=dict(candidate_preparation=dict(policy_eligible=True))) for ch in ('a','b','c')]
  lines=[(json.dumps(unit)+'\n').encode() for unit in units]
  payload=b''.join(lines);self.manifest.write_bytes(payload)
  self.pointer=self.folder/(self.key+'.json')
  schedule['context'].update(required_manifest=dict(schema=1,path=str(self.manifest),
      sha256=hashlib.sha256(payload).hexdigest(),required=len(units)),
      required_native_recipes={str(self.pointer):[[len(lines[0]),len(lines[1]),hashlib.sha256(lines[1]).hexdigest()]]})
  return schedule,lines[1],units[1]['recipe_blob_identity']
 def outcome(self,recipe,blob):
  return dict(phase='prepare',exit=0,recipe=recipe,
      worker=dict(native_pipeline_ready=True,artifact_publication_observed=True,artifact_counts=dict(attempts=1,built=1)),
      artifact_events=[dict(key=self.key,state=2,archive_sha256=hashlib.sha256(blob).hexdigest())])
 def test_indexed_corrupt_archive_dispatches_only_its_actual_recipe(self):
  schedule,line,recipe=self.indexed_schedule()
  def runner(**kw):
   self.assertTrue(kw['repair'])
   self.assertEqual(kw['manifest'].read_bytes(),line)
   new=self.publish(b'repaired archive',11)
   self.events['events']+=[[1,2,0,str(self.pointer).lstrip('/')],[1,3,0,str(new).lstrip('/')]]
   report=completed(hashlib.sha256(line).hexdigest())
   report['outcomes_preview']=[self.outcome(recipe,b'repaired archive')]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner)as invoked:
   value=self.repair(schedule,None);invoked.assert_called_once()
  self.assertEqual(invoked.call_args.kwargs['repair_local'],schedule['local'])
  self.assertEqual(value['status'],'required-artifacts-repaired')
  self.assertEqual(value['completion_coverage_counts'],dict(required=1,scheduled_reused=0,native_hits=0,native_built=1))
  self.assertEqual(value['native_recovery']['affected_recipes'],1)
  self.assertEqual(value['native_recovery']['covered_recipes'],3)
  self.assertFalse(value['native_recovery']['full_required_queue_invoked'])
  self.assertFalse(invoked.call_args.kwargs['manifest'].exists())
 def test_repair_timeout_defers_without_retry_or_full_queue(self):
  schedule,_,_=self.indexed_schedule()
  report=dict(status='partial',budget_deferred=True,repair_local_environment_reused=True)
  with patch.object(launcher,'_run_required_queue',return_value=report) as invoked:
   self.assertEqual(self.repair(schedule,None),dict(status='pso-delta-pending',reason='repair-native-time'))
   invoked.assert_called_once()
   self.assertTrue(invoked.call_args.kwargs['repair'])
 def test_static_planning_uses_original_inputs_before_geometry_admission(self):
  schedule=self.schedule()
  del schedule['_warm_native_recovery']
  schedule['_warm_pso_delta']=['new.key']
  schedule=quick._WarmSchedule(schedule,None)
  rejected={'session_rejections':['geometry-session-chain-not-admitted']}
  def page(*args,geometry):
   geometry.append(rejected)
   return [rejected],'a'*64
  with patch.object(launcher,'_selected_pages',side_effect=page), \
       patch.object(launcher,'_selected_static_variants',return_value=None)as variants, \
       patch.object(launcher,'_selected_geometry',side_effect=ValueError('missing source')), \
       patch.object(launcher,'_run_required_queue')as worker:
   result=launcher._prepare_new_keys(schedule=schedule,project=self.f.root,
       runtime_profile=None,component={'native_layout':{}},gpu=self.f.gpu,cohort=self.f.cohort,
       environment=self.f.env,options={},check=lambda **kw:None,runner=None,backend=self.f.stage/'library',
       configure_capture=self.f.capture)
  variants.assert_called_once()
  self.assertEqual(variants.call_args.args[1],[rejected])
  self.assertIsNone(result)
  self.assertEqual(schedule['_delta_stop'],'geometry-inputs')
  worker.assert_not_called()
 def test_incremental_cancellation_never_falls_through_to_ordinary_preparation(self):
  schedule=self.schedule()
  del schedule['_warm_native_recovery']
  schedule['_warm_pso_delta']=['new.key']
  with patch.object(launcher,'_selected_pages',side_effect=InterruptedError('cancelled')):
   with self.assertRaisesRegex(InterruptedError,'cancelled'):
    launcher._prepare_new_keys(schedule=quick._WarmSchedule(schedule,None),project=self.f.root,
        runtime_profile=None,component={'native_layout':{}},gpu=self.f.gpu,cohort=self.f.cohort,
        environment=self.f.env,options={},check=lambda **kw:None,runner=None,backend=self.f.stage/'library',
        configure_capture=self.f.capture)
 def test_unusable_registered_environment_retries_only_the_selected_recipe(self):
  schedule,line,recipe=self.indexed_schedule()
  attempts=[]
  def runner(**kw):
   self.assertTrue(kw['repair'])
   self.assertEqual(kw['manifest'].read_bytes(),line)
   attempts.append(kw.get('repair_local'))
   if len(attempts)==1:return dict(status='partial',repair_local_environment_reused=True)
   new=self.publish(b'repaired archive',11)
   self.events['events']+=[[1,2,0,str(self.pointer).lstrip('/')],[1,3,0,str(new).lstrip('/')]]
   report=completed(hashlib.sha256(line).hexdigest())
   report['outcomes_preview']=[self.outcome(recipe,b'repaired archive')]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner):
   value=self.repair(schedule,None)
  self.assertEqual(attempts,[schedule['local'],None])
  self.assertFalse(value['native_recovery']['full_required_queue_invoked'])
 def test_legacy_stem_and_current_locator_repair_two_distinct_registered_faults(self):
  schedule,vertex_line,vertex_recipe=self.indexed_schedule()
  self.archive.write_bytes(b'original archive')
  base=self.folder.parent.parent/self.folder.name;base.mkdir()
  base_key='e'*64;base_pointer=base/(base_key+'.json')
  def publish_base(blob,generation):
   sha=hashlib.sha256(blob).hexdigest()
   archive=base/(base_key+'-'+sha+'-'+str(generation)+'-1.binaryarchive')
   archive.write_bytes(blob)
   quick.write_json(base_pointer,dict(schema=1,recipe_key=base_key,
       preparation=base.name.removeprefix('native-pipeline-artifacts-v1-'),
       archive=archive.name,archive_sha256=sha,archive_bytes=len(blob)))
   return archive
  original_base=publish_base(b'healthy base payload',10)
  products,events=self.w.product_events([self.archive,base_pointer])
  self.events.clear();self.events.update(events)
  self.archive.write_bytes(b'damaged vertex archive')
  base_pointer.unlink()
  raw=self.manifest.read_bytes();base_line=raw.splitlines(keepends=True)[-1]
  locators=schedule['context']['required_native_recipes']
  locators[self.key]=locators.pop(str(self.pointer)) # Old persisted stem format.
  locators[str(base_pointer)]=[[len(raw)-len(base_line),len(base_line),hashlib.sha256(base_line).hexdigest()]]
  schedule['products']=products
  schedule['_warm_native_recovery']=[str(self.archive)] # The fresh history adds the missing pointer.
  selected=vertex_line+base_line
  def worker(**kw):
   self.assertTrue(kw['repair']);self.assertEqual(kw['manifest'].read_bytes(),selected)
   vertex_bytes=b'rebuilt vertex payload';base_bytes=b'rebuilt base payload'
   new_vertex=self.publish(vertex_bytes,11);new_base=publish_base(base_bytes,11)
   self.events['events'] += [[1,10+i,0,str(path).lstrip('/')] for i,path in
                            enumerate((self.pointer,new_vertex,base_pointer,new_base))]
   report=completed(hashlib.sha256(selected).hexdigest(),required=2)
   base_outcome=self.outcome('c'*64,base_bytes);base_outcome['artifact_events'][0]['key']=base_key
   report['outcomes_preview']=[self.outcome(vertex_recipe,vertex_bytes),base_outcome]
   return report
  with (patch.object(launcher,'_run_required_queue',side_effect=worker) as invoked,
        patch.object(quick,'_inventory',side_effect=AssertionError('whole output rescan'))):
   result=self.repair(schedule,None);invoked.assert_called_once()
  self.assertEqual(result['status'],'required-artifacts-repaired')
  self.assertEqual(result['native_recovery']['outputs'],2)
  self.assertEqual(result['native_recovery']['affected_recipes'],2)
  self.assertEqual(result['native_recovery']['covered_recipes'],3)
  self.assertFalse(result['native_recovery']['full_required_queue_invoked'])
  self.assertEqual(result['completion_coverage_counts']['native_built'],2)
  self.assertEqual(original_base.read_bytes(),b'healthy base payload')

 def test_registered_fault_with_unrecognized_input_never_dispatches_recovery(self):
  schedule,_,_=self.indexed_schedule()
  hint=quick._warm_path(self.f.gpu,schedule['binding'])
  prior={k:v for k,v in schedule.items() if k not in quick.WARM_INTERNAL}
  quick.write_json(hint,dict(body=prior,sha256=digest(prior)));raw=hint.read_bytes()
  unknown=self.w.cache/'uncategorized-new-source.meta'
  unknown.write_bytes(b'unknown input paired with a real damaged output')
  self.events['events'].append([1,2,0,str(unknown).lstrip('/')])
  with patch.object(launcher,'_run_required_queue',side_effect=AssertionError('mixed inputs reached repair')):
   self.assertIsNone(self.repair(schedule,None))
  self.assertEqual(hint.read_bytes(),raw)
  self.assertEqual(self.archive.read_bytes(),b'BAD')

 def test_repaired_generation_survives_simultaneous_pointer_and_archive_fault(self):
  schedule,line,recipe=self.indexed_schedule()
  hint=quick._warm_path(self.f.gpu,schedule['binding']);generated=[]
  def runner(**kw):
   self.assertTrue(kw['repair']);self.assertEqual(kw['manifest'].read_bytes(),line)
   blob=b'rebuilt generation '+str(len(generated)+1).encode()
   new=self.publish(blob,11+len(generated));generated.append(new)
   self.events['events'] += [[1,10+len(generated),0,str(p).lstrip('/')] for p in (self.pointer,new)]
   report=completed(hashlib.sha256(line).hexdigest())
   report['outcomes_preview']=[self.outcome(recipe,blob)]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner) as invoked:
   first=self.repair(schedule,None)
   self.assertEqual(first['native_recovery']['replacement_outputs_registered'],2)
   durable=quick._private_hint(hint,quick.WARM_MAX_BYTES)['body']
   active,=generated
   self.assertIn(str(active),durable['products']['pso_additions'])
   self.pointer.write_bytes(b'invalid pointer')
   active.unlink()
   self.events['events']=[[1,100+i,0,str(p).lstrip('/')] for i,p in enumerate((self.pointer,active))]
   failed=set()
   self.assertTrue(quick._products_current(durable['products'],durable['context'],lambda:None,recoverable=failed))
   self.assertEqual(failed,{str(self.pointer),str(active)})
   result=self.repair(dict(durable,_warm_native_recovery=sorted(failed)),None)
   self.assertEqual(result['native_recovery']['outputs'],2)
   self.assertEqual(result['native_recovery']['affected_recipes'],1)
   self.assertFalse(result['native_recovery']['full_required_queue_invoked'])
   self.assertEqual(invoked.call_count,2)
  durable=quick._private_hint(hint,quick.WARM_MAX_BYTES)['body']
  self.assertIn(str(generated[-1]),durable['products']['pso_additions'])
 def test_verified_repair_can_continue_if_optional_registration_cannot_write(self):
  from pso_startup_schedule import native_artifact_receipt
  schedule,line,recipe=self.indexed_schedule();hint=quick._warm_path(self.f.gpu,schedule['binding'])
  previous={k:v for k,v in schedule.items() if k not in quick.WARM_INTERNAL}
  quick.write_json(hint,dict(body=previous,sha256=digest(previous)));raw=hint.read_bytes()
  def runner(**kw):
   self.assertTrue(kw['repair'])
   blob=b'real fixture repair';new=self.publish(blob,11)
   self.events['events'] += [[1,2+i,0,str(p).lstrip('/')] for i,p in enumerate((self.pointer,new))]
   report=completed(hashlib.sha256(line).hexdigest())
   report['outcomes_preview']=[self.outcome(recipe,blob)]
   return report
  with (patch.object(launcher,'_run_required_queue',side_effect=runner),
        patch('incremental_file_hashes.replaceable',return_value=False),
        patch.object(quick,'_remember_product_history',side_effect=AssertionError('advanced original hint without registration'))):
   result=self.repair(schedule,None)
  self.assertEqual(result['status'],'required-artifacts-repaired')
  self.assertEqual(result['native_recovery']['replacement_outputs_registered'],0)
  self.assertIsInstance(result['_restart_context'],quick._Context)
  self.assertIsNotNone(native_artifact_receipt(self.pointer,lambda:None))
  self.assertEqual(hint.read_bytes(),raw)
 def test_appending_same_pointer_preserves_distinct_valid_recipe_locations(self):
  schedule,line,_=self.indexed_schedule();context=schedule['context']
  raw=self.manifest.read_bytes();new_line=raw.splitlines(keepends=True)[-1]
  pointer=str(self.pointer);span=[len(raw)-len(new_line),len(new_line),hashlib.sha256(new_line).hexdigest()]
  indexed=launcher._merge_recipe_locators(context,{pointer:[span]},append=True)
  self.assertEqual(len(indexed[pointer]),2)
  subset=self.manifest.parent/'same-pointer.jsonl'
  units,_,pointers=launcher._select_repair_recipes(self.manifest,subset,[str(self.archive)],indexed,lambda:None)
  self.assertEqual(pointers,{pointer})
  self.assertEqual([unit['recipe_blob_identity'] for unit in units],['b'*64,'c'*64])
  self.assertEqual(subset.read_bytes(),line+new_line)
  context['required_native_recipes'][pointer]='malformed location'
  self.assertEqual(launcher._merge_recipe_locators(context,{pointer:[span]},append=True),{pointer:[span]})
 def test_indexed_interruption_propagates_without_dispatching_full_queue(self):
  schedule,_,_=self.indexed_schedule();hint=quick._warm_path(self.f.gpu,schedule['binding'])
  previous={k:v for k,v in schedule.items() if k not in quick.WARM_INTERNAL}
  quick.write_json(hint,dict(body=previous,sha256=digest(previous)));raw=hint.read_bytes()
  def interrupted(**kw):
   # Native may have written a valid output before the queue's terminal fence.
   self.publish(b'provisional native output',11)
   return {'status':'stopped','error':'interrupted'}
  with patch.object(launcher,'_run_required_queue',side_effect=interrupted)as invoked:
   with self.assertRaisesRegex(RuntimeError,'interrupted'):self.repair(schedule,None)
   self.assertTrue(invoked.call_args.kwargs['repair']);invoked.assert_called_once()
  self.assertEqual(hint.read_bytes(),raw)
  self.assertFalse(invoked.call_args.kwargs['manifest'].exists())
 def test_worker_interrupted_error_stops_selected_and_legacy_dispatch(self):
  schedule,_,_=self.indexed_schedule()
  hint=quick._warm_path(self.f.gpu,schedule['binding'])
  previous={k:v for k,v in schedule.items() if k not in quick.WARM_INTERNAL}
  quick.write_json(hint,dict(body=previous,sha256=digest(previous)));raw=hint.read_bytes()
  for selected in (True,False):
   value=copy.deepcopy(schedule)
   if not selected:value['context'].pop('required_native_recipes')
   called=[]
   def interrupted(**kw):
    called.append((kw['manifest'],kw.get('repair',False)))
    if len(called)==1:raise InterruptedError('owned worker interrupted')
    return {'status':'partial'}
   with self.subTest(selected=selected),patch.object(launcher,'_run_required_queue',side_effect=interrupted):
    try:self.repair(value,None)
    except InterruptedError as error:self.assertRegex(str(error),'owned worker interrupted')
    else:self.fail(f'interruption was swallowed, dispatches: {called}')
    self.assertEqual(len(called),1)
    self.assertEqual(called[0][1],selected)
    self.assertEqual(called[0][0].exists(),not selected)
    self.assertEqual(hint.read_bytes(),raw)
 def test_malformed_legacy_locator_does_not_discard_verified_full_repair(self):
  schedule,line,recipe=self.indexed_schedule()
  schedule['context']['required_native_recipes']='old invalid optional metadata'
  report=completed(schedule['context']['required_manifest']['sha256'],required=3)
  work=self.manifest.parent.parent;job=work/'game-pso-worker-99';job.mkdir(mode=0o700)
  outcomes=job/'outcomes.jsonl'
  report.update(outcomes_jsonl=str(outcomes),outcome_count=1)
  def runner(**kw):
   self.assertEqual(kw['manifest'],self.manifest)
   blob=b'actual legacy queue repair';new=self.publish(blob,11)
   self.events['events']+=[[1,2+i,0,str(path).lstrip('/')] for i,path in enumerate((self.pointer,new))]
   outcomes.write_text(json.dumps(self.outcome(recipe,blob))+'\n')
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner) as invoked:
   result=self.repair(schedule,None);invoked.assert_called_once()
  self.assertTrue(result['native_recovery']['full_required_queue_invoked'])
  repaired=result['_restart_context']['required_native_recipes'][str(self.pointer)]
  self.assertEqual(repaired[0][1:],[len(line),hashlib.sha256(line).hexdigest()])
 def test_partial_subset_does_not_trigger_full_queue_after_unknown_input(self):
  schedule,_,_=self.indexed_schedule()
  def partial(**kw):
   self.assertTrue(kw['repair'])
   changed=self.w.cache/'new-required.key';changed.write_bytes(b'unconfirmed actual input')
   self.events['events'].append([1,2,0,str(changed).lstrip('/')])
   return {'status':'partial'}
  with patch.object(launcher,'_run_required_queue',side_effect=partial) as invoked:
   self.assertIsNone(self.repair(schedule,None));invoked.assert_called_once()
 def test_wrong_range_digest_only_uses_legacy_queue(self):
  schedule,_,_=self.indexed_schedule()
  schedule['context']['required_native_recipes'][str(self.pointer)][0][2]='0'*64
  with patch.object(launcher,'_run_required_queue',return_value={'status':'partial'})as invoked:
   self.assertIsNone(self.repair(schedule,None))
   self.assertEqual(invoked.call_args.kwargs['manifest'],self.manifest);invoked.assert_called_once()
 def test_full_native_result_indexes_only_observed_outputs_in_current_manifest(self):
  schedule,line,recipe=self.indexed_schedule()
  manifest=schedule['context']['required_manifest']
  work=self.manifest.parent.parent;job=work/'game-pso-worker-99';job.mkdir(mode=0o700)
  outcomes=job/'outcomes.jsonl'
  actual=dict(phase='prepare',exit=0,recipe=recipe,
      worker=dict(native_pipeline_ready=True,artifact_publication_observed=True,artifact_counts=dict(attempts=1,built=1)),
      artifact_events=[dict(key=self.key,state=2,archive_sha256='1'*64)])
  failed=dict(actual,exit=1,recipe='c'*64)
  outcomes.write_text(''.join(json.dumps(row)+'\n' for row in (actual,failed)))
  report=completed(manifest['sha256'])
  report.update(outcomes_jsonl=str(outcomes),outcome_count=2)
  known=launcher._completed_native_keys(report,work,lambda:None)
  self.assertEqual(known,{recipe:{self.key}})
  indexed=launcher._index_required_manifest(self.manifest,manifest['sha256'],known,lambda:None)
  target=job/'repair.jsonl'
  selected,sha,_=launcher._select_repair_recipes(self.manifest,target,[str(self.archive)],indexed,lambda:None)
  self.assertEqual([row['recipe_blob_identity'] for row in selected],[recipe])
  self.assertEqual(sha,hashlib.sha256(line).hexdigest());self.assertEqual(target.read_bytes(),line)
  self.assertEqual(launcher._completed_native_keys(dict(report,status='partial'),work,lambda:None),{})
  outcomes.write_text(outcomes.read_text()+'unexpected')
  self.assertEqual(launcher._completed_native_keys(report,work,lambda:None),{})
 def test_new_stage_and_new_library_follow_exact_selected_candidate(self):
  from game_pso_candidates import cache_records
  from test_pipeline_input_completion import fixture as stage_fixture,layout
  self.archive.write_bytes(b'original archive')
  old_cache=stage_fixture(self.w.cache/'CUSA03173-metal-selected')
  new_capture=stage_fixture(self.f.root/'new-capture',program=0x7001)
  new_stage=[p for p in new_capture.iterdir() if p.name!='profile.bin']
  files=[old_cache/p.name for p in new_stage]
  current=self.schedule()
  original=b''.join((json.dumps(row)+'\n').encode() for row in cache_records(old_cache,layout()))
  self.manifest.write_bytes(original)
  current['context']['required_manifest']['sha256']=hashlib.sha256(original).hexdigest()
  self.products,self.events=self.w.product_events([])
  # This fixture's product query emits precisely the selected root changes.
  self.patches[0].stop()
  token=dict(self.events,next_cursor=2)
  events=[]
  def observed(paths):
   events.extend([[1,len(events)+i+1,0,str(p).lstrip('/')] for i,p in enumerate(paths)])
  token['events']=events
  requests,artifacts=quick._local_delta_roles(self.w.local);key='a'*64
  shard=requests/key[:2];source_files=[shard/(key+s) for s in ('.json','.metal')]
  outputs=[artifacts/(key+s) for s in ('.json','.metallib')]
  for source,target in zip(new_stage,files):target.write_bytes(source.read_bytes())
  observed(files)
  pso={};library={'local':self.w.local}
  ready_payloads=[];phases=[]
  def runner(**kw):
   rows=kw['manifest'].read_bytes()
   unit=json.loads(rows);self.assertEqual(unit['stages'][0]['program_hash'],'0000000000007001')
   phases.append('record' if kw['record'] else 'prepare')
   if phases==['prepare']:
    return dict(status='partial',source_late_deferred=1)
   if kw['record']:
    shard.mkdir()
    for source in source_files:source.write_bytes(b'new local request')
    observed([shard,*source_files])
    return dict(status='partial',cycle_stage='done',index_complete=True,
        manifest_sha256=hashlib.sha256(rows).hexdigest(),not_visited=0,rejected=0,index_rejected=0,recorded=1,unique_units=1)
   new=self.publish(b'new native output',12)
   observed([self.folder/(self.key+'.json'),new])
   report=completed(hashlib.sha256(rows).hexdigest())
   report['outcomes_preview']=[dict(phase='prepare',exit=0,recipe=unit['recipe_blob_identity'],
       worker=dict(native_pipeline_ready=True,artifact_publication_observed=True,artifact_counts=dict(attempts=1,built=1)),
       artifact_events=[dict(key=self.key,state=2,archive_sha256=hashlib.sha256(b'new native output').hexdigest())])]
   return report
  def builder(local,keys):
   self.assertEqual(local,self.w.local);self.assertEqual(keys,(key,))
   for path in outputs:path.write_bytes(b'new local product')
   observed(outputs)
   added={}
   for path in (*source_files,*outputs):
    st=path.stat();added[str(path)]=['file',hashlib.sha256(path.read_bytes()).hexdigest(),st.st_size,st.st_mode,st.st_uid,st.st_gid]
   return dict(status='passed',added_rows=added,requests=1,request_tree_scans=0,built=1)
  def resume(**kw):
   ready_payloads.append(kw['schedule'])
   return dict(capture_environment={})
  with patch.object(journal,'query',return_value=token),patch.object(journal,'checkpoint',return_value=token):
   self.assertTrue(quick._products_current(self.products,self.f.context,lambda:None,library_delta=library,pso_delta=pso))
   schedule=quick._WarmSchedule(dict(current,products=self.products,_warm_pso_delta=pso['keys'],
       _warm_pso_captures=pso['captures'],_warm_pso_library_builder=builder),None)
   with patch.object(launcher,'_run_required_queue',side_effect=runner),patch.object(launcher,'_selected_static_variants',return_value=None),patch.object(quick,'resume_warm',side_effect=resume),patch.object(quick,'registered_local',return_value=True):
    result=launcher._prepare_new_keys(schedule=schedule,project=self.f.root,runtime_profile=None,
        component=dict(self.f.component,native_layout=layout()),gpu=self.f.gpu,cohort=self.f.cohort,
        environment=self.f.env,options={},check=lambda **kw:None,runner=None,backend=self.f.stage/'library',
        configure_capture=self.f.capture)
  self.assertEqual(phases,['prepare','record','prepare'])
  self.assertEqual(result['pso_delta'],dict(keys=1,previous_required=1,combined_required=2,
      stage_files=2,libraries=dict(requests=1,request_tree_scans=0,built=1)))
  ready,=ready_payloads
  pointer=str(self.folder/(self.key+'.json'))
  self.assertIn(pointer,ready['context']['required_native_recipes'])
  self.assertNotIn('_warm_pso_library_builder',ready)
  self.assertEqual(set(ready['products']['local_additions']),{str(p) for p in (*source_files,*outputs,shard)})
 def test_later_generation_of_registered_key_can_be_repaired_without_full_reinventory(self):
  self.archive=self.publish(b'later generation',11);self.archive.write_bytes(b'BAD')
  self.events['events']=[[1,1,0,str(self.archive).lstrip('/')],[1,2,0,str(self.folder/(self.key+'.json')).lstrip('/')]]
  failed=set();self.assertTrue(self.current(recoverable=failed));self.assertIn(str(self.archive),failed)
  schedule=self.schedule();schedule['_warm_native_recovery']=sorted(failed);report=completed(schedule['context']['required_manifest']['sha256'])
  def runner(**kw):
   repaired=self.publish(b'next repaired generation',12);self.events['events'].append([1,3,0,str(repaired).lstrip('/')]);return report
  with patch.object(launcher,'_run_required_queue',side_effect=runner),patch.object(quick,'_inventory',side_effect=AssertionError('whole output reinventory')):
   self.assertEqual(self.repair(schedule,None)['status'],'required-artifacts-repaired')

 def test_selected_library_timeout_stops_before_registration_or_full_retry(self):
  def verify(*args,library_delta,**kwargs):
   library_delta['plan']={'keys':('a'*64,)}
   return True
  with patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_products_current',side_effect=verify),patch.object(
     quick,'_register_library_delta',side_effect=AssertionError('registered after timeout')):
   with self.assertRaisesRegex(launcher._DeltaBudget,'native-time'):
    launcher._prepare_pso_libraries({}, {}, {'journal':{},'scope':{'roots':[]}}, {},
        lambda *_:dict(status='stopped',stop_kind='time-budget'),lambda:None)

 def test_selected_library_pin_failure_replays_only_the_same_request_keys(self):
  from unittest.mock import Mock
  keys=('a'*64,'b'*64)
  def exercise(second_keys):
   selections=iter((keys,second_keys))
   def verify(*args,library_delta,**kwargs):
    library_delta['plan']={'keys':next(selections)}
    return True
   builder=Mock(side_effect=[
       dict(status='refused',error='new request changed during preparation',built=2),
       dict(status='passed',built=0,skipped=2,added_rows={})])
   with patch.object(journal,'unchanged',return_value=True), \
        patch.object(quick,'_products_current',side_effect=verify), \
        patch.object(quick,'_register_library_delta',return_value='registered'):
    answer=launcher._prepare_pso_libraries({}, {}, {'journal':{},'scope':{'roots':[]}}, {},builder,lambda:None)
   return answer,builder.call_count
  (registered,report),calls=exercise(keys)
  self.assertEqual((registered,report['built'],report['targeted_rechecks'],calls),('registered',2,1,2))
  self.assertEqual(exercise(('c'*64,)),(None,1))
 def test_unregistered_key_does_not_gain_membership_from_pointer_metadata(self):
  key='e'*64;blob=b'new unknown output';sha=hashlib.sha256(blob).hexdigest();path=self.folder/(key+'-'+sha+'-99-1.binaryarchive');path.write_bytes(b'BAD')
  (self.folder/(key+'.json')).write_text(json.dumps(dict(schema=1,recipe_key=key,preparation=self.folder.name.removeprefix('native-pipeline-artifacts-v1-'),archive=path.name,archive_bytes=len(blob),archive_sha256=sha)))
  self.events['events']=[[1,1,0,str(path).lstrip('/')]];self.assertFalse(self.current(recoverable=set()))
 def test_completed_report_cannot_hide_an_unrepaired_archive(self):
  schedule=self.schedule();report=completed(schedule['context']['required_manifest']['sha256'])
  with patch.object(launcher,'_run_required_queue',return_value=report):self.assertIsNone(self.repair(schedule,None))
 def test_changed_tool_environment_cannot_keep_old_local_selection(self):
  schedule=self.schedule();report=completed(schedule['context']['required_manifest']['sha256']);self.same_environment=False
  with patch.object(launcher,'_run_required_queue',return_value=report):self.assertIsNone(self.repair(schedule,None))
 def test_source_or_input_change_at_repair_handoff_cannot_publish_ready(self):
  schedule=self.schedule();report=completed(schedule['context']['required_manifest']['sha256'])
  with patch.object(journal,'unchanged',return_value=False),patch.object(launcher,'_run_required_queue',side_effect=AssertionError('source fence lost')):self.assertIsNone(self.repair(schedule,None))
  def changed(**kw):
   new=self.publish(b'repaired archive',11);unknown=self.w.cache/'new-required.key';unknown.write_bytes(b'new actual input')
   self.events['events']+=[[1,2,0,str(new).lstrip('/')],[1,3,0,str(unknown).lstrip('/')]]
   return report
  with patch.object(launcher,'_run_required_queue',side_effect=changed):self.assertIsNone(self.repair(schedule,None))
 def test_missing_changed_or_foreign_queue_never_runs_native_repair(self):
  schedule=self.schedule()
  for changed in('bytes','missing','foreign','count'):
   value=copy.deepcopy(schedule)
   if changed=='bytes':self.manifest.write_bytes(b'changed queue')
   elif changed=='missing':self.manifest.unlink()
   elif changed=='foreign':value['context']['required_manifest']['path']=str(self.w.cache/'pso.bin')
   else:value['context']['required_manifest']['required']=True
   with patch.object(launcher,'_run_required_queue',side_effect=AssertionError('unverified queue ran')):self.assertIsNone(self.repair(value,None))
   self.manifest.write_text('{"authored":"queue"}\n')
 def test_incomplete_worker_uses_normal_fallback_and_protection_stop_propagates(self):
  schedule=self.schedule()
  with patch.object(launcher,'_run_required_queue',return_value={'status':'deferred'}):self.assertIsNone(self.repair(schedule,None))
  with patch.object(launcher,'_run_required_queue',return_value={'status':'stopped','error':'authored original guard'}):
   with self.assertRaisesRegex(RuntimeError,'original guard'):self.repair(schedule,None)

class ReviewedIdentity(unittest.TestCase):
 def test_dispatch_workflow_protocol_preserves_ordinary_reuse_but_not_f3_identity(self):
  w=fixture.Warm();w.setUp();self.addCleanup(w.doCleanups)
  manifest=w.tool_manifest()
  for name in quick.GPU_DISPATCH_TOOLS|{'decode_shader_cache.py','game_module_inputs.py','future_reader.py'}:
   manifest['runtime_tools'][name]='a'*64
  w.install_manifest(manifest);original=w.f.bound();ordinary=quick.warm_binding(original)
  self.assertTrue(w.f.publish(bound=original))
  # Actual package admission still owns these bytes. Ordinary GPU scheduling
  # binds their explicit required-input/static-runtime workflow instead.
  for name in ('launcher_game_pso.py','launcher_local_aot.py','launcher_runtime_profile.py','game_pso_queue.py'):
   with self.subTest(orchestrator=name):
    changed=copy.deepcopy(manifest);changed['runtime_tools'][name]='b'*64;w.install_manifest(changed)
    current=w.f.bound();self.assertEqual(quick.warm_binding(current),ordinary)
    self.assertNotEqual(current,original) # F3 retains the full manifest SHA.
    self.assertIsNone(w.f.resume(bound=current))
  w.install_manifest(manifest)
  with patch.object(quick,'GPU_FLOW_PROTOCOL',quick.GPU_FLOW_PROTOCOL+'-changed-required-inputs'):
   self.assertNotEqual(quick.warm_binding(w.f.bound()),ordinary)
  for name in ('decode_shader_cache.py','game_module_inputs.py','future_reader.py'):
   with self.subTest(actual_reader=name):
    changed=copy.deepcopy(manifest);changed['runtime_tools'][name]='b'*64;w.install_manifest(changed)
    self.assertNotEqual(quick.warm_binding(w.f.bound()),ordinary)

if __name__=='__main__':unittest.main()
