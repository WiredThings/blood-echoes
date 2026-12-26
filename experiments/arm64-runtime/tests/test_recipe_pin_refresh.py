"""Exact old-reader output + current byte proofs; no actual Metal compilation."""
from pathlib import Path
import copy,hashlib,json,os,sys,types,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import recipe_preparation_schedule as schedules
from compilation_domains import current_pso_schedule_identity,recipe_schedule_identity,pso_schedule_identity,PSO_RECIPE_PROTOCOLS,PSO_SCHEDULE_PROTOCOLS
import test_recipe_preparation_schedule as fixture

OLD_READERS=dict(recipe_preparation_schedule='77566c4e94b9f1cd7e3f43c5a0fcb296e20eeb5d67950c917801814e322199cc',
    resource_parse_products='ced894add21d6d9d8ad6ee2d52b49705322f40325f663a2b837760aae0570212')

def reviewed_old_reader():
    root=Path(__file__).parent/'fixtures/recipe-schedule-readers-v1';modules={}
    for name in ('resource_parse_products','recipe_preparation_schedule'):
        path=root/(name+'.py.txt');raw=path.read_bytes()
        expected=OLD_READERS[name]
        if hashlib.sha256(raw).hexdigest()!=expected:raise AssertionError('reviewed predecessor bytes changed')
        module=types.ModuleType('reviewed_old_'+name);module.__file__=str(path)
        with patch.dict(sys.modules,{'resource_parse_products':modules['resource_parse_products']}if modules else {}):
            exec(compile(raw,str(path),'exec'),module.__dict__)
        modules[name]=module
    return modules['recipe_preparation_schedule'].Recipes


class Refresh(unittest.TestCase):
    def setUp(self):
        self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups);self.f.seed()
    def fresh(self,**kw):
        reader=self.f.make(**kw);self.addCleanup(reader.close);return reader
    def key_rows(self):
        store=self.f.r.store;return list(store.db.execute('SELECT id,payload FROM products WHERE key=? ORDER BY id',(store.key(self.f.r.inputs(self.f.u)),)))
    def test_replaced_same_bytes_hash_once_and_persist_current_pin(self):
        original=self.key_rows();path=self.f.archive;replacement=path.with_suffix('.fresh');replacement.write_bytes(path.read_bytes());os.replace(replacement,path)
        current=self.fresh();reads=[];original_hash=schedules.file_sha
        def observed(path,*args):reads.append(Path(path));return original_hash(path,*args)
        with patch.object(schedules,'file_sha',side_effect=observed):self.assertIsNotNone(current.reuse(self.f.u))
        self.assertEqual(reads,[path]);self.assertEqual(current.stats['refreshed'],1)
        self.assertEqual(self.key_rows()[0],original[0]);self.assertEqual(len(self.key_rows()),len(original)+1)
        next_reader=self.fresh();before=self.key_rows()
        with patch.object(schedules,'file_sha',side_effect=AssertionError('stable next launch rehashed bytes')):self.assertIsNotNone(next_reader.reuse(self.f.u))
        self.assertEqual(next_reader.stats['refreshed'],0);self.assertEqual(self.key_rows(),before)
    def test_changed_bytes_are_not_renewed_or_published(self):
        old=self.key_rows();path=self.f.archive;state=path.stat();raw=path.read_bytes();path.write_bytes(b'x'*len(raw));os.utime(path,ns=(state.st_atime_ns,state.st_mtime_ns))
        reader=self.fresh();self.assertIsNone(reader.reuse(self.f.u));self.assertEqual(self.key_rows(),old);self.assertEqual(reader.stats['refreshed'],0)
    def test_same_bytes_change_after_full_hash_does_not_publish_new_pin(self):
        path=self.f.archive;path.write_bytes(path.read_bytes());reader=self.fresh();old=self.key_rows();original=reader.proof_file
        def changed(path,*args,**kw):
            result=original(path,*args,**kw)
            if Path(path)==self.f.archive:Path(path).write_bytes(Path(path).read_bytes())
            return result
        with patch.object(reader,'proof_file',side_effect=changed):self.assertIsNone(reader.reuse(self.f.u))
        self.assertEqual(self.key_rows(),old)
    def test_second_change_before_sqlite_publication_is_not_renewed(self):
        path=self.f.archive;path.write_bytes(path.read_bytes());reader=self.fresh();old=self.key_rows();original=reader.current_files
        def changed(*args,**kw):
            result=original(*args,**kw);path.write_bytes(path.read_bytes());return result
        with patch.object(reader,'current_files',side_effect=changed):self.assertIsNone(reader.reuse(self.f.u))
        self.assertEqual(self.key_rows(),old);self.assertEqual(reader.stats['refreshed'],0)
    def test_stable_warm_hit_does_not_insert_or_rewrite_metadata(self):
        reader=self.fresh();old=self.key_rows()
        with patch.object(reader.store,'put',side_effect=AssertionError('unchanged proof rewritten')):self.assertIsNotNone(reader.reuse(self.f.u))
        self.assertEqual(self.key_rows(),old)
    def test_environment_commit_keeps_post_read_pins_for_first_warm_start(self):
        self.f.r.observe(self.f.u,self.f.row,[self.f.key]);path=self.f.archive;path.write_bytes(path.read_bytes())
        self.assertTrue(self.f.r.commit(self.f.u));self.assertEqual(self.f.r.stats['refreshed'],1)
        reader=self.fresh()
        with patch.object(schedules,'file_sha',side_effect=AssertionError('newly committed pins reread')):self.assertIsNotNone(reader.reuse(self.f.u))


