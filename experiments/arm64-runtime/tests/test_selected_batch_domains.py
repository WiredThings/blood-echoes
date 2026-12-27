"""Frozen actual readers and preparation code, with authored native proofs."""
from pathlib import Path
import ast,copy,hashlib,json,sys,types,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import recipe_preparation_schedule as recipes
import warm_product_inventory as inventory
import quick_restart_preparation as quick
from compilation_domains import current_pso_schedule_identity,recipe_schedule_identity,pipeline_context,NATIVE_DOMAINS_KIND
from game_pso_progress_identity import layout_abi_identity
import test_recipe_preparation_schedule as fixture
from frozen_recipe_protocols import historical,original_source
F=Path(__file__).parent/'fixtures/selected-batch-v1'
HASHES=json.loads((F/'sha256.json').read_text())

class Domains(unittest.TestCase):
 def text(self,name):
  text=(F/(name+'.txt')).read_text();self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),HASHES[name]);return text
 def functions(self,text):return {n.name:ast.dump(n,include_attributes=False)for n in ast.walk(ast.parse(text))if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
 def test_inventory_point_reader_and_format_match_reviewed_source(self):
  # The authenticated all_rows fallback was added after this fixture. Inline
  # only the exact lazy-open extraction to compare the original point reader.
  old=self.functions(self.text('warm_product_inventory.py'))
  source=Path(inventory.__file__).read_text()
  for node in reversed(ast.parse(source).body):
   if isinstance(node,ast.ClassDef) and node.name in ('Reader','LazyReader'):
    method,=[m for m in node.body if isinstance(m,ast.FunctionDef) and m.name=='all_rows']
    lines=source.splitlines(keepends=True);del lines[method.lineno-1:method.end_lineno];source=''.join(lines)
  source=source.replace("""return self._open().get(path)
    def _open(self):
        if self.reader is None:
            self.full_checks+=1;self.reader=Reader(self.descriptor,self.context,self.check)
        return self.reader""","""if self.reader is None:
            self.full_checks+=1;self.reader=Reader(self.descriptor,self.context,self.check)
        return self.reader.get(path)""")
  current=self.functions(source)
  for name in ('root','plain','selection','Reader','LazyReader','rows'):self.assertEqual(old[name],current[name])
  self.assertEqual(quick.REVIEWED_INVENTORY_SCHEDULE_ALIASES[hashlib.sha256(Path(inventory.__file__).read_bytes()).hexdigest()],
   quick.REVIEWED_INVENTORY_SCHEDULE_ALIASES[HASHES['warm_product_inventory.py']])
 def test_historical_batch_extraction_kept_native_functions_and_context_construction(self):
  original=self.text('prepare_game_psos.py');text=original_source('f43bf313','prepare_game_psos.py')
  self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),recipes.SEPARATED_BATCH_PREPARE_SHA)
  self.assertEqual(HASHES['prepare_game_psos.py'],recipes.PREVIOUS_BATCH_PREPARE_SHA)
  old=self.functions(original);current=self.functions(text)
  for name in old:
   if name not in ('prepare',):self.assertEqual(old[name],current[name],name)
  def context(s):
   return [ast.dump(n.value,include_attributes=False)for n in ast.walk(ast.parse(s))if isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id=='context'for t in n.targets)]
  self.assertEqual(context(original),context(text))
 def setUp(self):
  self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.recipient,self.full=historical('f43bf313')
  self.code=recipe_schedule_identity(self.full)
  self.context={**self.f.context,'runner_sha256':recipes.SEPARATED_BATCH_PREPARE_SHA}
 def seed(self):
  text=self.text('recipe_preparation_schedule.py');self.assertEqual(HASHES['recipe_preparation_schedule.py'],recipes.PREVIOUS_BATCH_RECIPE_SHA)
  module=types.ModuleType('reviewed_pre_batch_reader');module.__file__=str(F/'recipe_preparation_schedule.py.txt')
  exec(compile(text,str(F/'recipe_preparation_schedule.py.txt'),'exec'),module.__dict__)
  code=copy.deepcopy(self.code);code['files'].update({'recipe_preparation_schedule.py':recipes.PREVIOUS_BATCH_RECIPE_SHA,'prepare_game_psos.py':recipes.PREVIOUS_BATCH_PREPARE_SHA})
  r=module.Recipes(context={**self.context,'runner_sha256':recipes.PREVIOUS_BATCH_PREPARE_SHA},environment=self.f.env,gpu=self.f.gpu,
   artifact=self.f.artifact,progress=self.f.progress,code_identity=code,check=lambda:None)
  self.addCleanup(r.close);r.observe(self.f.u,self.f.row,[self.f.key]);self.assertTrue(r.commit(self.f.u));return r
 def fresh(self,**kw):
  r=self.recipient.Recipes(context=kw.pop('context',self.context),environment=self.f.env,gpu=self.f.gpu,
   artifact=self.f.artifact,progress=self.f.progress,code_identity=kw.pop('code_identity',self.code),check=lambda:None,**kw)
  self.addCleanup(r.close);return r
 def test_exact_additive_observer_reuses_old_prepare_and_recipe_proof_without_hashes(self):
  old=self.seed();before=list(old.store.db.execute('SELECT id,payload FROM products'))
  r=self.fresh()
  with patch.object(self.recipient,'file_sha',side_effect=AssertionError('unchanged native bytes reread')):self.assertIsNotNone(r.reuse(self.f.u))
  self.assertEqual(r.stats['compatible_reused'],1);self.assertEqual(list(old.store.db.execute('SELECT id,payload FROM products WHERE id<=?',(before[-1][0],))),before)
 def test_future_prepare_change_or_unmatched_runner_cannot_use_reviewed_override(self):
  self.seed();code=copy.deepcopy(self.code);code['files']['prepare_game_psos.py']='0'*64
  self.assertIsNone(self.fresh(code_identity=code).reuse(self.f.u))
  self.assertIsNone(self.fresh(context={**self.context,'runner_sha256':'0'*64}).reuse(self.f.u))
 def test_native_options_and_artifact_still_invalidate(self):
  self.seed();self.assertIsNone(self.fresh(context={**self.context,'compile_options':'0'*64}).reuse(self.f.u))
  self.f.archive.write_bytes(b'corrupt archive');self.assertIsNone(self.fresh().reuse(self.f.u))
 def test_current_reader_refuses_pre_normal_domain_runner_migration_and_retains_old_proof(self):
  old=self.seed();before=list(old.store.db.execute('SELECT id,payload FROM products'))
  import prepare_game_psos
  code=recipe_schedule_identity(current_pso_schedule_identity(Path(recipes.__file__).parent))
  current={**self.f.context,'runner_sha256':hashlib.sha256(Path(prepare_game_psos.__file__).read_bytes()).hexdigest()}
  reader=self.f.make(context=current,code_identity=code);self.addCleanup(reader.close)
  self.assertIsNone(reader.reuse(self.f.u));self.assertEqual(list(old.store.db.execute('SELECT id,payload FROM products')),before)

