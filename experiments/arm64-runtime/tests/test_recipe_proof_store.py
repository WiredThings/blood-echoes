"""Authored metadata only; capacity and lifecycle cannot grant native authority."""
from pathlib import Path
import concurrent.futures,copy,json,os,sqlite3,sys,tempfile,threading,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import recipe_proof_store as storage
import resource_parse_products as legacy_storage

class RecipeProofStore(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()/'recipes';self.parser='a'*64
        self.value=dict(schema=1,files=[],native_verification='actual-worker-and-stable-environment',runtime_artifact_authority=False)
    def open(self,parser=None):
        result=storage.RecipeProducts(self.root,parser or self.parser)
        self.addCleanup(result.close);return result
    def test_full_old_database_stays_unchanged_and_does_not_block_new_proofs(self):
        with patch.object(storage,'MAX_DATABASE',256*1024),patch.object(legacy_storage,'MAX_DATABASE',256*1024):
            old=storage.Products(self.root,self.parser)
            self.assertTrue(old.put({'old':1},self.value))
            for n in range(100):
                if not old.put({'fill':n},{'padding':'x'*8192}):break
            else:self.fail('authored old store never filled')
            old.close();original=(self.root/'metadata-v1.sqlite').read_bytes()
            new=self.open();self.assertEqual(new.get({'old':1}),self.value)
            for n in range(30):
                value=dict(self.value,padding='y'*8192)
                self.assertTrue(new.put({'current':n},value))
            self.assertGreater(new.path.stat().st_size,storage.MAX_DATABASE)
            new.close();fresh=self.open()
            self.assertEqual(fresh.get({'current':29}),value)
            self.assertEqual((self.root/'metadata-v1.sqlite').read_bytes(),original)
            self.assertEqual(fresh.stats['write_refusals'],0)
    def test_pending_is_session_only_and_rejected_as_completed(self):
        store=self.open();pending={'unit':'same','uncommitted_session':'b'*32}
        value=dict(self.value,native_verification='pending-real-environment-check')
        self.assertTrue(store.put(pending,value));self.assertEqual(store.get(pending),value)
        self.assertFalse(store.put({'unit':'same'},value))
        self.assertIsNone(self.open().get(pending))
        temporary=Path(store.temporary.name);self.assertTrue(temporary.exists())
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM products').fetchone()[0],0)
        store.close();store.close();self.assertFalse(temporary.exists())
        self.assertTrue(store.stats['session_closed'])
        self.assertTrue(self.open().put({'unit':'same'},self.value))
    def test_identical_proof_is_not_appended_and_different_inputs_stay_distinct(self):
        store=self.open();self.assertTrue(store.put({'code':'one'},self.value))
        size=store.path.stat().st_size
        self.assertTrue(store.put({'code':'one'},self.value))
        self.assertEqual(store.path.stat().st_size,size)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM products').fetchone()[0],1)
        self.assertIsNone(store.get({'code':'different'}))
        self.assertIsNone(self.open('b'*64).get({'code':'one'}))
    def test_corrupt_row_remains_and_actual_new_proof_can_supersede_it(self):
        store=self.open();inputs={'code':'one'};self.assertTrue(store.put(inputs,self.value))
        store.db.execute('UPDATE products SET payload=?',(b'corrupt authored row',));store.db.commit()
        self.assertIsNone(store.get(inputs));self.assertTrue(store.put(inputs,self.value))
        self.assertEqual(self.open().get(inputs),self.value)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM products').fetchone()[0],2)
    def test_corrupt_new_index_is_retained_and_can_be_rebuilt(self):
        store=self.open();path=store.path;store.close();path.write_bytes(b'broken authored sqlite')
        recovered=self.open();self.assertEqual(recovered.stats['index_recoveries'],1)
        self.assertEqual(list(path.parent.glob('retained-corrupt-*/metadata-v1.sqlite'))[0].read_bytes(),b'broken authored sqlite')
        self.assertTrue(recovered.put({'after':'recovery'},self.value))
        self.assertEqual(self.open().get({'after':'recovery'}),self.value)
    def test_index_recovery_never_renames_a_database_held_by_another_session(self):
        store=self.open();path=store.path;path.write_bytes(b'broken while reader is held')
        with self.assertRaises((OSError,ValueError,sqlite3.DatabaseError)):self.open()
        self.assertEqual(path.read_bytes(),b'broken while reader is held')
        self.assertEqual(list(path.parent.glob('retained-corrupt-*')),[])
        store.close();recovered=self.open();self.assertEqual(recovered.stats['index_recoveries'],1)
    def test_busy_or_full_database_is_not_retained_as_corruption(self):
        first=self.open();path=first.path;first.close();before=path.read_bytes()
        for code in(sqlite3.SQLITE_BUSY,sqlite3.SQLITE_FULL,sqlite3.SQLITE_IOERR):
            error=sqlite3.OperationalError('authored transient database failure');error.sqlite_errorcode=code
            with patch.object(storage,'_RecipeRows',side_effect=error):
                with self.assertRaises(sqlite3.OperationalError):self.open()
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(list(path.parent.glob('retained-corrupt-*')),[])
    def test_two_writers_share_index_without_losing_independent_keys(self):
        first=self.open();first.close();barrier=threading.Barrier(2)
        def write(n):
            store=storage.RecipeProducts(self.root,self.parser)
            try:
                barrier.wait(timeout=5)
                return store.put({'writer':n},self.value)
            finally:store.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2)as pool:
            futures=[pool.submit(write,n)for n in range(2)]
            self.assertTrue(all(f.result(timeout=10)for f in futures))
        current=self.open()
        for n in range(2):self.assertEqual(current.get({'writer':n}),self.value)
    def test_bounded_rows_and_linked_indexes_still_reject(self):
        store=self.open()
        with patch.object(storage,'MAX_ROW',256):
            self.assertFalse(store.put({'big':1},dict(self.value,padding='x'*256)))
        self.assertEqual(store.stats['write_refusals'],1)
        path=store.path;store.close();alias=path.with_suffix('.alias');os.link(path,alias)
        with self.assertRaises(ValueError):self.open()
        self.assertEqual(list(path.parent.glob('retained-corrupt-*')),[])
    def test_legacy_candidates_and_malformed_legacy_database_do_not_block_progress(self):
        old=storage.Products(self.root,self.parser);old.put({'old':1},self.value)
        key=old.key({'old':1});old.close();current=self.open()
        self.assertTrue(list(current.candidates(key)));current.close()
        original=self.root/'metadata-v1.sqlite';original.write_bytes(b'bad retained legacy')
        recovered=self.open();self.assertIsNone(recovered.get({'old':1}))
        self.assertTrue(recovered.put({'new':1},self.value))
        self.assertEqual(original.read_bytes(),b'bad retained legacy')


