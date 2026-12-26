"""Authored identity separation; no native cache admission or hardware claim."""
from pathlib import Path
import copy,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from compilation_domains import split_manifest,library_product_key,pso_schedule_identity,current_pso_schedule_identity,recipe_schedule_identity,PSO_SCHEDULE_PROTOCOLS,PSO_RECIPE_PROTOCOLS
from local_metal_builder import derive_key,RECIPE,LIBRARY_RECIPE
from warm_archive_manifest import make_manifest,prepare_startup_archive_policy

class Domains(unittest.TestCase):
 def test_recipe_contract_retains_native_proof_protocols_without_source_discovery(self):
  tools={k:'a'*64 for k in PSO_SCHEDULE_PROTOCOLS};full=pso_schedule_identity(tools);recipe=recipe_schedule_identity(full)
  self.assertEqual(set(recipe['files']),PSO_RECIPE_PROTOCOLS)
  self.assertNotEqual(recipe['kind'],full['kind'])
  for name in PSO_SCHEDULE_PROTOCOLS:
   changed=pso_schedule_identity({**tools,name:'b'*64});self.assertNotEqual(full,changed)
   if name in PSO_RECIPE_PROTOCOLS:self.assertNotEqual(recipe,recipe_schedule_identity(changed))
   else:self.assertEqual(recipe,recipe_schedule_identity(changed))
 def test_split_library_reader_not_producer_controls_the_warm_and_recipe_contracts(self):
  from compilation_domains import METAL_LIBRARY_PRODUCER, METAL_LIBRARY_PROTOCOL
  from quick_restart_preparation import gpu_preparation_contract
  tools = {name:'a'*64 for name in PSO_SCHEDULE_PROTOCOLS | {METAL_LIBRARY_PROTOCOL}}
  changed_producer = {**tools, METAL_LIBRARY_PRODUCER:'b'*64}
  changed_reader = {**tools, METAL_LIBRARY_PROTOCOL:'b'*64}
  warm = lambda selected: gpu_preparation_contract({'schema':1, 'runtime_tools':selected})
  schedule = lambda selected: recipe_schedule_identity(pso_schedule_identity(selected))
  self.assertEqual(warm(tools), warm(changed_producer))
  self.assertEqual(schedule(tools), schedule(changed_producer))
  self.assertNotEqual(warm(tools), warm(changed_reader))
  self.assertNotEqual(schedule(tools), schedule(changed_reader))
  self.assertNotIn(METAL_LIBRARY_PRODUCER, schedule(tools)['files'])
  self.assertIn(METAL_LIBRARY_PROTOCOL, schedule(tools)['files'])
  legacy = {name:sha for name,sha in tools.items() if name != METAL_LIBRARY_PROTOCOL}
  self.assertNotEqual(warm(legacy), warm({**legacy, METAL_LIBRARY_PRODUCER:'b'*64}))
  self.assertNotEqual(schedule(legacy), schedule(tools))
  with self.assertRaises(ValueError):
   recipe_schedule_identity(dict(pso_schedule_identity(tools), schema=1))
 def test_catalogue_controller_is_only_full_batch_dependency_after_file_helpers_are_local(self):
  tools={k:'a'*64 for k in PSO_SCHEDULE_PROTOCOLS};full=pso_schedule_identity(tools);before=recipe_schedule_identity(full)
  changed=pso_schedule_identity({**tools,'launcher_game_catalog.py':'b'*64})
  self.assertNotEqual(full,changed);self.assertEqual(before,recipe_schedule_identity(changed))
  self.assertEqual(before['schema'],2);self.assertEqual(before['kind'],'per-recipe-input-protocols')
  self.assertNotIn('launcher_game_catalog.py',before['files'])
  changed=pso_schedule_identity({**tools,'recipe_preparation_schedule.py':'b'*64})
  self.assertNotEqual(before,recipe_schedule_identity(changed))
 def test_recipe_projection_rejects_unknown_incomplete_or_corrupt_contracts(self):
  full=pso_schedule_identity({k:'a'*64 for k in PSO_SCHEDULE_PROTOCOLS})
  for changed in [dict(full,schema=True),dict(full,schema=2),dict(full,kind='unknown'),dict(full,extra='future'),dict(full,files={}),dict(full,files={**full['files'],'incremental_file_hashes.py':'invalid'}),dict(full,files={**full['files'],'unknown.py':'a'*64})]:
   with self.assertRaises(ValueError):recipe_schedule_identity(changed)
 def test_private_QA_uses_actual_protocol_identity_without_a_production_profile(self):
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp).resolve();tools={}
   import hashlib
   for name in PSO_SCHEDULE_PROTOCOLS:
    raw=('# authored '+name).encode();(root/name).write_bytes(raw);tools[name]=hashlib.sha256(raw).hexdigest()
   before=current_pso_schedule_identity(root);self.assertEqual(before,pso_schedule_identity(tools))
   (root/'unrelated-ui.py').write_bytes(b'UI change');self.assertEqual(before,current_pso_schedule_identity(root))
   (root/'game_pso_queue.py').write_bytes(b'actual scheduling protocol change');self.assertNotEqual(before,current_pso_schedule_identity(root))
   (root/'game_pso_queue.py').unlink()
   with self.assertRaises(OSError):current_pso_schedule_identity(root)
   (root/'game_pso_queue.py').symlink_to(root/'prepare_game_psos.py')
   with self.assertRaises(ValueError):current_pso_schedule_identity(root)
 def test_ui_log_restart_and_bundle_additions_do_not_invalidate_pso_schedule(self):
  all_tools={k:'a'*64 for k in PSO_SCHEDULE_PROTOCOLS};before=pso_schedule_identity(all_tools)
  all_tools.update({'texture_binding_request.py':'b'*64,'launcher_local_aot.py':'c'*64,'unrelated_new_tool.py':'d'*64})
  self.assertEqual(before,pso_schedule_identity(all_tools))
  for name in PSO_SCHEDULE_PROTOCOLS:
   changed={**all_tools,name:'e'*64};self.assertNotEqual(before,pso_schedule_identity(changed))
  with self.assertRaises(ValueError):pso_schedule_identity({})
  with self.assertRaises(ValueError):pso_schedule_identity({**all_tools,'prepare_game_psos.py':'invalid'})
 def manifest(self):return dict(schema=1,translator=dict(gpu_library=dict(sha256='a'*64,bytes=12)),game=dict(boot=dict(sha256='b'*64,bytes=12),settings=dict(sha256='c'*64,bytes=12)),options=dict(BB_MTL_VERTEX_MATH='1',BB_MTL_PRECISE_RESIDENCY='1'),profile=dict(engine='arm64',profile_abi='SPV10-meta7-key5-msl3'))
 def request(self,schema=1,**changes):
  r=dict(schema=schema,recipe=RECIPE if schema==1 else LIBRARY_RECIPE,cohort='a'*64,source_sha256='b'*64,language='metal3.1',math_mode='safe',math_fp32='fast')
  if schema==1:r['entry']='main0'
  r.update(changes);r['key']=derive_key(r);return r
 def test_mod_A_AB_A_and_original_resource_do_not_change_compiler_identity(self):
  base=self.manifest();one=split_manifest(base);both=copy.deepcopy(base);both['game']['boot']['sha256']='d'*64;two=split_manifest(both);restored=split_manifest(copy.deepcopy(base))
  self.assertEqual(one['compilation_token'],two['compilation_token']);self.assertNotEqual(one['selection_token'],two['selection_token']);self.assertEqual(one,restored);self.assertEqual(two['selection_manifest']['game'],both['game']);self.assertFalse(two['artifact_authority'])
 def test_unrelated_settings_and_execution_options_are_only_launch_selection(self):
  before=split_manifest(self.manifest());changed=self.manifest();changed['game']['settings']['sha256']='e'*64;changed['options']['BB_MTL_PRECISE_RESIDENCY']='0';after=split_manifest(changed);self.assertEqual(before['compilation_token'],after['compilation_token']);self.assertNotEqual(before['selection_token'],after['selection_token'])
 def test_guest_freshness_controls_preserve_gpu_compile_domain_and_remain_provenance(self):
  base=self.manifest();before=split_manifest(base)
  for flag in ['BB_GUEST_HOOKS','BB_LAYER_READ_TRAPS']:
   selected=[]
   for value in ['0','1']:
    changed=copy.deepcopy(base);changed['options'][flag]=value;after=split_manifest(changed)
    self.assertEqual(before['compilation_token'],after['compilation_token'])
    self.assertEqual(after['selection_manifest']['execution_options'][flag],value)
    self.assertNotIn(flag,after['unclassified_options']);selected.append(after['selection_token'])
   self.assertNotEqual(*selected)
 def test_actual_compiler_abi_or_source_affecting_options_still_invalidate(self):
  base=self.manifest();before=split_manifest(base)['compilation_token']
  for mutate in [lambda m:m['translator']['gpu_library'].update(sha256='d'*64),lambda m:m['profile'].update(profile_abi='changed'),lambda m:m['options'].update(BB_MTL_VERTEX_MATH='0')]:
   changed=copy.deepcopy(base);mutate(changed);self.assertNotEqual(before,split_manifest(changed)['compilation_token'])
 def test_unknown_future_control_is_not_silently_discarded(self):
  before=split_manifest(self.manifest());changed=self.manifest();changed['options']['BB_MTL_FUTURE_COMPILER_OPTION']='1';after=split_manifest(changed);self.assertNotEqual(before['compilation_token'],after['compilation_token']);self.assertIn('BB_MTL_FUTURE_COMPILER_OPTION',after['unclassified_options'])
 def test_library_source_is_reusable_across_provenance_cohorts_without_forging_old_key(self):
  for schema in (1,2):
   a=self.request(schema);b=self.request(schema,cohort='c'*64);self.assertNotEqual(a['key'],b['key']);self.assertEqual(library_product_key(a,'d'*64),library_product_key(b,'d'*64))
 def test_source_all_compile_options_and_toolchain_are_product_inputs(self):
  for schema in (1,2):
   a=self.request(schema);key=library_product_key(a,'d'*64)
   for changes in [dict(source_sha256='e'*64),dict(language='metal3.2'),dict(math_mode='relaxed'),dict(math_fp32='precise')]+([dict(entry='another')]if schema==1 else[]):self.assertNotEqual(key,library_product_key(self.request(schema,**changes),'d'*64))
   self.assertNotEqual(key,library_product_key(a,'e'*64))
 def test_bad_original_key_extra_fields_and_unsupported_schema_rejected(self):
  for change in [dict(key='0'*64),dict(extra_flag='unsafe'),dict(schema=True),dict(recipe='invented')]:
   with self.assertRaises(ValueError):library_product_key(dict(self.request(),**change),'d'*64)
 def test_actual_existing_producer_uses_compile_domain_and_retains_full_legacy_selection(self):
  with tempfile.TemporaryDirectory()as tmp:
   root=Path(tmp);lib=root/'gpu';game=root/'boot';lib.write_bytes(b'author compiler');game.write_bytes(b'author game')
   def resolve(*args):return dict(library=str(lib))
   args=dict(enabled=True,engine='arm64',selected_executable=lib,backend_root=root,game_artifacts={'boot':game},options={},profile={'abi':'author'},resolver=resolve)
   env,report=prepare_startup_archive_policy(**args);self.assertIn('domains',report);self.assertEqual(env['BB_MTL_ARCHIVE_COMPATIBILITY_ID'],report['token']);self.assertEqual(report['token'],report['domains']['compilation_token']);before=report['token'];game.write_bytes(b'author mod');newenv,changed=prepare_startup_archive_policy(**args);self.assertEqual(before,changed['token']);self.assertNotEqual(report['legacy_selection_token'],changed['legacy_selection_token']);self.assertEqual(env,newenv);self.assertTrue(report['compilation_identity_active'])

if __name__=='__main__':unittest.main(verbosity=2)