class CurrentProtocols(unittest.TestCase):
 """Today's real context projection followed by the current recipe reader.

 Native payloads are authored fixtures; these are scheduling boundaries,
 never evidence of an actual native compilation or runtime import.
 """
 def setUp(self):
  self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.code=recipe_schedule_identity(current_pso_schedule_identity(Path(recipes.__file__).parent))
  self.layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['one'])
  self.domains=dict(schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='1'*64,module='2'*64,
   serialization_abi=layout_abi_identity(self.layout),library_sha256='3'*64,worker_sha256='4'*64,
   module_consumer_sha256='5'*64,source_witness_sha256='6'*64)
  self.raw=dict(self.f.context,library_sha256='3'*64,worker_sha256='4'*64,layout_sha256='7'*64,
   runner_sha256='8'*64,cohort=self.f.cohort,artifact_cache_dir=str(self.f.artifact))
 def fresh(self,context,code=None):
  reader=self.f.make(context=context,code_identity=self.code if code is None else code);self.addCleanup(reader.close);return reader
 def seed(self,context):
  reader=self.fresh(context);reader.observe(self.f.u,self.f.row,[self.f.key]);self.assertTrue(reader.commit(self.f.u));return reader
 def rows(self,reader):return list(reader.store.db.execute('SELECT id,payload FROM products ORDER BY id'))
 def test_current_normal_domain_reuses_same_native_proof_across_actual_signature_and_runner(self):
  old=self.seed(pipeline_context(self.raw,self.domains,self.layout));before=self.rows(old)
  raw=dict(self.raw,library_sha256='a'*64,worker_sha256='b'*64,runner_sha256='c'*64,layout_sha256='d'*64)
  declared=dict(self.domains,library_sha256='a'*64,worker_sha256='b'*64,source_witness_sha256='e'*64)
  reader=self.fresh(pipeline_context(raw,declared,self.layout))
  with patch.object(recipes,'file_sha',side_effect=AssertionError('stable current normal proof rehashed')):
   hit=reader.reuse(self.f.u)
  self.assertIsNotNone(hit);self.assertFalse(hit['native_worker_invoked']);self.assertFalse(hit['runtime_artifact_authority'])
  self.assertEqual(reader.stats['compatible_reused'],0);self.assertEqual(self.rows(old),before)
 def test_current_native_pipeline_abi_options_and_unknown_reader_still_invalidate(self):
  old=self.seed(pipeline_context(self.raw,self.domains,self.layout));before=self.rows(old)
  abi_layout=dict(self.layout,**{'InfoPersistent.size':64})
  contexts=[pipeline_context(self.raw,dict(self.domains,pipeline='a'*64),self.layout),
   pipeline_context(self.raw,dict(self.domains,serialization_abi=layout_abi_identity(abi_layout)),abi_layout),
   pipeline_context(dict(self.raw,compile_options='a'*64),self.domains,self.layout),
   pipeline_context(dict(self.raw,new_required_control=True),self.domains,self.layout)]
  for context in contexts:
   with self.subTest(context=context):self.assertIsNone(self.fresh(context).reuse(self.f.u))
  for name in('game_pso_admission.py','compilation_domains.py','prepare_game_psos.py'):
   code=copy.deepcopy(self.code);code['files'][name]='0'*64
   with self.subTest(reader=name):self.assertIsNone(self.fresh(pipeline_context(self.raw,self.domains,self.layout),code).reuse(self.f.u))
  self.assertEqual(self.rows(old),before)
 def test_current_no_declaration_keeps_actual_code_and_runner_identity(self):
  old=self.seed(pipeline_context(self.raw,None,self.layout));before=self.rows(old)
  self.assertIsNotNone(self.fresh(self.raw).reuse(self.f.u))
  for name in('library_sha256','worker_sha256','runner_sha256','layout_sha256'):
   with self.subTest(actual=name):self.assertIsNone(self.fresh(dict(self.raw,**{name:'a'*64})).reuse(self.f.u))
  self.assertIsNone(self.fresh(pipeline_context(self.raw,self.domains,self.layout)).reuse(self.f.u))
  self.assertEqual(self.rows(old),before)
 def test_current_normal_domain_never_hides_damaged_native_artifact(self):
  context=pipeline_context(self.raw,self.domains,self.layout);old=self.seed(context);before=self.rows(old)
  self.f.archive.write_bytes(b'corrupt original authored native archive')
  self.assertIsNone(self.fresh(context).reuse(self.f.u));self.assertEqual(self.rows(old),before)

if __name__=='__main__':unittest.main()
