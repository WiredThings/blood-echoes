"""Authored scheduling proofs; no game, native compiler or Metal admission."""
from pathlib import Path
import hashlib,json,os,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import module_product_schedule as schedule

class Products(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name).resolve()
        self.root=self.base/('a'*64);self.root.mkdir()
        self.source=self.base/'source';self.source.mkdir();self.source.chmod(0o500)
        self.catalog=self.base/'catalog.json';self.catalog.write_text('{"author":"catalog"}')
        self.uid='b'*64;self.case=self.root/('module-'+self.uid+'-'+'c'*16)
        inp=self.case/'input';out=self.case/'output';inp.mkdir(parents=True);out.mkdir()
        packet=dict(walker=None,walker_bytes=0)
        for name in ('code','profile','spec','flat','expected_spirv'):
            path=inp/(name+'.bin');raw=('author '+name).encode();path.write_bytes(raw)
            packet[name]=dict(path=str(path),name=path.name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw))
        self.packet=inp/'packet.json';self.packet.write_text(json.dumps(packet))
        (out/'result.json').write_text('{"author":"checked separately"}');(out/'module.spv').write_bytes(b'author SPV')
        self.entry=dict(packet=str(self.packet),packet_sha256=hashlib.sha256(self.packet.read_bytes()).hexdigest(),receipt=str(out/'result.json'),spirv=str(out/'module.spv'))
        self.history=True;self.query=patch.object(schedule,'query',return_value=dict(author='journal'));self.query.start()
        self.unchanged=patch.object(schedule,'unchanged',side_effect=lambda *args:self.history);self.unchanged.start()
        self.addCleanup(self.query.stop);self.addCleanup(self.unchanged.stop)
    def tearDown(self):self.source.chmod(0o700);self.tmp.cleanup()
    def create(self):return schedule.ModuleProducts(root=self.root,source=self.source,compiler='a'*64,catalog=self.catalog,check=lambda:None)
    def registered(self):
        first=self.create();first.record(self.uid,self.entry);self.assertTrue(first.publish())
        return self.create()
    def test_only_previously_source_validated_exact_product_can_skip_extraction(self):
        self.assertIsNone(self.create().packet(self.uid,self.entry))
        next=self.registered();self.assertIsNotNone(next.packet(self.uid,self.entry));self.assertEqual(next.hits,1)
        self.assertIsNone(next.packet('d'*64,self.entry));changed={**self.entry,'packet_sha256':'d'*64}
        self.assertIsNone(next.packet(self.uid,changed))
    def test_partial_unrecorded_and_new_capture_inventory_remain_on_original_path(self):
        first=self.create();self.assertFalse(first.publish());next=self.registered()
        inventory=self.root/('companion-inventory-'+'1'*24);inventory.mkdir();(inventory/'result.json').write_text('new owned capture')
        (self.root/'stage-links-123.jsonl').write_text('new links');(self.root/'recipe-links-123.jsonl').write_text('new recipes');(self.root/'report.json').write_text('new report')
        resumed=self.create();self.assertIsNotNone(resumed.packet(self.uid,self.entry))
        self.assertIsNone(resumed.packet('e'*64,self.entry))
    def test_actual_packet_or_frozen_input_change_is_rejected_per_product(self):
        for path in (self.packet,self.case/'input/code.bin'):
            self.registered();old=path.read_bytes();path.write_bytes(b'changed')
            with self.assertRaises(ValueError):self.create().packet(self.uid,self.entry)
            path.write_bytes(old)
    def test_catalog_change_refuses_prior_source_proof(self):
        self.registered();self.catalog.write_bytes(b'changed catalog')
        self.assertIsNone(self.create().packet(self.uid,self.entry))
    def test_unrelated_product_or_report_does_not_require_a_whole_cache_pass(self):
        self.registered();other=self.root/('module-'+'d'*64+'-'+'e'*16);other.mkdir()
        (other/'unrelated-broken-product').write_bytes(b'bad unrelated data')
        with patch('os.walk',side_effect=AssertionError('whole cache enumeration')):
            next=self.create();self.assertIsNotNone(next.packet(self.uid,self.entry))
            next.record(self.uid,self.entry);self.assertTrue(next.publish())
    def test_history_loss_or_writable_source_does_not_authorize_shortcut(self):
        self.registered();self.history=False;self.assertIsNone(self.create().packet(self.uid,self.entry))
        self.history=True;self.source.chmod(0o700);self.assertIsNone(self.create().packet(self.uid,self.entry))
    def test_source_change_during_use_refuses_publication(self):
        next=self.registered();self.assertIsNotNone(next.packet(self.uid,self.entry));next.record(self.uid,self.entry)
        self.history=False
        with self.assertRaisesRegex(ValueError,'source changed'):next.publish()
    def test_changed_frozen_bytes_after_initial_proof_are_still_checked(self):
        next=self.registered();(self.case/'input/spec.bin').write_bytes(b'changed after proof')
        with self.assertRaises(ValueError):next.packet(self.uid,self.entry)
    def test_no_reference_into_skipped_inventory_or_foreign_root_is_accepted(self):
        next=self.registered();wrong={**self.entry,'packet':str(self.root/('companion-inventory-'+'1'*24)/'input/packet.json')}
        self.assertIsNone(next.identity(wrong));wrong={**self.entry,'receipt':str(self.base/'outside.json')}
        self.assertIsNone(next.identity(wrong))
    def native_seed(self):
        p=self.create();current=dict(full_spec='spec-A',compiler='a'*64)
        paths=[self.packet,self.case/'output/result.json',self.case/'output/module.spv',self.case/'input/spec.bin']
        attempt=p.begin_native('author-successful-contract',self.entry,current,paths)
        self.assertIsNotNone(attempt);self.assertTrue(p.record_native(attempt));self.assertTrue(p.publish())
        return current,paths
    def test_same_source_epoch_is_checked_once_and_closed_before_publication(self):
        current,_=self.native_seed();p=self.create()
        with patch.object(schedule,'unchanged',side_effect=lambda *args:self.history)as history:
            for _ in range(43):self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
            self.assertEqual(history.call_count,1)
            self.assertTrue(p.publish());self.assertEqual(history.call_count,2)
            self.history=False
            self.assertFalse(p.reuse_native('author-successful-contract',self.entry,current))
            self.assertEqual(history.call_count,3)
    def test_source_change_after_batched_reuse_refuses_publication(self):
        current,_=self.native_seed();p=self.create()
        self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
        self.history=False
        # The phase may consume previously checked frozen bytes, but cannot
        # publish/return a ready result after source continuity is lost.
        self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
        with self.assertRaisesRegex(ValueError,'source changed'):p.publish()
        self.assertFalse(p.reuse_native('author-successful-contract',self.entry,current))
    def test_source_failure_without_a_new_epoch_is_retried_and_epochs_are_independent(self):
        p=self.create();origin=dict(source=str(self.source),catalog=p.catalog_sha,journal=dict(epoch=1))
        with patch.object(schedule,'unchanged',side_effect=[False,True,True])as history:
            self.assertFalse(p._same_origin(origin));self.assertTrue(p._same_origin(origin))
            self.assertTrue(p._same_origin(origin));self.assertEqual(history.call_count,2)
            self.assertTrue(p._same_origin(dict(origin,journal=dict(epoch=2))))
            self.assertEqual(history.call_count,3)
            self.assertTrue(p._same_origin(origin))
            self.assertEqual(history.call_count,3)
    def test_obsolete_refused_epoch_coalesces_only_misses_after_a_fresh_checkpoint(self):
        current,paths=self.native_seed();p=self.create()
        with patch.object(schedule,'unchanged',return_value=False)as history:
            self.assertFalse(p.reuse_native('author-successful-contract',self.entry,current))
            # The original complete validator obtains a new source checkpoint.
            with patch.object(schedule,'query',return_value=dict(author='fresh-journal')):
                attempt=p.begin_native('author-successful-contract',self.entry,current,paths)
            self.assertIsNotNone(attempt)
            for _ in range(42):self.assertFalse(p.reuse_native('author-successful-contract',self.entry,current))
            self.assertEqual(history.call_count,1)
            self.assertEqual(p.native_hits,0)
            # No new native proof appears before complete validation succeeds.
            self.assertFalse(p.native_verified)
            p.publish();self.assertEqual(history.call_count,2)
            self.assertFalse(p.reuse_native('author-successful-contract',self.entry,current))
            self.assertEqual(history.call_count,3)
    def test_refused_hint_retries_when_fresh_checkpoint_is_missing_or_identical(self):
        for token in [None,dict(epoch=1)]:
            p=self.create();origin=dict(source=str(self.source),catalog=p.catalog_sha,journal=dict(epoch=1))
            with patch.object(schedule,'unchanged',side_effect=[False,True])as history:
                self.assertFalse(p._same_origin(origin))
                with patch.object(schedule,'query',return_value=token):p._origin()
                self.assertTrue(p._same_origin(origin));self.assertEqual(history.call_count,2)
    def test_refused_old_epoch_never_hides_a_different_epoch(self):
        p=self.create();origin=dict(source=str(self.source),catalog=p.catalog_sha,journal=dict(epoch=1))
        with patch.object(schedule,'unchanged',side_effect=[False,True])as history:
            self.assertFalse(p._same_origin(origin))
            with patch.object(schedule,'query',return_value=dict(epoch=3)):p._origin()
            self.assertFalse(p._same_origin(origin))
            self.assertTrue(p._same_origin(dict(origin,journal=dict(epoch=2))))
            self.assertEqual(history.call_count,2)
    def test_native_contract_warm_reuse_skips_reads_not_input_identity(self):
        current,paths=self.native_seed();p=self.create()
        with patch.object(schedule,'checked_bytes',side_effect=AssertionError('known frozen payload reread')):
            self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
        self.assertFalse(p.reuse_native('author-successful-contract',self.entry,dict(current,full_spec='spec-B')))
        self.assertFalse(p.reuse_native('author-successful-contract',dict(self.entry,receipt_sha256='f'*64),current))
    def test_changed_or_linked_native_dependency_falls_back_per_product(self):
        current,paths=self.native_seed();path=paths[-1];raw=path.read_bytes();s=path.stat()
        path.write_bytes(b'changed same-size'.ljust(len(raw),b'x')[:len(raw)]);os.utime(path,ns=(s.st_atime_ns,s.st_mtime_ns))
        self.assertFalse(self.create().reuse_native('author-successful-contract',self.entry,current))
        path.unlink();path.symlink_to(self.case/'input/code.bin')
        self.assertFalse(self.create().reuse_native('author-successful-contract',self.entry,current))
    def test_change_between_full_validation_and_publication_cannot_be_recorded(self):
        p=self.create();current=dict(spec='A');paths=[self.packet,self.case/'output/module.spv']
        attempt=p.begin_native('author-successful-contract',self.entry,current,paths)
        paths[-1].write_bytes(b'changed after semantic check')
        self.assertFalse(p.record_native(attempt));self.assertFalse(p.publish())
    def test_native_A_AB_B_A_keeps_unselected_proofs_and_unrelated_files(self):
        current,paths=self.native_seed();b=dict(current,full_spec='B');p=self.create()
        self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
        self.assertTrue(p.record_native(p.begin_native('author-successful-contract',self.entry,b,paths)));self.assertTrue(p.publish())
        p=self.create();self.assertTrue(p.reuse_native('author-successful-contract',self.entry,b));self.assertTrue(p.publish())
        (self.root/'unrelated-new-module').write_bytes(b'new capture, not a dependency')
        self.assertTrue(self.create().reuse_native('author-successful-contract',self.entry,current))
    def test_native_reuse_requires_continuous_source_until_phase_end(self):
        current,_=self.native_seed();p=self.create();self.assertTrue(p.reuse_native('author-successful-contract',self.entry,current))
        self.history=False
        with self.assertRaisesRegex(ValueError,'source changed'):p.publish()
        self.assertFalse(self.create().reuse_native('author-successful-contract',self.entry,current))
    def test_output_directory_membership_remains_part_of_original_contract(self):
        current,_=self.native_seed()
        (self.case/'output/unexpected.bin').write_bytes(b'extra output')
        self.assertFalse(self.create().reuse_native('author-successful-contract',self.entry,current))
    def test_directory_change_during_full_validation_cannot_be_recorded(self):
        p=self.create();current=dict(spec='A');attempt=p.begin_native('author-successful-contract',self.entry,current,[self.packet,self.case/'output/module.spv'])
        (self.case/'output/unexpected.bin').write_bytes(b'extra output')
        self.assertFalse(p.record_native(attempt))
    def legacy_entry(self,*,other_state=False,other_compiler=False):
        import shutil
        state=self.base/'state';new=state/'gui-gpu-local-aot-101/automatic-game-inputs'/('a'*64)
        new.mkdir(parents=True);self.root=new
        old=(self.base/'other-state'if other_state else state)/'gui-gpu-local-aot-100/arm64-native-v1/automatic-game-inputs'/('d'*64 if other_compiler else'a'*64)
        case=old/self.case.name;shutil.copytree(self.case,case)
        entry=dict(self.entry,packet=str(case/'input/packet.json'),receipt=str(case/'output/result.json'),spirv=str(case/'output/module.spv'))
        return entry,[entry['packet'],entry['receipt'],entry['spirv']]
    def test_registered_same_compiler_legacy_generic_contract_keeps_real_paths(self):
        entry,paths=self.legacy_entry();current=dict(spec='A');p=self.create()
        attempt=p.begin_native('generic-module',entry,current,paths);self.assertIsNotNone(attempt)
        self.assertTrue(p.record_native(attempt));self.assertTrue(p.publish())
        self.assertTrue(self.create().reuse_native('generic-module',entry,current))
        Path(entry['spirv']).write_bytes(b'changed legacy output')
        self.assertFalse(self.create().reuse_native('generic-module',entry,current))
    def test_legacy_different_state_root_is_not_a_native_proof_scope(self):
        entry,paths=self.legacy_entry(other_state=True)
        self.assertIsNone(self.create().begin_native('generic-module',entry,dict(spec='A'),paths))
    def test_legacy_different_compiler_is_not_a_native_proof_scope(self):
        entry,paths=self.legacy_entry(other_compiler=True)
        self.assertIsNone(self.create().begin_native('generic-module',entry,dict(spec='A'),paths))
    def test_symlink_or_hardlink_in_product_set_never_grants_byte_proof(self):
        self.registered();p=self.case/'input/code.bin';old=p.read_bytes();outside=self.base/'outside';outside.write_bytes(old)
        p.unlink();p.symlink_to(outside)
        with self.assertRaises(ValueError):self.create().packet(self.uid,self.entry)
        p.unlink();p.write_bytes(old);os.link(p,self.base/'extra-link')
        with self.assertRaises(ValueError):self.create().packet(self.uid,self.entry)

