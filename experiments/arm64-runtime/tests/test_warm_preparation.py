"""Cross-Play reuse contracts, using authored inputs and a deterministic journal.

No real game, save, GPU or system tool is invoked by these tests.
"""
from pathlib import Path
import copy,hashlib,json,os,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import quick_restart_preparation as quick
import startup_change_journal as journal
import test_quick_restart_preparation as fixture

class Warm(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Restart();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.local=self.f.local_env();self.bound=self.f.bound()
  self.cache=self.f.gpu/'cache';self.cache.mkdir();(self.cache/'pso.bin').write_bytes(b'authored pipeline')
  self.capture=self.f.cache/('runtime-'+self.f.cohort)/'fetch-compiler-companions-v1';self.capture.mkdir()
  self.patches=[patch.object(journal,'query',side_effect=self.query),patch.object(journal,'unchanged',side_effect=self.unchanged)]
  for p in self.patches:p.start();self.addCleanup(p.stop)
 def query(self,roots,previous=None,**kw):
  # Simulate continuous FileEvents, including unknown additions and inode
  # replacement. No metadata-only equivalence is accepted by this test journal.
  rows={}
  for root in roots:
   p=Path(root)
   for f in [p,*p.rglob('*')]:
    st=f.lstat();rows[str(f)]=[st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,hashlib.sha256(f.read_bytes()).hexdigest()if f.is_file()else None]
  return dict(rows=rows,unchanged=previous is not None and previous['rows']==rows)
 def unchanged(self,token,roots,**kw):return token['rows']==self.query(roots)['rows']
 def publish(self,**overrides):
  values=dict(anchor=quick.warm_anchor(self.bound),context=self.f.context,gpu=self.f.gpu,local_environment=self.local);values.update(overrides)
  return quick.publish_warm(**values)
 def load(self,**overrides):
  values=dict(bound=self.f.bound(),environment=self.f.env,gpu=self.f.gpu,tool_check=lambda local,check:True);values.update(overrides)
  return quick.prepared_warm(**values)
 def resume(self,schedule,**overrides):
  values=dict(schedule=schedule,gpu=self.f.gpu,component=self.f.component,backend=self.f.stage/'library',cohort=self.f.cohort,check=lambda:None,configure_capture=self.f.capture);values.update(overrides)
  return quick.resume_warm(**values)
 def test_final_source_checkpoint_only_after_successful_capture_and_products(self):
  self.assertTrue(self.publish())
  path=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound));before=path.read_bytes()
  rows=[[1,7,256,'/old']]
  def attempt(*,dirty=False,failed=False):
   schedule=self.load();source=schedule['source'];original=source['journal']
   original.update(schema=1,complete=True,pins={},cursor=1,events=rows)
   def query(roots,previous=None,**kw):
    if previous is original:return dict(original,unchanged=not dirty,next_cursor=9000)
    return self.query(roots,previous,**kw)
   current=quick._products_current
   with patch.object(journal,'query',side_effect=query),patch.object(quick,'_products_current',side_effect=(lambda *a,**k:False)if failed else current):
    return self.resume(schedule)
  self.assertIsNone(attempt(dirty=True));self.assertEqual(path.read_bytes(),before)
  self.assertIsNone(attempt(failed=True));self.assertEqual(path.read_bytes(),before)
  self.assertTrue(attempt()['source_history_checkpointed'])
  saved=quick._private_hint(path,quick.WARM_MAX_BYTES)['body']['source']['journal']
  self.assertEqual(saved['cursor'],9000);self.assertEqual(saved['events'],rows)
  self.assertNotIn('next_cursor',saved)
 def test_new_supervisor_and_nonces_reuse_preparation_without_quickload(self):
  self.assertTrue(self.publish());old=self.bound
  self.f.owner['start']='new Play';self.f.env['BB_ARM_SESSION_NONCE']='3'*32;self.f.env['BB_ARM_RESTART_NONCE']='4'*32
  self.assertNotEqual(old,self.f.bound());self.assertEqual(quick.warm_binding(old),quick.warm_binding(self.f.bound()))
  saved=self.load();self.assertIsNotNone(saved)
  result=self.resume(saved);self.assertEqual(result['status'],'unchanged-preparation-schedule-reused')
  self.assertFalse(result['artifact_authority']);self.assertTrue(result['runtime_full_key_checks_retained'])
  self.assertEqual(set(saved['local']),quick.LOCAL_ENV)
  self.assertIsNone(self.f.resume(bound=old)) # Existing F3 authority is unchanged.
 def test_normal_save_changes_do_not_invalidate_or_enter_receipt(self):
  self.assertTrue(self.publish());save=self.f.root/'savedata/character';save.parent.mkdir();save.write_text('new progress')
  self.assertIsNotNone(self.load());path=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound))
  self.assertNotIn('new progress',path.read_text());self.assertNotIn('savedata',path.read_text())
 def test_online_mode_and_credentials_are_never_restored_or_serialized(self):
  self.f.env.update(BB_ONLINE='1',BB_THD_TOKEN='private-current-token');self.assertTrue(self.publish())
  saved=self.load();self.assertIsNotNone(saved);self.assertNotIn('private-current-token',json.dumps(saved))
  self.assertIsNone(self.load(environment={**self.f.env,'BB_QUICKLOAD_PENDING':'1'}))
 def test_external_game_change_missing_mod_root_creation_or_new_required_key_invalidates(self):
  for folder,name in [(self.f.game,'shader.bin'),(self.cache,'new.key')]:
   self.assertTrue(self.publish());p=folder/name;p.write_text('new input');self.assertIsNone(self.load());p.unlink()
  self.assertTrue(self.publish());mods=self.f.root/'mods';mods.mkdir();self.assertIsNone(self.load())
 def test_supplementary_capture_does_not_invalidate_complete_required_queue(self):
  self.assertTrue(self.publish());(self.capture/'new-session.befetchc').write_text('new observation')
  self.assertIsNotNone(self.load())
  (self.cache/'new-required.key').write_text('new actual PSO input');self.assertIsNone(self.load())
 def test_mod_selection_order_compiled_inputs_and_compatibility_identity_miss(self):
  self.assertTrue(self.publish())
  changed=copy.deepcopy(self.f.archive);changed['manifest']['game']['boot']['sha256']='0'*64
  for bound in (self.f.bound(archive_identity=changed),self.f.bound(cohort='b'*64),self.f.bound(environment={**self.f.env,'BB_MODS_ENABLED':'0'})):
   self.assertIsNone(self.load(bound=bound))
  self.assertIsNone(self.load(tool_check=lambda local,check:False))
 def test_cpu_rebuild_or_package_provenance_does_not_repeat_gpu_preparation(self):
  self.assertTrue(self.publish());old=self.f.bound()
  self.assertTrue(self.f.publish(bound=old))
  # An actual different executable and global package receipt still enter
  # binding(). The GPU cohort, producers, tools, sources and products are same.
  self.f.cpu.write_text('new actual CPU')
  (self.f.stage/'NATIVE-METAL.json').write_text('{"source_revision":"new", "cpu_backends":["fex","bbcpu"]}')
  current=self.f.bound();self.assertNotEqual(old,current)
  self.assertEqual(quick.warm_binding(old),quick.warm_binding(current))
  saved=self.load();self.assertIsNotNone(saved)
  self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertNotIn('cpu',saved['binding']['value'])
  self.assertNotIn('NATIVE-METAL.json',saved['binding']['value']['component_files'])
  self.assertIsNone(self.f.resume(bound=current)) # Never supplies F3 authority.
 def test_exact_reviewed_translation_wrapper_reuses_gpu_but_not_F3_process_authority(self):
  current_sha,previous_sha=next(iter(quick.REVIEWED_SOURCE_SCHEDULE_ALIASES.items()))
  old=copy.deepcopy(self.f.bound());old['value']['component_files']['SOURCE-PARITY.json']=previous_sha;old['identity']=quick.digest(old['value'])
  self.bound=old;self.assertTrue(self.publish());self.assertTrue(self.f.publish())
  current=copy.deepcopy(old);current['value']['component_files']['SOURCE-PARITY.json']=current_sha;current['identity']=quick.digest(current['value'])
  self.assertNotEqual(current,old);self.assertEqual(quick.warm_binding(current),quick.warm_binding(old))
  saved=self.load(bound=current);self.assertIsNotNone(saved);self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertIsNone(self.f.resume(bound=current))
  for sha in ('a'*64,'b'*64):
   changed=copy.deepcopy(current);changed['value']['component_files']['SOURCE-PARITY.json']=sha;changed['identity']=quick.digest(changed['value'])
   self.assertIsNone(self.load(bound=changed))
 def tool_manifest(self):
  manifest=dict(schema=1,production=False,runtime_support={'original.py':'c'*64},
      runtime_tools={name:'a'*64 for name in quick.NON_GPU_PREPARATION_TOOLS})
  manifest['runtime_tools'].update({'launcher_game_modules.py':'a'*64,'fex_component.py':'a'*64,'quick_restart_preparation.py':'a'*64})
  return manifest
 def install_manifest(self,manifest):
  (self.f.stage/'ARM64-LOCAL-PREPARATION.json').write_text(json.dumps(manifest))
 def test_CPU_container_helper_presence_and_bytes_are_not_GPU_inputs(self):
  manifest=self.tool_manifest();manifest['runtime_tools'].pop('fex_container.py',None);before=quick.gpu_preparation_contract(manifest)
  manifest['runtime_tools']['fex_container.py']='b'*64;self.assertEqual(quick.gpu_preparation_contract(manifest),before)
  manifest['runtime_tools']['fex_container.py']='c'*64;self.assertEqual(quick.gpu_preparation_contract(manifest),before)
  manifest['runtime_tools']['unknown_container.py']='c'*64;self.assertNotEqual(quick.gpu_preparation_contract(manifest),before)
 def test_bootstrap_transport_and_store_presence_are_not_GPU_compile_inputs(self):
  manifest=self.tool_manifest();manifest['runtime_tools'].pop('recipe_proof_store.py',None)
  manifest['startup_bootstrap_sha256']='1'*64;previous=quick.gpu_preparation_contract(manifest)
  manifest['runtime_tools']['recipe_proof_store.py']='a'*64;manifest['startup_bootstrap_sha256']='2'*64
  self.assertEqual(quick.gpu_preparation_contract(manifest),previous)
  manifest['startup_bootstrap_sha256']='0'*64;self.assertEqual(quick.gpu_preparation_contract(manifest),previous)
  manifest['unknown_compilation_setting']='new';self.assertNotEqual(quick.gpu_preparation_contract(manifest),previous)
 def normal_component(self):
  from compilation_domains import NATIVE_DOMAINS_KIND
  domains=dict(schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='1'*64,module='2'*64,
   serialization_abi='3'*64,library_sha256='4'*64,worker_sha256='5'*64,module_consumer_sha256='6'*64,source_witness_sha256='7'*64)
  component=dict(schema=1,kind='blood-echoes-game-pso-component',library='bin/gpu-metal-arm64/libbbgpu.dylib',
   worker='bin/game-pso-preparer',module_consumer='bin/game-module-preparer',library_sha256='4'*64,
   worker_sha256='5'*64,module_consumer_sha256='6'*64,layout_sha256='8'*64,source_layout_sha256='8'*64,
   automatic_capture_schema=1,native_compilation_domains=domains)
  self.install_manifest(self.tool_manifest())
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component))
  self.f.archive['manifest']['native_domains']=domains
  return component
 def test_normal_compatible_signatures_share_ordinary_identity_but_keep_full_F3_identity(self):
  component=self.normal_component();before=self.f.bound();self.bound=before
  self.assertEqual(quick.warm_binding(before)['value']['schema'],6)
  self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=before))
  component=copy.deepcopy(component)
  for key,value in [('library_sha256','9'*64),('worker_sha256','a'*64),('module_consumer_sha256','b'*64)]:
   component[key]=value;component['native_compilation_domains'][key]=value
  component['layout_sha256']='c'*64;component['source_layout_sha256']='c'*64
  component['native_compilation_domains']['source_witness_sha256']='d'*64
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component));self.f.archive['manifest']['native_domains']=component['native_compilation_domains']
  current=self.f.bound();self.assertNotEqual(before,current)
  self.assertEqual(quick.warm_binding(before),quick.warm_binding(current))
  self.assertIsNotNone(self.load(bound=current));self.assertIsNone(self.f.resume(bound=current))
  a=quick.compatible_binding(quick.warm_binding(before),self.f.context['game_root'],self.f.context['snapshot_ready_sha256'])
  b=quick.compatible_binding(quick.warm_binding(current),self.f.context['game_root'],self.f.context['snapshot_ready_sha256'])
  self.assertEqual(a,b)
 def test_normal_component_actual_compile_ABI_capability_and_unknown_changes_stay_bound(self):
  original=self.normal_component();before=quick.warm_binding(self.f.bound())
  for key in ('pipeline','module','serialization_abi'):
   component=copy.deepcopy(original);component['native_compilation_domains'][key]='e'*64
   (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component));self.f.archive['manifest']['native_domains']=component['native_compilation_domains']
   self.assertNotEqual(before,quick.warm_binding(self.f.bound()),key)
  for fields in ({'automatic_capture_schema':2},{'future_compile_control':True},{'library':'bin/different-role'}):
   component=copy.deepcopy(original);component.update(fields)
   (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component));self.f.archive['manifest']['native_domains']=component['native_compilation_domains']
   self.assertNotEqual(before,quick.warm_binding(self.f.bound()),fields)
 def test_normal_component_projection_cannot_replace_current_actual_declaration(self):
  component=self.normal_component();component['library_sha256']='f'*64
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component));self.assertIsNone(self.f.bound())
 def test_projected_game_component_fields_must_be_exact_and_bounded_digests(self):
  self.normal_component();current=self.f.bound()
  for fields in ({},dict(sha256='a'*64),dict(sha256='bad',gpu_preparation='a'*64),dict(sha256='a'*64,gpu_preparation=True),dict(sha256='a'*64,gpu_preparation='b'*64,unknown='c'*64)):
   changed=copy.deepcopy(current);changed['value']['component_files']['GAME-PSO-COMPONENT.json']=fields;changed['identity']=quick.digest(changed['value'])
   self.assertIsNone(quick.warm_binding(changed))

 def test_cpu_and_image_tool_updates_reuse_completed_gpu_schedule_without_f3_authority(self):
  manifest=self.tool_manifest();self.install_manifest(manifest);self.bound=self.f.bound()
  self.assertEqual(quick.warm_binding(self.bound)['value']['schema'],5)
  self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  for tool in quick.NON_GPU_PREPARATION_TOOLS:
   changed=copy.deepcopy(manifest);changed['runtime_tools'][tool]='b'*64;self.install_manifest(changed)
   current=self.f.bound();self.assertNotEqual(current,self.bound,tool)
   self.assertEqual(quick.warm_binding(current),quick.warm_binding(self.bound),tool)
   saved=self.load();self.assertIsNotNone(saved,tool)
   self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
   self.assertIsNone(self.f.resume(bound=current),tool)
 def test_module_flow_keeps_completed_schedule_without_relaxing_validation_or_f3(self):
  from test_static_storage_preparation_contract import manifest
  from module_product_schedule import VALIDATORS
  tools=manifest();controller='launcher_game_modules.py'
  readers=(*VALIDATORS,'module_product_schedule.py')
  tools['runtime_tools'].update(dict.fromkeys(readers,'a'*64))
  tools['runtime_tools'][controller]='51252d9ef9733b066fbc728531ca93d326ca9ca9704319bcc1f00c843ef09f89'
  self.install_manifest(tools);self.bound=self.f.bound()
  self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  tools['runtime_tools'][controller]='b'*64;self.install_manifest(tools)
  current=self.f.bound()
  self.assertNotEqual(self.bound,current)
  self.assertEqual(quick.warm_binding(current),quick.warm_binding(self.bound))
  self.assertIsNone(self.f.resume(bound=current))
  self.assertEqual(self.resume(self.load())['status'],'unchanged-preparation-schedule-reused')
  with patch.object(quick,'GPU_FLOW_PROTOCOL','changed-module-coverage'):
   self.assertIsNone(self.load())
  for reader in readers:
   with self.subTest(reader=reader):
    changed=copy.deepcopy(tools);changed['runtime_tools'][reader]='c'*64
    self.install_manifest(changed);self.assertIsNone(self.load())
    del changed['runtime_tools'][reader]
    before=quick.gpu_preparation_contract(changed)
    changed['runtime_tools'][controller]='d'*64
    self.assertNotEqual(before,quick.gpu_preparation_contract(changed))
 def test_other_tools_unknown_tools_and_non_tool_manifest_fields_still_miss(self):
  manifest=self.tool_manifest();self.install_manifest(manifest);self.bound=self.f.bound();self.assertTrue(self.publish())
  variants=[]
  for name in ('launcher_game_modules.py','future_gpu_protocol.py'):
   changed=copy.deepcopy(manifest);changed['runtime_tools'][name]='b'*64;variants.append(changed)
  changed=copy.deepcopy(manifest);changed['runtime_support']['original.py']='b'*64;variants.append(changed)
  variants.extend([dict(manifest,production=True),dict(manifest,future_policy='new')])
  for changed in variants:
   self.install_manifest(changed);self.assertIsNone(self.load(),changed)
 def test_scheduler_bytes_do_not_invalidate_unchanged_GPU_products(self):
  manifest=self.tool_manifest();self.install_manifest(manifest);self.bound=self.f.bound()
  self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  manifest['runtime_tools']['quick_restart_preparation.py']='b'*64;self.install_manifest(manifest)
  current=self.f.bound();self.assertNotEqual(current,self.bound)
  self.assertEqual(quick.warm_binding(current),quick.warm_binding(self.bound))
  with patch.object(quick,'_inventory',side_effect=AssertionError('warm full inventory')):
   saved=self.load();self.assertIsNotNone(saved)
   self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertIsNone(self.f.resume(bound=current)) # Does not migrate session authority.
  with patch.object(quick,'GPU_HINT_PROTOCOL','changed-inventory-semantics-v2'):
   self.assertIsNone(self.load())
 def test_queue_edit_reuses_completed_work_without_full_inventory_or_F3_authority(self):
  manifest=self.tool_manifest();manifest['runtime_tools']['game_pso_queue.py']='a'*64
  self.install_manifest(manifest);self.bound=self.f.bound();self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  manifest['runtime_tools']['game_pso_queue.py']='b'*64;self.install_manifest(manifest)
  current=self.f.bound();self.assertNotEqual(current,self.bound)
  with patch.object(quick,'_inventory',side_effect=AssertionError('queue-only edit replayed inventory')):
   saved=self.load();self.assertIsNotNone(saved)
   self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertIsNone(self.f.resume(bound=current))
  for tool in ('prepare_game_psos.py','local_metal_builder.py','future_dispatch.py'):
   changed=copy.deepcopy(manifest);changed['runtime_tools'][tool]='c'*64;self.install_manifest(changed)
   self.assertIsNone(self.load(),tool)
 def test_reviewed_source_proof_transport_edit_reuses_GPU_without_full_inventory_or_F3_authority(self):
  # Replay the exact historical transport pair, not today's modified reader.
  current_sha,previous=next(iter(quick.REVIEWED_SOURCE_VIEW_SCHEDULE_ALIASES.items()))
  manifest=self.tool_manifest();manifest['runtime_tools']['launcher_source_view.py']=previous
  self.install_manifest(manifest);self.bound=self.f.bound();self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  manifest['runtime_tools']['launcher_source_view.py']=current_sha;self.install_manifest(manifest)
  current=self.f.bound();self.assertNotEqual(current,self.bound)
  with patch.object(quick,'_inventory',side_effect=AssertionError('proof transport edit replayed full inventory')):
   saved=self.load();self.assertIsNotNone(saved)
   self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertIsNone(self.f.resume(bound=current))
  manifest['runtime_tools']['launcher_source_view.py']='0'*64;self.install_manifest(manifest)
  self.assertIsNone(self.load())
 def test_reviewed_formal_Mod_scope_keeps_GPU_schedule_not_full_F3_binding(self):
  # Current code-only admission/path transport is outside shader compilation;
  # full F3 identity still retains the actual current package.
  current_sha,previous=next(iter(quick.REVIEWED_FORMAL_PATH_SCHEDULE_ALIASES.items()))
  manifest=self.tool_manifest();manifest['runtime_tools']['launcher_runtime_profile.py']=previous
  self.install_manifest(manifest);self.bound=self.f.bound();self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  manifest['runtime_tools']['launcher_runtime_profile.py']=current_sha;self.install_manifest(manifest)
  current=self.f.bound();self.assertNotEqual(current,self.bound)
  with patch.object(quick,'_inventory',side_effect=AssertionError('formal path role edit replayed full GPU inventory')):
   saved=self.load();self.assertIsNotNone(saved)
   self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused')
  self.assertIsNone(self.f.resume(bound=current))
  manifest['runtime_tools']['launcher_runtime_profile.py']='0'*64;self.install_manifest(manifest)
  self.assertIsNotNone(self.load())
  manifest['runtime_tools']['decode_shader_cache.py']='0'*64;self.install_manifest(manifest)
  self.assertIsNone(self.load())
 def test_exact_event_transport_changes_keep_compile_identity_unknown_readers_do_not(self):
  import startup_change_journal,incremental_file_hashes,pso_selected_schedule,game_companion_modules
  entries=[('startup_change_journal.py',startup_change_journal,quick.REVIEWED_JOURNAL_SCHEDULE_ALIASES)]
  for name,module in [('incremental_file_hashes.py',incremental_file_hashes),('pso_selected_schedule.py',pso_selected_schedule)]:
   sha=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
   entries.append((name,module,{sha:quick.REVIEWED_EVENT_READER_ALIASES[(name,sha)]}))
  name='game_companion_modules.py';module=game_companion_modules
  sha=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
  entries.append((name,module,{sha:quick.REVIEWED_MODULE_ADMISSION_SCHEDULE_ALIASES[(name,sha)]}))
  for name,module,aliases in entries:
   sha=hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest();old=aliases[sha]
   manifest=self.tool_manifest();manifest['runtime_tools'][name]=old
   prior=quick.gpu_preparation_contract(manifest);manifest['runtime_tools'][name]=sha
   self.assertEqual(prior,quick.gpu_preparation_contract(manifest),name)
   manifest['runtime_tools'][name]='0'*64;self.assertNotEqual(prior,quick.gpu_preparation_contract(manifest),name)
 def test_old_queue_scope_adopts_only_the_current_admitted_queue_then_ignores_later_edits(self):
  manifest=self.tool_manifest();manifest['runtime_tools']['game_pso_queue.py']='a'*64;self.install_manifest(manifest)
  with patch.object(quick,'GPU_DISPATCH_TOOLS',frozenset()):
   self.bound=self.f.bound();self.assertTrue(self.publish())
  old=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound));original=old.read_bytes()
  manifest['runtime_tools']['game_pso_queue.py']='b'*64;self.install_manifest(manifest)
  self.assertIsNone(self.load()) # Never guess the old queue's bytes.
  manifest['runtime_tools']['game_pso_queue.py']='a'*64;self.install_manifest(manifest)
  with patch.object(quick,'_inventory',side_effect=AssertionError('old queue scope full inventory')):
   saved=self.load();self.assertIsNotNone(saved);self.assertTrue(saved['_warm_binding_migrated'])
   self.assertTrue(self.resume(saved)['source_history_checkpointed'])
  self.assertEqual(old.read_bytes(),original)
  manifest['runtime_tools']['game_pso_queue.py']='b'*64;self.install_manifest(manifest)
  with patch.object(quick,'warm_predecessors',side_effect=AssertionError('already adopted queue scope searched history')):
   self.assertIsNotNone(self.load())
 def test_queue_scope_migration_still_rejects_changed_products_and_native_options(self):
  manifest=self.tool_manifest();manifest['runtime_tools']['game_pso_queue.py']='a'*64;self.install_manifest(manifest)
  with patch.object(quick,'GPU_DISPATCH_TOOLS',frozenset()):
   self.bound=self.f.bound();self.assertTrue(self.publish())
  self.assertIsNone(self.load(bound=self.f.bound(cohort='b'*64)))
  (self.cache/'pso.bin').write_bytes(b'damaged actual native product')
  self.assertIsNone(self.load())
 def publish_reviewed_predecessor(self,sha=None):
  manifest=self.tool_manifest()
  manifest['runtime_tools']['quick_restart_preparation.py']=sha or quick.REVIEWED_HINT_PREDECESSORS[quick.GPU_HINT_PROTOCOL][0]
  self.install_manifest(manifest)
  def old_contract(value):
   return quick.digest(dict(schema=2,kind='gpu-preparation-manifest',flow_protocol=quick.GPU_FLOW_PROTOCOL,manifest={**value,
    'runtime_tools':{k:v for k,v in value['runtime_tools'].items()if k not in quick.NON_GPU_PREPARATION_TOOLS}}))
  with patch.object(quick,'gpu_preparation_contract',side_effect=old_contract):
   self.bound=self.f.bound();self.assertTrue(self.publish())
  return manifest
 def test_reviewed_predecessor_adopts_once_without_full_scan_or_compilation(self):
  self.publish_reviewed_predecessor()
  old=quick.warm_binding(self.bound);current=quick.warm_binding(self.f.bound());self.assertNotEqual(old,current)
  with patch.object(quick,'_inventory',side_effect=AssertionError('adoption full inventory')):
   saved=self.load();self.assertIsNotNone(saved);self.assertTrue(saved['_warm_binding_migrated'])
   self.assertTrue(self.resume(saved)['source_history_checkpointed'])
  self.assertTrue(quick._warm_path(self.f.gpu,old).exists()) # Preserve old receipt.
  with patch.object(quick,'warm_predecessors',side_effect=AssertionError('warm searched predecessors')):
   self.assertIsNotNone(self.load())
 def test_unknown_reader_or_changed_real_inputs_cannot_use_predecessor(self):
  self.publish_reviewed_predecessor(sha='e'*64)
  self.assertIsNone(self.load())
  self.publish_reviewed_predecessor()
  (self.cache/'pso.bin').write_bytes(b'corrupt product')
  self.assertIsNone(self.load())
 def test_predecessor_never_projects_a_changed_compiler_or_input_protocol(self):
  manifest=self.publish_reviewed_predecessor()
  manifest['runtime_tools']['launcher_game_modules.py']='c'*64;self.install_manifest(manifest)
  self.assertIsNone(self.load())
  self.publish_reviewed_predecessor()
  with patch.object(quick,'GPU_HINT_PROTOCOL','different-v2'):
   self.assertIsNone(self.load())
 def test_projected_contract_keeps_current_boot_and_settings_and_gpu_inputs(self):
  self.install_manifest(self.tool_manifest());self.bound=self.f.bound();self.assertTrue(self.publish())
  for name in self.f.archive['manifest']['game']:
   changed=copy.deepcopy(self.f.archive);changed['manifest']['game'][name]['sha256']='0'*64
   self.assertIsNone(self.load(bound=self.f.bound(archive_identity=changed)),name)
  self.assertIsNone(self.load(bound=self.f.bound(cohort='b'*64)))
  (self.f.stage/'GAME-PSO-COMPONENT.json').write_text('{"new_gpu":true}')
  self.assertIsNone(self.load())
 def test_legacy_full_manifest_schedule_is_not_reinterpreted_as_projected_contract(self):
  self.assertTrue(self.publish());old=quick.warm_binding(self.bound)
  self.install_manifest(self.tool_manifest());current=quick.warm_binding(self.f.bound())
  self.assertEqual(old['value']['schema'],2);self.assertEqual(current['value']['schema'],5)
  self.assertIsNone(self.load())
 def test_admitted_package_move_reuses_GPU_work_without_F3_authority(self):
  self.install_manifest(self.tool_manifest());self.bound=self.f.bound();self.assertTrue(self.publish());self.assertTrue(self.f.publish(bound=self.bound))
  old=self.f.stage;new=self.f.root/'moved-stage';old.rename(new);self.f.stage=new;self.f.cpu=new/'cpu';self.f.component=dict(self.f.component,source_root=new);self.f.owner['start']='next Play'
  current=self.f.bound();self.assertNotEqual(current,self.bound);self.assertEqual(quick.warm_binding(current),quick.warm_binding(self.bound));self.assertNotIn('stage',quick.warm_binding(current)['value'])
  saved=self.load();self.assertIsNotNone(saved);self.assertEqual(self.resume(saved)['status'],'unchanged-preparation-schedule-reused');self.assertIsNone(self.f.resume(bound=current));self.assertFalse(old.exists())
  self.assertEqual(self.f.calls[-1]['backend'],new/'library')
 def test_package_move_still_requires_same_GPU_sources_and_products(self):
  self.install_manifest(self.tool_manifest());self.bound=self.f.bound();self.assertTrue(self.publish())
  old=self.f.stage;new=self.f.root/'moved-stage';old.rename(new);self.f.stage=new;self.f.cpu=new/'cpu'
  self.assertIsNotNone(self.load())
  self.assertIsNone(self.load(bound=self.f.bound(cohort='b'*64)))
  changed=copy.deepcopy(self.f.archive);changed['manifest']['game']['boot']['sha256']='0'*64
  self.assertIsNone(self.load(bound=self.f.bound(archive_identity=changed)))
  (self.cache/'pso.bin').write_bytes(b'changed actual cached artifact');self.assertIsNone(self.load())
 def test_schema4_stage_bound_schedule_is_preserved_for_normal_registration(self):
  self.install_manifest(self.tool_manifest());anchor=quick.warm_anchor(self.f.bound());old=anchor['binding'];old['value'].update(schema=4,stage=str(self.f.stage));old['identity']=quick.digest(old['value'])
  self.assertTrue(self.publish(anchor=anchor));path=quick._warm_path(self.f.gpu,old);before=path.read_bytes()
  self.assertIsNone(self.load());self.assertEqual(path.read_bytes(),before)
 def test_schema3_schedule_requires_normal_registration_and_is_preserved(self):
  # Recreate the previous six-tool projection using authored fixtures only.
  self.install_manifest(self.tool_manifest())
  with patch.object(quick,'NON_GPU_PREPARATION_TOOLS',quick.NON_GPU_PREPARATION_TOOLS-{'fex_component.py'}):
   anchor=quick.warm_anchor(self.f.bound())
  old=anchor['binding'];old['value']['schema']=3;old['identity']=quick.digest(old['value'])
  self.assertTrue(self.publish(anchor=anchor));path=quick._warm_path(self.f.gpu,old)
  before=path.read_bytes();stamp=path.stat().st_mtime_ns
  self.assertIsNone(self.load());self.assertEqual(path.read_bytes(),before);self.assertEqual(path.stat().st_mtime_ns,stamp)
  self.bound=self.f.bound();self.assertTrue(self.publish());self.assertIsNotNone(self.load())
  self.assertEqual(path.read_bytes(),before);self.assertEqual(path.stat().st_mtime_ns,stamp)
 def test_malformed_or_unknown_manifest_retains_full_digest_dependency(self):
  for manifest in ({},dict(schema=2,runtime_tools={}),dict(schema=True,runtime_tools={}),dict(schema=1,runtime_tools={}),dict(schema=1,runtime_tools={'image_preparation_products.py':'invalid'})):
   self.install_manifest(manifest);first=self.f.bound();self.assertIsNotNone(first)
   self.assertIsInstance(first['value']['component_files']['ARM64-LOCAL-PREPARATION.json'],str)
   self.assertEqual(quick.warm_binding(first)['value']['schema'],2)
   self.assertIsNone(quick.gpu_preparation_contract(manifest))
 def test_projected_binding_requires_both_exact_digest_fields(self):
  self.install_manifest(self.tool_manifest());current=self.f.bound()
  for fields in ({},dict(sha256='a'*64),dict(sha256='bad',gpu_preparation='a'*64),dict(sha256='a'*64,gpu_preparation=True),dict(sha256='a'*64,gpu_preparation='b'*64,unknown='c'*64)):
   changed=copy.deepcopy(current);changed['value']['component_files']['ARM64-LOCAL-PREPARATION.json']=fields;changed['identity']=quick.digest(changed['value'])
   self.assertIsNone(quick.warm_binding(changed))
 def test_gpu_producers_tools_and_original_scripts_still_invalidate_warm_work(self):
  for name in ('GAME-PSO-COMPONENT.json','ARM64-LOCAL-PREPARATION.json','SOURCE-PARITY.json'):
   self.assertTrue(self.publish());path=self.f.stage/name;before=path.read_bytes()
   try:
    document=json.loads(before);document['changed_preparation_contract']=True;path.write_text(json.dumps(document))
    self.assertIsNone(self.load(),name)
   finally:path.write_bytes(before)
 def test_unknown_preparation_contract_is_not_silently_ignored(self):
  self.assertTrue(self.publish());bound=copy.deepcopy(self.f.bound())
  bound['value']['component_files']['new-compiler-contract.json']='0'*64;bound['identity']=quick.digest(bound['value'])
  self.assertIsNone(quick.warm_binding(bound));self.assertIsNone(self.load(bound=bound))
  bound=copy.deepcopy(self.f.bound());bound['value']['schema']=2;bound['identity']=quick.digest(bound['value'])
  self.assertIsNone(quick.warm_binding(bound));self.assertIsNone(self.load(bound=bound))
 def test_local_damage_catalog_damage_and_lost_history_preserve_files_and_fall_back(self):
  for folder,name in [(Path(self.local['BB_MTL_LOCAL_AOT_ROOT'])/self.f.cohort/'artifacts'/('d'*64),'damaged.metallib'),(self.f.generation,'catalog.json')]:
   old=(folder/name).read_bytes()if(folder/name).exists()else None
   self.assertTrue(self.publish());(folder/name).write_bytes(b'corrupt');self.assertIsNone(self.load());self.assertEqual((folder/name).read_bytes(),b'corrupt')
   if old is None:(folder/name).unlink()
   else:(folder/name).write_bytes(old)
  self.assertTrue(self.publish())
  with patch.object(journal,'unchanged',return_value=False):self.assertIsNone(self.load())
 def test_source_change_during_full_preparation_cannot_publish(self):
  anchor=quick.warm_anchor(self.bound);(self.f.game/'changed').write_text('changed while preparing')
  self.assertFalse(self.publish(anchor=anchor))
 def test_refusal_diagnostic_is_bounded_and_preserves_return_contract(self):
  self.assertTrue(self.publish());diagnostic={}
  self.assertIsNotNone(self.load(diagnostic=diagnostic));self.assertEqual(diagnostic,{'last_check':'accepted','product_check':'accepted'})
  (self.cache/'unknown.key').write_text('new actual input');diagnostic={}
  self.assertIsNone(self.load(diagnostic=diagnostic));self.assertEqual(diagnostic['last_check'],'product-history-and-bytes');self.assertIn(diagnostic['product_check'],('journal-query','unregistered-event'))
  if 'product_event_id'in diagnostic:self.assertRegex(diagnostic['product_event_id'],r'^[0-9a-f]{64}$')
  self.assertNotIn(str(self.f.root),json.dumps(diagnostic))
 def product_events(self,paths,**overrides):
  scope=quick._warm_products(self.f.gpu,quick.warm_binding(self.bound),self.f.context,self.local)
  files=quick._inventory(scope,self.f.context,lambda:None)
  old=dict(schema=1,pins={'root':[1,0,0,0,0,0,'/']},events=[])
  current=dict(schema=1,unchanged=False,events=[[1,i+1,0,str(p).lstrip('/')]for i,p in enumerate(paths)])
  products=dict(scope=scope,files=files,journal=old);products.update(overrides)
  return products,current
 def test_clone_only_static_root_verifies_contents_and_fence(self):
  root=self.f.generation
  products,current=self.product_events([root])
  current['events'][0][2]=0x420000
  def verify(fence=True):
   with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=fence):
    return quick._products_current(products,self.f.context,lambda:None)
  self.assertTrue(verify())
  self.assertFalse(verify(False))
  current['events'][0][2]|=0x1000
  self.assertFalse(verify())
  current['events'][0][2]=0x420000
  current['events'].append([1,2,0x20000,str(root).lstrip('/')])
  self.assertFalse(verify())
  current['events'].pop()
  current['events'].append([1,3,0x410000,str(root/'catalog.json').lstrip('/')])
  self.assertFalse(verify())
  current['events'].pop()
  receipt=root/'READY.json';original=receipt.read_bytes()
  receipt.write_bytes(original+b' ')
  self.assertFalse(verify())
  receipt.write_bytes(original)
  file=root/'catalog.json';file.write_bytes(b'X'+file.read_bytes()[1:])
  with self.assertRaisesRegex(ValueError,'metadata changed'):verify()
 def test_byte_identical_atomic_republication_can_reuse_without_full_inventory(self):
  p=self.cache/'pso.bin';products,current=self.product_events([p]);temporary=p.with_suffix('.new');temporary.write_bytes(p.read_bytes());os.replace(temporary,p)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('whole cache traversal')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  p.write_bytes(b'corrupt pipeline')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_only_absent_exact_native_temporary_names_can_be_ignored(self):
  temp=self.cache/'.pending-123-4';products,current=self.product_events([temp])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   temp.write_text('still pending');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  unknown=self.cache/'unknown.key';products,current=self.product_events([unknown])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_runtime_read_permission_republication_keeps_exact_content_proof(self):
  p=self.cache/'pso.bin';p.chmod(0o600);products,current=self.product_events([p])
  temporary=p.with_suffix('.new');temporary.write_bytes(p.read_bytes());temporary.chmod(0o644);os.replace(temporary,p)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('whole cache traversal')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   p.write_bytes(b'changed pipeline!');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_read_permission_equivalence_does_not_admit_writers_executables_or_aliases(self):
  p=self.cache/'pso.bin';p.chmod(0o600);products,current=self.product_events([p])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   for mode in (0o620,0o666,0o700):
    p.chmod(mode);self.assertFalse(quick._products_current(products,self.f.context,lambda:None),oct(mode))
   p.chmod(0o644);alias=p.with_suffix('.alias');os.link(p,alias)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None));alias.unlink()
   products['files'][str(p)][-2]+=1
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def runtime_archive(self):
  p=self.cache/'CUSA03173/metal/vertex-invariant-v1'/('pipelines-v3-'+'a'*64+'.binaryarchive');p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'authored runtime archive');return p
 def runtime_writer_temporaries(self):
  parent=self.runtime_archive().parent
  artifacts=parent/('native-pipeline-artifacts-v1-'+'b'*64);artifacts.mkdir()
  return(parent/'1392D6EC-4FD9-40DA-BC27-3F35BAA3B5E6.metallib',artifacts/('c'*64+'.candidate-123-4'))
 def test_disappeared_native_candidate_and_metal_uuid_events_keep_preparation(self):
  paths=self.runtime_writer_temporaries();products,current=self.product_events(paths)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('full cache traversal')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
 def test_existing_native_candidate_uuid_file_or_dangling_link_is_not_ignored(self):
  library,candidate=self.runtime_writer_temporaries();products,current=self.product_events([library])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   library.write_bytes(b'uncommitted Metal library');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   library.unlink();library.symlink_to(self.f.root/'missing');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  library.unlink();products,current=self.product_events([candidate]);candidate.mkdir()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_missing_registered_uuid_library_is_still_a_missing_product(self):
  library,_=self.runtime_writer_temporaries();library.write_bytes(b'registered real bytes');products,current=self.product_events([library]);library.unlink()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   with self.assertRaises(FileNotFoundError):quick._products_current(products,self.f.context,lambda:None)
 def test_absent_uuid_inside_native_archive_writer_keeps_preparation(self):
  library,candidate=self.runtime_writer_temporaries();library=candidate.parent/library.name
  products,current=self.product_events([library])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('full cache traversal')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   library.write_bytes(b'uncommitted Metal library')
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   library.unlink();library.symlink_to(self.f.root/'missing')
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_registered_native_uuid_deletion_and_unknown_writer_remain_changes(self):
  library,candidate=self.runtime_writer_temporaries();library=candidate.parent/library.name
  library.write_bytes(b'registered original library');products,current=self.product_events([library]);library.unlink()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   with self.assertRaises(FileNotFoundError):quick._products_current(products,self.f.context,lambda:None)
  scope=dict(roots=[str(self.cache)])
  for p in (library.parent.parent/'unknown-writer'/library.name,library.parent/'extra'/library.name,library.with_name(library.name.lower()),library.with_suffix('.meta')):
   self.assertFalse(quick._absent_runtime_temporary(p,scope),str(p))
 def test_runtime_temporary_exemption_requires_exact_writer_parent_and_name(self):
  library,candidate=self.runtime_writer_temporaries();scope=dict(roots=[str(self.cache)])
  for p in(self.cache/library.name,library.parent/'wrong.metallib',library.with_suffix('.meta'),candidate.parent.parent/candidate.name,candidate.with_suffix('.candidate-123-x'),candidate.parent/('d'*64+'.json')):
   self.assertFalse(quick._absent_runtime_temporary(p,scope),str(p))
 def test_runtime_archive_repack_is_not_a_required_input_change(self):
  p=self.runtime_archive();products,current=self.product_events([p]);self.assertEqual(products['files'][str(p)][0],'runtime-archive-output')
  p.write_bytes(b'new runtime-produced subset of PSOs')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
 def test_legacy_runtime_archive_registration_can_migrate_without_touching_bytes(self):
  p=self.runtime_archive();products,current=self.product_events([p]);s=p.stat();products['files'][str(p)]=['file',*quick.file_sha(p),s.st_mode,s.st_uid,s.st_gid];p.write_bytes(b'repacked output')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  self.assertEqual(p.read_bytes(),b'repacked output')
 def test_new_runtime_archive_keeps_real_input_and_prepared_artifact_checks(self):
  p=self.runtime_archive();products,current=self.product_events([p]);del products['files'][str(p)]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  key=self.cache/'required.key';products,current=self.product_events([p,key]);key.write_bytes(b'actual new required input')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  blob=p.parent/('native-pipeline-artifacts-v1-'+'b'*64)/('c'*64+'-real.binaryarchive');blob.parent.mkdir();blob.write_bytes(b'required native artifact');products,current=self.product_events([p,blob]);blob.write_bytes(b'broken')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_runtime_archive_alias_unsafe_mode_and_missing_file_refuse_reuse(self):
  p=self.runtime_archive();products,current=self.product_events([p]);p.chmod(0o666)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  p.chmod(0o644);outside=self.f.root/'outside';outside.write_bytes(b'alias');p.unlink();p.symlink_to(outside)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  p.unlink()
  with self.assertRaises(OSError):quick._safe_runtime_archive(p,products['scope'])
 def test_runtime_output_exemption_does_not_cover_other_paths_or_names(self):
  for relative in('pipelines-v3-'+ 'a'*64+'.binaryarchive','CUSA01363/metal/pipelines-v3-'+ 'a'*64+'.binaryarchive','CUSA03173/metal/pipelines-v2.binaryarchive','CUSA03173/metal/other/pipelines-v3-'+ 'a'*64+'.binaryarchive'):
   p=self.cache/relative;self.assertFalse(quick._runtime_archive_output(p,dict(roots=[str(self.cache)])))
 def test_changes_during_delta_hashing_or_immutable_snapshot_events_reject_reuse(self):
  p=self.cache/'pso.bin';products,current=self.product_events([p])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=False):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  products,current=self.product_events([self.f.view/'shader.bin'])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_existing_startup_preference_semantics_keep_real_archive_validation(self):
  from launcher_game_catalog import write_json
  prep='c'*64;root=self.cache/'CUSA03173/metal'/('native-pipeline-artifacts-v1-'+prep);root.mkdir(parents=True)
  keys=['a'*64,'b'*64]
  for key in keys:
   blob=('authored '+key).encode();sha=hashlib.sha256(blob).hexdigest()
   archive=root/(key+'-'+sha+'-10-1.binaryarchive');archive.write_bytes(blob)
   write_json(root/(key+'.json'),dict(schema=1,recipe_key=key,preparation=prep,archive=archive.name,archive_bytes=len(blob),archive_sha256=sha))
  entry=root/'startup-entry.json';write_json(entry,dict(schema=1,preparation=prep,key=keys[0]))
  products,current=self.product_events([entry,archive]);write_json(entry,dict(schema=1,preparation=prep,key=keys[1]))
  output_event=current['events'].pop()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   with patch('pso_startup_schedule.native_artifact_receipt',side_effect=AssertionError('selector reread its target')):
    self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
    archive.write_bytes(b'damaged')
    self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   current['events'].append(output_event)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   recoverable=set()
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,recoverable=recoverable))
   self.assertEqual(recoverable,{str(archive)})
 def native_output(self):
  from launcher_game_catalog import write_json
  key='c'*64;prep='d'*64;folder=self.cache/'CUSA03173/metal/vertex-invariant-v1'/('native-pipeline-artifacts-v1-'+prep);folder.mkdir(parents=True)
  def publish(blob,pid):
   sha=hashlib.sha256(blob).hexdigest();archive=folder/(key+'-'+sha+'-'+str(pid)+'-1.binaryarchive');archive.write_bytes(blob)
   write_json(folder/(key+'.json'),dict(schema=1,recipe_key=key,preparation=prep,archive=archive.name,archive_sha256=sha,archive_bytes=len(blob)))
   return archive
  return folder,key,prep,publish
 def test_native_output_new_generation_and_pointer_reuse_without_input_rescan(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first valid output',10)
  products,current=self.product_events([]);new=publish(b'new native output',11)
  current['events']=[[1,i+1,0,str(p).lstrip('/')]for i,p in enumerate((new,folder/(key+'.json'))) ]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('whole cache rescan')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  self.assertEqual(old.read_bytes(),b'first valid output')
 def test_selected_outputs_supply_recovery_rows_without_rewriting_base_inventory(self):
  from launcher_game_pso import _selected_native_outputs
  folder,key,_,publish=self.native_output();products,current=self.product_events([])
  blob=b'actual fixture output';archive=publish(blob,10);pointer=folder/(key+'.json')
  recipe='a'*64
  outcome=dict(phase='prepare',exit=0,recipe=recipe,
      worker=dict(native_pipeline_ready=True,artifact_publication_observed=True,artifact_counts=dict(attempts=1,built=1)),
      artifact_events=[dict(key=key,state=2,archive_sha256=hashlib.sha256(blob).hexdigest())])
  selected=[dict(recipe_blob_identity=recipe)];report=dict(outcomes_preview=[outcome])
  rows,_=_selected_native_outputs(folder.parents[1],selected,report,products['scope'],lambda:None)
  self.assertEqual(set(rows),{str(pointer),str(archive)})
  self.assertNotIn(str(pointer),products['files'])
  archive.write_bytes(b'broken')
  with self.assertRaises(ValueError):
   _selected_native_outputs(folder.parents[1],selected,report,products['scope'],lambda:None)
  products['pso_additions']=rows
  current['events']=[[1,1,0,str(archive).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   targets=set()
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,recoverable=targets))
   self.assertEqual(targets,{str(archive)})
   # New active generation is still recoverable via the registered pointer.
   replacement=publish(blob,11);replacement.unlink()
   current['events']=[[1,2,0,str(replacement).lstrip('/')]]
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,recoverable=targets))
   self.assertIn(str(replacement),targets)
 def test_absent_generation_created_after_inventory_reuses_only_valid_same_key_replacement(self):
  folder,key,prep,publish=self.native_output();publish(b'original',10);products,current=self.product_events([])
  retired=publish(b'once appended after inventory',11);active=publish(b'current',12);retired.unlink()
  current['events']=[[1,1,0,str(retired).lstrip('/')],[1,2,0,str(folder/(key+'.json')).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   retired.symlink_to(active);self.assertFalse(quick._products_current(products,self.f.context,lambda:None));retired.unlink()
   active.write_bytes(b'broken');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_new_derived_shader_text_does_not_widen_a_registered_archive_repair(self):
  folder,_,_,publish=self.native_output();archive=publish(b'registered archive',10)
  memo=folder.parent.parent/'000000000f6d2ebf_compute_2a7b6819fbb76248.metal'
  temporary=memo.with_name(memo.name+'.tmp123_4')
  products,current=self.product_events([archive,memo,temporary])
  archive.write_bytes(b'BAD');memo.write_bytes(b'// bbport-msl 3\n')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   targets=set();diagnostic={}
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,diagnostic,recoverable=targets))
   self.assertEqual(targets,{str(archive)})
   self.assertEqual(diagnostic['runtime_shader_text_events'],2)
   temporary.write_bytes(b'publication still in progress')
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None,recoverable=set()))
   temporary.unlink()
   memo.chmod(0o666)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None,recoverable=set()))
   memo.unlink();memo.symlink_to(archive)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None,recoverable=set()))
 def test_known_shader_text_bytes_and_unknown_metal_paths_stay_bound(self):
  folder,_,_,_=self.native_output()
  memo=folder.parent/'000000000f6d2ebf_compute_2a7b6819fbb76248.metal'
  memo.write_bytes(b'registered text')
  products,current=self.product_events([memo]);memo.write_bytes(b'changed content')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   for unknown in (folder/memo.name,folder.parent/'unrecognized.metal'):
    unknown.write_bytes(b'not a native cache leaf')
    current['events']=[[1,2,0,str(unknown).lstrip('/')]]
    self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_new_native_startup_preference_requires_current_valid_archive(self):
  folder,key,prep,publish=self.native_output();archive=publish(b'prepared',10);products,current=self.product_events([])
  preference=folder/'startup-entry.json';preference.write_text(json.dumps(dict(schema=1,preparation=prep,key=key)))
  current['events']=[[1,1,0,str(preference).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   archive.write_bytes(b'broken');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_new_output_namespace_is_structural_and_does_not_exempt_its_unknown_files(self):
  products,current=self.product_events([]);folder,key,prep,publish=self.native_output();archive=publish(b'prepared',10)
  current['events']=[[1,1,0,str(folder).lstrip('/')] ,[1,2,0,str(archive).lstrip('/')],[1,3,0,str(folder/(key+'.json')).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   unknown=folder/'unknown.bin';unknown.write_bytes(b'not an admitted output');current['events'].append([1,4,0,str(unknown).lstrip('/')])
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_foreign_host_cohort_observation_does_not_extend_current_native_queue(self):
  folder=self.cache/'authored-shader-cache';folder.mkdir();products,current=self.product_events([])
  foreign=folder/('h2_'+'b'*64+'_'+'c'*64+'.hostpso');foreign.write_bytes(b'foreign observation, never read by current native prefix')
  current['events']=[[1,1,0,str(foreign).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'file_sha',side_effect=AssertionError('foreign helper bytes read')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  active=folder/('h2_'+self.f.cohort+'_'+'c'*64+'.hostpso');active.write_bytes(b'new current helper invocation')
  current['events']=[[1,2,0,str(active).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  foreign.unlink();foreign.symlink_to(active);current['events']=[[1,3,0,str(foreign).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_new_current_host_recipe_leaves_game_preparation_and_keeps_history_fence(self):
  folder=self.cache/'CUSA03173-metal-authored';folder.mkdir();products,current=self.product_events([])
  blob=b'fixture native-owned observation'
  path=folder/('h2_'+self.f.cohort+'_'+hashlib.sha256(blob).hexdigest()+'.hostpso')
  path.write_bytes(blob)
  current.update(next_cursor=10,events=[[1,1,0,str(path).lstrip('/')]])
  diagnostics={};checkpoint={}
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'file_sha',side_effect=AssertionError('native owns helper wire validation')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,diagnostics,checkpointed=checkpoint))
   self.assertEqual(checkpoint['journal'],current)
   self.assertEqual(diagnostics['native_host_capture_events'],1)
   unknown=folder/'new-input.bin';unknown.write_bytes(b'unknown game input')
   current['events'].append([1,2,0,str(unknown).lstrip('/')])
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   current['events'].pop()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=False):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_current_host_recipe_cannot_waive_known_bytes_or_admit_unsafe_additions(self):
  folder=self.cache/'CUSA03173-metal-authored';folder.mkdir()
  known=folder/('h2_'+self.f.cohort+'_'+'1'*64+'.hostpso')
  known.write_bytes(b'previous recipe');products,current=self.product_events([known])
  self.assertEqual(products['files'][str(known)][0],'file')
  known.write_bytes(b'damaged recipe!')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   known.write_bytes(b'previous recipe')
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   new=folder/('h2_'+self.f.cohort+'_'+'2'*64+'.hostpso')
   current['events']=[[1,2,0,str(new).lstrip('/')]]
   new.symlink_to(known)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   new.unlink();new.write_bytes(b'oversize'*257)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
   new.write_bytes(b'write access changed');new.chmod(0o666)
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_progress_cursor_and_counters_do_not_invalidate_prepared_products(self):
  folder,key,prep,publish=self.native_output();archive=publish(b'valid native output',10)
  path=folder/'progress.json';path.write_text(json.dumps(dict(schema=1,preparation=prep,after='a'*64,ready=18,built=18)))
  products,current=self.product_events([path]);self.assertEqual(products['files'][str(path)][0],'runtime-progress-output')
  path.write_text(json.dumps(dict(schema=1,preparation=prep,after='',ready=18,built=0)))
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'_inventory',side_effect=AssertionError('full product rescan')):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   path.write_text('malformed optional cursor');self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   path.unlink();self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  self.assertEqual(archive.read_bytes(),b'valid native output')
 def test_runtime_metadata_replays_without_opening_the_old_inventory(self):
  from launcher_game_catalog import write_json
  from warm_product_inventory import Reader,Writer

  folder,key,prep,publish=self.native_output()
  archive=publish(b'valid native output',10)
  progress=folder/'progress.json';progress.write_text('{}')
  preference=folder/'startup-entry.json'
  write_json(preference,dict(schema=1,preparation=prep,key=key))
  temporary=folder/'progress.json.tmp-12-1'
  products,current=self.product_events([progress,preference,temporary])
  products['journal'].update(complete=True,cursor=1)
  current.update(complete=True,cursor=1,next_cursor=20,pins=products['journal']['pins'])
  writer=Writer(self.f.context,lambda:None)
  try:
   for path,row in products['files'].items():writer.add(path,row)
   products['files']=writer.finish()
  finally:writer.close()

  hint=self.f.root/'original-warm.json'
  body=dict(products=products,context=self.f.context)
  write_json(hint,dict(body=body,sha256=quick.digest(body)))
  def admitted():
   document=quick._private_hint(hint,quick.WARM_MAX_BYTES)
   saved=dict(document['body'])
   quick._confirmed_products_from_hint(document,saved)
   return saved,document['sha256']

  saved,digest=admitted()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=False):
   checkpoint={}
   self.assertFalse(quick._products_current(saved['products'],self.f.context,lambda:None,checkpointed=checkpoint))
   self.assertEqual(checkpoint,{})
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   diag,checkpoint={},{}
   self.assertTrue(quick._products_current(saved['products'],self.f.context,lambda:None,diag,checkpointed=checkpoint))
   self.assertEqual(diag['inventory_row_lookups'],2)
   self.assertEqual(set(checkpoint['runtime_metadata']),{str(progress),str(preference)})
   saved['products']=quick._product_journal(saved['products'],checkpoint['journal'],
                                           runtime_metadata=checkpoint['runtime_metadata'])
   self.assertTrue(quick._remember_product_history(self.f.gpu,saved,digest))

   restored,digest=admitted()
   quick._restore_product_history(self.f.gpu,restored,digest)
   current.update(cursor=20,next_cursor=40,events=[
    [1,20+i,0,str(path).lstrip('/')] for i,path in enumerate(
     (progress,preference,folder/'progress.json.tmp-13-1'),1)])
   with patch.object(Reader,'__init__',side_effect=AssertionError('whole index opened')):
    diag={}
    self.assertTrue(quick._products_current(restored['products'],self.f.context,lambda:None,diag))
    self.assertEqual((diag['inventory_row_lookups'],diag['runtime_metadata_reused']),(0,2))
    progress.chmod(0o666)
    self.assertFalse(quick._products_current(restored['products'],self.f.context,lambda:None))
   progress.chmod(0o644)
   archive.write_bytes(b'damaged')
   current['events'].append([1,24,0,str(archive).lstrip('/')])
   recoverable=set()
   self.assertTrue(quick._products_current(restored['products'],self.f.context,lambda:None,recoverable=recoverable))
   self.assertEqual(recoverable,{str(archive)})

  history=quick._history_path(self.f.gpu,restored)
  payload=json.loads(history.read_text())['body']
  payload['runtime_metadata'][str(archive)]=payload['runtime_metadata'][str(progress)]
  write_json(history,dict(body=payload,sha256=quick.digest(payload)))
  restored,digest=admitted()
  quick._restore_product_history(self.f.gpu,restored,digest)
  self.assertEqual(restored['products'].runtime_metadata,{})

 def test_legacy_progress_registration_and_new_progress_are_output_only(self):
  folder,key,prep,publish=self.native_output();publish(b'valid',10);path=folder/'progress.json'
  products,current=self.product_events([path]);path.write_text('{}')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  s=path.stat();products['files'][str(path)]=['file',*quick.file_sha(path),s.st_mode,s.st_uid,s.st_gid];path.write_text('{"built":0}')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
 def test_progress_does_not_hide_artifact_damage_or_new_real_inputs(self):
  folder,key,prep,publish=self.native_output();archive=publish(b'valid',10);path=folder/'progress.json';path.write_text('{}')
  products,current=self.product_events([path,archive]);path.write_text('{"built":0}');archive.write_bytes(b'broken')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  wrong=self.cache/'progress.json';wrong.write_text('{}');products,current=self.product_events([wrong]);wrong.write_text('{"built":0}')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_progress_symlink_hardlink_and_extra_writer_refuse(self):
  folder,key,prep,publish=self.native_output();publish(b'valid',10);path=folder/'progress.json';path.write_text('{}')
  products,current=self.product_events([path])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   path.chmod(0o666);self.assertFalse(quick._products_current(products,self.f.context,lambda:None));path.chmod(0o600)
   alias=folder/'progress.alias';os.link(path,alias);self.assertFalse(quick._products_current(products,self.f.context,lambda:None));alias.unlink()
   path.unlink();path.symlink_to(self.cache/'pso.bin');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_output_active_registered_archive_damage_still_rejects(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first',10);products,current=self.product_events([old]);old.write_bytes(b'broken')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_retired_registered_generation_is_not_read_after_same_key_replacement_verified(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first',10);products,current=self.product_events([old]);active=publish(b'new output',11)
  original=quick.file_sha
  def read(path,*args):
   self.assertNotEqual(Path(path),old,'retired output bytes are not a native input');return original(path,*args)
  for missing in(False,True):
   if missing:old.unlink()
   else:old.write_bytes(b'corrupt but unreferenced old generation')
   with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True),patch.object(quick,'file_sha',side_effect=read):
    self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
  active.write_bytes(b'damaged current generation')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_previously_recorded_damaged_retired_bytes_do_not_bind_valid_replacement(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first',10);old.write_bytes(b'bad')
  products,current=self.product_events([old]);active=publish(b'new output',11);old.unlink()
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None))
   active.write_bytes(b'bad');self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_retired_generation_does_not_admit_cross_key_or_linked_replacements(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first',10);products,current=self.product_events([old]);active=publish(b'new output',11)
  old.unlink();old.symlink_to(active)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  old.unlink();pointer=folder/(key+'.json');body=json.loads(pointer.read_text());body['recipe_key']='e'*64;pointer.write_text(json.dumps(body))
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_pointer_read_permission_change_still_checks_archive_bytes(self):
  folder,key,prep,publish=self.native_output();archive=publish(b'first',10);pointer=folder/(key+'.json');pointer.chmod(0o600);products,current=self.product_events([pointer]);pointer.chmod(0o644)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None));archive.write_bytes(b'broken')
   self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_output_bad_digest_or_cross_key_pointer_refuses(self):
  folder,key,prep,publish=self.native_output();old=publish(b'first',10);products,current=self.product_events([]);new=publish(b'next',11);pointer=folder/(key+'.json')
  current['events']=[[1,1,0,str(new).lstrip('/')],[1,2,0,str(pointer).lstrip('/')]]
  new.write_bytes(b'bad')
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  new=publish(b'next',11);body=json.loads(pointer.read_text());body['recipe_key']='e'*64;pointer.write_text(json.dumps(body))
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_outputs_do_not_exempt_new_real_keys_or_unknown_files(self):
  folder,key,prep,publish=self.native_output();publish(b'first',10);products,current=self.product_events([])
  for path in(self.cache/'new-required.key',folder/'unknown.bin'):
   path.write_bytes(b'new input');current['events']=[[1,1,0,str(path).lstrip('/')]]
   with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_native_output_alias_and_uncommitted_orphan_refuse(self):
  folder,key,prep,publish=self.native_output();publish(b'first',10);products,current=self.product_events([]);new=publish(b'next',11);alias=new.with_suffix('.alias');os.link(new,alias)
  current['events']=[[1,1,0,str(new).lstrip('/')]]
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
  alias.unlink();publish(b'latest',12)
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None))
 def test_change_between_load_and_capture_cannot_be_adopted(self):
  self.assertTrue(self.publish());saved=self.load();(self.cache/'pso.bin').write_text('changed after lookup')
  self.assertIsNone(self.resume(saved))
 def test_bad_receipt_unknown_schema_and_extra_local_fields_are_rejected(self):
  for field,value in [('schema',2),('artifact_authority',True),('kind','same-supervisor-f3-preparation-schedule'),('local',{**self.local,'BB_THD_TOKEN':'forbidden'})]:
   self.assertTrue(self.publish());p=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound));doc=json.loads(p.read_text());doc['body'][field]=value;doc['sha256']=quick.digest(doc['body']);p.write_text(json.dumps(doc));self.assertIsNone(self.load())
  p.write_bytes(b'not json');self.assertIsNone(self.load());self.assertEqual(p.read_bytes(),b'not json')
 def test_unknown_capture_fields_and_protection_failure_are_not_suppressed(self):
  self.assertTrue(self.publish());saved=self.load()
  self.assertIsNone(self.resume(saved,configure_capture=lambda **kw:dict(capture_environment={'BB_THD_TOKEN':'wrong'})))
  def stop():raise RuntimeError('severe pressure')
  with self.assertRaisesRegex(RuntimeError,'severe pressure'):self.load(check=stop)
 def test_front_controller_preserves_online_and_normal_save_semantics(self):
  import launcher_local_aot as local
  from test_launcher_local_aot import Startup
  f=Startup();f.setUp();self.addCleanup(f.tearDown)
  def forbidden(**kw):raise AssertionError('repeated ordinary batch')
  saved=dict(local=self.local,context=self.f.context)
  result=dict(status='unchanged-preparation-schedule-reused',capture_environment={})
  with patch.object(quick,'binding',return_value=self.bound),patch.object(quick,'prepared_warm',return_value=saved),patch.object(quick,'publish',return_value=True),patch.object(local,'launcher_inputs',wraps=local.launcher_inputs):
   env,report=local.prepare_launch(str(f.inputs/'runtime'),f.args,{**f.env,'BB_ONLINE':'1'},project=f.root,archive_prepare=f.identity,
     local_prepare=forbidden,fixed_helper_prepare=forbidden,game_prepare=lambda **kw:result,observe=lambda:dict(locked=False,pressure=1,swap_mib=0))
  self.assertEqual(env['BB_ONLINE'],'1');self.assertEqual(env['BB_THD_TOKEN'],f.env['BB_THD_TOKEN']);self.assertNotIn('BB_QUICKLOAD_PENDING',env)
  self.assertFalse(report['local']['builder_invoked']);self.assertTrue(report['local']['unchanged_schedule_reused'])
 def expired_source(self):
  self.assertTrue(self.publish());p=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound));d=json.loads(p.read_text());d['body']['source']['journal']['expired']=True;d['sha256']=quick.digest(d['body']);p.write_text(json.dumps(d))
  original=self.unchanged
  patcher=patch.object(journal,'unchanged',side_effect=lambda token,roots,**kw:not token.get('expired',False)and original(token,roots,**kw));patcher.start();self.addCleanup(patcher.stop)
  return p
 def recovered_source(self,context):
  self.assertEqual(context,self.f.context)
  return dict(source=quick.warm_anchor(self.f.bound()),snapshot=dict(roots=[str(self.f.view)],journal=self.query([self.f.view])))
 def test_complete_source_revalidation_refreshes_only_the_optional_schedule(self):
  p=self.expired_source();before=p.read_bytes();calls=[]
  def recover(context):calls.append(context);return self.recovered_source(context)
  saved=self.load(source_revalidate=recover);self.assertIsNotNone(saved);self.assertEqual(len(calls),1);self.assertEqual(p.read_bytes(),before)
  result=self.resume(saved);self.assertTrue(result['source_revalidated']);self.assertTrue(result['source_history_checkpointed'])
  body=json.loads(p.read_text())['body'];self.assertNotIn('_warm_source_refreshed',body);self.assertNotIn('expired',body['source']['journal'])
  self.assertIsNotNone(self.load(source_revalidate=lambda _:self.fail('completed source recovery repeated')))
 def test_failed_revalidation_wrong_scope_or_lost_snapshot_interval_preserves_hint(self):
  p=self.expired_source();before=p.read_bytes()
  self.assertIsNone(self.load(source_revalidate=lambda _:None))
  for field in ['binding','snapshot']:
   result=self.recovered_source(self.f.context)
   if field=='binding':result['source']['binding']=dict(identity='0'*64,value={})
   else:result['snapshot']=None
   self.assertIsNone(self.load(source_revalidate=lambda _:result))
  self.assertEqual(p.read_bytes(),before)
 def test_source_recovery_cannot_waive_product_damage_or_changed_compiler(self):
  p=self.expired_source();before=p.read_bytes();self.assertIsNone(self.load(source_revalidate=self.recovered_source,tool_check=lambda *_:False))
  (self.cache/'pso.bin').write_bytes(b'corrupt actual pipeline');self.assertIsNone(self.load(source_revalidate=self.recovered_source));self.assertEqual(p.read_bytes(),before)
 def test_source_change_after_recovery_or_before_capture_prevents_checkpoint(self):
  p=self.expired_source();before=p.read_bytes();saved=self.load(source_revalidate=self.recovered_source);self.assertIsNotNone(saved)
  (self.f.game/'new.bin').write_bytes(b'new required source');self.assertIsNone(self.resume(saved));self.assertEqual(p.read_bytes(),before)
 def expired_products(self,change=None):
  self.f.context['required_manifest']={}
  self.assertTrue(self.publish())
  path=quick._warm_path(self.f.gpu,quick.warm_binding(self.bound))
  document=json.loads(path.read_text())
  body=document['body']
  roots=body['products']['scope']['roots']
  pins={name:[Path(name).stat().st_dev,Path(name).stat().st_ino,0o40700,os.getuid(),0,'test','/']for name in roots}
  body['products']['journal']=dict(schema=1,complete=True,pins=pins,cursor=1,events=[])
  document['sha256']=quick.digest(body)
  quick.write_json(path,document)
  if change:change(pins)
  baseline=None
  def query(names,previous=None,**kw):
   nonlocal baseline
   result=self.query(names,previous if previous and 'rows'in previous else None,**kw)
   if sorted(map(str,names))!=roots:return result
   if previous is not None and previous['cursor']==1:return None
   if previous is None:baseline=result['rows']
   return dict(schema=1,complete=True,pins=pins,cursor=2,next_cursor=3,events=[],
               unchanged=previous is not None and baseline==result['rows'])
  def unchanged(token,names,**kw):
   if 'cursor' not in token:return self.unchanged(token,names,**kw)
   current=query(names,token,**kw)
   return current is not None and current['unchanged']
  for name,fn in [('query',query),('unchanged',unchanged)]:
   patcher=patch.object(journal,name,side_effect=fn);patcher.start();self.addCleanup(patcher.stop)
  return path,body
 def reset_uuid(self,pins):
  for pin in pins.values():pin[5]='fresh-events'
 def test_uuid_reset_rechecks_bytes_then_uses_new_history(self):
  path,body=self.expired_products(self.reset_uuid)
  before=path.read_bytes();d={}
  schedule=self.load(source_revalidate=self.recovered_source,diagnostic=d)
  self.assertIsNotNone(schedule,d)
  self.assertGreater(d['history_recovery_file_hashes'],0)
  self.assertEqual(before,path.read_bytes())
  self.assertIsNotNone(self.resume(schedule))
  pins=json.loads(path.read_text())['body']['products']['journal']['pins']
  self.assertEqual({v[5] for v in pins.values()},{'fresh-events'})
  with patch.object(quick,'_recovery_paths',side_effect=AssertionError('unnecessary scan')):
   self.assertIsNotNone(self.load())
 def test_uuid_reset_refuses_replaced_root(self):
  def move(pins):
   self.reset_uuid(pins)
   next(iter(pins.values()))[1]+=1
  path,_=self.expired_products(move);before=path.read_bytes();d={}
  self.assertIsNone(self.load(source_revalidate=self.recovered_source,diagnostic=d))
  self.assertEqual(d['recovery_reason'],'product-roots-changed')
  self.assertEqual(before,path.read_bytes())
 def test_uuid_reset_refuses_same_size_damage(self):
  path,_=self.expired_products(self.reset_uuid);before=path.read_bytes()
  p=self.cache/'pso.bin';st=p.stat();p.write_bytes(b'x'*st.st_size);os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))
  self.assertIsNone(self.load(source_revalidate=self.recovered_source))
  self.assertEqual(before,path.read_bytes())
 def test_expired_history_reports_failed_fence_without_sensitive_exception_text(self):
  path,_=self.expired_products()
  before=path.read_bytes()
  d={}
  self.assertIsNone(self.load(source_revalidate=lambda _:None,diagnostic=d))
  self.assertEqual(d['recovery_reason'],'source-unconfirmed')
  d={}
  with patch.object(quick,'_recovery_paths',side_effect=PermissionError(13,'private-path')):
   self.assertIsNone(self.load(source_revalidate=self.recovered_source,diagnostic=d))
  self.assertEqual((d['failure_type'],d['failure_errno']),('PermissionError',13))
  self.assertNotIn('private-path',json.dumps(d))
  self.assertEqual(path.read_bytes(),before)

 def paged_recovery(self):
  for i in range(8):(self.cache/f'pso-{i}.bin').write_bytes(bytes([i])*12)
  path,body=self.expired_products()
  before=path.read_bytes()
  diagnostic={}
  self.assertIsNone(self.load(source_revalidate=self.recovered_source,diagnostic=diagnostic,recovery_seconds=0))
  self.assertEqual(diagnostic['last_check'],'recovery-deferred',diagnostic)
  self.assertEqual(diagnostic['history_recovery_pages_checked'],1)
  self.assertEqual(path.read_bytes(),before)
  progress=path.with_name('recovery-'+quick.digest(body)+'.json')
  self.assertTrue(progress.is_file())
  return path,before,progress
 def test_partial_recovery_never_renews_hint_and_converges_beyond_one_pass(self):
  with patch.object(quick,'RECOVERY_PAGE_FILES',1),patch.object(quick,'RECOVERY_PASS_BYTES',32):
   path,before,progress=self.paged_recovery()
   for attempt in range(12):
    d={}
    result=self.load(source_revalidate=self.recovered_source,diagnostic=d)
    self.assertGreater(d['history_recovery_pages_reused'],0,d)
    self.assertLessEqual(d['history_recovery_page_bytes'],32)
    self.assertEqual(path.read_bytes(),before)
    if result is not None:break
    self.assertEqual(d['last_check'],'recovery-deferred',d)
   self.assertGreater(attempt,0)
   self.assertIsNotNone(result,d)
   self.assertIsNotNone(self.resume(result))
   with patch.object(quick,'_recovery_paths',side_effect=AssertionError('repeated inventory scan')):
    self.assertIsNotNone(self.load())
 def test_damaged_progress_requires_full_revalidation(self):
  path,before,progress=self.paged_recovery()
  progress.write_bytes(b'corrupt')
  d={}
  self.assertIsNotNone(self.load(source_revalidate=self.recovered_source,diagnostic=d),d)
  self.assertEqual(d['history_recovery_pages_reused'],0)
  self.assertGreaterEqual(d['history_recovery_file_hashes'],9)
  self.assertEqual(path.read_bytes(),before)
 def test_previously_checked_page_changed_between_passes_is_not_admitted(self):
  path,before,progress=self.paged_recovery()
  page=next(iter(json.loads(progress.read_text())['body']['pages']))
  bucket=int(page.split('-')[0])
  old=next(p for p in self.cache.iterdir() if hashlib.sha256(os.fsencode(p)).digest()[0]==bucket)
  old.write_bytes(b'Z'*old.stat().st_size)
  d={}
  self.assertIsNone(self.load(source_revalidate=self.recovered_source,diagnostic=d),d)
  self.assertEqual(path.read_bytes(),before)
 def test_unregistered_input_during_paged_recovery_prevents_admission(self):
  path,before,progress=self.paged_recovery()
  (self.cache/'surprise.bin').write_bytes(b'unknown')
  self.assertIsNone(self.load(source_revalidate=self.recovered_source))
  self.assertEqual(path.read_bytes(),before)
 def test_expired_product_history_reanchors_after_full_comparison_and_next_warm_uses_no_scan(self):
  path,body=self.expired_products()
  diagnostic={}
  source=self.recovered_source(self.f.context)
  with patch.object(journal,'checkpoint',wraps=journal.checkpoint)as compact:
   saved=self.load(source_revalidate=lambda _:source,diagnostic=diagnostic)
  self.assertIsNotNone(saved,diagnostic)
  self.assertTrue(saved['_warm_product_history_recovered'])
  self.assertEqual(compact.call_count,1)
  self.assertGreater(diagnostic['history_recovery_file_hashes'],0)
  self.assertEqual(json.loads(path.read_text())['body'],body)
  self.assertIsNotNone(self.resume(saved))
  with patch.object(quick,'_recovery_paths',side_effect=AssertionError('repeated inventory scan')):
   self.assertIsNotNone(self.load())
 def test_expired_product_history_keeps_two_unregistered_psos_for_selected_preparation(self):
  folder=self.cache/'CUSA03173-metal-profile';folder.mkdir()
  path,body=self.expired_products()
  keys=[folder/'g_0x0001.key',folder/'g_0x0002.key']
  for key in keys:key.write_bytes(b'new captured key')
  diagnostic={}
  saved=self.load(source_revalidate=lambda _:self.recovered_source(self.f.context),
                  allow_pso_delta=True,diagnostic=diagnostic)
  self.assertIsNotNone(saved,diagnostic)
  self.assertEqual(saved['_warm_pso_delta'],tuple(map(str,keys)))
  self.assertEqual(saved['_warm_pso_captures'],tuple(map(str,keys)))
  self.assertEqual(json.loads(path.read_text())['body'],body)
 def test_expired_product_history_preserves_original_hint_on_damage_unknown_input_or_late_write(self):
  path,body=self.expired_products()
  old=self.cache/'pso.bin';original=old.read_bytes()
  recover=lambda _:self.recovered_source(self.f.context)
  old.unlink()
  self.assertIsNone(self.load(source_revalidate=recover,allow_pso_delta=True))
  old.write_bytes(b'x'*len(original))
  self.assertIsNone(self.load(source_revalidate=recover,allow_pso_delta=True))
  old.write_bytes(original)
  unexpected=self.cache/'unknown.bin';unexpected.write_bytes(b'unregistered input')
  self.assertIsNone(self.load(source_revalidate=recover,allow_pso_delta=True))
  unexpected.unlink()
  compare=quick._recovery_paths
  def changed_after_enumeration(*args):
   paths=compare(*args);unexpected.write_bytes(b'late input');return paths
  with patch.object(quick,'_recovery_paths',side_effect=changed_after_enumeration):
   self.assertIsNone(self.load(source_revalidate=recover,allow_pso_delta=True))
  self.assertEqual(json.loads(path.read_text())['body'],body)
 def pending_history(self,matching):
  import launcher_local_aot as local
  (self.cache/'another.bin').write_bytes(b'authored')
  self.expired_products()
  def source(**kw):
   return dict(game_root=self.f.view,_snapshot_history=dict(roots=[str(self.f.view)],journal=self.query([self.f.view])))
  def forbidden(**kw):self.fail('unverified partial inventory used for batch work')
  def libraries(**kw):
   self.assertEqual(kw['mode'],'record')
   return {},dict(status='record',builder_invoked=False)
  actual=quick.prepared_warm
  def bounded(**kw):
   self.assertEqual(kw['recovery_seconds'],2.0)
   kw['recovery_seconds']=0
   return actual(tool_check=lambda *_:matching,**kw)
  (self.cache/'pso.bin').touch()
  with patch.object(quick,'binding',return_value=self.bound),patch.object(quick,'prepared_warm',side_effect=bounded),patch.object(quick,'RECOVERY_PAGE_FILES',1):
   env,report=local._prepared(str(self.f.cpu),self.f.args,{**self.f.env,'BB_GPU_PROCESS':str(self.f.stage/'gpu')},self.f.root,{}, {},'auto',
    lambda **kw:({},dict(token=self.f.cohort,**self.f.archive)),libraries,lambda:dict(locked=False,pressure=1,swap_mib=0),self.f.stage,self.f.stage,forbidden,forbidden,source_view_prepare=source)
  self.assertEqual(report['game_pso']['status'],'history-recovery-pending')
  self.assertNotIn('BB_FETCH_CAPTURE_ROOT',env)
  self.assertNotIn('BB_FETCH_CAPTURE_GAME_ROOT',env)
  self.assertNotIn('restart_schedule_published',report['game_pso'])
  return env,report

 def test_pending_history_only_loads_individually_verified_libraries(self):
  env,report=self.pending_history(True)
  self.assertEqual(report['status'],'recovery-pending')
  self.assertEqual(report['local']['reason'],'validated-per-key')
  self.assertEqual({k:env[k] for k in quick.LOCAL_ENV},self.local)

 def test_pending_history_wrong_toolchain_still_records(self):
  env,report=self.pending_history(False)
  self.assertEqual(report['status'],'record')
  self.assertNotIn('BB_MTL_LOCAL_AOT_BUILD_ID',env)

 def indexed_pass(self):
  with patch.object(quick,'RECOVERY_INDEX_MIN_ROWS',1),patch.object(quick,'RECOVERY_FINAL_BUCKETS',0):
   with patch.object(quick,'_recovery_paths',side_effect=AssertionError('unnecessary namespace scan')):
    path,before,progress=self.paged_recovery()
    d={};local={}
    self.assertIsNone(self.load(source_revalidate=self.recovered_source,diagnostic=d,recovery_seconds=0,recovery_local=local))
    self.assertEqual(local,self.local)
    self.assertTrue(d['history_recovery_index_only'])
    self.assertEqual(d['history_recovery_scan_paths'],0)
    self.assertEqual(d['history_recovery_pages_reused'],1)
    self.assertEqual(d['history_recovery_pages_checked'],1)
    self.assertEqual(path.read_bytes(),before)
    return path,before,progress

 def recorded_events(self):
  from test_f3_generation_history import Journal
  backend=Journal()
  for name in ('query','unchanged'):
   p=patch.object(journal,name,side_effect=getattr(backend,name));p.start();self.addCleanup(p.stop)
  self.f.context['required_manifest']={}
  self.assertTrue(self.publish())
  return quick._warm_path(self.f.gpu,quick.warm_binding(self.bound))

 def test_managed_play_defers_verified_pso_inputs(self):
  folder=self.cache/'CUSA03173-metal-authored';folder.mkdir()
  path=self.recorded_events();before=path.read_bytes()
  for i in range(quick.PSO_NATIVE_PAGE_SIZE):(folder/f'g_0x{i+1:x}.key').write_bytes(b'new key')
  d={};local={}
  def load(**kw):
   local.clear();d.clear()
   return self.load(allow_pso_delta=True,diagnostic=d,recovery_local=local,**kw)
  self.assertIsNone(load(foreground=True));self.assertEqual(local,self.local)
  self.assertEqual(d['last_check'],'pso-delta-deferred')
  self.assertEqual(len(load()['_warm_pso_delta']),quick.PSO_NATIVE_PAGE_SIZE)
  for i in range(quick.PSO_NATIVE_PAGE_SIZE+1,25):
   (folder/f'g_0x{i:x}.key').write_bytes(b'new key')
  self.assertEqual(len(load()['_warm_pso_delta']),24)
  self.assertIsNone(load(foreground=True));self.assertEqual(local,self.local)
  self.assertEqual(d['last_check'],'pso-delta-deferred')
  self.assertTrue(d['pso_delta_handoff']);self.assertEqual(d['pso_delta_keys'],24)
  self.assertNotIn('history_recovery_pending',d)
  self.assertIsNone(load(foreground=True,tool_check=lambda *_:False))
  self.assertFalse(local);self.assertNotIn('pso_delta_handoff',d)
  unknown=folder/'unregistered.bin';unknown.write_bytes(b'unknown')
  self.assertIsNone(load(foreground=True));self.assertFalse(local);unknown.unlink()
  old=self.cache/'pso.bin';original=old.read_bytes();old.write_bytes(b'corrupt')
  self.assertIsNone(load(foreground=True));self.assertFalse(local)
  old.write_bytes(original)
  def race(*_):
   (self.f.game/'new.bin').write_bytes(b'late source change')
   return True
  self.assertIsNone(load(foreground=True,tool_check=race))
  self.assertEqual(d['last_check'],'pso-delta-handoff-check')
  self.assertFalse(local);self.assertNotIn('pso_delta_handoff',d)
  self.assertEqual(path.read_bytes(),before)

 def test_pending_delta_publishes_only_independently_verified_f3_context(self):
  folder=self.cache/'CUSA03173-metal-authored';folder.mkdir()
  path=self.recorded_events();before=path.read_bytes()
  (folder/'g_0x1.key').write_bytes(b'new key')
  from unittest.mock import Mock
  restart=Mock(return_value=True);d={}
  for foreground,valid in ((False,True),(True,False)):
   self.load(allow_pso_delta=True,foreground=foreground,recovery_local={},tool_check=lambda *_:valid,publish_restart=restart)
   restart.assert_not_called()
  self.assertIsNone(self.load(allow_pso_delta=True,foreground=True,recovery_local={},diagnostic=d,publish_restart=restart))
  restart.assert_called_once()
  context,local=restart.call_args.args
  self.assertEqual(local,self.local)
  self.assertEqual(context['identity'],self.f.context['identity'])
  self.assertTrue(d['restart_schedule_published'])
  self.assertEqual(path.read_bytes(),before)

 def test_managed_play_builds_captured_library_before_pso_handoff(self):
  folder=self.cache/'CUSA03173-metal-authored';folder.mkdir()
  path=self.recorded_events();before=path.read_bytes()
  (folder/'g_0x1.key').write_bytes(b'new key')
  requests,artifacts=quick._local_delta_roles(self.local);key='a'*64
  shard=requests/key[:2];shard.mkdir()
  for suffix in ('.json','.metal'):(shard/(key+suffix)).write_bytes(b'request')
  def build(local,keys):
   self.assertEqual(keys,(key,))
   for suffix in ('.json','.metallib'):(artifacts/(key+suffix)).write_bytes(b'library')
   files=[*shard.iterdir(),*artifacts.glob(key+'.*')]
   return dict(status='passed',added_rows={str(f):['file',hashlib.sha256(f.read_bytes()).hexdigest(),f.stat().st_size,f.stat().st_mode,f.stat().st_uid,f.stat().st_gid] for f in files})
  local={};d={}
  self.assertIsNone(self.load(allow_pso_delta=True,foreground=True,prepare_library_delta=build,recovery_local=local,diagnostic=d))
  self.assertEqual(d['last_check'],'pso-delta-deferred')
  self.assertEqual(d['local_library_delta_requests'],1)
  self.assertEqual(local,self.local);self.assertEqual(path.read_bytes(),before)
  saved=self.load(allow_pso_delta=True,prepare_library_delta=build)
  self.assertTrue(saved['_warm_pso_library_pending'])
  self.assertEqual(saved['_warm_pso_delta'],(str(folder/'g_0x1.key'),))

 def test_only_library_time_budget_can_defer_without_advancing_receipt(self):
  path=self.recorded_events();before=path.read_bytes()
  requests,_=quick._local_delta_roles(self.local);key='a'*64
  shard=requests/key[:2];shard.mkdir()
  for suffix in ('.json','.metal'):(shard/(key+suffix)).write_bytes(b'new request')
  for status,kind in [('stopped','time-budget'),('stopped','pressure'),('failed','time-budget')]:
   local={};d={}
   def build(*_):return dict(status=status,stop_kind=kind)
   self.assertIsNone(self.load(prepare_library_delta=build,diagnostic=d,foreground=True,recovery_local=local))
   pending=status=='stopped' and kind=='time-budget'
   self.assertEqual(d['last_check'],'local-library-delta-pending' if pending else 'new-local-library-requests')
   self.assertEqual(local,self.local if pending else {})
   self.assertEqual(path.read_bytes(),before)

 def test_managed_play_yields_inventory_without_publishing_or_mutating_pages(self):
  path,before,progress=self.indexed_pass()
  untouched=progress.read_bytes();d={};local={}
  with patch('warm_product_inventory.rows',side_effect=AssertionError('foreground inventory')):
   self.assertIsNone(self.load(source_revalidate=self.recovered_source,foreground=True,diagnostic=d,recovery_local=local))
  self.assertEqual(local,self.local)
  self.assertTrue(d['history_recovery_handoff'])
  self.assertEqual(d['history_recovery_pages_checked'],0)
  self.assertEqual(path.read_bytes(),before)
  self.assertEqual(progress.read_bytes(),untouched)

 def test_managed_play_does_not_bypass_registered_tool_check(self):
  path,before,progress=self.indexed_pass()
  local={}
  self.assertIsNone(self.load(source_revalidate=self.recovered_source,foreground=True,recovery_seconds=0,
       tool_check=lambda *a:False,recovery_local=local))
  self.assertFalse(local)
  self.assertEqual(path.read_bytes(),before)

 def test_managed_play_current_history_still_uses_complete_schedule(self):
  self.assertTrue(self.publish())
  local={}
  self.assertIsNotNone(self.load(foreground=True,recovery_local=local))
  self.assertFalse(local)

 def test_resume_does_not_replay_original_expired_interval(self):
  path,before,progress=self.indexed_pass()
  original=journal.query;d={}
  def query(roots,previous=None,**kw):
   if previous and previous.get('cursor')==1:raise AssertionError('replayed expired journal')
   return original(roots,previous,**kw)
  with patch.object(journal,'query',side_effect=query):
   self.assertIsNotNone(self.load(source_revalidate=self.recovered_source,diagnostic=d),d)
  self.assertEqual(d['history_recovery_pages_reused'],2)
  self.assertTrue(d['product_history_recovered'])
 def test_indexed_resume_finishes_only_after_full_namespace_audit(self):
  path,before,progress=self.indexed_pass()
  with patch.object(quick,'_recovery_paths',wraps=quick._recovery_paths) as scan:
   d={}
   result=self.load(source_revalidate=self.recovered_source,diagnostic=d)
   self.assertIsNotNone(result,d)
   self.assertEqual(scan.call_count,1)
   self.assertEqual(d['history_recovery_pages_reused'],2)
   self.assertTrue(d['product_history_recovered'])

 def test_indexed_resume_unknown_file_never_enters_schedule(self):
  path,before,progress=self.indexed_pass()
  (self.cache/'new-unknown.bin').write_bytes(b'unknown')
  self.assertIsNone(self.load(source_revalidate=self.recovered_source))
  self.assertEqual(path.read_bytes(),before)

 def test_indexed_resume_does_not_hide_replaced_bytes(self):
  path,before,progress=self.indexed_pass()
  for p in self.cache.glob('*.bin'):p.write_bytes(b'Z'*p.stat().st_size)
  self.assertIsNone(self.load(source_revalidate=self.recovered_source))
  self.assertEqual(path.read_bytes(),before)
 def test_timing_correlation_does_not_expose_nonces_or_environment(self):
  import launcher_local_aot as local
  env=dict(BB_ARM_SESSION_NONCE='a'*32,BB_ARM_RESTART_NONCE='b'*32,BB_THD_TOKEN='sensitive')
  first=local._timing_identity(None,env,{})
  self.assertEqual(set(first),{'session'})
  self.assertNotIn('a'*32,json.dumps(first))
  self.assertEqual(first,local._timing_identity(None,dict(env,BB_ARM_RESTART_NONCE='c'*32),{}))
  self.assertNotEqual(first,local._timing_identity(None,dict(env,BB_ARM_SESSION_NONCE='d'*32),{}))
 def test_full_original_source_probe_is_checked_before_skipping_batches(self):
  import launcher_local_aot as local
  p=self.expired_source();calls=[]
  def source(**kw):
   calls.append(kw);kw['check']();return dict(game_root=self.f.view,_snapshot_history=dict(roots=[str(self.f.view)],journal=self.query([self.f.view])))
  def forbidden(**kw):self.fail('unchanged complete GPU preparation repeated')
  def game(**kw):self.assertTrue(kw['resume_only']);return self.resume(kw['warm_schedule'])
  actual=quick.prepared_warm
  with patch.object(quick,'binding',return_value=self.bound),patch.object(quick,'prepared_warm',side_effect=lambda **kw:actual(tool_check=lambda *_:True,**kw)),patch.object(quick,'publish',return_value=True):
   env,report=local._prepared(str(self.f.cpu),self.f.args,{**self.f.env,'BB_GPU_PROCESS':str(self.f.stage/'gpu')},self.f.root,{}, {},'auto',
    lambda **kw:({},dict(token=self.f.cohort,**self.f.archive)),forbidden,lambda:dict(locked=False,pressure=1,swap_mib=0),self.f.stage,self.f.stage,game,forbidden,source_view_prepare=source)
  self.assertEqual(len(calls),1);self.assertEqual(calls[0]['arguments'],self.f.args);self.assertTrue(report['local']['unchanged_schedule_reused'])
 def test_changed_source_probe_is_consumed_once_by_normal_preparation(self):
  import launcher_local_aot as local
  self.expired_source();other=self.f.cache/'source-views/new/view';other.mkdir(parents=True);other.chmod(0o500);self.addCleanup(other.chmod,0o700);(other.parent/'READY.json').write_text('new source snapshot')
  calls=[];batches=[]
  def source(**kw):calls.append(kw);return dict(game_root=other,_snapshot_history=dict(roots=[str(other)],journal=self.query([other])))
  def libraries(**kw):batches.append('libraries');return self.local,dict(status='prepared',builder_invoked=False)
  def helper(**kw):batches.append('helpers');return {},dict(status='completed')
  def game(**kw):
   self.assertFalse(kw.get('resume_only',False));chosen=kw['source_view_prepare'](project=self.f.root,gpu_root=self.f.gpu,stage=self.f.stage,arguments=self.f.args,environment=self.f.env,check=lambda:None);self.assertEqual(chosen['game_root'],other)
   return dict(status='completed')
  actual=quick.prepared_warm
  with patch.object(quick,'binding',return_value=self.bound),patch.object(quick,'prepared_warm',side_effect=lambda **kw:actual(tool_check=lambda *_:True,**kw)):
   local._prepared(str(self.f.cpu),self.f.args,{**self.f.env,'BB_GPU_PROCESS':str(self.f.stage/'gpu')},self.f.root,{}, {},'auto',
    lambda **kw:({},dict(token=self.f.cohort,**self.f.archive)),libraries,lambda:dict(locked=False,pressure=1,swap_mib=0),self.f.stage,self.f.stage,game,helper,source_view_prepare=source)
  self.assertEqual(len(calls),1);self.assertEqual(batches,['libraries','helpers'])
 def test_snapshot_events_need_the_original_complete_validation_interval(self):
  products,current=self.product_events([self.f.view/'eboot.bin']);proof=dict(roots=[str(self.f.view)],journal={'authored':'snapshot proof'})
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   diagnostic={};self.assertFalse(quick._products_current(products,self.f.context,lambda:None,diagnostic));self.assertEqual(diagnostic['product_check'],'snapshot-history')
   self.assertTrue(quick._products_current(products,self.f.context,lambda:None,snapshot_history=proof))
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',side_effect=lambda token,*_:token!=proof['journal']):self.assertFalse(quick._products_current(products,self.f.context,lambda:None,snapshot_history=proof))
  products,current=self.product_events([self.f.generation/'catalog.json'])
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):self.assertFalse(quick._products_current(products,self.f.context,lambda:None,snapshot_history=proof))
 def test_completed_preparation_can_reanchor_after_full_source_verification(self):
  anchor=quick.warm_anchor(self.bound);anchor['journal']['expired']=True
  original=self.unchanged
  with patch.object(journal,'unchanged',side_effect=lambda token,roots,**kw:not token.get('expired',False)and original(token,roots,**kw)):
   self.assertFalse(self.publish(anchor=anchor))
   self.assertTrue(self.publish(anchor=anchor,source_revalidate=self.recovered_source));self.assertIsNotNone(self.load())
 def test_recovery_does_not_suppress_protection_or_checkpoint_io_failure(self):
  self.expired_source()
  def stop(_):raise RuntimeError('source recovery protection')
  with self.assertRaisesRegex(RuntimeError,'source recovery protection'):self.load(source_revalidate=stop)
  saved=self.load(source_revalidate=self.recovered_source)
  with patch.object(quick,'write_json',side_effect=OSError('read-only cache')):
   result=self.resume(saved);self.assertEqual(result['status'],'unchanged-preparation-schedule-reused');self.assertFalse(result['source_history_checkpointed'])

if __name__=='__main__':unittest.main()
