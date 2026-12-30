"""Actual predecessor reader and unchanged GS predicates, authored GPU files."""
from pathlib import Path
import ast,copy,hashlib,json,sys,types,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import recipe_preparation_schedule as recipes
import geometry_packet_admission as admission
from compilation_domains import (current_pso_schedule_identity,recipe_schedule_identity,
    pso_schedule_identity,PSO_SCHEDULE_PROTOCOLS)
import test_recipe_preparation_schedule as fixture

F=Path(__file__).parent/'fixtures/geometry-admission-v1'
HASHES=json.loads((F/'sha256.json').read_text())

def previous_reader():
 path=F/'recipe_preparation_schedule.py.txt'
 assert hashlib.sha256(path.read_bytes()).hexdigest()==HASHES['recipe_preparation_schedule.py']
 module=types.ModuleType('reviewed_geometry_schedule_v1');module.__file__=str(path)
 exec(compile(path.read_bytes(),str(path),'exec'),module.__dict__)
 return module.Recipes

class Boundary(unittest.TestCase):
 def test_all_extracted_predicates_are_byte_for_byte_identical(self):
  text=Path(admission.__file__).read_text()
  functions=lambda s:{n.name:ast.get_source_segment(s,n)for n in ast.parse(s).body if isinstance(n,ast.FunctionDef)}
  current=functions(text)
  groups={'game_module_inputs.py':('need',),'game_pso_candidates.py':('directory',),
   'complete_pipeline_inputs.py':('digest','source_profile_key'),
   'complete_geometry_psos.py':('require_geometry','verify_receipt','verify_stage_binding'),
   'game_pso_geometry_adapter.py':('is_geometry','read_reference','validate_packet')}
  self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),recipes.SEPARATED_GEOMETRY_SHA)
  for file,names in groups.items():
   old=(F/(file+'.txt')).read_text();self.assertEqual(hashlib.sha256(old.encode()).hexdigest(),HASHES[file])
   for name in names:self.assertEqual(current[name],functions(old)[name])

 def setUp(self):
  self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.f.geometry_packet()
  # This fixture predates the Metal library protocol split. Keep the
  # historical file roles on both sides of the reader-only transition.
  root=Path(recipes.__file__).parent
  files={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in PSO_SCHEDULE_PROTOCOLS}
  self.code=recipe_schedule_identity(pso_schedule_identity(files))
  self.previous=copy.deepcopy(self.code);self.previous['files']['recipe_preparation_schedule.py']=HASHES['recipe_preparation_schedule.py']

 def seed(self,*,committed=True,geometry=None):
  old=previous_reader()(context=self.f.context,environment=self.f.env,gpu=self.f.gpu,
   artifact=self.f.artifact,progress=self.f.progress,code_identity=self.previous,check=lambda:None,layout=self.f.r.layout)
  old.geometry_code=copy.deepcopy(geometry or recipes.PREVIOUS_GEOMETRY_PROTOCOL)
  self.addCleanup(old.close);old.observe(self.f.u,self.f.row,[self.f.key])
  if committed:self.assertTrue(old.commit(self.f.u))
  return old

 def fresh(self,**changes):
  reader=self.f.make(code_identity=changes.pop('code_identity',self.code),layout=self.f.r.layout,**changes)
  self.addCleanup(reader.close);return reader

 def test_current_protocol_commits_and_rechecks_geometry(self):
  current=recipe_schedule_identity(current_pso_schedule_identity(Path(recipes.__file__).parent))
  writer=self.fresh(code_identity=current)
  writer.observe(self.f.u,self.f.row,[self.f.key])
  self.assertTrue(writer.commit(self.f.u))
  reader=self.fresh(code_identity=current)
  self.assertIsNotNone(reader.reuse(self.f.u))
  packet=Path(self.f.u['owned_geometry_pso']['packet']['path'])
  packet.write_bytes(b'corrupt')
  self.assertIsNone(reader.reuse(self.f.u))

 def test_current_protocol_does_not_inherit_pre_split_geometry_proof(self):
  self.seed()
  current=recipe_schedule_identity(current_pso_schedule_identity(Path(recipes.__file__).parent))
  self.assertNotEqual(set(current['files']),set(self.previous['files']))
  self.assertIsNone(self.fresh(code_identity=current).reuse(self.f.u))

 def test_reviewed_geometry_adopts_without_revalidation_or_hashing_then_direct_hit(self):
  old=self.seed();before=list(old.store.db.execute('SELECT id,payload FROM products'))
  current=self.fresh()
  with patch.object(recipes,'file_sha',side_effect=AssertionError('unchanged bytes rehashed')),patch.object(admission,'validate_packet',side_effect=AssertionError('GS admission replayed')):
   hit=current.reuse(self.f.u)
  self.assertIsNotNone(hit);self.assertFalse(hit['native_worker_invoked']);self.assertFalse(hit['runtime_artifact_authority'])
  self.assertEqual(current.stats['compatible_reused'],1)
  self.assertEqual(list(old.store.db.execute('SELECT id,payload FROM products WHERE id<=?',(before[-1][0],))),before)
  fresh=self.fresh()
  with patch.object(fresh,'compatible_proof',side_effect=AssertionError('migration repeated')):self.assertIsNotNone(fresh.reuse(self.f.u))

 def test_discovery_and_producer_tools_are_not_geometry_reader_dependencies(self):
  self.seed();self.assertIsNotNone(self.fresh().reuse(self.f.u))
  self.assertEqual(set(self.fresh().geometry_protocol()['files']),{'geometry_packet_admission.py','decode_shader_cache.py'})

 def test_actual_reader_decoder_and_main_native_protocol_changes_refuse(self):
  self.seed()
  for name in recipes.GEOMETRY_PROTOCOLS:
   reader=self.fresh();reader.geometry_code=copy.deepcopy(reader.geometry_protocol());reader.geometry_code['files'][name]='0'*64
   self.assertIsNone(reader.reuse(self.f.u))
  for name in ('game_pso_owned_audit.py','game_pso_progress_identity.py','game_pso_admission.py','local_metal_builder.py'):
   code=copy.deepcopy(self.code);code['files'][name]='0'*64
   self.assertIsNone(self.fresh(code_identity=code).reuse(self.f.u))

 def test_unknown_legacy_reader_and_uncommitted_proof_refuse(self):
  geometry=copy.deepcopy(recipes.PREVIOUS_GEOMETRY_PROTOCOL);geometry['files']['game_module_inputs.py']='0'*64
  self.seed(geometry=geometry);self.assertIsNone(self.fresh().reuse(self.f.u))
  self.seed(committed=False);self.assertIsNone(self.fresh().reuse(self.f.u))

 def test_options_unit_and_native_output_changes_refuse(self):
  self.seed();self.assertIsNone(self.fresh(context={**self.f.context,'compile_options':'0'*64}).reuse(self.f.u))
  unit=copy.deepcopy(self.f.u);unit['stages'][0]['permutation_hash']='0'*16
  self.assertIsNone(self.fresh().reuse(unit))
  self.f.archive.write_bytes(b'corrupt native archive');self.assertIsNone(self.fresh().reuse(self.f.u))

 def test_each_geometry_packet_leaf_still_refuses_corruption_and_recovers_locally(self):
  self.seed();reader=self.fresh()
  base=Path(self.f.u['owned_geometry_pso']['packet']['path']).parent
  for path in sorted(base.iterdir()):
   with self.subTest(leaf=path.name):
    raw=path.read_bytes();path.write_bytes(b'X'*len(raw));self.assertIsNone(reader.reuse(self.f.u))
    path.write_bytes(raw);self.assertIsNotNone(reader.reuse(self.f.u))

 def test_corrupt_database_record_cannot_authorize_adoption(self):
  old=self.seed();key=old.store.key(old.inputs(self.f.u))
  old.store.db.execute('UPDATE products SET payload=? WHERE key=?',(b'corrupt proof',key));old.store.db.commit()
  self.assertIsNone(self.fresh().reuse(self.f.u))

if __name__=='__main__':unittest.main()