class SelectedLeaves(Products):
    def setUp(self):
        super().setUp();self.source.chmod(0o700)
        (self.source/'sce_sys').mkdir();sfo=self.source/'sce_sys/param.sfo';sfo.write_bytes(b'authored game identity')
        package=self.source/'shader.bin';package.write_bytes(b'authored unchanged shader container')
        sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
        self.game=dict(TITLE_ID='CUSA03173',APP_VER='01.09',sfo_sha256=sha(sfo))
        self.packages=[dict(path='shader.bin',kind='shader',debug=False,sha256=sha(package))]
        proof=dict(title_id=self.game['TITLE_ID'],app_ver=self.game['APP_VER'],sfo_sha256=self.game['sfo_sha256'],
            container_path='shader.bin',container_sha256=sha(package),entry_name='owned',entry_sha256='1'*64,
            code_offset=0,code_bytes=16,code_sha256='2'*64,code_prefix_verified=True)
        packet=json.loads(self.packet.read_text());packet['source_provenance']=proof;self.packet.write_text(json.dumps(packet))
        self.entry['packet_sha256']=sha(self.packet)
        for p in(sfo,package):p.chmod(0o400)
        self.source.chmod(0o500);self.write_catalog()
    def write_catalog(self):
        self.catalog.write_text(json.dumps(dict(game_root=str(self.source),game_identity=self.game,packages=self.packages)))
    def test_resource_mod_view_switch_and_return_reuse_unchanged_source(self):
        import shutil
        self.registered();original=self.source;other=self.base/'mod-B';shutil.copytree(original,other)
        other.chmod(0o700);(other/'unrelated-texture.bin').write_bytes(b'resource Mod B');(other/'unrelated-texture.bin').chmod(0o400);other.chmod(0o500)
        try:
            self.source=other;self.write_catalog();p=self.create();self.assertIsNotNone(p.packet(self.uid,self.entry));self.assertEqual(p.leaf_hits,1);p.record(self.uid,self.entry);self.assertTrue(p.publish())
            self.source=original;self.write_catalog();self.assertIsNotNone(self.create().packet(self.uid,self.entry))
        finally:self.source=original;other.chmod(0o700)
    def test_unrelated_catalog_rows_do_not_repeat_original_container_extraction(self):
        self.registered();self.packages.append(dict(path='another.bin',kind='shader',debug=False,sha256='3'*64));self.write_catalog()
        self.assertIsNotNone(self.create().packet(self.uid,self.entry))
    def test_selected_leaves_do_not_query_unrelated_whole_tree_history(self):
        with patch.object(schedule,'query',side_effect=AssertionError('unnecessary whole-tree query')):
            self.registered();p=self.create();self.assertIsNotNone(p.packet(self.uid,self.entry));p.record(self.uid,self.entry);self.assertTrue(p.publish())
    def test_relevant_source_must_match_actual_bytes_and_selected_catalog(self):
        self.registered();self.packages[0]['sha256']='3'*64;self.write_catalog();self.assertIsNone(self.create().packet(self.uid,self.entry))
        self.packages[0]['sha256']=json.loads(self.packet.read_text())['source_provenance']['container_sha256'];self.write_catalog()
        package=self.source/'shader.bin';package.chmod(0o600);package.write_bytes(b'changed outside frontend');package.chmod(0o400)
        self.assertIsNone(self.create().packet(self.uid,self.entry))
    def test_history_loss_uses_current_leaf_checks_not_whole_tree_proof(self):
        self.registered();self.history=False;p=self.create();self.assertIsNotNone(p.packet(self.uid,self.entry));p.record(self.uid,self.entry);self.assertTrue(p.publish())
    def test_unrelated_change_during_reuse_does_not_invalidate_selected_leaves(self):
        self.registered();p=self.create();self.assertIsNotNone(p.packet(self.uid,self.entry));p.record(self.uid,self.entry)
        self.history=False;self.assertTrue(p.publish())
    def test_selected_source_change_during_reuse_refuses_publication(self):
        self.registered();p=self.create();self.assertIsNotNone(p.packet(self.uid,self.entry));p.record(self.uid,self.entry)
        package=self.source/'shader.bin';package.chmod(0o600);package.write_bytes(b'changed during reuse');package.chmod(0o400)
        with self.assertRaisesRegex(ValueError,'changed'):p.publish()
    def seed_generic_native(self):
        p=self.create();current=dict(spec='actual-selected-spec',compiler='a'*64)
        paths=[self.packet,self.case/'output/result.json',self.case/'output/module.spv',self.case/'input/spec.bin']
        proof=json.loads(self.packet.read_text())['source_provenance']
        attempt=p.begin_native('generic-module',self.entry,current,paths,source_proof=proof)
        self.assertIsNotNone(attempt);self.assertTrue(p.record_native(attempt));self.assertTrue(p.publish())
        return current
    def test_generic_native_proof_reuses_across_unrelated_catalog_changes(self):
        current=self.seed_generic_native();self.packages.append(dict(path='unrelated.bin',kind='shader',debug=False,sha256='3'*64));self.write_catalog()
        self.history=False;p=self.create();self.assertTrue(p.reuse_native('generic-module',self.entry,current));self.assertTrue(p.publish())
    def test_generic_native_proof_uses_actual_selected_source_after_view_move(self):
        import shutil
        current=self.seed_generic_native();original=self.source;other=self.base/'another-source';shutil.copytree(original,other)
        try:
            self.source=other;self.write_catalog();p=self.create();self.assertTrue(p.reuse_native('generic-module',self.entry,current));self.assertTrue(p.publish())
            package=self.source/'shader.bin';package.chmod(0o600);package.write_bytes(b'changed code container');package.chmod(0o400)
            self.assertFalse(self.create().reuse_native('generic-module',self.entry,current))
        finally:self.source=original;other.chmod(0o700)
    def test_generic_native_source_change_before_publication_is_not_hidden(self):
        current=self.seed_generic_native();p=self.create();self.assertTrue(p.reuse_native('generic-module',self.entry,current))
        package=self.source/'shader.bin';package.chmod(0o600);package.write_bytes(b'changed during native reuse');package.chmod(0o400)
        with self.assertRaisesRegex(ValueError,'changed'):p.publish()
    def test_source_alias_or_writable_leaf_cannot_supply_generic_native_proof(self):
        current=self.seed_generic_native();package=self.source/'shader.bin';package.chmod(0o600)
        self.assertFalse(self.create().reuse_native('generic-module',self.entry,current))
        package.chmod(0o400);os.link(package,self.base/'source-hardlink')
        self.assertFalse(self.create().reuse_native('generic-module',self.entry,current))
    def test_oversized_source_is_refused_before_hashing(self):
        current=self.seed_generic_native();package=self.source/'shader.bin';package.chmod(0o600)
        with package.open('r+b')as stream:stream.truncate(schedule.LIMIT+1)
        package.chmod(0o400);p=self.create()
        with patch.object(schedule,'file_sha',side_effect=AssertionError('oversized source hashed')):
            self.assertFalse(p.reuse_native('generic-module',self.entry,current))
    # The inherited legacy-only checks assert a different fallback contract.
    def test_catalog_change_refuses_prior_source_proof(self):
        self.registered();self.catalog.write_bytes(b'changed catalog')
        with self.assertRaises(ValueError):self.create().packet(self.uid,self.entry)
    def test_history_loss_or_writable_source_does_not_authorize_shortcut(self):
        self.registered();self.source.chmod(0o700);self.assertIsNone(self.create().packet(self.uid,self.entry))
    def test_source_change_during_use_refuses_publication(self):
        self.test_selected_source_change_during_reuse_refuses_publication()

if __name__=='__main__':unittest.main(verbosity=2)
