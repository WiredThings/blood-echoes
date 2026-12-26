"""Original merge algorithm plus authored APFS views; no installed game inputs."""
from pathlib import Path
import hashlib, json, os, shutil, sys, tempfile, unittest
from collections import Counter
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import launcher_source_view as view

class SourceView(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name).resolve()
        self.project=self.base/'prototype';self.project.mkdir();self.gpu=self.project/'state/gpu';self.gpu.mkdir(parents=True)
        self.game=self.base/'game';(self.game/'dvdroot_ps4/shader').mkdir(parents=True)
        (self.game/'eboot.bin').write_bytes(b'authored ELF placeholder; never executed')
        (self.game/'dvdroot_ps4/shader/example.bin').write_bytes(b'authored base shader')
        self.stage=self.base/'stage';(self.stage/'scripts').mkdir(parents=True)
        source=Path(__file__).resolve().parents[3]/'scripts/mods.py'
        shutil.copyfile(source,self.stage/'scripts/mods.py')
        (self.stage/'SOURCE-PARITY.json').write_text(json.dumps(dict(effective_sources={
            'scripts/mods.py':hashlib.sha256(source.read_bytes()).hexdigest()})))
        self.mods=self.base/'mods';self.mods.mkdir();self.out=self.base/'out';self.out.mkdir()
        self.env=dict(BB_GAME_DIR=str(self.game),BB_DATA_DIR=str(self.base),BB_MODS_DIR=str(self.mods))
        self.clones=0

    def tearDown(self):
        for parent,dirs,files in os.walk(self.base):
            Path(parent).chmod(0o700)
        self.tmp.cleanup()

    def module(self):return view.load_original(self.stage)[0]

    def actual(self):
        module=self.module()
        layers=[(name,self.mods/name)for name in module.selected(self.mods,None)]
        return module.build_overlay(self.game,self.out,layers)

    def clone(self,source,target):
        self.clones+=1;view.clone(source,target)

    def prepare(self,actual=None,**kw):
        return view.prepare(project=self.project,gpu_root=self.gpu,stage=self.stage,
            arguments=['boot','--app0',str(actual or self.actual()),'--user','untouched'],
            environment=self.env,clone_file=kw.pop('clone_file',self.clone),**kw)

    def test_real_clone_has_distinct_inode_and_no_source_link_or_content_change(self):
        source=self.game/'eboot.bin';before=source.stat();raw=source.read_bytes()
        result=self.prepare();target=result['game_root']/'eboot.bin'
        self.assertEqual(target.read_bytes(),raw);self.assertNotEqual(target.stat().st_ino,before.st_ino)
        self.assertEqual(source.stat().st_nlink,before.st_nlink);self.assertEqual(source.read_bytes(),raw)
        self.assertEqual(target.stat().st_mode&0o777,0o400)
        self.assertTrue(result['report']['CoW'])

    def test_mod_override_matches_original_merge_not_base_game(self):
        mod=self.mods/'authored/dvdroot_ps4/shader';mod.mkdir(parents=True)
        (mod/'example.bin').write_bytes(b'authored mod shader')
        original=self.actual();before=(self.game/'dvdroot_ps4/shader/example.bin').read_bytes()
        result=self.prepare(original)
        self.assertEqual((result['game_root']/'dvdroot_ps4/shader/example.bin').read_bytes(),b'authored mod shader')
        self.assertEqual((self.game/'dvdroot_ps4/shader/example.bin').read_bytes(),before)
        self.assertTrue((original/'eboot.bin').is_symlink())

    def test_new_ephemeral_overlay_reuses_same_stable_snapshot(self):
        mod=self.mods/'authored/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'authored text')
        first=self.prepare();count=self.clones;second=self.prepare()
        self.assertEqual(first['game_root'],second['game_root']);self.assertEqual(self.clones,count)
        self.assertEqual(second['report']['status'],'reused')

    def journal(self,roots,previous=None):
        # Authored deterministic event ledger; it is intentionally independent
        # of the production mapping/hash helpers asserted absent below.
        rows=[]
        for root in roots:
            p=Path(root);s=p.lstat();rows.append((str(p),s.st_ino,s.st_mode))
            for parent,dirs,names in os.walk(p):
                for name in sorted(dirs+names):
                    f=Path(parent)/name;s=f.lstat()
                    rows.append((str(f),s.st_mode,s.st_ino,hashlib.sha256(f.read_bytes()).hexdigest()if f.is_file()else None))
        return dict(schema=1,authored=view.digest(rows))

    def history(self):
        import contextlib,startup_change_journal as journal
        stack=contextlib.ExitStack();stack.enter_context(patch.object(journal,'query',side_effect=self.journal))
        stack.enter_context(patch.object(journal,'unchanged',side_effect=lambda token,roots:token==self.journal(roots)))
        return stack

    def test_registered_warm_does_not_walk_stat_or_hash_game_files(self):
        mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'text')
        with self.history():
            first=self.prepare();before=self.clones;hasher=view.file_sha
            actual=self.actual();read=[]
            def record(path,*args):read.append(Path(path));return hasher(path,*args)
            with patch.object(view,'mapping',side_effect=AssertionError('full mapping on warm launch')),patch.object(view,'plain_tree',side_effect=AssertionError('full tree on warm launch')),patch.object(view,'file_sha',side_effect=record):
                second=self.prepare(actual)
            self.assertEqual(second['game_root'],first['game_root']);self.assertEqual(before,self.clones)
            self.assertEqual(second['report']['reuse_mode'],'registered-selection')
            self.assertFalse(second['report']['full_tree_enumerated'])
            self.assertFalse(any(p.is_relative_to(self.game)or p.is_relative_to(first['game_root'])for p in read))

    def test_registered_warm_does_not_rewrite_identical_source_hints(self):
        mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'text')
        with self.history():
            first=self.prepare();views=first['game_root'].parent.parent
            hints=[views/'last-verified-view.json',*views.glob('effective-selection-*.json')]
            self.assertEqual(len(hints),2);before={p:(p.stat().st_ino,p.stat().st_mtime_ns,p.read_bytes())for p in hints}
            with patch.object(view,'write_json',side_effect=AssertionError('unchanged source hint was rewritten')):
                current=self.prepare()
            self.assertEqual(current['game_root'],first['game_root'])
            self.assertEqual(before,{p:(p.stat().st_ino,p.stat().st_mtime_ns,p.read_bytes())for p in hints})

    def test_corrupt_optional_source_hints_are_repaired_without_recloning_verified_source(self):
        with self.history():
            first=self.prepare();views=first['game_root'].parent.parent
            hints=[views/'last-verified-view.json',*views.glob('effective-selection-*.json')]
            before={p:p.read_bytes()for p in hints};clones=self.clones
            for p in hints:p.write_bytes(b'{broken optional hint')
            current=self.prepare();self.assertEqual(current['game_root'],first['game_root']);self.assertEqual(self.clones,clones)
            self.assertEqual(before,{p:p.read_bytes()for p in hints})

    def test_mod_A_AB_A_returns_to_registered_A_without_full_registration(self):
        a=self.mods/'a/dvdroot_ps4/msg';a.mkdir(parents=True);(a/'text.bin').write_bytes(b'a')
        config=self.base/'mods.json';config.write_text('{"disabled":["b"]}');self.env['BB_MODS_CONFIG']=str(config)
        with self.history():
            first=self.prepare();b=self.mods/'b/dvdroot_ps4/msg';b.mkdir(parents=True);(b/'text.bin').write_bytes(b'b')
            config.write_text('{}');both=self.prepare()
            self.assertNotEqual(first['game_root'],both['game_root'])
            config.write_text('{"disabled":["b"]}')
            actual=self.module().build_overlay(self.game,self.out,[('a',self.mods/'a')])
            with patch.object(view,'plain_tree',side_effect=AssertionError('full game registration repeated')):
                restored=self.prepare(actual)
            self.assertEqual(restored['game_root'],first['game_root'])
            self.assertEqual((restored['game_root']/'dvdroot_ps4/msg/text.bin').read_bytes(),b'a')

    def test_new_mod_selection_keeps_complete_base_registration_without_walking_or_hashing_base(self):
        a=self.mods/'a/dvdroot_ps4/shader';a.mkdir(parents=True);(a/'example.bin').write_bytes(b'a override')
        with self.history():
            first=self.prepare()
            b=self.mods/'b/dvdroot_ps4/msg';b.mkdir(parents=True);(b/'text.bin').write_bytes(b'b added')
            original_map=view.mapping;original_plain=view.plain_tree;original_hash=view.file_sha
            def map_(root,*args):
                self.assertNotEqual(Path(root),self.game,'base registration should survive a new Mod')
                return original_map(root,*args)
            def plain(root,*args,**kwargs):
                self.assertNotEqual(Path(root),self.game,'base tree should not be walked for a Mod change')
                return original_plain(root,*args,**kwargs)
            def hash_(path,*args):
                self.assertFalse(Path(path).is_relative_to(self.game),'base bytes should already be registered')
                return original_hash(path,*args)
            with patch.object(view,'mapping',side_effect=map_),patch.object(view,'plain_tree',side_effect=plain),patch.object(view,'file_sha',side_effect=hash_):
                second=self.prepare()
            self.assertTrue(second['report']['source_hashes']['base_inventory_reused'])
            self.assertEqual(second['report']['source_hashes']['hashed_files'],1)
            # Hidden vanilla is still registered even though neither view used
            # it. Turning all Mods off selects the original without rereading.
            self.env['BB_MODS_ENABLED']='0'
            with patch.object(view,'mapping',side_effect=map_),patch.object(view,'plain_tree',side_effect=plain),patch.object(view,'file_sha',side_effect=hash_):
                vanilla=self.prepare(self.game)
            self.assertEqual(vanilla['report']['source_hashes']['hashed_files'],0)
            self.assertEqual((vanilla['game_root']/'dvdroot_ps4/shader/example.bin').read_bytes(),b'authored base shader')
            self.assertEqual((first['game_root']/'dvdroot_ps4/shader/example.bin').read_bytes(),b'a override')

    def test_new_base_member_during_snapshot_is_not_hidden_by_registered_inventory(self):
        with self.history():
            self.prepare();mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'new')
            changed=False
            def mutate(source,target):
                nonlocal changed
                view.clone(source,target)
                if not changed:(self.game/'new-file.bin').write_bytes(b'new base member');changed=True
            with self.assertRaisesRegex(ValueError,'base file set changed'):
                self.prepare(clone_file=mutate)

    def test_registered_base_directory_replaced_by_mod_file_keeps_original_mapping(self):
        with self.history():
            self.prepare();mod=self.mods/'a/dvdroot_ps4';mod.mkdir(parents=True);(mod/'shader').write_bytes(b'directory replaced by selected leaf')
            result=self.prepare()
            self.assertEqual((result['game_root']/'dvdroot_ps4/shader').read_bytes(),b'directory replaced by selected leaf')
            self.assertFalse((result['game_root']/'dvdroot_ps4/shader/example.bin').exists())

    def test_real_kernel_clones_reuse_verified_readonly_bytes_and_only_hash_new_mod(self):
        with self.history():
            first=self.prepare(clone_file=view.KERNEL_CLONE)
            self.assertEqual(first['report']['selected_kernel_clones'],2)
            self.assertEqual(first['report']['source_hashes']['hashed_files'],2)
            self.assertEqual(first['report']['snapshot_hashes']['hashed_files'],0)
            mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'new selected resource')
            second=self.prepare(clone_file=view.KERNEL_CLONE)
            self.assertEqual(second['report']['sealed_kernel_clones'],2)
            self.assertEqual(second['report']['selected_kernel_clones'],1)
            self.assertEqual(second['report']['snapshot_hashes']['hashed_files'],0)
            self.assertEqual(second['report']['source_hashes']['hashed_files'],1)
            for rel in('eboot.bin','dvdroot_ps4/shader/example.bin'):
                a=first['game_root']/rel;b=second['game_root']/rel
                self.assertEqual(a.read_bytes(),b.read_bytes());self.assertNotEqual(a.stat().st_ino,b.stat().st_ino)
                self.assertEqual(b.stat().st_nlink,1);self.assertEqual(b.stat().st_mode&0o777,0o400)
            self.assertEqual((second['game_root']/'dvdroot_ps4/msg/text.bin').read_bytes(),b'new selected resource')

    def test_custom_clone_callbacks_never_gain_kernel_equality_authority(self):
        with self.history():
            self.prepare(clone_file=view.KERNEL_CLONE);mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'new')
            def wrong(source,target):
                view.clone(source,target)
                if source.name=='eboot.bin':target.write_bytes(b'X'*target.stat().st_size)
            with self.assertRaisesRegex(ValueError,'snapshot contents changed'):self.prepare(clone_file=wrong)

    def test_lost_retained_history_uses_current_source_pins_not_old_clone_proofs(self):
        import startup_change_journal as journal
        with self.history():
            first=self.prepare(clone_file=view.KERNEL_CLONE)
            mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'new')
            with patch.object(journal,'unchanged',return_value=False):second=self.prepare(clone_file=view.KERNEL_CLONE)
            self.assertEqual(second['report']['sealed_kernel_clones'],0)
            self.assertEqual(second['report']['selected_kernel_clones'],1)
            self.assertEqual(second['report']['snapshot_hashes']['hashed_files'],2)
            self.assertTrue((first['game_root']/'eboot.bin').exists())

    def test_metadata_only_source_hint_cannot_replace_destination_byte_verification(self):
        with self.history():
            first=self.prepare(clone_file=view.KERNEL_CLONE)
            source=str(self.game/'eboot.bin');views=first['game_root'].parent.parent;changed=False
            for path in views.glob('origin-metadata-*.json'):
                value=json.loads(path.read_text());files=value['body']['files']
                if source not in files:continue
                files[source]['sha256']='0'*64;value['sha256']=view.digest(value['body'])
                path.write_text(json.dumps(value));changed=True
            self.assertTrue(changed)
            mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'new')
            with self.assertRaisesRegex(ValueError,'source snapshot contents changed'):
                self.prepare(clone_file=view.KERNEL_CLONE)

    def test_first_kernel_source_clone_keeps_source_bytes_and_mode_unchanged(self):
        from incremental_file_hashes import stat_stamp
        sources=[self.game/'eboot.bin',self.game/'dvdroot_ps4/shader/example.bin']
        before={p:(stat_stamp(p.stat()),p.read_bytes())for p in sources}
        with self.history():result=self.prepare(clone_file=view.KERNEL_CLONE)
        for source,(pin,raw)in before.items():
            self.assertEqual(stat_stamp(source.stat()),pin)
            self.assertEqual(source.read_bytes(),raw)
            target=result['game_root']/source.relative_to(self.game)
            self.assertEqual(target.read_bytes(),raw)
            self.assertNotEqual(target.stat().st_ino,source.stat().st_ino)
            self.assertEqual(target.stat().st_nlink,1)
            self.assertEqual(target.stat().st_mode&0o777,0o400)
        self.assertEqual(result['report']['selected_kernel_clones'],2)
        self.assertEqual(result['report']['snapshot_hashes']['hashed_bytes'],0)

    def test_custom_copy_still_hashes_every_new_destination(self):
        with self.history():result=self.prepare()
        self.assertEqual(result['report']['selected_kernel_clones'],0)
        self.assertEqual(result['report']['sealed_kernel_clones'],0)
        self.assertEqual(result['report']['snapshot_hashes']['hashed_files'],2)

    def test_source_mutation_during_real_descriptor_clone_cannot_certify_bytes(self):
        from incremental_file_hashes import stat_stamp
        source=self.game/'eboot.bin';before=source.stat();raw=source.read_bytes()
        entry=dict(stamp=stat_stamp(before),sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        real=view.ctypes.CDLL('/usr/lib/libSystem.B.dylib',use_errno=True).fclonefileat
        real.argtypes=(view.ctypes.c_int,view.ctypes.c_int,view.ctypes.c_char_p,view.ctypes.c_int);real.restype=view.ctypes.c_int
        class MutatingClone:
            def __call__(self,*args):
                result=real(*args)
                source.write_bytes(b'X'*len(raw))
                os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns))
                return result
        class Library:pass
        library=Library();library.fclonefileat=MutatingClone()
        with patch.object(view.ctypes,'CDLL',return_value=library):
            with self.assertRaisesRegex(ValueError,'source changed during kernel clone'):
                view.verified_clone(source,self.base/'racing-clone',entry)

    def test_changed_current_source_pin_never_creates_a_certified_destination(self):
        from incremental_file_hashes import stat_stamp
        source=self.game/'eboot.bin';pin=source.stat();raw=source.read_bytes()
        entry=dict(stamp=stat_stamp(pin),sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        source.write_bytes(b'X'*len(raw));os.utime(source,ns=(pin.st_atime_ns,pin.st_mtime_ns))
        target=self.base/'must-not-be-certified'
        self.assertIsNone(view.verified_clone(source,target,entry));self.assertFalse(target.exists())

    def test_source_changed_after_certified_clone_is_rejected_by_final_read_set(self):
        original=view.verified_clone;changed=False
        def mutate(source,target,entry,**kw):
            nonlocal changed
            copied=original(source,target,entry,**kw)
            if copied is not None and not changed:
                pin=source.stat();source.write_bytes(b'X'*pin.st_size)
                os.utime(source,ns=(pin.st_atime_ns,pin.st_mtime_ns));changed=True
            return copied
        with self.history(),patch.object(view,'verified_clone',side_effect=mutate):
            with self.assertRaisesRegex(ValueError,'selected source contents changed'):
                self.prepare(clone_file=view.KERNEL_CLONE)

    def test_destination_changed_after_certified_clone_still_requires_actual_bytes(self):
        original=view.verified_clone;changed=False
        def mutate(source,target,entry,**kw):
            nonlocal changed
            copied=original(source,target,entry,**kw)
            if copied is not None and not changed:
                pin=target.stat();target.chmod(0o600);target.write_bytes(b'X'*pin.st_size)
                os.utime(target,ns=(pin.st_atime_ns,pin.st_mtime_ns));target.chmod(0o400);changed=True
            return copied
        with self.history(),patch.object(view,'verified_clone',side_effect=mutate):
            with self.assertRaisesRegex(ValueError,'source snapshot contents changed'):
                self.prepare(clone_file=view.KERNEL_CLONE)

    def test_fresh_publication_carries_its_actual_verified_history_after_initial_tree_history_gap(self):
        import startup_change_journal as journal
        def query(roots,previous=None):
            if len(roots)==1 and Path(roots[0]).name=='view':return None
            return self.journal(roots,previous)
        with self.history(),patch.object(journal,'query',side_effect=query):
            result=self.prepare();proof=result['_snapshot_history']
            self.assertFalse(result['report']['snapshot_hashes']['journal_reused'])
            self.assertIsNotNone(proof)
            self.assertIn(str(result['game_root']),proof['roots']);self.assertIn(str(self.game),proof['roots'])
            self.assertTrue(journal.unchanged(proof['journal'],proof['roots']))
            views=result['game_root'].parent.parent
            saved=json.loads(next(views.glob('selection-*.json')).read_text())
            self.assertEqual(saved['journal'],proof['journal'])
            actual=self.actual();before=self.clones
            with patch.object(view,'plain_tree',side_effect=AssertionError('repeated complete source confirmation')):
                again=self.prepare(actual)
            self.assertEqual(again['game_root'],result['game_root']);self.assertEqual(before,self.clones)

    def test_first_complete_base_validation_reuses_its_before_history(self):
        with self.history():
            registered=view.RegisteredSources(self.gpu,self.game,[self.game],'authored',lambda:None)
            token=registered.hashes[self.game].journal_token
            with patch.object(view,'plain_tree',wraps=view.plain_tree)as plain,patch.object(view,'mapping',side_effect=AssertionError('redundant base mapping')):
                registered.verify();registered.verify();registered.publish()
                self.assertEqual(plain.call_count,1)
            self.assertTrue(registered.hashes[self.game].journal_valid)
            self.assertEqual(registered.hashes[self.game].journal_token,token)
            self.assertFalse(registered.base_registered,'a new inventory is not an old inventory reuse')

    def test_promoted_base_still_detects_new_member_and_changed_leaf(self):
        with self.history():
            for kind in ('new-member','changed-leaf'):
                registered=view.RegisteredSources(self.gpu,self.game,[self.game],kind,lambda:None)
                registered.verify();self.assertTrue(registered.hashes[self.game].journal_valid)
                if kind=='new-member':(self.game/'new.bin').write_bytes(b'added after validation')
                else:(self.game/'eboot.bin').write_bytes(b'changed after validation')
                with self.assertRaisesRegex(ValueError,'selected source contents changed'):registered.verify()
                self.assertFalse(registered.hashes[self.game].journal_valid)

    def test_late_discovery_events_use_a_fresh_before_validation_anchor(self):
        original=self.journal;settled=False
        def current(*a,**kw):return dict(original(*a,**kw),authored_settled=settled)
        with patch.object(self,'journal',side_effect=current),self.history():
            registered=view.RegisteredSources(self.gpu,self.game,[self.game],'authored',lambda:None)
            old=registered.hashes[self.game].journal_token;settled=True
            self.assertNotEqual(old,self.journal([self.game]))
            with patch.object(view,'plain_tree',wraps=view.plain_tree)as walked:
                registered.verify();registered.verify()
                self.assertEqual(walked.call_count,1)
            self.assertTrue(registered.hashes[self.game].journal_valid)
            self.assertEqual(registered.hashes[self.game].journal_token,self.journal([self.game]))

    def test_fresh_before_anchor_does_not_admit_a_changed_already_hashed_leaf(self):
        with self.history():
            registered=view.RegisteredSources(self.gpu,self.game,[self.game],'authored',lambda:None)
            source=self.game/'eboot.bin';source.write_bytes(b'changed before fresh cursor')
            with self.assertRaisesRegex(ValueError,'selected source contents changed'):registered.verify()
            self.assertFalse(registered.hashes[self.game].journal_valid)
            self.assertEqual(source.read_bytes(),b'changed before fresh cursor')

    def test_base_event_after_complete_mapping_cannot_promote_a_new_cursor(self):
        with self.history():
            registered=view.RegisteredSources(self.gpu,self.game,[self.game],'authored',lambda:None)
            token=registered.hashes[self.game].journal_token;original=view.plain_tree
            def race(*a,**kw):
                result=original(*a,**kw);(self.game/'late.bin').write_bytes(b'added after mapping');return result
            with patch.object(view,'plain_tree',side_effect=race):registered.verify()
            self.assertFalse(registered.hashes[self.game].journal_valid)
            self.assertEqual(registered.hashes[self.game].journal_token,token)
            with self.assertRaisesRegex(ValueError,'base file set changed'):registered.verify()

    def test_missing_base_history_retains_complete_verification_each_time(self):
        import startup_change_journal as journal
        with self.history(),patch.object(journal,'query',return_value=None):
            registered=view.RegisteredSources(self.gpu,self.game,[self.game],'authored',lambda:None)
            with patch.object(view,'plain_tree',wraps=view.plain_tree)as plain,patch.object(view,'mapping',side_effect=AssertionError('redundant base mapping')):
                registered.verify();registered.verify()
                self.assertEqual(plain.call_count,2)
            self.assertFalse(registered.hashes[self.game].journal_valid)
            self.assertIsNone(registered.hashes[self.game].journal_token)

    def test_carried_publication_history_detects_later_origin_and_snapshot_mutation(self):
        import startup_change_journal as journal
        with self.history():
            result=self.prepare();proof=result['_snapshot_history']
            original=self.game/'eboot.bin';before=original.read_bytes();original.write_bytes(b'changed actual original')
            self.assertFalse(journal.unchanged(proof['journal'],proof['roots']));original.write_bytes(before)
            target=result['game_root']/'eboot.bin';target.chmod(0o600);target.write_bytes(b'changed validated snapshot');target.chmod(0o400)
            self.assertFalse(journal.unchanged(proof['journal'],proof['roots']))

    def test_publication_race_returns_no_history_and_publishes_no_selection(self):
        with self.history():
            result=self.prepare();root=result['game_root'];views=root.parent.parent;path=next(views.glob('selection-*.json'));saved=json.loads(path.read_text());ready=json.loads((root.parent/'READY.json').read_text());path.unlink()
            def mutate():(self.game/'eboot.bin').write_bytes(b'changed during publication interval')
            proof=view.publish_selection(views,saved['binding'],[self.game],root,saved['identity'],ready['proof']['files'],saved['logical_bytes'],lambda:None,mutate)
            self.assertFalse(proof);self.assertFalse(path.exists())

    def test_no_continuous_publication_history_does_not_manufacture_a_proof(self):
        import startup_change_journal as journal
        with self.history(),patch.object(journal,'query',return_value=None):
            result=self.prepare()
            self.assertIsNone(result['_snapshot_history'])

    def test_complete_large_history_reuses_without_dropping_overlap_or_rewalking(self):
        original=self.journal
        def large(roots,previous=None):
            return dict(original(roots,previous),authored_retained_overlap='x'*300000)
        with patch.object(self,'journal',side_effect=large),self.history():
            first=self.prepare();actual=self.actual();before=self.clones
            views=first['game_root'].parent.parent;saved=next(views.glob('selection-*.json'))
            self.assertGreater(saved.stat().st_size,16384)
            self.assertEqual(json.loads(saved.read_text())['journal']['authored_retained_overlap'],'x'*300000)
            with patch.object(view,'mapping',side_effect=AssertionError('large valid history forced full mapping')),patch.object(view,'plain_tree',side_effect=AssertionError('large valid history forced full tree')):
                again=self.prepare(actual)
            self.assertEqual(again['report']['reuse_mode'],'registered-selection');self.assertEqual(before,self.clones)
            (self.game/'eboot.bin').write_bytes(b'actual mutation under large history')
            with patch.object(view,'plain_tree',side_effect=RuntimeError('full current validation required')):
                with self.assertRaisesRegex(RuntimeError,'full current validation required'):self.prepare(actual)

    def test_selection_preserves_original_envelope_bound_and_native_history_bound(self):
        self.assertTrue(view.selection_size_valid(dict(journal={'overlap':'x'*300000},binding='small')))
        self.assertFalse(view.selection_size_valid(dict(journal={},binding='x'*16384)))
        self.assertFalse(view.selection_size_valid(dict(journal={'overlap':'x'*view.JOURNAL_MAX_BYTES},binding='small')))

    def test_large_history_semantic_config_format_keeps_registered_selection(self):
        config=self.base/'mods.json';config.write_text('{}');self.env['BB_MODS_CONFIG']=str(config)
        original=self.journal
        def large(roots,previous=None):return dict(original(roots,previous),authored_retained_overlap='x'*300000)
        with patch.object(self,'journal',side_effect=large),self.history():
            first=self.prepare();before=self.clones
            config.write_text('{"order":[],"disabled":[]}');actual=self.actual()
            with patch.object(view,'plain_tree',side_effect=AssertionError('same effective large history forced full walk')):
                again=self.prepare(actual)
            self.assertEqual(first['game_root'],again['game_root']);self.assertEqual(before,self.clones)
            self.assertEqual(again['report']['reuse_mode'],'registered-selection')
            self.assertNotIn('current_selection_registered',again['report'])

    def test_sealed_source_pin_change_cannot_certify_a_clone(self):
        from incremental_file_hashes import stat_stamp
        with self.history():
            first=self.prepare(clone_file=view.KERNEL_CLONE);source=first['game_root']/'eboot.bin';data=source.read_bytes()
            entry=dict(stamp=stat_stamp(source.stat()),bytes=len(data),sha256=hashlib.sha256(data).hexdigest())
            source.chmod(0o600);source.write_bytes(b'X'*len(data));source.chmod(0o400)
            target=self.base/'must-not-exist';self.assertIsNone(view.sealed_clone(source,target,entry));self.assertFalse(target.exists())

    def test_hidden_mod_stack_change_reuses_actual_source_mapping_without_registration_or_clone(self):
        chinese=self.base/'translation';(chinese/'dvdroot_ps4/msg').mkdir(parents=True);text=chinese/'dvdroot_ps4/msg/text.bin';text.write_bytes(b'visible translation')
        self.env.update(BB_CHINESE_SOURCE='community',BB_CHINESE_LANGUAGE='11',BB_CHINESE_TRANSLATION_DIR=str(chinese))
        with self.history():
            first=self.prepare(self.module().build_overlay(self.game,self.out,[('Chinese Retranslation',chinese)]))
            lower=self.mods/'a/dvdroot_ps4/msg';lower.mkdir(parents=True);(lower/'text.bin').write_bytes(b'hidden lower priority')
            actual=self.module().build_overlay(self.game,self.out,[('a',self.mods/'a'),('Chinese Retranslation',chinese)])
            with patch.object(view,'RegisteredSources',side_effect=AssertionError('unchanged effective resources re-enrolled')),patch.object(view,'clone',side_effect=AssertionError('unchanged view cloned')):
                second=self.prepare(actual)
            self.assertEqual(first['game_root'],second['game_root']);self.assertEqual(second['report']['reuse_mode'],'same-effective-source-selection');self.assertTrue(second['report']['current_selection_registered'])
            self.assertTrue(second['report']['original_source_mapping_unchanged'])
            # The NEW recipe now has its own normal unchanged certificate.
            again=self.prepare(self.module().build_overlay(self.game,self.out,[('a',self.mods/'a'),('Chinese Retranslation',chinese)]))
            self.assertEqual(again['report']['reuse_mode'],'registered-selection')
            text.write_bytes(b'actually changed visible translation')
            changed=self.prepare(self.module().build_overlay(self.game,self.out,[('a',self.mods/'a'),('Chinese Retranslation',chinese)]))
            self.assertNotEqual(changed['game_root'],first['game_root']);self.assertEqual((changed['game_root']/'dvdroot_ps4/msg/text.bin').read_bytes(),b'actually changed visible translation')

    def test_legacy_hash_candidates_are_rechecked_per_file_and_hidden_base_members_enrolled(self):
        from incremental_file_hashes import Hashes
        with self.history():
            module,algorithm=view.load_original(self.stage);views=self.gpu/'automatic-game-inputs/source-views';views.mkdir(parents=True)
            identity=view.digest(dict(schema=1,role='selected-file-content',algorithm=algorithm,base=str(self.game)))
            legacy=Hashes(views/('source-metadata-'+identity+'.json'),identity,hasher=view.file_sha)
            # This old mixed hint deliberately lacks one base member. It must
            # never be promoted into a complete base inventory by assumption.
            legacy.get(self.game/'eboot.bin');legacy.publish();old=(views/('source-metadata-'+identity+'.json')).read_bytes()
            current=view.RegisteredSources(views,self.game,[self.game],algorithm,lambda:None)
            self.assertFalse(current.base_registered);self.assertEqual(len(current.files),2)
            self.assertEqual(current.report()['hashed_files'],1);self.assertEqual(current.report()['legacy_base_hash_candidates'],1)
            self.assertEqual((views/('source-metadata-'+identity+'.json')).read_bytes(),old)
            current.publish();p=self.game/'eboot.bin';p.write_bytes(b'changed after legacy source proof')
            # A new independent registration must not borrow its old bytes.
            reread=view.RegisteredSources(views,self.game,[self.game],algorithm,lambda:None)
            self.assertEqual(reread.report()['hashed_files'],1)

    def test_registered_hint_missing_history_and_single_bad_receipt_fall_back_preserving_old(self):
        import startup_change_journal as journal
        with self.history():
            first=self.prepare();hint=next((self.gpu/'automatic-game-inputs/source-views').glob('selection-*.json'))
            original=first['game_root']/'eboot.bin';old=original.read_bytes()
            with patch.object(journal,'unchanged',return_value=False):
                fallback=self.prepare();self.assertNotIn('reuse_mode',fallback['report'])
            hint.write_text('broken selection hint')
            fallback=self.prepare();self.assertNotIn('reuse_mode',fallback['report'])
            self.assertEqual(original.read_bytes(),old)

    def test_registered_source_change_or_unexpected_overlay_still_rejected_or_reprepared(self):
        mod=self.mods/'a/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'text')
        with self.history():
            first=self.prepare();(self.game/'eboot.bin').write_bytes(b'real change')
            changed=self.prepare();self.assertNotEqual(first['game_root'],changed['game_root'])
            actual=self.actual();outside=self.base/'outside';outside.write_bytes(b'not selected')
            (actual/'eboot.bin').unlink();(actual/'eboot.bin').symlink_to(outside)
            with self.assertRaisesRegex(ValueError,'escape'):self.prepare(actual)

    def test_unknown_link_target_rejected_before_clone(self):
        mod=self.mods/'authored/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'text')
        actual=self.actual();outside=self.base/'unselected';outside.write_bytes(b'private unrelated bytes')
        (actual/'eboot.bin').unlink();(actual/'eboot.bin').symlink_to(outside)
        with self.assertRaisesRegex(ValueError,'escape'):self.prepare(actual)
        self.assertEqual(self.clones,0)

    def test_different_selected_source_not_accepted_by_matching_contents(self):
        mod=self.mods/'authored/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'text')
        actual=self.actual();wrong=self.game/'other.bin';wrong.write_bytes((self.game/'eboot.bin').read_bytes())
        (actual/'eboot.bin').unlink();(actual/'eboot.bin').symlink_to(wrong)
        with self.assertRaisesRegex(ValueError,'differs'):self.prepare(actual)
        self.assertEqual(self.clones,0)

    def test_clone_failure_does_not_fall_back_to_copy_or_modify_source(self):
        source=self.game/'eboot.bin';before=source.read_bytes()
        def unsupported(*_):raise view.SnapshotUnavailable(18,'authored cross-volume refusal')
        with self.assertRaises(view.SnapshotUnavailable):self.prepare(clone_file=unsupported)
        self.assertEqual(source.read_bytes(),before)
        result=self.prepare();count=self.clones;again=self.prepare()
        self.assertEqual(result['game_root'],again['game_root']);self.assertEqual(self.clones,count)

    def test_canonical_base_and_snapshot_need_one_complete_walk_each(self):
        expected=view.mapping(self.game,[self.game],lambda:None)
        with patch.object(view.os,'walk',wraps=os.walk)as walk:
            self.assertEqual(view.plain_tree(self.game,lambda:None),expected)
            self.assertEqual(walk.call_count,1)
        snapshot=self.prepare()['game_root']
        records=json.loads((snapshot.parent/'READY.json').read_text())['proof']['files']
        with patch.object(view.os,'walk',wraps=os.walk)as walk:
            view.verify_snapshot(snapshot,records,lambda:None)
            self.assertEqual(walk.call_count,1)
        self.assertEqual({r['path'] for r in records},set(expected))
        self.assertEqual({r['path']:r['sha256'] for r in records},
                         {name:hashlib.sha256(path.read_bytes()).hexdigest() for name,path in expected.items()})

    def test_single_snapshot_walk_rejects_writable_and_linked_members(self):
        snapshot=self.prepare()['game_root'];file=snapshot/'eboot.bin'
        records=json.loads((snapshot.parent/'READY.json').read_text())['proof']['files']
        nested=snapshot/'dvdroot_ps4/shader'
        for path,error in ((nested,'directory must remain readonly'),(file,'file must remain readonly')):
            with self.subTest(error=error):
                mode=path.stat().st_mode&0o777
                path.chmod(mode|0o200)
                with self.assertRaisesRegex(ValueError,error):
                    view.verify_snapshot(snapshot,records,lambda:None)
                path.chmod(mode)
        alias=self.base/'hardlink';os.link(file,alias)
        with self.assertRaisesRegex(ValueError,'file has an alias'):
            view.verify_snapshot(snapshot,records,lambda:None)
        alias.unlink()
        snapshot.chmod(0o700);(snapshot/'link').symlink_to(nested,target_is_directory=True);snapshot.chmod(0o500)
        with self.assertRaisesRegex(ValueError,'owned canonical'):
            view.verify_snapshot(snapshot,records,lambda:None)

    def test_snapshot_permissions_changed_after_walk_are_rejected_by_byte_pins(self):
        snapshot=self.prepare()['game_root'];file=snapshot/'eboot.bin'
        records=json.loads((snapshot.parent/'READY.json').read_text())['proof']['files']
        tree=view.plain_tree
        def change_after_walk(*args,**kwargs):
            files=tree(*args,**kwargs)
            file.chmod(0o600)
            return files
        hashes=view.Hashes(self.gpu/'authored-hashes.json','snapshot',hasher=view.file_sha)
        with patch.object(view,'plain_tree',side_effect=change_after_walk):
            with self.assertRaisesRegex(ValueError,'file must remain readonly'):
                view.verify_snapshot(snapshot,records,lambda:None,hashes)

    def test_source_tree_symlinks_are_not_laundered(self):
        (self.game/'alias').symlink_to(self.game/'eboot.bin')
        with self.assertRaisesRegex(ValueError,'linked original'):self.prepare()
        self.assertEqual(self.clones,0)

    def test_original_mod_algorithm_tamper_refused(self):
        (self.stage/'scripts/mods.py').write_text('raise AssertionError("never execute")')
        with self.assertRaisesRegex(ValueError,'algorithm changed'):self.prepare(self.game)

    def test_original_unset_game_directory_default_is_preserved(self):
        target=self.base/'CUSA03173';self.game.rename(target);self.game=target
        self.env.pop('BB_GAME_DIR')
        result=self.prepare(self.game)
        self.assertEqual((result['game_root']/'eboot.bin').read_bytes(),(self.game/'eboot.bin').read_bytes())

    def test_original_relative_game_mod_config_and_translation_paths(self):
        config=self.base/'selected.json';config.write_text('{}')
        translation=self.base/'translation';(translation/'dvdroot_ps4/msg').mkdir(parents=True)
        (translation/'dvdroot_ps4/msg/text.bin').write_bytes(b'authored translated text')
        self.env.update(BB_GAME_DIR='../game',BB_MODS_DIR='../mods',BB_MODS_CONFIG='../selected.json',
            BB_CHINESE_SOURCE='community',BB_CHINESE_LANGUAGE='11',BB_CHINESE_TRANSLATION_DIR='../translation')
        actual=self.module().build_overlay(self.game,self.out,[('Chinese Retranslation',translation)])
        result=self.prepare(actual)
        self.assertEqual((result['game_root']/'dvdroot_ps4/msg/text.bin').read_bytes(),b'authored translated text')

    def test_community_translation_keeps_original_last_mod_precedence(self):
        normal=self.mods/'normal/dvdroot_ps4/msg';normal.mkdir(parents=True);(normal/'text.bin').write_bytes(b'normal mod text')
        chinese=self.base/'translation';(chinese/'dvdroot_ps4/msg').mkdir(parents=True)
        (chinese/'dvdroot_ps4/msg/text.bin').write_bytes(b'authored community text')
        self.env.update(BB_CHINESE_SOURCE='community',BB_CHINESE_LANGUAGE='11',BB_CHINESE_TRANSLATION_DIR=str(chinese))
        actual=self.module().build_overlay(self.game,self.out,[('normal',self.mods/'normal'),('Chinese Retranslation',chinese)])
        result=self.prepare(actual)
        self.assertEqual((result['game_root']/'dvdroot_ps4/msg/text.bin').read_bytes(),b'authored community text')
        self.assertEqual((normal/'text.bin').read_bytes(),b'normal mod text')

    def test_mod_disable_policy_uses_original_configuration(self):
        mod=self.mods/'authored/dvdroot_ps4/shader';mod.mkdir(parents=True);(mod/'example.bin').write_bytes(b'modified')
        config=self.base/'mods.json';config.write_text(json.dumps(dict(disabled=['authored'])))
        self.env['BB_MODS_CONFIG']=str(config)
        result=self.prepare(self.game)
        self.assertEqual((result['game_root']/'dvdroot_ps4/shader/example.bin').read_bytes(),b'authored base shader')

    def test_modified_cache_snapshot_is_refused_and_preserved(self):
        first=self.prepare();p=first['game_root']/'eboot.bin';p.chmod(0o600);p.write_bytes(b'changed private snapshot')
        second=self.prepare()
        self.assertNotEqual(first['game_root'],second['game_root'])
        self.assertEqual(second['report']['cache_recovery'],'source-snapshot-invalid')
        self.assertEqual((second['game_root']/'eboot.bin').read_bytes(),(self.game/'eboot.bin').read_bytes())
        self.assertEqual(p.read_bytes(),b'changed private snapshot')

    def test_source_content_change_creates_new_snapshot_and_keeps_previous(self):
        first=self.prepare();old=(first['game_root']/'eboot.bin').read_bytes()
        (self.game/'eboot.bin').write_bytes(b'new authored input')
        second=self.prepare();self.assertNotEqual(first['game_root'],second['game_root'])
        self.assertEqual((first['game_root']/'eboot.bin').read_bytes(),old)
        self.assertEqual((second['game_root']/'eboot.bin').read_bytes(),b'new authored input')

    def test_earlier_source_change_during_later_clone_prevents_ready(self):
        shader=self.game/'dvdroot_ps4/shader/example.bin'
        def mutate(source,target):
            view.clone(source,target)
            if source.name=='eboot.bin':shader.write_bytes(b'changed during later clone')
        with self.assertRaisesRegex(ValueError,'selected source contents changed'):
            self.prepare(clone_file=mutate)
        self.assertFalse(list((self.gpu/'automatic-game-inputs/source-views').glob('*/READY.json')))
        self.assertEqual(shader.read_bytes(),b'changed during later clone')

    def test_warm_snapshot_extra_file_is_refused_without_deletion(self):
        first=self.prepare();root=first['game_root'];root.chmod(0o700)
        extra=root/'unexpected.bin';extra.write_bytes(b'authored unadmitted file');root.chmod(0o500)
        second=self.prepare()
        self.assertNotEqual(first['game_root'],second['game_root'])
        self.assertFalse((second['game_root']/'unexpected.bin').exists())
        self.assertEqual(extra.read_bytes(),b'authored unadmitted file')

    def no_ready(self):
        self.assertFalse(list((self.gpu/'automatic-game-inputs/source-views').glob('*/READY.json')))

    def test_cold_hashes_each_source_once_and_each_clone_once(self):
        counts=Counter();original=view.file_sha
        def count(path,*args,**kwargs):
            counts[Path(path)]+=1;return original(path,*args,**kwargs)
        sources=[p for p in self.game.rglob('*')if p.is_file()]
        with patch.object(view,'file_sha',side_effect=count):result=self.prepare()
        for source in sources:
            self.assertEqual(counts[source],1,'initial source SHA plus final unchanged metadata')
            destination=result['game_root']/source.relative_to(self.game)
            self.assertEqual(counts[destination],1,'final complete snapshot SHA remains')
            self.assertEqual(destination.stat().st_mode&0o777,0o400)
        self.assertEqual(result['game_root'].stat().st_mode&0o777,0o500)

    def test_warm_does_not_read_any_game_or_snapshot_contents(self):
        first=self.prepare();clones=self.clones;counts=Counter();original=view.file_sha
        def count(path,*args,**kwargs):counts[Path(path)]+=1;return original(path,*args,**kwargs)
        with patch.object(view,'file_sha',side_effect=count):second=self.prepare()
        self.assertEqual(first['game_root'],second['game_root']);self.assertEqual(self.clones,clones)
        for source in self.game.rglob('*'):
            if source.is_file():
                self.assertEqual(counts[source],0)
                self.assertEqual(counts[first['game_root']/source.relative_to(self.game)],0)

    def test_same_size_change_before_clone_is_rejected_by_final_snapshot_sha(self):
        source=self.game/'eboot.bin';old=source.read_bytes();stamp=source.stat()
        def mutate(path,target):
            if path==source:
                path.write_bytes(b'X'*len(old));os.utime(path,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
            view.clone(path,target)
        with self.assertRaisesRegex(ValueError,'snapshot contents changed'):self.prepare(clone_file=mutate)
        self.no_ready()

    def test_corrupt_clone_even_with_restored_source_is_rejected(self):
        source=self.game/'eboot.bin';old=source.read_bytes()
        def mutate(path,target):
            if path==source:path.write_bytes(b'X'*len(old))
            view.clone(path,target)
            if path==source:path.write_bytes(old)
        with self.assertRaisesRegex(ValueError,'snapshot contents changed'):self.prepare(clone_file=mutate)
        self.assertEqual(source.read_bytes(),old);self.no_ready()

    def test_same_size_clone_tampering_is_rejected_by_final_snapshot_sha(self):
        def mutate(source,target):
            view.clone(source,target)
            if source.name=='eboot.bin':target.write_bytes(b'X'*target.stat().st_size)
        with self.assertRaisesRegex(ValueError,'snapshot contents changed'):self.prepare(clone_file=mutate)
        self.no_ready()

    def test_source_change_after_snapshot_validation_is_rejected_by_final_live_sha(self):
        original=view.verify_snapshot;source=self.game/'eboot.bin';old=source.read_bytes();stamp=source.stat()
        def verify(*args,**kwargs):
            original(*args,**kwargs)
            source.write_bytes(b'X'*len(old));os.utime(source,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
        with patch.object(view,'verify_snapshot',side_effect=verify):
            with self.assertRaisesRegex(ValueError,'selected source contents changed'):self.prepare()
        self.no_ready()

    def test_final_snapshot_file_set_cannot_gain_unhashed_extra_file(self):
        def add_extra(source,target):
            view.clone(source,target)
            if source.name=='eboot.bin':
                extra=target.parent/'not-in-records';extra.write_bytes(b'author extra');extra.chmod(0o400)
        with self.assertRaisesRegex(ValueError,'snapshot file set changed'):self.prepare(clone_file=add_extra)
        self.no_ready()

    def test_after_clone_source_link_and_hardlink_destination_are_refused(self):
        source=self.game/'eboot.bin';other=self.game/'other.bin';other.write_bytes(source.read_bytes())
        def replace(path,target):
            view.clone(path,target)
            if path==source:path.unlink();path.symlink_to(other.name)
        with self.assertRaisesRegex(ValueError,'linked CoW'):self.prepare(clone_file=replace)
        self.no_ready();source.unlink();source.write_bytes(other.read_bytes())
        def hardlink(path,target):os.link(path,target)
        with self.assertRaisesRegex(ValueError,'must not alias'):self.prepare(clone_file=hardlink)
        self.no_ready()

    def test_late_original_mod_selection_change_prevents_ready(self):
        actual=self.actual();original=view.verify_snapshot
        def verify(*args,**kwargs):
            original(*args,**kwargs);self.env['BB_MODS_ENABLED']='0'
        with patch.object(view,'verify_snapshot',side_effect=verify):
            with self.assertRaisesRegex(ValueError,'mod selection changed'):self.prepare(actual)
        self.no_ready()

    def test_late_mapping_change_is_rejected_even_with_equal_bytes(self):
        mod=self.mods/'authored/dvdroot_ps4/msg';mod.mkdir(parents=True);(mod/'text.bin').write_bytes(b'author mod')
        duplicate=self.game/'duplicate.bin';duplicate.write_bytes((self.game/'eboot.bin').read_bytes())
        actual=self.actual();original=view.verify_snapshot
        def verify(*args,**kwargs):
            original(*args,**kwargs);link=actual/'eboot.bin';link.unlink();link.symlink_to(duplicate)
        with patch.object(view,'verify_snapshot',side_effect=verify):
            with self.assertRaisesRegex(ValueError,'mapping changed'):self.prepare(actual)
        self.no_ready()


if __name__=='__main__':unittest.main()
