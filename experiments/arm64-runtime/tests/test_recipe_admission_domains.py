"""Real predecessor proof reader and exact predicates; authored GPU bytes only."""
from pathlib import Path
import ast, copy, hashlib, sys, types, unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import recipe_preparation_schedule as recipes
import game_pso_admission as admission
from compilation_domains import current_pso_schedule_identity, recipe_schedule_identity
import test_recipe_preparation_schedule as fixture
from frozen_recipe_protocols import historical

F = Path(__file__).parent / 'fixtures/recipe-admission-v1'

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def old_reader():
    path = F / 'recipe_preparation_schedule.py.txt'
    assert sha(path) == recipes.PREVIOUS_RECIPE_READERS[0]
    module = types.ModuleType('reviewed_recipe_admission_v1')
    module.__file__ = str(path)
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    return module.Recipes


class Boundary(unittest.TestCase):
    def test_predicates_are_identical_to_both_reviewed_real_queue_sources(self):
        current = Path(admission.__file__)
        self.assertEqual(sha(current), recipes.SEPARATED_ADMISSION_SHA)
        def functions(path):
            return {node.name: ast.dump(node, include_attributes=False) for node in ast.parse(path.read_text()).body
                    if isinstance(node, ast.FunctionDef)}
        extracted = functions(current)
        for name, expected in zip(('game_pso_queue-f2.py.txt', 'game_pso_queue-061.py.txt'), recipes.PREVIOUS_RECIPE_QUEUES):
            path = F / name
            self.assertEqual(sha(path), expected)
            previous = functions(path)
            for name in ('local_inputs_ready', 'local_preparation_ready', 'strict_lookup_ready'):
                self.assertEqual(extracted[name], previous[name])
                def source(path, name):
                    text = path.read_text()
                    node = next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name==name)
                    return ast.get_source_segment(text,node)
                self.assertEqual(source(current,name), source(path,name))

    def setUp(self):
        self.f = fixture.RecipeProof()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        # Replay the actual af0a extraction boundary. Current normal native
        # domains changed compilation_domains in 897 and deliberately no
        # longer authorize this exact old queue migration.
        self.recipient, self.full = historical('af0a83df')
        self.code = recipe_schedule_identity(self.full)
        self.previous = next(code for code in self.recipient.reviewed_recipe_predecessors(self.code)
            if code['files'].get('game_pso_queue.py') == recipes.PREVIOUS_RECIPE_QUEUES[1]
            and code['files']['recipe_preparation_schedule.py'] == recipes.PREVIOUS_RECIPE_READERS[0])

    def seed(self, *, queue=None, committed=True):
        code = copy.deepcopy(self.previous)
        if queue is not None:
            code['files']['game_pso_queue.py'] = queue
        reader = old_reader()(context=self.f.context, environment=self.f.env, gpu=self.f.gpu,
            artifact=self.f.artifact, progress=self.f.progress, code_identity=code, check=lambda:None)
        self.addCleanup(reader.close)
        reader.observe(self.f.u, self.f.row, [self.f.key])
        if committed:
            self.assertTrue(reader.commit(self.f.u))
        return reader

    def fresh(self, **changes):
        reader = self.recipient.Recipes(context=changes.pop('context',self.f.context),environment=self.f.env,
            gpu=self.f.gpu,artifact=self.f.artifact,progress=self.f.progress,
            code_identity=changes.pop('code_identity', self.code),check=lambda:None,**changes)
        self.addCleanup(reader.close)
        return reader

    def test_reviewed_old_queue_proof_adopts_without_native_or_byte_reread(self):
        old = self.seed()
        before = list(old.store.db.execute('SELECT id,payload FROM products'))
        current = self.fresh()
        with patch.object(self.recipient, 'file_sha', side_effect=AssertionError('unchanged artifact rehashed')):
            hit = current.reuse(self.f.u)
        self.assertIsNotNone(hit)
        self.assertFalse(hit['native_worker_invoked'])
        self.assertFalse(hit['runtime_artifact_authority'])
        self.assertEqual(current.stats['compatible_reused'], 1)
        self.assertEqual(list(old.store.db.execute('SELECT id,payload FROM products WHERE id<=?', (before[-1][0],))), before)
        next_reader = self.fresh()
        with patch.object(next_reader, 'compatible_proof', side_effect=AssertionError('adoption repeated')):
            self.assertIsNotNone(next_reader.reuse(self.f.u))

    def test_future_queue_only_change_reuses_recipe_but_changes_full_schedule(self):
        self.seed()
        current = self.fresh()
        self.assertIsNotNone(current.reuse(self.f.u))
        changed = copy.deepcopy(self.full)
        changed['files']['game_pso_queue.py'] = '0'*64
        self.assertNotEqual(changed, self.full)
        self.assertEqual(recipe_schedule_identity(changed), self.code)
        self.assertIsNotNone(self.fresh(code_identity=recipe_schedule_identity(changed)).reuse(self.f.u))

    def test_changed_actual_admission_or_compilation_domain_cannot_adopt(self):
        self.seed()
        for name in ('game_pso_admission.py', 'compilation_domains.py'):
            code = copy.deepcopy(self.code)
            code['files'][name] = '0'*64
            self.assertIsNone(self.fresh(code_identity=code).reuse(self.f.u))

    def test_unreviewed_old_queue_is_not_scanned_or_adopted(self):
        self.seed(queue='0'*64)
        self.assertIsNone(self.fresh().reuse(self.f.u))

    def test_pending_old_result_is_not_a_committed_proof(self):
        self.seed(committed=False)
        self.assertIsNone(self.fresh().reuse(self.f.u))

    def test_native_abi_options_and_actual_artifact_still_invalidate(self):
        self.seed()
        self.assertIsNone(self.fresh(context={**self.f.context, 'compile_options':'0'*64}).reuse(self.f.u))
        self.f.archive.write_bytes(b'corrupt actual native archive')
        self.assertIsNone(self.fresh().reuse(self.f.u))

    def test_corrupt_old_record_cannot_supply_migration_authority(self):
        old = self.seed()
        key = old.store.key(old.inputs(self.f.u))
        old.store.db.execute('UPDATE products SET payload=? WHERE key=?', (b'corrupt record', key))
        old.store.db.commit()
        self.assertIsNone(self.fresh().reuse(self.f.u))

    def test_current_reader_refuses_pre_normal_domain_queue_proof_and_preserves_it(self):
        old=self.seed();before=list(old.store.db.execute('SELECT id,payload FROM products'))
        code=recipe_schedule_identity(current_pso_schedule_identity(Path(recipes.__file__).parent))
        reader=self.f.make(code_identity=code);self.addCleanup(reader.close)
        self.assertIsNone(reader.reuse(self.f.u))
        self.assertEqual(list(old.store.db.execute('SELECT id,payload FROM products')),before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