class PreviousRealReader(unittest.TestCase):
    def test_historical_reader_proof_survives_full_legacy_store_and_new_changes_do_not(self):
        import test_recipe_preparation_schedule as fixture
        import recipe_preparation_schedule as current
        from compilation_domains import current_pso_schedule_identity,recipe_schedule_identity
        from quick_restart_preparation import recipe_reader_identity
        from frozen_recipe_protocols import historical
        f=fixture.RecipeProof();f.setUp();self.addCleanup(f.doCleanups)
        module,full=historical('f43bf313')
        code=recipe_reader_identity(recipe_schedule_identity(full))
        current_code=recipe_reader_identity(recipe_schedule_identity(current_pso_schedule_identity(Path(current.__file__).parent)))
        self.assertNotEqual(code,current_code)
        with patch.object(storage,'MAX_DATABASE',256*1024),patch.object(legacy_storage,'MAX_DATABASE',256*1024):
            old=module.Recipes(context=f.context,environment=f.env,gpu=f.gpu,artifact=f.artifact,
                progress=f.progress,code_identity=code,check=lambda:None)
            self.addCleanup(old.close)
            old.observe(f.u,f.row,[f.key]);self.assertTrue(old.commit(f.u))
            for n in range(100):
                if not old.store.put({'fill':n},{'padding':'x'*8192}):break
            else:self.fail('authored legacy database never saturated')
            before=old.store.path.read_bytes()
            new=f.make(code_identity=code);self.addCleanup(new.close)
            with patch.object(current,'file_sha',side_effect=AssertionError('unchanged old read set rehashed')):
                self.assertIsNotNone(new.reuse(f.u))
            self.assertGreater(new.store.stats['legacy_hits'],0)
            new.observe(f.u,f.row,[f.key]);self.assertTrue(new.commit(f.u))
            self.assertEqual(new.store.stats['write_refusals'],0)
            self.assertEqual(new.store.stats['completed_writes'],1)
            self.assertEqual(old.store.path.read_bytes(),before)
            unknown=copy.deepcopy(code);unknown['files']['resource_parse_products.py']='0'*64
            other=f.make(code_identity=unknown);self.addCleanup(other.close)
            self.assertIsNone(other.reuse(f.u))
            import quick_restart_preparation as quick
            with patch.object(quick,'RECIPE_STORE_TRANSPORT_SHA','0'*64):
                unknown_store=f.make(code_identity=code);self.addCleanup(unknown_store.close)
                self.assertIsNone(unknown_store.reuse(f.u))
            f.archive.write_bytes(b'corrupt actual authored archive')
            self.assertIsNone(new.reuse(f.u))
            current_reader=f.make(code_identity=current_code);self.addCleanup(current_reader.close)
            self.assertIsNone(current_reader.reuse(f.u))

if __name__=='__main__':unittest.main()
