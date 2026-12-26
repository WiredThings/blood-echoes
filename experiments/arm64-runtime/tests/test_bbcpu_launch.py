"""Scheduling/admission boundaries. Mock tools here are not CPU execution proof."""
from pathlib import Path
import json,os,plistlib,struct,subprocess,sys,tempfile,unittest,uuid
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import bbcpu_launch as launch

class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='bbcpu-dispatch-',dir='/private/tmp');self.root=Path(self.temp.name)
        self.stage=self.root/'QA.app/Contents/Resources/bbport';self.stage.mkdir(parents=True,mode=0o700)
        self.project=self.root/'project';self.data=self.project/'state/case';self.out=self.data/'out';self.out.mkdir(parents=True,mode=0o700)
        self.kit=self.root/'producer';self.kit.mkdir(mode=0o700);(self.kit/'produce.py').write_text('# owned source fixture\n')
        for name in('boot-linked.bin','eboot.elf','patches.bin'):(self.out/name).write_bytes(b'authored fixture')
        self.doc=dict(schema=1,development_only=True,backend='bbcpu',producer_root=str(self.kit),producer_entry='produce.py',producer_files={'produce.py':launch.sha(self.kit/'produce.py')},toolchain=dict(compiler='/explicit/clang',linker='/explicit/ld',sdk='/explicit/sdk',dependency_roots=[str(self.kit)]))
        for name,file in dict(cpu='bb-game-bbcpu',preparer='bbcpu-code-preparer',scanner='bbcpu-scan',generator='bbrecomp',abi='bbcpu-abi-identity.json').items():
            p=self.stage/file;p.write_bytes(b'admitted role fixture '+file.encode());self.doc[name]=dict(path=file,sha256=launch.sha(p))
        self.write_doc();(self.stage/'NATIVE-METAL.json').write_text(json.dumps(dict(game_runtime='arm64',production=False,cpu_backends=['fex','bbcpu'],frozen_runtime={row['path']:row['sha256']for key,row in self.doc.items()if key in('cpu','preparer','scanner','generator','abi')})))
        self.env=dict(BB_CPU_BACKEND='bbcpu',BB_DATA_DIR=str(self.data),BB_THD_TOKEN='never-pass-to-compiler',BB_RESTART_NONCE='original-supervisor')
        self.args=[str(self.out/'boot-linked.bin'),'--patches',str(self.out/'patches.bin')];self.calls=[]
    def tearDown(self):self.temp.cleanup()
    def write_doc(self):(self.stage/'BBCPU-COMPONENT.json').write_text(json.dumps(self.doc))
    def child(self,argv,**kw):
        self.calls.append(argv);self.assertNotIn('BB_THD_TOKEN',kw['env'])
        self.assertEqual(kw['timeout'],3600 if Path(argv[0]).name=='bbcpu-code-preparer'else 7200)
        if Path(argv[0]).name=='bbcpu-code-preparer':
            out=Path(argv[argv.index('--out')+1]);out.mkdir(mode=0o700)
            for name in('effective.elf','pointers.txt','effective-input.json'):(out/name).write_text('mock output')
            return subprocess.CompletedProcess(argv,0,'','')
        products=Path(argv[argv.index('--work')+1]);artifact=products/'generations/test';artifact.mkdir(parents=True,mode=0o700,exist_ok=True)
        (artifact/'librecomp.dylib').write_bytes(b'mock product, not execution evidence')
        return subprocess.CompletedProcess(argv,0,json.dumps(dict(event='done',artifact=str(artifact),counters=dict(object_compiles=0)))+'\n','')
    def prepare(self):return launch.prepare('original-fex-role',self.args,self.env,stage=self.stage,project=self.project,runner=self.child)
    def test_single_selected_execution_and_preserved_supervisor_environment(self):
        exe,env,report=self.prepare();self.assertEqual(exe,str(self.stage/'bb-game-bbcpu'));self.assertEqual(env['BB_THD_TOKEN'],self.env['BB_THD_TOKEN']);self.assertEqual(env['BB_RESTART_NONCE'],self.env['BB_RESTART_NONCE']);self.assertTrue(report['effective_exported'])
        _,_,warm=self.prepare();self.assertFalse(warm['effective_exported']);self.assertEqual(sum(Path(a[0]).name=='bbcpu-code-preparer'for a in self.calls),1)
        self.assertFalse(any('fex'in str(p).lower()for a in self.calls for p in a))
    def test_real_code_change_only_reexports_affected_inputs(self):
        self.prepare();(self.data/'unrelated-ui.txt').write_text('changed');self.assertFalse(self.prepare()[2]['effective_exported'])
        (self.out/'patches.bin').write_bytes(b'changed code patch');self.assertTrue(self.prepare()[2]['effective_exported'])
    def test_compile_ceiling_is_prep_only_and_does_not_change_code_selection(self):
        self.prepare();self.env['BB_CPU_COMPILE_JOBS']='1';_,env,report=self.prepare()
        self.assertFalse(report['effective_exported']);self.assertNotIn('BB_CPU_COMPILE_JOBS',env)
        self.assertEqual(self.calls[-1][self.calls[-1].index('--jobs')+1],'1')
        count=len(self.calls);self.env['BB_CPU_COMPILE_JOBS']='999999'
        with self.assertRaisesRegex(ValueError,'job limit'):self.prepare()
        self.assertEqual(len(self.calls),count)
    def test_broken_schedule_preserved_and_rebuilt(self):
        self.prepare();index=next(p for p in(self.data/'bbcpu-preparation/effective').glob('*.json')if p.name!='input-register.json');index.write_text('{broken')
        self.assertTrue(self.prepare()[2]['effective_exported']);self.assertTrue(any(p.read_text()=='{broken'for p in index.parent.glob('*previous*.json')))
    def test_identical_patch_rewrite_reuses_actual_content_registration(self):
        self.prepare();path=self.out/'patches.bin';path.write_bytes(path.read_bytes())
        self.assertFalse(self.prepare()[2]['effective_exported'])
    def test_mod_switch_back_adopts_preserved_original_export(self):
        self.prepare();path=self.out/'patches.bin';original=path.read_bytes();path.write_bytes(b'modified')
        self.assertTrue(self.prepare()[2]['effective_exported']);path.write_bytes(original)
        self.assertFalse(self.prepare()[2]['effective_exported'])
    def test_runtime_hook_context_change_invalidates_only_export_selection(self):
        self.prepare();self.env['BB_GAME_MENU']='0';self.assertTrue(self.prepare()[2]['effective_exported'])
        self.env.pop('BB_GAME_MENU');self.assertFalse(self.prepare()[2]['effective_exported'])
    def test_ephemeral_views_and_user_argv_do_not_invalidate_code_export(self):
        self.args+=['--app0','/temporary/original-mod-view','--user','/temporary/user-a','--timeout','0']
        self.prepare();self.args[self.args.index('--app0')+1]='/temporary/new-mod-view'
        self.args[self.args.index('--user')+1]='/temporary/user-b';self.args[-1]='1800'
        self.assertFalse(self.prepare()[2]['effective_exported'])
        index=next(p for p in(self.data/'bbcpu-preparation/effective').glob('*.json')if p.name!='input-register.json')
        self.assertIn('/temporary/original-mod-view',launch.read(index)['provenance_arguments'])
        self.env['BB_ARM_PACKED_VENEERS']='0';self.assertTrue(self.prepare()[2]['effective_exported'])
    def runtime_export(self):
        self.doc['runtime_image_export']=1
        self.runtime_host=self.stage/launch.RUNTIME_EXPORT_HOST
        self.runtime_host.parent.mkdir(parents=True)
        self.runtime_host.write_bytes(b'authored host A')
        self.other_dependency=self.runtime_host.with_name('libother.dylib')
        self.other_dependency.write_bytes(b'unrelated frozen dependency')
        self.freeze_runtime_dependencies()
    def freeze_runtime_dependencies(self):
        paths=[self.runtime_host,self.other_dependency]
        self.doc['runtime_dependencies']={str(path.relative_to(self.stage)):launch.sha(path)for path in paths}
        self.write_doc()
        manifest=self.stage/'NATIVE-METAL.json'
        native=json.loads(manifest.read_text())
        native['frozen_runtime'].update(self.doc['runtime_dependencies'])
        manifest.write_text(json.dumps(native))
    def runtime_child(self,argv,**kw):
        if Path(argv[0]).name!='bbcpu-code-preparer':return self.child(argv,**kw)
        self.calls.append(argv)
        out=Path(kw['env']['BB_CPU_EXPORT_ROOT']);out.mkdir(mode=0o700)
        for name in('effective.elf','pointers.txt','effective-input.json'):(out/name).write_text('mock output')
        (out/'analysis').mkdir();(out/'analysis/effective.elf').write_text('real pre-hook analysis fixture')
        return subprocess.CompletedProcess(argv,0,'','')
    def prepare_runtime(self,runner=None):
        return launch.prepare('original-fex-role',self.args,self.env,stage=self.stage,project=self.project,runner=runner or self.runtime_child)
    def test_same_path_admitted_host_change_reexports_and_reverting_reuses(self):
        self.runtime_export()
        original=self.runtime_host.read_bytes()
        with patch.object(launch,'sha',wraps=launch.sha)as hashed:
            self.assertTrue(self.prepare_runtime()[2]['effective_exported'])
        self.assertEqual(sum(row.args==(self.runtime_host,)for row in hashed.call_args_list),1)
        first=self.calls[-1][self.calls[-1].index('--effective')+1]
        self.runtime_host.write_bytes(b'authored host B')
        count=len(self.calls)
        with self.assertRaisesRegex(ValueError,'CPU component bytes changed'):self.prepare_runtime()
        self.assertEqual(len(self.calls),count)
        self.freeze_runtime_dependencies()
        self.assertTrue(self.prepare_runtime()[2]['effective_exported'])
        second=self.calls[-1][self.calls[-1].index('--effective')+1]
        self.assertNotEqual(first,second)
        # The producer still sees the actual exports, which may be equal across hosts.
        self.assertEqual((Path(first)/'effective.elf').read_bytes(),(Path(second)/'effective.elf').read_bytes())
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        self.runtime_host.write_bytes(original)
        self.freeze_runtime_dependencies()
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        self.assertEqual(self.calls[-1][self.calls[-1].index('--effective')+1],first)
    def test_host_metadata_identical_replacement_and_unrelated_component_reuse_export(self):
        self.runtime_export()
        self.assertTrue(self.prepare_runtime()[2]['effective_exported'])
        os.utime(self.runtime_host,ns=(1,1))
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        replacement=self.runtime_host.with_suffix('.incoming')
        replacement.write_bytes(self.runtime_host.read_bytes())
        old_inode=self.runtime_host.stat().st_ino
        replacement.replace(self.runtime_host)
        self.assertNotEqual(self.runtime_host.stat().st_ino,old_inode)
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        self.other_dependency.write_bytes(b'updated unrelated dependency')
        self.freeze_runtime_dependencies()
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
    def test_host_changed_during_export_does_not_publish_selection(self):
        self.runtime_export()
        def child(argv,**kw):
            result=self.runtime_child(argv,**kw)
            if Path(argv[0]).name=='bbcpu-code-preparer':
                self.runtime_host.write_bytes(b'host changed in flight')
            return result
        with self.assertRaisesRegex(ValueError,'sources changed during preparation'):
            self.prepare_runtime(child)
        self.assertEqual(len(self.calls),1)
        self.assertEqual([p.name for p in(self.data/'bbcpu-preparation/effective').glob('*.json')],['input-register.json'])
    def test_runtime_export_uses_original_arguments_and_strips_credentials(self):
        self.runtime_export()
        self.env.update(BB_PIPELINE_CACHE='1',BB_MTL_PERSIST_WARM_ARCHIVE='1',BB_GUEST_HOOKS='1')
        def child(argv,**kw):
            if Path(argv[0]).name!='bbcpu-code-preparer':return self.child(argv,**kw)
            self.calls.append(argv);self.assertEqual(argv[1:],self.args);self.assertNotIn('BB_THD_TOKEN',kw['env']);self.assertEqual(kw['env']['BB_CPU_BACKEND'],'bbcpu')
            self.assertEqual(kw['env']['BB_PIPELINE_CACHE'],'0');self.assertEqual(kw['env']['BB_MTL_PERSIST_WARM_ARCHIVE'],'0');self.assertEqual(kw['env']['BB_GUEST_HOOKS'],'1')
            out=Path(kw['env']['BB_CPU_EXPORT_ROOT']);out.mkdir(mode=0o700)
            for name in('effective.elf','pointers.txt','effective-input.json'):(out/name).write_text('mock output')
            (out/'analysis').mkdir();(out/'analysis/effective.elf').write_text('real pre-hook analysis fixture')
            return subprocess.CompletedProcess(argv,0,'','')
        _,runtime,report=launch.prepare('original-fex-role',self.args,self.env,stage=self.stage,project=self.project,runner=child)
        self.assertEqual(runtime['BB_PIPELINE_CACHE'],'1');self.assertEqual(runtime['BB_MTL_PERSIST_WARM_ARCHIVE'],'1')
        self.assertTrue(report['effective_exported'])
    def test_changed_kit_refused_before_any_child(self):
        (self.kit/'produce.py').write_text('changed')
        with self.assertRaisesRegex(ValueError,'bytes changed'):self.prepare()
        self.assertEqual(self.calls,[])
    def localize_kit(self,schema):
        import shutil
        local=self.stage/'bbcpu-producer';shutil.copytree(self.kit,local)
        headers=self.stage/'bbcpu-headers';headers.mkdir();header=headers/'abi.h';header.write_text('frozen ABI header')
        self.doc.update(schema=schema,producer_root='bbcpu-producer'if schema==2 else str(self.kit),dependency_headers={'bbcpu-headers/abi.h':launch.sha(header)})
        self.doc['toolchain']['dependency_roots']=[str(self.root)]
        self.doc['toolchain']['includes']=['bbcpu-headers'if schema==2 else '/missing-old-package/bbcpu-headers']
        self.write_doc();return local,header
    def test_relocated_bundle_uses_only_its_verified_kit_and_headers(self):
        import shutil
        local,header=self.localize_kit(2);shutil.rmtree(self.kit)
        moved=self.stage.parents[2].with_name('Moved QA.app');self.stage.parents[2].rename(moved)
        self.stage=moved/'Contents/Resources/bbport';self.prepare()
        self.assertEqual(Path(self.calls[-1][1]),self.stage/'bbcpu-producer/produce.py')
        self.assertEqual(self.calls[-1][self.calls[-1].index('--include')+1],str(self.stage/'bbcpu-headers'))
    def move_app(self):
        moved=self.stage.parents[2].with_name('Moved QA.app')
        self.stage.parents[2].rename(moved)
        self.stage=moved/'Contents/Resources/bbport'

    def test_portable_export_reuses_all_products_after_bundle_move(self):
        self.localize_kit(2)
        self.runtime_export()
        self.assertTrue(self.prepare_runtime()[2]['effective_exported'])
        original=self.calls[-1][self.calls[-1].index('--effective')+1]
        self.move_app()
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        self.assertEqual(self.calls[-1][self.calls[-1].index('--effective')+1],original)
        # A real product change still forces export in the moved location.
        (Path(original)/'analysis/effective.elf').write_text('changed pre-hook image')
        self.assertTrue(self.prepare_runtime()[2]['effective_exported'])

    def test_migrates_legacy_export_after_move_with_no_original_package(self):
        self.localize_kit(2)
        self.runtime_export()
        self.prepare_runtime()
        root=self.data/'bbcpu-preparation/effective'
        portable,=list(p for p in root.glob('*.json') if p.name!='input-register.json')
        record=launch.read(portable)
        self.assertEqual(record['semantic_inputs'][-1],['bundle:'+self.doc['preparer']['path'],self.doc['preparer']['sha256']])
        legacy=[*record['semantic_inputs'][:-1],[str(self.stage/self.doc['preparer']['path']),self.doc['preparer']['sha256']]]
        old_index=launch.export_index(root,legacy,record['context'])
        launch.publish(old_index,dict(record,semantic_inputs=legacy))
        old_bytes=old_index.read_bytes()
        portable.unlink()
        previous=self.stage
        self.move_app()
        self.assertFalse(previous.exists())
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])
        self.assertEqual(launch.read(portable),record)
        self.assertEqual(old_index.read_bytes(),old_bytes)
        self.assertFalse(self.prepare_runtime()[2]['effective_exported'])

    def test_legacy_bundle_adopts_local_kit_without_reopening_old_package(self):
        local,header=self.localize_kit(1);(self.kit/'produce.py').write_text('old package unavailable or changed')
        self.prepare();self.assertEqual(Path(self.calls[-1][1]),local/'produce.py')
        self.assertEqual(self.calls[-1][self.calls[-1].index('--include')+1],str(header.parent))
    def test_new_bundle_rejects_external_roots_and_changed_frozen_inputs(self):
        local,header=self.localize_kit(2)
        for field,value in [('producer_root',str(self.kit)),('producer_root','../bbcpu-producer')]:
            self.doc[field]=value;self.write_doc()
            with self.assertRaisesRegex(ValueError,'producer root'):self.prepare()
        self.doc['producer_root']='bbcpu-producer';self.doc['toolchain']['includes']=[str(header.parent)];self.write_doc()
        with self.assertRaisesRegex(ValueError,'include root'):self.prepare()
        self.doc['toolchain']['includes']=['bbcpu-headers'];self.write_doc();header.write_text('changed ABI')
        with self.assertRaisesRegex(ValueError,'bytes changed'):self.prepare()
        self.assertEqual(self.calls,[])
    def test_formal_application_refused(self):
        (self.stage.parents[2]/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='io.github.bbport.optimized')))
        with self.assertRaisesRegex(ValueError,'development-only'):self.prepare()
    def test_unknown_backend_and_incomplete_capabilities_refused(self):
        self.env['BB_CPU_BACKEND']='unknown'
        with self.assertRaisesRegex(ValueError,'selected CPU'):self.prepare()
        self.env['BB_CPU_BACKEND']='bbcpu';(self.stage/'NATIVE-METAL.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'capabilities'):self.prepare()
    def test_original_exit_error_not_restart(self):
        def failed(*a,**kw):return subprocess.CompletedProcess(a,3,'','authored tool error')
        with self.assertRaisesRegex(ValueError,'effective-code failed'):launch.prepare('original-fex-role',self.args,self.env,stage=self.stage,project=self.project,runner=failed)
        self.assertNotIn('BB_RECOMP_LIB',self.env)
    def scratch_generation(self, products, selected, *, repaired=False):
        generation=products/'generations'/(
            ('repair-' if repaired else 'a'*64+'-')+uuid.uuid4().hex)
        artifact=generation/'artifact'
        generation.mkdir(parents=True,mode=0o700)
        artifact.mkdir()
        for folder,filenames in (('gen',('recomp.c',)),('preprocessed',('recomp.i','recomp.d')),
                                 ('scan',('functions.tsv','all.txt'))):
            scratch=generation/folder
            scratch.mkdir()
            for name in filenames:
                (scratch/name).write_text('authored intermediate')
        (generation/'link.dependencies').write_text('retained linker evidence')
        elf=selected/'effective.elf'
        (artifact/'effective.elf').write_bytes(elf.read_bytes())
        library=artifact/'librecomp.dylib'
        library.write_bytes(b'published machine code')
        report=dict(event='done',artifact=str(artifact),reused_ready=False,generated_units=1,
                    counters=dict(generator_processes=2,preprocessor_processes=1),
                    header_contract_sha256='b'*64,effective_identity='c'*64,
                    library_sha256=launch.sha(library),library_bytes=library.stat().st_size)
        (selected/'effective-input.json').write_text(json.dumps(dict(
            effective_identity=report['effective_identity'],effective_elf_sha256=launch.sha(elf))))
        hashes=(report['header_contract_sha256'],report['effective_identity'],launch.sha(elf),report['library_sha256'])
        (artifact/'bbcpu.aot-receipt').write_bytes(struct.pack(
            '<8sQQ32s32s32s32s',b'BBAOT005',5,0x0100000c,*map(bytes.fromhex,hashes)))
        return generation,report

    def launch_scratch(self, change=lambda generation,report:None, *, returncode=0):
        generations=[]
        def child(argv,**kwargs):
            if Path(argv[0]).name=='bbcpu-code-preparer':
                return self.child(argv,**kwargs)
            products=Path(argv[argv.index('--work')+1]);selected=Path(argv[argv.index('--effective')+1])
            generation,report=self.scratch_generation(products,selected)
            generations.append(generation)
            change(generation,report)
            return subprocess.CompletedProcess(argv,returncode,json.dumps(report)+'\n','')
        args=dict(stage=self.stage,project=self.project,runner=child)
        if returncode:
            with self.assertRaisesRegex(ValueError,'static-library failed'):
                launch.prepare('original',self.args,self.env,**args)
        else:
            launch.prepare('original',self.args,self.env,**args)
        return generations[0]

    def test_published_generation_discards_only_own_intermediates(self):
        def setup(generation,report):
            old=generation.parent/('d'*64+'-'+'e'*32)/'gen'
            old.mkdir(parents=True)
            (old/'recomp.c').write_text('preexisting generation')
            objects=generation.parents[1]/'objects'
            objects.mkdir()
            (objects/'compiled.o').write_text('repair input')
        generation=self.launch_scratch(setup)
        self.assertEqual({p.name for p in generation.iterdir()},{'artifact','link.dependencies'})
        self.assertEqual((generation/'link.dependencies').read_text(),'retained linker evidence')
        self.assertEqual({p.name for p in (generation/'artifact').iterdir()},
                         {'effective.elf','librecomp.dylib','bbcpu.aot-receipt'})
        self.assertTrue((generation.parent/('d'*64+'-'+'e'*32)/'gen/recomp.c').exists())
        self.assertTrue((generation.parents[1]/'objects/compiled.o').exists())

    def test_incomplete_or_unknown_generation_keeps_scratch(self):
        def corrupt(generation,report):
            (generation/'artifact/bbcpu.aot-receipt').write_bytes(b'invalid')
        def missing(generation,report):
            (generation/'artifact/bbcpu.aot-receipt').unlink()
        def unknown(generation,report):
            (generation/'scan/foreign.txt').write_text('unrecognized file')
        target=self.root/'linked-target';target.write_text('outside file')
        def linked(generation,report):
            leaf=generation/'gen/recomp.c'
            leaf.unlink()
            leaf.symlink_to(target)
        outside=self.root/'outside';outside.mkdir()
        (outside/'recomp.c').write_text('outside generated name')
        def linked_folder(generation,report):
            scratch=generation/'gen'
            (scratch/'recomp.c').unlink()
            scratch.rmdir()
            scratch.symlink_to(outside)
        def repaired(generation,report):
            new=generation.with_name('repair-'+uuid.uuid4().hex)
            generation.rename(new)
            report['artifact']=str(new/'artifact')
        def reused(generation,report):
            report['reused_ready']=True
        for change in (corrupt,missing,unknown,linked,linked_folder,reused):
            with self.subTest(change=change.__name__):
                generation=self.launch_scratch(change)
                self.assertTrue(all((generation/name).is_dir() for name in ('gen','preprocessed','scan')))
        generation=self.launch_scratch(repaired)
        repair,=generation.parent.glob('repair-*')
        self.assertTrue(all((repair/name).is_dir() for name in ('gen','preprocessed','scan')))
        self.assertEqual(target.read_text(),'outside file')
        self.assertEqual((outside/'recomp.c').read_text(),'outside generated name')
        failure=self.launch_scratch(returncode=1)
        self.assertTrue(all((failure/name).is_dir() for name in ('gen','preprocessed','scan')))

    def test_cannot_cleanup_an_earlier_generation_with_a_replayed_completion(self):
        self.prepare()
        products=self.data/'bbcpu-preparation/products'
        selected=Path(self.calls[-1][self.calls[-1].index('--effective')+1])
        old,report=self.scratch_generation(products,selected)
        def replay(generation,ignored_report):
            ignored_report.update(report)
        self.launch_scratch(replay)
        self.assertTrue(all((old/name).is_dir() for name in ('gen','preprocessed','scan')))

    def test_compile_guard_recognizes_the_host_not_its_offline_tool(self):
        from qa_build_guard import parse_game_processes
        rows='10 /private/tmp/bb-game-bbcpu\n11 /private/tmp/bb-game-bbcpu-check\n12 /private/tmp/bbcpu-scan\n'
        self.assertEqual([pid for pid,_ in parse_game_processes(rows)],[10,11])

if __name__=='__main__':unittest.main()