class Compatible(unittest.TestCase):
    def setUp(self):
        self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups)
        from hashlib import sha256
        root = Path(schedules.__file__).parent
        tools = {name: sha256((root / name).read_bytes()).hexdigest() for name in PSO_SCHEDULE_PROTOCOLS}
        # Exercise the actual legacy contract and its reviewed reader migration.
        # The split format has its own proof namespace.
        self.code = recipe_schedule_identity(pso_schedule_identity(tools))
        self.old_code=copy.deepcopy(self.code)
        # This fixture is the actual 77566c reader, not whichever historical
        # revision happens to be first in today's production compatibility list.
        self.assertIn(dict(recipe_preparation_schedule=OLD_READERS['recipe_preparation_schedule']),schedules.COMPATIBLE_READERS)
        self.old_code['files']['recipe_preparation_schedule.py']=OLD_READERS['recipe_preparation_schedule']
        old=reviewed_old_reader();self.old=old(context=self.f.context,environment=self.f.env,gpu=self.f.gpu,artifact=self.f.artifact,progress=self.f.progress,code_identity=self.old_code,check=lambda:None);self.addCleanup(self.old.close)
    def seed(self):
        self.old.observe(self.f.u,self.f.row,[self.f.key]);self.assertTrue(self.old.commit(self.f.u))
    def fresh(self,**kw):
        reader=self.f.make(code_identity=kw.pop('code_identity',self.code),**kw);self.addCleanup(reader.close);return reader
    def test_real_old_reader_record_reuses_under_current_code_and_next_start(self):
        self.seed();old_rows=list(self.old.store.db.execute('SELECT id,payload FROM products'));reader=self.fresh()
        with patch.object(schedules,'file_sha',side_effect=AssertionError('unchanged reviewed old proof rehashed')):hit=reader.reuse(self.f.u)
        self.assertIsNotNone(hit);self.assertFalse(hit['native_worker_invoked']);self.assertFalse(hit['runtime_artifact_authority']);self.assertEqual(reader.stats['compatible_reused'],1)
        self.assertEqual(list(self.old.store.db.execute('SELECT id,payload FROM products WHERE id<=?',(old_rows[-1][0],))),old_rows)
        next_reader=self.fresh()
        with patch.object(next_reader,'compatible_proof',side_effect=AssertionError('registered adoption repeated')),patch.object(schedules,'file_sha',side_effect=AssertionError('adopted proof reread')):self.assertIsNotNone(next_reader.reuse(self.f.u))
    def test_legacy_proof_does_not_fill_the_split_protocol_namespace(self):
        self.seed()
        split = recipe_schedule_identity(current_pso_schedule_identity(Path(schedules.__file__).parent))
        self.assertIsNone(self.fresh(code_identity=split).reuse(self.f.u))

    def test_other_protocols_keep_exact_boundaries(self):
        self.seed()
        for name in PSO_RECIPE_PROTOCOLS-{'recipe_preparation_schedule.py'}:
            changed=copy.deepcopy(self.code);changed['files'][name]='0'*64
            with self.subTest(protocol=name):self.assertIsNone(self.fresh(code_identity=changed).reuse(self.f.u))
    def test_pending_old_environment_record_is_not_promoted(self):
        self.old.observe(self.f.u,self.f.row,[self.f.key]);self.assertIsNone(self.fresh().reuse(self.f.u))
    def test_old_record_still_requires_native_bytes_and_current_abi_environment(self):
        self.seed();changed={**self.f.context,'compile_options':'0'*64};self.assertIsNone(self.fresh(context=changed).reuse(self.f.u))
        self.f.archive.write_bytes(b'corrupt actual dependency');self.assertIsNone(self.fresh().reuse(self.f.u))
    def test_old_corrupt_sqlite_record_is_not_an_authority(self):
        self.seed();key=self.old.store.key(self.old.inputs(self.f.u));self.old.store.db.execute('UPDATE products SET payload=? WHERE key=?',(b'corrupt old receipt',key));self.old.store.db.commit()
        self.assertIsNone(self.fresh().reuse(self.f.u));self.assertEqual(self.old.store.db.execute('SELECT payload FROM products WHERE key=?',(key,)).fetchone()[0],b'corrupt old receipt')
    def test_unknown_historical_reader_is_not_considered(self):
        self.seed();reader=self.fresh()
        with patch.object(schedules,'COMPATIBLE_READERS',(dict(recipe_preparation_schedule='0'*64),)):self.assertIsNone(reader.reuse(self.f.u))

if __name__=='__main__':unittest.main()
