"""Only synthetic cache files under a fresh temporary directory are disposable."""
from pathlib import Path
import fcntl, json, os, sys, tempfile, unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import cache_retention as gc
from quick_restart_preparation import digest

class Retention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.gpu = self.work/'arm64-native-v1'
        self.auto = self.gpu/'automatic-game-inputs'
        self.auto.mkdir(parents=True)
        self.profile = SimpleNamespace(gpu_root=self.gpu, gpu=lambda root: root, work_root=self.work)
        self.report = dict(status='prepared', cohort='c'*64,
            local=dict(unchanged_schedule_reused=True),
            game_pso=dict(status='unchanged-preparation-schedule-reused'))
        self.previous = self.add('a','1',1)
        self.rollback = self.add('b','2',2)
        self.active = self.add('c','3',3)
        self.old = self.previous/'artifacts'/self.build
        self.pack = self.previous/'library-containers-v1'/self.build

    def add(self, key, family, order):
        cohort = key*64
        value = dict(cohort=cohort, gpu_root=str(self.gpu),
                     component_files={gc._COMPONENT: family*64})
        binding = dict(identity=digest(value), value=value)
        body = dict(schema=1, kind='unchanged-preparation-schedule',binding=binding,
                    local=dict(BB_MTL_LOCAL_AOT_COHORT=cohort))
        path = self.auto/('warm-prepared-'+binding['identity']+'.json')
        path.write_text(json.dumps(dict(body=body, sha256=digest(body))))
        path.chmod(0o600)
        os.utime(path, (order, order))
        root = self.gpu/'local-metal'/cohort
        manifest = dict(schema=2, sdk='fixture')
        self.build = gc.digest(gc.canonical(manifest))
        build = root/'artifacts'/self.build
        build.mkdir(parents=True)
        (build.parent/'.builder.lock').touch(mode=0o600)
        (build/'build.json').write_bytes(gc.canonical(manifest))
        (build/('1'*64+'.metallib')).write_bytes(b'compiled')
        pack = root/'library-containers-v1'/self.build
        pack.mkdir(parents=True)
        for name in ['sources.json','index.bin','library-pack-'+'f'*64+'.bin']:
            (pack/name).touch()
        (root/'requests').mkdir()
        (root/'requests'/'keep.metal').touch()
        return root

    def collect(self, check=lambda: None):
        return gc.reclaim(self.profile, self.report, check)

    def test_native_eviction_uses_only_retired_build_and_bounded_outputs(self):
        from unittest.mock import patch
        host = (b'123:GPU', b'OS')
        dirs = {}
        for receipt in self.auto.glob('warm-prepared-*.json'):
            doc = json.loads(receipt.read_bytes())
            selection = doc['body']['local']
            selection['BB_MTL_LOCAL_AOT_BUILD_ID'] = self.build
            doc['sha256'] = digest(doc['body'])
            stamp = receipt.stat().st_mtime_ns
            receipt.write_text(json.dumps(doc))
            os.utime(receipt, ns=(stamp,stamp))
            name = gc.native_namespaces(selection, {}, host)[0]
            folder = self.gpu/'cache/CUSA03173/metal/vertex-invariant-v1'/name
            folder.mkdir(parents=True)
            (folder/'startup-entry.json').write_text(json.dumps(dict(schema=1, preparation=name[-64:], key='a'*64)))
            (folder/('a'*64+'-'+'b'*64+'-1-1.binaryarchive')).write_bytes(b'archive')
            dirs[selection['BB_MTL_LOCAL_AOT_COHORT'][0]] = folder
        old = dirs['a']
        def cycle(check=lambda:None):
            with patch.object(gc,'_metal_host',return_value=host):
                return gc.reclaim(self.profile,self.report,check,environment={})
        unknown = old/'other'
        unknown.touch()
        with self.assertRaises(ValueError):cycle()
        unknown.unlink()
        link = old/('a'*64+'.json')
        link.symlink_to(dirs['b']/'startup-entry.json')
        with self.assertRaises(ValueError):cycle()
        link.unlink()
        def cancel():
            if len(list(old.iterdir())) == 1:raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):cycle(cancel)
        self.assertTrue((old/'startup-entry.json').exists())
        self.assertEqual(cycle()['kind'],'native-pipeline')
        self.assertFalse(old.exists())
        self.assertTrue(all(len(list(dirs[k].iterdir()))==2 for k in ('b','c')))
        self.assertTrue(self.old.is_dir())

    def test_only_rebuildable_old_outputs(self):
        sibling = self.add('e','2',0)
        unknown = self.gpu/'local-metal'/('d'*64)
        unknown.mkdir()
        kept = [p/'unrelated' for p in (unknown,self.auto,self.gpu,self.work)]
        for f in kept: f.touch()
        self.assertEqual(self.collect()['files'],5)
        self.assertFalse(self.pack.exists())
        self.assertFalse(self.old.exists())
        self.assertTrue((self.previous/'requests/keep.metal').exists())
        for p in [self.active,self.rollback,sibling]:
            self.assertTrue((p/'artifacts'/self.build/'build.json').exists())
        self.assertTrue(all(p.is_file() for p in kept))
        self.assertEqual(self.collect()['status'],'current')

    def test_no_deletion_on_cold_partial_or_repaired(self):
        for change in [dict(status='partial'),dict(local={}),dict(game_pso=dict(status='required-artifacts-repaired'))]:
            result=gc.reclaim(self.profile,dict(self.report,**change),lambda:None)
            self.assertEqual(result['status'],'waiting-for-warm-reuse')
        self.assertTrue(self.old.exists())

    def test_recent_rollback_beats_receipt_timestamp(self):
        self.report['cohort']='a'*64
        self.collect()
        self.assertTrue(self.old.exists())
        self.assertFalse((self.rollback/'artifacts'/self.build).exists())
        self.report['cohort']='c'*64
        self.collect()
        self.assertTrue(self.old.exists())

    def test_invalid_receipt_refuses_cleanup(self):
        next(self.auto.glob('warm-prepared-*')).write_text('{}')
        with self.assertRaises(ValueError):self.collect()
        self.assertTrue(self.old.exists())

    def test_cancel_or_busy_builder_preserves_cache(self):
        def cancel():raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):self.collect(cancel)
        with (self.old.parent/'.builder.lock').open('rb') as stream:
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):self.collect()
        self.assertTrue(self.old.exists())
        self.assertTrue(self.pack.exists())

    def test_foreign_data_and_links_not_followed(self):
        outside=self.work/'keep'
        outside.write_bytes(b'preserve')
        for mode in ('link','hard','unknown'):
            name=self.pack/('index.other' if mode=='unknown' else 'library-pack-'+'a'*64+'.bin')
            if mode=='link':name.symlink_to(outside)
            elif mode=='hard':os.link(outside,name)
            else:name.touch()
            with self.assertRaises(ValueError):self.collect()
            self.assertEqual(outside.read_bytes(),b'preserve')
            self.assertTrue((self.pack/'index.bin').exists())
            name.unlink()

    def test_ancestor_symlink_refused(self):
        local=self.gpu/'local-metal'
        local.rename(self.work/'outside')
        local.symlink_to(self.work/'outside')
        with self.assertRaises(ValueError):self.collect()
        self.assertTrue(self.old.exists())

    def test_validate_both_folders_before_deleting(self):
        extra = self.old/'keep.txt'
        extra.touch()
        with self.assertRaises(ValueError):
            self.collect()
        self.assertTrue((self.pack/'index.bin').exists())
        extra.unlink()
        (self.old/'build.json').write_text('{"schema":123}')
        with self.assertRaises(ValueError):
            self.collect()
        self.assertTrue((self.pack/'index.bin').exists())

    def test_cancel_mid_cleanup_resumes_with_markers(self):
        def cancel():
            if self.pack.exists() and len(list(self.pack.iterdir())) == 2:
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.collect(cancel)
        self.assertTrue((self.pack/'sources.json').is_file())
        self.assertTrue((self.old/'build.json').is_file())
        self.assertEqual(self.collect()['files'], 4)
        self.assertFalse(self.old.exists())

    def test_idle_waits_for_fex_and_rechecks_game_before_reclaiming(self):
        from unittest.mock import patch
        from launcher_local_aot import _idle_run
        from launcher_runtime_profile import WORK
        (self.work/WORK).mkdir()
        env = dict(BB_DATA_DIR=str(self.work), BB_GAME_DIR='fixture', BB_USER_DIR='fixture')
        admitted = SimpleNamespace(native={'source_revision':'fixture'})
        with (patch('launcher_runtime_profile.code_bundle', return_value=admitted),
              patch('launcher_runtime_profile.derive', return_value=self.profile),
              patch('launcher_local_aot._idle_view', return_value='fixture'),
              patch('launcher_local_aot.prepare_launch', return_value=({},self.report)),
              patch('launcher_local_aot._idle_fex') as fex,
              patch('qa_build_guard.require_no_games') as guard):
            def cycle():
                return _idle_run(self.work,env,lambda:None,lambda result:None)
            fex.return_value = dict(status='partial')
            self.assertNotIn('metal_retention', cycle())
            self.assertTrue(self.old.is_dir())
            fex.return_value = dict(status='ready')
            guard.side_effect = [None,None,None,RuntimeError('game started')]
            with self.assertRaisesRegex(RuntimeError,'game started'):
                cycle()
            self.assertTrue(self.old.is_dir())
            guard.side_effect = None
            self.assertEqual(cycle()['metal_retention']['status'],'reclaimed')
            self.assertFalse(self.old.exists())


