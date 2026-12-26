"""Small actual APFS controls for persistent catalogue projection admission."""
import json
import multiprocessing
from pathlib import Path
import os
import unittest
from unittest.mock import patch

import launcher_source_view as view
import startup_change_journal as journal
import test_scoped_catalogue_source as fixture


class PersistentProjection(unittest.TestCase):
    def setUp(self):
        source=fixture.ScopedCatalogueSource();source.setUp();self.addCleanup(source.doCleanups)
        self.source=source;self.project=source.root/'project'
        self.gpu=self.project/'state/gpu';self.gpu.mkdir(parents=True)
        self.namespace=self.gpu/'automatic-game-inputs'/view.CATALOGUE_SOURCE_NAMESPACE
        self.addCleanup(view._unseal_staging,self.gpu)
        self.enterContext(patch.object(journal,'query',return_value=None))
        self.enterContext(patch.object(journal,'unchanged',return_value=False))

    def prepare(self,actual=None):
        source=self.source
        return view.prepare_catalogue_projection(project=self.project,gpu_root=self.gpu,
            stage=source.stage,arguments=['boot','--app0',str(actual or source.actual())],environment=source.env)

    def load(self,result):
        return view.load_catalogue_projection(gpu_root=self.gpu,game_root=result['game_root'],
            expected_identity=result['source_identity'],expected_ready_sha256=result['ready_sha256'])

    def test_publication_uses_only_scoped_apfs_bytes_and_process_proof(self):
        self.source.write(self.source.base/'dvdroot_ps4/map/ignored.bin',b'unrelated')
        original_hasher=view.file_sha
        def no_projection_hash(path, *args):
            self.assertFalse(Path(path).is_relative_to(self.namespace),'verified projection reread')
            return original_hasher(path,*args)
        with patch.object(view,'file_sha',side_effect=no_projection_hash), \
             patch.object(view,'RegisteredSources',side_effect=AssertionError('whole source admission')):
            first=self.prepare()
            self.assertEqual(first['report']['status'],'snapshotted')
            self.assertEqual(first['report']['source_hashes']['hashed_files'],5)
            self.assertEqual(first['report']['snapshot_hashes']['hashed_files'],0)
            self.assertEqual(first['_projection_proof'].inputs,first['inputs'])
            first['_projection_proof'].verify()
            loaded=self.load(first)
            self.assertEqual(loaded['_projection_proof'].inputs,first['inputs'])
            self.assertIsNone(loaded['_snapshot_history'])
        ready=json.loads((first['game_root'].parent/'READY.json').read_text())
        self.assertEqual(set(ready),{'schema','kind','identity','role_policy_sha256','inputs'})
        self.assertEqual(ready['kind'],view.CATALOGUE_SOURCE_KIND)
        self.assertEqual(ready['identity'],first['source_identity'])
        self.assertEqual(first['game_root'].parent.name,first['source_identity'])
        self.assertFalse((self.gpu/'automatic-game-inputs/source-views').exists())

    def test_same_logical_roles_cross_selection_reuse_exact_view(self):
        first=self.prepare()
        layer=self.source.mods/'A'
        self.source.write(layer/fixture.SHADER,(self.source.base/fixture.SHADER).read_bytes())
        actual=self.source.actual([('A',layer)])
        with patch.object(view,'verified_clone',side_effect=AssertionError('equivalent projection cloned')):
            second=self.prepare(actual)
        self.assertEqual(second['source_identity'],first['source_identity'])
        self.assertEqual(second['game_root'],first['game_root'])
        self.assertEqual(second['ready_sha256'],first['ready_sha256'])
        self.assertEqual(second['report']['status'],'reused')

    def test_added_eligible_role_creates_distinct_view_and_preserves_old(self):
        old=self.prepare()
        added='dvdroot_ps4/shader/new.shaderbnd.dcx'
        self.source.write(self.source.base/added,b'new shader')
        new=self.prepare()
        self.assertNotEqual(new['source_identity'],old['source_identity'])
        self.assertNotEqual(new['game_root'],old['game_root'])
        self.assertFalse((old['game_root']/added).exists())
        self.assertTrue((new['game_root']/added).is_file())
        self.load(old)

    def test_corrupt_leaf_recovers_in_new_generation_with_same_content_identity(self):
        first=self.prepare()
        old_file=first['game_root']/fixture.PRX
        old_file.chmod(0o600);old_file.write_bytes(b'damaged');old_file.chmod(0o400)
        with self.assertRaisesRegex(ValueError,'source snapshot contents changed'):
            self.load(first)
        second=self.prepare()
        self.assertEqual(second['source_identity'],first['source_identity'])
        self.assertNotEqual(second['game_root'],first['game_root'])
        self.assertEqual(second['report']['cache_recovery'],'catalogue-projection-invalid')
        self.assertEqual(old_file.read_bytes(),b'damaged')
        self.assertEqual((second['game_root']/fixture.PRX).read_bytes(),b'base input')
        self.assertEqual(self.prepare()['game_root'],second['game_root'])

    def test_no_complete_view_ready_equivalence_or_foreign_path(self):
        first=self.prepare()
        root=self.gpu/'automatic-game-inputs/source-views'/first['source_identity']/'view'
        root.mkdir(parents=True);root.chmod(0o500)
        (root.parent/'READY.json').write_bytes((first['game_root'].parent/'READY.json').read_bytes())
        with self.assertRaisesRegex(ValueError,'outside catalogue projection namespace'):
            view.load_catalogue_projection(gpu_root=self.gpu,game_root=root)
        ready=first['game_root'].parent/'READY.json'
        ready.write_text(json.dumps(dict(schema=1,identity=first['source_identity'],proof={'files':first['inputs']})))
        with self.assertRaisesRegex(ValueError,'READY protocol'):
            view.load_catalogue_projection(gpu_root=self.gpu,game_root=first['game_root'])

    def test_illegal_ready_path_or_digest_rejected_even_with_local_file(self):
        first=self.prepare();ready=first['game_root'].parent/'READY.json'
        value=json.loads(ready.read_text())
        value['inputs'].append(dict(path='sce_module/../eboot.bin',sha256='0'*64,bytes=5))
        value['inputs'].sort(key=lambda row:row['path'])
        ready.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError,'invalid catalogue projection input role'):
            view.load_catalogue_projection(gpu_root=self.gpu,game_root=first['game_root'])
        with self.assertRaisesRegex(ValueError,'READY changed'):
            self.load(first)

    def test_unknown_member_after_load_breaks_in_memory_proof(self):
        first=self.prepare()
        root=first['game_root']
        root.chmod(0o700)
        extra=root/'unexpected.bin';extra.write_bytes(b'unknown');extra.chmod(0o400)
        root.chmod(0o500)
        with self.assertRaisesRegex(ValueError,'file set changed'):
            first['_projection_proof'].verify()

    def test_failed_clone_and_live_change_never_publish_ready(self):
        original=view.verified_clone
        for failure in ('clone','source'):
            def interrupted(source,target,row):
                value=original(source,target,row)
                if failure=='clone':raise InterruptedError('during scoped clone')
                if target.name==Path(fixture.PRX).name:
                    (self.source.base/fixture.SHADER).write_bytes(b'late physical change')
                return value
            with self.subTest(failure=failure),patch.object(view,'verified_clone',side_effect=interrupted):
                with self.assertRaises((InterruptedError,ValueError)):
                    self.prepare()
                self.assertFalse(list(self.namespace.glob('*/READY.json')))
                self.assertFalse(list(self.namespace.glob('.catalogue-pending-*')))
                self.assertFalse(list(self.namespace.glob('*.json')))

    def test_existing_empty_generation_is_preserved(self):
        first=self.prepare()
        empty=first['game_root'].parent
        view._unseal_staging(empty)
        import shutil
        shutil.rmtree(empty)
        empty.mkdir(mode=0o700)
        second=self.prepare()
        self.assertTrue(empty.is_dir())
        self.assertFalse(list(empty.iterdir()))
        self.assertNotEqual(second['game_root'].parent,empty)
        self.assertEqual(second['source_identity'],first['source_identity'])

    def test_pointer_symlink_does_not_get_followed_or_overwritten(self):
        first=self.prepare()
        pointer=self.namespace/(first['source_identity']+'.json')
        pointer.unlink()
        outside=self.source.root/'unowned-pointer'
        outside.write_bytes(b'original content')
        pointer.symlink_to(outside)
        second=self.prepare()
        self.assertEqual(first['game_root'],second['game_root'])
        self.assertTrue(pointer.is_symlink())
        self.assertEqual(outside.read_bytes(),b'original content')

    def test_optional_pointer_sha_damage_does_not_reclone_valid_canonical_view(self):
        first=self.prepare()
        pointer=self.namespace/(first['source_identity']+'.json')
        raw=json.loads(pointer.read_text())
        raw['ready_sha256']='0'*64
        pointer.write_text(json.dumps(raw))
        with patch.object(view,'verified_clone',side_effect=AssertionError('good view recloned')):
            second=self.prepare()
        self.assertEqual(second['game_root'],first['game_root'])
        self.assertEqual(json.loads(pointer.read_text())['ready_sha256'],first['ready_sha256'])

    def test_interrupted_pointer_commit_retains_only_complete_generation(self):
        original=view.write_json
        def fail_pointer(path,value):
            if path.parent==self.namespace:
                raise InterruptedError('before pointer publication')
            original(path,value)
        with patch.object(view,'write_json',side_effect=fail_pointer):
            with self.assertRaisesRegex(InterruptedError,'before pointer publication'):
                self.prepare()
        ready,=self.namespace.glob('*/READY.json')
        self.assertFalse(list(self.namespace.glob('*.json')))
        self.assertFalse(list(self.namespace.glob('.catalogue-pending-*')))
        result=view.load_catalogue_projection(gpu_root=self.gpu,game_root=ready.parent/'view')
        self.assertEqual(result['report']['files'],5)
        with patch.object(view,'verified_clone',side_effect=AssertionError('complete view recloned')):
            self.assertEqual(self.prepare()['game_root'],result['game_root'])

    def test_history_is_current_and_rooted_at_view(self):
        with patch.object(journal,'query',side_effect=lambda roots:dict(paths=list(map(str,roots)))), \
             patch.object(journal,'unchanged',side_effect=lambda token,roots:token==dict(paths=list(map(str,roots)))):
            first=self.prepare()
            expected=[str(first['game_root'])]
            self.assertEqual(first['_snapshot_history']['roots'],expected)
            self.assertEqual(first['_snapshot_history']['journal']['paths'],expected)
            with patch.object(view,'plain_tree',side_effect=AssertionError('current proof rescanned')):
                first['_projection_proof'].verify()
                self.assertEqual(self.load(first)['_snapshot_history']['roots'],expected)

    def test_concurrent_equal_publishers_coalesce(self):
        ctx=multiprocessing.get_context('fork')
        queue=ctx.Queue()
        start=ctx.Event()
        def run():
            start.wait()
            try:
                output=self.prepare()
                queue.put((str(output['game_root']),output['report']['status']))
            except BaseException as error:
                queue.put((None,repr(error)))
        children=[ctx.Process(target=run) for _ in range(2)]
        for child in children:child.start()
        start.set()
        try:
            outputs=[queue.get(timeout=15) for _ in children]
            for child in children:child.join(5)
        finally:
            for child in children:
                if child.is_alive():child.terminate();child.join(5)
            queue.close()
        self.assertEqual(len({path for path,_ in outputs}),1,outputs)
        self.assertEqual({status for _,status in outputs},{'snapshotted','reused'},outputs)
        self.assertEqual(len(list(self.namespace.glob('*/READY.json'))),1)
