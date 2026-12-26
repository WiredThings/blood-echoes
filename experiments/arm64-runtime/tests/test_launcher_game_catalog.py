"""Automatic orchestration controls; authored sources, no private game data."""
from pathlib import Path
import hashlib, json, sys, tempfile, unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import launcher_game_catalog as catalog


def authored_capture_ready(output, identity, *, game_root=None, index=''):
    for name in catalog.CAPTURE_FILES:
        path=output/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text('{}')
    (output/'catalog.json').write_text(json.dumps(dict(game_root=game_root) if game_root is not None else {})+'\n')
    (output/'static-program-index.jsonl').write_text(index)
    catalog.write_json(output/'READY.json',dict(schema=1,identity=identity,status='indexed',
        files=catalog.output_receipt(output),resource_audit='explicit-only',
        resources=catalog.CAPTURE_ONLY_RESOURCES,complete_pso_claim=False))


class AutomaticCatalogue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name).resolve()
        self.project = self.base / 'prototype'; self.project.mkdir()
        self.gpu = self.project / 'state/gpu'; self.gpu.mkdir(parents=True)
        self.game = self.base / 'game'; self.game.mkdir()
        (self.game / 'game.bin').write_bytes(b'authored static source')
        self.source = self.base / 'source'; self.source.mkdir()
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def runner(self, path, check):
        check(); request = json.loads(path.read_text()); self.calls.append(request)
        authored_capture_ready(Path(request['output']),request['identity'],game_root=request['game_root'])

    def prepare(self, **kw):
        with patch.object(catalog, 'scanner_identity', return_value='b' * 64):
            return catalog.prepare(project=self.project, gpu_root=self.gpu, game_root=self.game,
                source_root=self.source, cohort=kw.pop('cohort', 'a' * 64),
                runner=kw.pop('runner', self.runner), **kw)

    def test_empty_install_indexes_without_existing_gpu_cache(self):
        result = self.prepare()
        self.assertEqual(result['report']['status'], 'indexed')
        self.assertTrue(result['index'].exists())
        self.assertTrue(result['report']['default_enabled'])
        self.assertFalse(result['report']['full_pso_claim'])
        self.assertIs(self.calls[0]['resource_audit'], False)

    def test_new_catalogue_reuses_original_snapshot_byte_proof_without_rereading_game(self):
        from test_launcher_source_view import SourceView
        authored=SourceView();authored.setUp();self.addCleanup(authored.tearDown)
        with authored.history():
            selected=authored.prepare();game=selected['game_root'];original=catalog.file_sha
            def no_source_read(path,*args):
                self.assertFalse(Path(path).is_relative_to(game),'verified snapshot reread by catalogue')
                return original(path,*args)
            with patch.object(catalog,'scanner_identity',return_value='b'*64),patch.object(catalog,'file_sha',side_effect=no_source_read):
                result=catalog.prepare(project=authored.project,gpu_root=authored.gpu,game_root=game,
                    source_root=self.source,cohort='a'*64,runner=self.runner)
            self.assertEqual(result['report']['source_hashes']['hashed_files'],0)
            self.assertTrue(result['report']['source_hashes']['journal_reused'])
            self.assertEqual(len(self.calls),1)

    def test_registered_snapshot_lost_history_rechecks_members_and_stamps_not_unchanged_bytes(self):
        from test_launcher_source_view import SourceView
        authored=SourceView();authored.setUp();self.addCleanup(authored.tearDown)
        import startup_change_journal as journal
        with authored.history():
            selected=authored.prepare();game=selected['game_root'];cache=authored.gpu/'automatic-game-inputs'
            self.assertIsNotNone(catalog.registered_snapshot_hashes(game,cache,lambda:None))
            with patch.object(journal,'unchanged',return_value=False):
                original=catalog.file_sha
                def no_unchanged_source_read(path,*args):
                    self.assertFalse(Path(path).is_relative_to(game),'unchanged registered bytes reread')
                    return original(path,*args)
                with patch.object(catalog,'file_sha',side_effect=no_unchanged_source_read):
                    hint=catalog.registered_snapshot_hashes(game,cache,lambda:None)
                    worker_inventory=catalog.source_inventory(game)
                self.assertIsNotNone(hint);self.assertFalse(hint.journal_valid)
                self.assertEqual(worker_inventory,sorted((dict(path=str(Path(name).relative_to(game)),sha256=row['sha256'],bytes=row['bytes'])for name,row in hint.seen.items()),key=lambda row:row['path']))
                added=game/'unexpected';game.chmod(0o700);added.write_bytes(b'new member');added.chmod(0o400);game.chmod(0o500)
                self.assertIsNone(catalog.registered_snapshot_hashes(game,cache,lambda:None))
                game.chmod(0o700);added.unlink();game.chmod(0o500)
            ready=game.parent/'READY.json';old=ready.read_bytes();value=json.loads(old);value['proof']['files'][0]['sha256']='0'*64;ready.write_text(json.dumps(value))
            self.assertIsNone(catalog.registered_snapshot_hashes(game,cache,lambda:None));self.assertNotEqual(old,ready.read_bytes())

    def test_registered_snapshot_receipt_is_held_once_without_hash_read_hash_reopens(self):
        from test_launcher_source_view import SourceView
        authored=SourceView();authored.setUp();self.addCleanup(authored.tearDown)
        with authored.history():
            selected=authored.prepare();game=selected['game_root'];ready=game.parent/'READY.json'
            original_hash=catalog.file_sha;original_text=Path.read_text
            def no_receipt_hash(path,*args):
                self.assertNotEqual(Path(path),ready,'snapshot receipt reopened for a redundant hash')
                return original_hash(path,*args)
            def no_receipt_reopen(path,*args,**kwargs):
                self.assertNotEqual(Path(path),ready,'decoded JSON reopened after validation')
                return original_text(path,*args,**kwargs)
            with patch.object(catalog,'file_sha',side_effect=no_receipt_hash),patch.object(Path,'read_text',new=no_receipt_reopen):
                result=catalog.registered_snapshot_hashes(game,authored.gpu/'automatic-game-inputs',lambda:None)
            self.assertIsNotNone(result)

    def test_held_receipt_rejects_bounds_links_and_replacement_during_read(self):
        path=self.base/'receipt.json';raw=b'{"verified":true}';path.write_bytes(raw)
        self.assertEqual(catalog._receipt_bytes(path,len(raw),lambda:None),raw)
        with self.assertRaises(ValueError):catalog._receipt_bytes(path,len(raw)-1,lambda:None)
        link=self.base/'receipt-link';link.symlink_to(path)
        with self.assertRaises(ValueError):catalog._receipt_bytes(link,1024,lambda:None)
        original_read=catalog.os.read;changed=False
        def replaced(fd,size):
            nonlocal changed
            value=original_read(fd,size)
            if not changed:
                changed=True;other=self.base/'replacement.json';other.write_bytes(raw);catalog.os.replace(other,path)
            return value
        with patch.object(catalog.os,'read',side_effect=replaced),self.assertRaisesRegex(ValueError,'changed during read'):
            catalog._receipt_bytes(path,1024,lambda:None)

    def test_identical_mod_bytes_reuse_catalogue_with_its_proven_readonly_source_root(self):
        from test_launcher_source_view import SourceView
        authored=SourceView();authored.setUp();self.addCleanup(authored.tearDown)
        with authored.history(),patch.object(catalog,'scanner_identity',return_value='b'*64):
            first=authored.prepare(clone_file=authored.clone)
            def prepare(game):return catalog.prepare(project=authored.project,gpu_root=authored.gpu,game_root=game,source_root=self.source,cohort='a'*64,runner=self.runner)
            registered=prepare(first['game_root'])
            mod=authored.mods/'same/dvdroot_ps4/shader';mod.mkdir(parents=True);(mod/'example.bin').write_bytes((authored.game/'dvdroot_ps4/shader/example.bin').read_bytes())
            second=authored.prepare();self.assertNotEqual(first['game_root'],second['game_root'])
            current=prepare(second['game_root'])
            self.assertEqual(current['generation'],registered['generation']);self.assertEqual(current['game_root'],first['game_root']);self.assertEqual(len(self.calls),1)
            self.assertTrue(current['report']['source_view_reused_by_complete_byte_identity'])
            self.assertEqual(current['report']['selected_game_root'],str(second['game_root']))
            old=first['game_root']/'eboot.bin';old.chmod(0o600);old.write_bytes(b'bad old source');old.chmod(0o400)
            repaired=prepare(second['game_root']);self.assertNotEqual(repaired['generation'],registered['generation']);self.assertEqual(repaired['game_root'],second['game_root'])
            self.assertEqual(len(self.calls),2);self.assertEqual(old.read_bytes(),b'bad old source')

    def test_warm_start_revalidates_outputs_and_skips_decoder(self):
        first = self.prepare(); second = self.prepare()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(second['report']['status'], 'reused')
        self.assertEqual(first['generation'], second['generation'])

    def test_change_addition_and_removal_each_invalidate(self):
        previous = self.prepare()
        for action in ('change', 'add', 'remove'):
            if action == 'change': (self.game / 'game.bin').write_bytes(b'changed source')
            elif action == 'add': (self.game / 'new.bin').write_bytes(b'new source')
            else: (self.game / 'new.bin').unlink()
            current = self.prepare()
            self.assertNotEqual(previous['identity'], current['identity'])
            self.assertTrue(previous['index'].exists())
            previous = current

    def test_compatible_exact_generation_reused_when_current_pointer_is_another_mod(self):
        first=self.prepare();path=self.game/'game.bin';raw=path.read_bytes()
        path.write_bytes(b'another selected resource');self.prepare();path.write_bytes(raw)
        with patch.object(catalog,'scanner_identity',return_value='c'*64),patch.object(catalog,'legacy_scanners',return_value=['b'*64]):
            result=catalog.prepare(project=self.project,gpu_root=self.gpu,game_root=self.game,source_root=self.source,cohort='a'*64,runner=lambda *a: self.fail('unchanged compatible selected source was decoded'))
        self.assertEqual(result['generation'],first['generation']);self.assertEqual(result['report']['status'],'reused')
        self.assertEqual(result['report']['scanner_identity'],'b'*64);self.assertEqual(result['report']['scheduler_identity'],'c'*64)
        self.assertEqual(len(self.calls),2)
    def test_compatible_scanner_resolution_runs_once_for_both_exact_lookup_stages(self):
        first=self.prepare();path=self.game/'game.bin';raw=path.read_bytes()
        path.write_bytes(b'another selected resource');self.prepare();path.write_bytes(raw)
        with patch.object(catalog,'scanner_identity',return_value='c'*64),patch.object(catalog,'legacy_scanners',return_value=['b'*64])as resolve:
            result=catalog.prepare(project=self.project,gpu_root=self.gpu,game_root=self.game,source_root=self.source,cohort='a'*64,runner=lambda *a:self.fail('compatible selected source decoded'))
        self.assertEqual(resolve.call_count,1);self.assertEqual(result['generation'],first['generation'])
    def test_compatible_generation_lookup_does_not_hide_changed_source(self):
        first=self.prepare();(self.game/'game.bin').write_bytes(b'changed selected source')
        with patch.object(catalog,'scanner_identity',return_value='c'*64),patch.object(catalog,'legacy_scanners',return_value=['b'*64]):
            result=catalog.prepare(project=self.project,gpu_root=self.gpu,game_root=self.game,source_root=self.source,cohort='a'*64,runner=self.runner)
        self.assertNotEqual(result['generation'],first['generation']);self.assertEqual(result['report']['status'],'indexed')
        self.assertEqual(result['report']['scanner_identity'],'c'*64);self.assertEqual(len(self.calls),2)
    def test_compatible_generation_lookup_rejects_corrupt_output(self):
        first=self.prepare();path=self.game/'game.bin';raw=path.read_bytes()
        path.write_bytes(b'another selected resource');self.prepare();path.write_bytes(raw)
        (first['generation']/'static-program-index.jsonl').write_text('changed metadata')
        with patch.object(catalog,'scanner_identity',return_value='c'*64),patch.object(catalog,'legacy_scanners',return_value=['b'*64]):
            result=catalog.prepare(project=self.project,gpu_root=self.gpu,game_root=self.game,source_root=self.source,cohort='a'*64,runner=self.runner)
        self.assertNotEqual(result['generation'],first['generation']);self.assertEqual(result['report']['status'],'indexed')
        self.assertEqual(result['report']['cache_recovery'],'legacy-static-metadata-invalid')
        self.assertEqual((first['generation']/'static-program-index.jsonl').read_text(),'changed metadata')

    def test_option_cohort_kept_separate_from_static_source_identity(self):
        first = self.prepare(); second = self.prepare(cohort='c' * 64)
        self.assertEqual(first['identity'], second['identity'])
        self.assertNotEqual(first['cohort'], second['cohort'])
        self.assertEqual(len(self.calls), 1)

    def test_content_change_with_preserved_size_and_mtime_invalidates(self):
        import os
        first = self.prepare(); p = self.game / 'game.bin'; s = p.stat()
        raw = p.read_bytes(); p.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
        os.utime(p, ns=(s.st_atime_ns, s.st_mtime_ns))
        self.assertNotEqual(first['identity'], self.prepare()['identity'])

    def test_output_tampering_refused_without_overwrite(self):
        first = self.prepare(); first['index'].write_text('tampered\n')
        second=self.prepare()
        self.assertNotEqual(first['generation'],second['generation'])
        self.assertIn('-retry-',second['generation'].name)
        self.assertEqual(second['report']['cache_recovery'],'static-metadata-invalid')
        self.assertEqual(first['index'].read_text(), 'tampered\n')
        self.assertEqual(len(self.calls), 2)

    def test_source_file_and_directory_links_refused(self):
        link = self.game / 'link'; link.symlink_to(self.game / 'game.bin')
        with self.assertRaisesRegex(ValueError, 'linked'):
            self.prepare()
        link.unlink(); link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'canonical'):
            self.prepare()
        self.assertEqual(self.calls, [])

    def test_formal_state_root_refused(self):
        with self.assertRaisesRegex(ValueError, 'isolated selected'):
            catalog.prepare(project=self.project, gpu_root=self.project, game_root=self.game,
                source_root=self.source, cohort='a' * 64, runner=self.runner)

    def test_failed_worker_cannot_publish_success_and_retry_reused(self):
        def fail(request, check):
            raise RuntimeError('authored interruption')
        with self.assertRaisesRegex(RuntimeError, 'authored interruption'):
            self.prepare(runner=fail)
        second = self.prepare(); third = self.prepare()
        self.assertIn('-retry-', second['generation'].name)
        self.assertEqual(third['generation'], second['generation'])
        self.assertEqual(third['report']['status'], 'reused')

    def test_missing_ready_is_failure(self):
        with self.assertRaisesRegex(ValueError, 'did not publish'):
            self.prepare(runner=lambda request, check: None)

    def test_protection_stops_before_worker(self):
        def stop(): raise RuntimeError('authored severe pressure')
        with self.assertRaisesRegex(RuntimeError, 'severe pressure'):
            self.prepare(check=stop)
        self.assertEqual(self.calls, [])

    def test_no_sources_or_existing_caches_are_modified(self):
        old = self.gpu / 'existing-cache'; old.write_bytes(b'keep')
        before = catalog.source_inventory(self.game)
        self.prepare()
        self.assertEqual(before, catalog.source_inventory(self.game))
        self.assertEqual(old.read_bytes(), b'keep')

    def test_real_existing_decoders_publish_authored_static_index(self):
        import contextlib, io, struct
        from test_game_shader_catalog import sfo, binder, wrap
        from test_gnm_shader_metadata import fixture
        (self.game / 'sce_sys').mkdir()
        (self.game / 'sce_sys/param.sfo').write_bytes(sfo())
        shader = self.game / 'dvdroot_ps4/shader'; shader.mkdir(parents=True)
        (shader / 'authored.shaderbnd.dcx').write_bytes(wrap(binder(fixture(4))))
        material = self.game / 'dvdroot_ps4/mtd'; material.mkdir()
        (material / 'allmaterialbnd.mtdbnd.dcx').write_bytes(wrap(binder(b'authored material')))
        elf = bytearray(5000) + fixture(4, wrapper=38)
        ident = b'\x7fELF\x02\x01\x01' + bytes(9)
        struct.pack_into('<16sHHIQQQIHHHHHH', elf, 0, ident, 2, 62, 1,
                         0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
        struct.pack_into('<IIQQQQQQ', elf, 64, 1, 4, 0, 0, 0, len(elf), len(elf), 1)
        (self.game / 'eboot.bin').write_bytes(elf)
        output = self.gpu / 'authored-output'; output.mkdir(mode=0o700)
        sources = catalog.source_inventory(self.game)
        native = Path(__file__).resolve().parents[1] / 'vendor/metal_api/shadps4'
        with contextlib.redirect_stdout(io.StringIO()):
            result = catalog.build_static(game_root=self.game, source_root=native,
                output=output, identity='d' * 64, source_files=sources)
        self.assertFalse(result['complete_pso_claim'])
        rows = [json.loads(line) for line in (output / 'static-program-index.jsonl').read_text().splitlines()]
        self.assertTrue(rows)
        self.assertTrue(all(row['identity']['hardware_stage'] == 'compute' for row in rows))
        embedded = next(p for p in json.loads((output / 'catalog.json').read_text())['packages'] if p['kind'] == 'embedded')
        self.assertEqual(embedded['offset_domain'], 'reconstructed-elf-bytes')
        self.assertFalse(embedded['compressed_segments_not_decoded'])
        gaps = [json.loads(line) for line in (output / 'gaps.jsonl').read_text().splitlines()]
        compute_gaps = [row for row in gaps if row['kind'] == 'unresolved-compile-inputs']
        self.assertTrue(compute_gaps)
        self.assertTrue(all(row['pipeline_missing'] == ['complete-compute-specialization']
                            and not row['dynamic_requirement_proven'] for row in compute_gaps))
        self.assertEqual(result, catalog.read_ready(output, 'd' * 64))
        self.assertEqual(sources, catalog.source_inventory(self.game))
        self.assertNotIn('resource_audit', result) # Historical requests still run the audit.
        self.assertGreater(result['resources']['files'], 0)

        def actual_runner(request, check):
            check()
            job = json.loads(request.read_text())
            self.assertIs(job['resource_audit'], False)
            catalog.build_static(**job)

        with patch('full_game_catalog.Scanner', side_effect=AssertionError('Play ran full audit')):
            fast = catalog.prepare(project=self.project, gpu_root=self.gpu, game_root=self.game,
                source_root=native, cohort='a' * 64, runner=actual_runner)
        new = fast['generation']
        ready = catalog.read_ready(new, fast['identity'])
        self.assertEqual(ready['resource_audit'], 'explicit-only')
        self.assertEqual(ready['resources'], dict(status='explicit-audit-only', files=0, bytes=0))
        self.assertFalse((new / 'resources').exists())
        for name in ('catalog.json', 'static-program-index.jsonl', 'gnm/headers.jsonl',
                     'accepted-headers.jsonl', 'gaps.jsonl'):
            self.assertEqual((output / name).read_bytes(), (new / name).read_bytes(), name)
        from prepare_fetch_capture_receipt import receipt
        backend=self.source/'authored-native-library';backend.write_bytes(b'fixture backend identity')
        def capture(generation):
            return receipt(game_root=self.game,catalog=generation/'catalog.json',
                index=generation/'static-program-index.jsonl',backend=backend,runtime_source_root=native)
        self.assertEqual(capture(output),capture(new))

        required=new/'gnm/headers.jsonl'
        required.unlink()
        ready['files']=[row for row in ready['files'] if row['path']!='gnm/headers.jsonl']
        catalog.write_json(new/'READY.json',ready)
        with self.assertRaisesRegex(ValueError,'incomplete capture-only'):
            catalog.read_ready(new, fast['identity'])
        ready.pop('resource_audit');ready.pop('status')
        catalog.write_json(new/'READY.json',ready)
        with self.assertRaisesRegex(ValueError,'identity or state'):
            catalog.read_ready(new, fast['identity'])

    def test_original_complete_ready_is_reused_and_full_outputs_keep_original_fence(self):
        def previous_runner(path, check):
            request=json.loads(path.read_text());self.calls.append(request)
            output=Path(request['output']);(output/'gnm').mkdir();(output/'resources').mkdir()
            for name in (*catalog.CAPTURE_FILES, *('resources/'+n for n in catalog.RESOURCE_FILES)):
                (output/name).write_text(json.dumps(dict(game_root=request['game_root']))+'\n')
            catalog.write_json(output/'READY.json',dict(schema=1,identity=request['identity'],
                status='indexed',files=catalog.output_receipt(output),complete_pso_claim=False))
        previous=self.prepare(runner=previous_runner)
        with patch('full_game_catalog.Scanner',side_effect=AssertionError('old valid generation rebuilt')):
            current=self.prepare(runner=lambda *_:self.fail('compatible old receipt did not reuse'))
        self.assertEqual(current['generation'],previous['generation'])
        self.assertEqual(current['report']['status'],'reused')
        generation=previous['generation'];audit=generation/'resources/models.jsonl'
        audit.write_text('changed original output')
        with self.assertRaisesRegex(ValueError,'static metadata changed'):
            catalog.read_ready(generation,previous['identity'])
        audit.unlink()
        ready=json.loads((generation/'READY.json').read_text())
        ready['files']=[row for row in ready['files'] if row['path']!='resources/models.jsonl']
        catalog.write_json(generation/'READY.json',ready)
        with self.assertRaisesRegex(ValueError,'incomplete audited'):
            catalog.read_ready(generation,previous['identity'])

    def test_capture_only_keeps_the_original_source_fence_before_ready(self):
        import startup_change_journal as journal
        target=self.gpu/'capture-fence';target.mkdir()
        source=self.game/'game.bin';original=catalog.source_inventory(self.game)
        def changed(**kw):
            self.assertIs(kw['resource_audit'],False)
            source.write_bytes(b'changed before generation')
            return build(**kw)
        build=catalog._build_static
        with (
            patch.object(journal,'unchanged',return_value=False),
            patch.object(catalog,'_build_static',side_effect=changed),
            patch('game_shader_catalog.inventory',return_value=dict(packages=[])),
            patch('gnm_shader_metadata.census') as census,
            patch('static_program_links.collect',return_value=([],[],{})),
        ):
            def no_rows(_root,_catalog,output,**_kw):
                output.mkdir();(output/'headers.jsonl').write_text('')
            census.side_effect=no_rows
            with self.assertRaisesRegex(ValueError,'inputs changed during static preparation'):
                catalog.build_static(game_root=self.game,source_root=self.source,output=target,
                    identity='1'*64,source_files=original,resource_audit=False)
        self.assertFalse((target/'READY.json').exists())


class ReplayCompatibility(unittest.TestCase):
    def setUp(self):
        import shutil
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();tools=self.root/'tools';tools.mkdir()
        for name in catalog.DEPENDENCIES:shutil.copy2(catalog.TOOLS/name,tools/name)
        loader=self.root/'vendor/blood_echoes/loader/prepare.py';loader.parent.mkdir(parents=True)
        shutil.copy2(catalog.TOOLS.parent/'vendor/blood_echoes/loader/prepare.py',loader)
        self.source=self.root/'native';header=self.source/'shader_recompiler/runtime_info.h';header.parent.mkdir(parents=True);header.write_text('authored native enum bytes')
        self.tools=tools;self.patch=patch.object(catalog,'TOOLS',tools);self.patch.start();self.addCleanup(self.patch.stop)
    def test_audited_output_only_change_reuses_real_previous_parser_namespace(self):
        current=catalog.scanner_identity(self.source);previous=catalog.replay_compatible_scanners(self.source)
        self.assertEqual(len(previous),1);self.assertNotEqual(current,previous[0])
        self.assertEqual(catalog.resource_parser_identity(self.source),previous[0])
        self.assertEqual(catalog.legacy_scanners(self.source),previous)
    def test_unapproved_reader_or_controller_change_disables_previous_namespace(self):
        for name,before,after in [('full_game_catalog.py','LIMIT=','LIMIT_CHANGED='),('launcher_game_catalog.py','MAX_FILES = 100000','MAX_FILES = 100001')]:
            p=self.tools/name;original=p.read_text()
            # A changed reader byte, even an appended comment, is outside the
            # one audited serialization transformation and must fail closed.
            changed=original+'\n# unapproved reader edit\n'if name=='full_game_catalog.py'else original.replace(before,after)
            self.assertNotEqual(changed,original);p.write_text(changed)
            self.assertEqual(catalog.replay_compatible_scanners(self.source),[])
            self.assertEqual(catalog.resource_parser_identity(self.source),catalog.scanner_identity(self.source))
            p.write_text(original)
    def test_other_parser_and_native_abi_changes_do_not_reuse_previous_namespace(self):
        old=catalog.resource_parser_identity(self.source)
        for p in [self.tools/'game_shader_catalog.py',self.source/'shader_recompiler/runtime_info.h']:
            raw=p.read_bytes();p.write_bytes(raw+b'\nchanged parser or ABI bytes\n')
            self.assertNotEqual(catalog.resource_parser_identity(self.source),old)
            self.assertNotIn(old,catalog.legacy_scanners(self.source));p.write_bytes(raw)


if __name__ == '__main__': unittest.main()