class FexRetention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name).resolve()
        self.root = self.data/'fex-preparation'
        self.profile = SimpleNamespace(data_root=self.data, work_root=self.data,
                                       cpu_preparation_root=lambda: self.root)
        self.report = dict(local=dict(unchanged_schedule_reused=True))
        self.old = self.add('a','1',1)
        self.alternate = self.add('d','2',2)
        self.rollback = self.add('b','2',3)
        self.current = self.add('c','3',4)
        self.select(self.current)

    def select(self, folder):
        from launcher_game_catalog import write_json
        body = dict(schema=1, key=folder.name, flags={})
        write_json(self.data/'idle-fex.json',dict(body=body, sha256=digest(body)))

    def add(self, token, family, order):
        from bbcpu_launch import state
        key = token*64
        export = self.root/'effective'/(token*32)
        export.mkdir(parents=True)
        env = dict(schema=1,key_sha256=key,runtime_build='1'*64,bridge_build=family*64,capture_storage=1)
        (export/'cpu-cache-environment.json').write_text(json.dumps(env))
        folder = self.root/'products-v2'/key
        folder.mkdir(mode=0o700, parents=True)
        index = folder/'directory.bin'
        index.write_bytes(b'BFXDIR03'+bytes(8)+bytes.fromhex(key)+bytes(56))
        ready = dict(schema=1,key=key,index=dict(state=state(index),sha256=gc.digest(index.read_bytes())),
                     producer=dict(backend='fex',event='done',guest_executed=False))
        (folder/'ready.json').write_text(json.dumps(ready))
        os.utime(folder/'ready.json',(order,order))
        (folder/('shard-'+key+'.becc.seed')).write_bytes(bytes.fromhex(key)*2)
        for name in ['shard-'+key+'.becc','units-shard-'+key+'.becc.bin','container-'+key+'.bin',
                     'container-index.bin','plan-'+key+'.bin','unrelated','repair-requests.bin']:
            (folder/name).touch()
        return folder

    def collect(self, check=lambda: None):
        return gc.reclaim_fex(self.profile,self.report,check)

    def test_only_obsolete_products_and_no_capture_or_legacy_deletion(self):
        preserve = [self.old/'unrelated',self.old/'repair-requests.bin']
        for parent in ['captures','generations','capture-inventories']:
            path = self.root/parent/self.old.name/('shard-'+self.old.name+'.becc')
            path.parent.mkdir(parents=True)
            path.touch()
            preserve.append(path)
        for path in [self.current,self.rollback,self.alternate]:
            preserve.extend(path.iterdir())
        invalid = self.old/('shard-'+'e'*64+'.becc.seed')
        invalid.write_bytes(b'unrelated')
        self.assertEqual(self.collect()['files'],7)
        self.assertFalse((self.old/('shard-'+self.old.name+'.becc.seed')).exists())
        self.assertEqual(invalid.read_bytes(), b'unrelated')
        self.assertFalse((self.old/'directory.bin').exists())
        self.assertTrue(all(p.is_file() for p in preserve))
        self.assertEqual(self.collect()['status'],'current')

    def test_interrupted_cleanup_has_no_active_index_and_resumes(self):
        marker = self.old/'.retired-index.bin'
        def stop():
            if marker.exists() and len(list(self.old.glob('*.becc*'))) < 2:
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.collect(stop)
        self.assertFalse((self.old/'directory.bin').exists())
        self.assertTrue(marker.is_file())
        self.assertEqual(self.collect()['status'],'reclaimed')
        self.assertFalse(marker.exists())
        self.assertFalse(list(self.old.glob('*.becc*')))

    def change_device(self,folder,*,damage=False,replace=False):
        p=folder/'ready.json'
        st=p.stat()
        r=json.loads(p.read_text())
        r['index']['state'][1]+=1
        if replace:r['index']['state'][2]+=1
        if damage:r['index']['sha256']='0'*64
        p.write_text(json.dumps(r))
        os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))

    def test_retire_after_device_renumber(self):
        self.change_device(self.old)
        self.assertEqual(self.collect()['status'],'reclaimed')
        self.assertFalse((self.old/'directory.bin').exists())
        for folder in (self.current,self.rollback,self.alternate):
            self.assertTrue((folder/'directory.bin').is_file())
    def test_device_renumber_does_not_authorize_different_index(self):
        for damage,replace in [(True,False),(False,True)]:
            p=self.old/'ready.json';before=p.read_bytes();st=p.stat()
            self.change_device(self.old,damage=damage,replace=replace)
            with self.assertRaises(ValueError):self.collect()
            self.assertTrue((self.old/'directory.bin').exists())
            p.write_bytes(before)
            os.utime(p,ns=(st.st_atime_ns,st.st_mtime_ns))

    def test_device_renumber_keeps_current_strict(self):
        self.change_device(self.current)
        with self.assertRaises(ValueError):self.collect()
        self.assertTrue((self.old/'directory.bin').exists())

    def test_missing_current_and_altered_old_receipts_fail_closed(self):
        for folder in [self.current,self.old]:
            path = folder/'ready.json'
            original = path.read_bytes()
            info = path.stat()
            path.write_bytes(original.replace(folder.name.encode(),b'e'*64))
            os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns))
            with self.assertRaises(ValueError):
                self.collect()
            self.assertTrue((self.old/'directory.bin').is_file())
            path.write_bytes(original)
            os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns))

    def test_unknown_family_and_matching_rollback_sibling_survive(self):
        (self.root/'effective'/('a'*32)/'cpu-cache-environment.json').unlink()
        self.assertEqual(self.collect()['status'],'current')
        for p in [self.current,self.old,self.rollback,self.alternate]:
            self.assertTrue((p/'directory.bin').is_file())

    def test_lock_links_and_foreign_files(self):
        from fex_container import writer
        outside = self.data/'preserved'
        outside.write_bytes(b'preserve')
        link = self.old/('shard-'+'e'*64+'.becc')
        link.symlink_to(outside)
        hard = self.old/('container-'+'f'*64+'.bin')
        os.link(outside, hard)
        with writer(self.old):
            with self.assertRaises(BlockingIOError):
                self.collect()
        self.assertTrue((self.old/'directory.bin').exists())
        self.assertEqual(self.collect()['status'],'reclaimed')
        self.assertTrue(link.is_symlink())
        self.assertTrue(hard.is_file())
        self.assertEqual(outside.read_bytes(), b'preserve')
