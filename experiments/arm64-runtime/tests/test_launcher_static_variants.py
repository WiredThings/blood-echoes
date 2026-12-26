"""Author-only native-record codec, incremental publication and full-key controls."""
import copy, hashlib, json,shutil,struct, sys, unittest
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_static_variant_inputs as inputs
from game_pso_owned_audit import metadata_sections
from inventory_shader_cache import combine
from launcher_game_modules import atomic_json
import launcher_static_variants as tool


class Controller(unittest.TestCase):
    def setUp(self):
        self.source=inputs.Inputs();self.source.setUp();self.f=self.source.fixture
        self.layout=inputs.source_fixture.layout();self.root=self.f.p/'modules';self.root.mkdir()
        self.gpu=self.f.p/'gpu';self.gpu.mkdir();self.index={};self.calls=0
    def tearDown(self):self.source.tearDown()
    def native(self,component,path,output,case,gpu,nonce,cohort,check,identity):
        self.calls+=1;packet=json.loads(Path(path).read_text());Path(output).mkdir()
        source=self.source.unit['stages'][0];raw=bytearray(Path(source['metadata']['path']).read_bytes())
        _,sections=metadata_sections(raw,self.layout);target=int(packet['program_hash'],16);ph=combine(target,0)
        struct.pack_into('<QQ',raw,8,ph,0)
        struct.pack_into('<Q',raw,sections['info_persistent_audit_only']['offset']+self.layout['InfoPersistent.pgm_hash'],target)
        spirv=Path(source['spirv']['path']).read_bytes()
        (Path(output)/'module.meta').write_bytes(raw);(Path(output)/'module.spv').write_bytes(spirv)
        result=dict(spirv_sha256=hashlib.sha256(spirv).hexdigest(),
            static_variant_publication=dict(schema=1,permutation_index=0,permutation_hash=f'{ph:016x}',
             metadata_sha256=hashlib.sha256(raw).hexdigest(),metadata_bytes=len(raw)),
            input_packet_sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),
            input_code_sha256=packet['code']['sha256'],input_spec_sha256=packet['spec']['sha256'],
            input_profile_sha256=packet['profile']['sha256'],source_provenance=packet['source_provenance'])
        (Path(output)/'result.json').write_text(json.dumps(result));return result
    def prepare(self,**extra):
        args=dict(records=[self.source.source,self.source.target],units=[self.source.unit],layout=self.layout,
            catalog=self.source.catalog,table=self.source.table,component={},identity={'library_sha256':'f'*64},
            root=self.root,gpu=self.gpu,nonce='a'*64,cohort='c'*64,check=lambda:None,
            native_runner=self.native,index=self.index,index_path=self.root/'index.json',atomic_json=atomic_json,
            capabilities={'static_variant_publication_schema':1})
        args.update(extra);return tool.prepare(**args)
    def entry(self):
        name,entry=next(iter(self.index['static_variants'].items()))
        return self.gpu/'automatic-game-inputs/static-native-variants'/('f'*64)/name,entry
    def component(self,library='f'*64,module='2'*64):
        from compilation_domains import NATIVE_DOMAINS_KIND
        from game_pso_progress_identity import layout_abi_identity
        return dict(worker_sha256='3'*64,module_consumer_sha256='4'*64,native_compilation_domains=dict(
            schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='1'*64,module=module,
            serialization_abi=layout_abi_identity(self.layout),library_sha256=library,
            worker_sha256='3'*64,module_consumer_sha256='4'*64,source_witness_sha256='5'*64))
    def selected_cohort(self,cohort,nonce,library='f'*64):
        from game_module_admission import compiler_identity
        component=dict(self.component(library),library_sha256=library,native_layout=self.layout)
        identity=compiler_identity(component,library,self.layout,cohort)
        self.root=self.gpu/'automatic-game-inputs'/identity
        self.root.mkdir(mode=0o700,parents=True)
        (self.root/'nonce').write_text(nonce)
        self.index={}
        return component
    def test_same_compiler_other_cohort_uses_original_output_and_keeps_warm_signature_recovery(self):
        a='a'*64;b='b'*64;nonce='9'*64
        component=self.selected_cohort(a,nonce)
        first=self.prepare(component=component,cohort=a,nonce=nonce)
        path,entry=self.entry();original=path.read_bytes();old=Path(entry['packet']);packet=old.read_bytes()
        component=self.selected_cohort(b,nonce)
        next=self.prepare(component=component,cohort=b,nonce=nonce)
        self.assertEqual(next['counts']['cross_cohort_reuses'],1)
        self.assertEqual(next['counts']['pipeline_contexts_reused'],1)
        self.assertEqual(next['counts']['unindexed_retired'],0)
        self.assertEqual(next['counts']['prepared'],0);self.assertEqual(self.calls,1)
        self.assertEqual(old.read_bytes(),packet);self.assertEqual(path.read_bytes(),original)
        self.assertEqual(Path(first['manifest']['path']).read_bytes(),Path(next['manifest']['path']).read_bytes())
        current=dict(self.component('e'*64),library_sha256='e'*64,native_layout=self.layout)
        saved,report=tool.resume_runtime_records(next['runtime_records'],gpu=self.gpu,component=current,cohort=b,check=lambda:None)
        self.assertEqual(report['records'],1);self.assertEqual(self.calls,1)
        self.assertEqual(saved['records'][0]['origin']['cohort'],a)
        self.assertEqual(old.read_bytes(),packet)
    def test_locator_never_creates_a_directory_through_a_linked_parent(self):
        cohort='a'*64;nonce='9'*64
        component=self.selected_cohort(cohort,nonce)
        base=self.gpu/'automatic-game-inputs/static-native-variants'
        base.mkdir()
        outside=self.f.p/'outside-locators';outside.mkdir()
        (base/'input-locators-v1').symlink_to(outside,target_is_directory=True)
        result=self.prepare(component=component,cohort=cohort,nonce=nonce)
        self.assertEqual(result['counts']['prepared'],1)
        self.assertEqual(list(outside.iterdir()),[])
    def test_cross_cohort_locator_requires_original_complete_native_receipt(self):
        a='a'*64;b='b'*64;nonce='9'*64
        component=self.selected_cohort(a,nonce)
        self.prepare(component=component,cohort=a,nonce=nonce)
        _,entry=self.entry();old=Path(entry['packet'])
        receipt=old.parent.parent/'output/result.json';receipt.write_bytes(b'bad original native receipt')
        component=self.selected_cohort(b,nonce)
        result=self.prepare(component=component,cohort=b,nonce=nonce)
        self.assertEqual(result['counts']['cross_cohort_reuses'],0)
        self.assertEqual(result['counts']['prepared'],1);self.assertEqual(self.calls,2)
        self.assertEqual(receipt.read_bytes(),b'bad original native receipt')
    def test_actual_current_legacy_record_can_register_contract_without_recompilation(self):
        first=self.prepare();path,entry=self.entry();before=path.read_bytes();recipe=entry['pipeline_input']
        current=self.prepare(component=self.component())
        self.assertEqual(current['counts']['compiler_contracts_registered'],1);self.assertEqual(self.calls,1)
        self.assertEqual(path.read_bytes(),before);self.assertEqual(entry['pipeline_input'],recipe)
        self.assertEqual(first['recipes'],current['recipes'])
        self.assertEqual(entry['compilation_contract']['producer_library_sha256'],'f'*64)
    def test_compatible_signature_republication_preserves_native_payload_and_pipeline_input(self):
        first=self.prepare(component=self.component());source,entry=self.entry();original=source.read_bytes();before=copy.deepcopy(entry)
        writes=[]
        def checkpoint(path,value):
            if path==self.root/'index.json':writes.append(copy.deepcopy(value))
            atomic_json(path,value)
        current=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64},atomic_json=checkpoint)
        self.assertEqual(writes,[self.index])
        _,entry=self.entry();name=source.relative_to(self.gpu/'automatic-game-inputs/static-native-variants'/('f'*64))
        target=self.gpu/'automatic-game-inputs/static-native-variants'/('e'*64)/name
        wire=tool.verify_record(target,entry,self.source.target['identity'],self.source.unit['profile']['reference']['sha256'],'e'*64)
        self.assertEqual(current['counts']['compatible_records_published'],1)
        self.assertEqual(current['counts']['compatible_records_repaired'],0)
        self.assertEqual(current['counts']['prepared'],0);self.assertEqual(self.calls,1)
        self.assertEqual(source.read_bytes(),original);self.assertEqual(wire[:192],original[:192]);self.assertEqual(wire[224:],original[224:])
        self.assertEqual(wire[192:224],bytes.fromhex('e'*64))
        self.assertEqual(entry['input_identity'],before['input_identity']);self.assertEqual(entry['pipeline_input'],before['pipeline_input'])
        self.assertEqual(Path(first['manifest']['path']).read_bytes(),Path(current['manifest']['path']).read_bytes())
        proof=json.loads(Path(entry['compatibility_provenance']['path']).read_text())
        self.assertFalse(proof['native_compiler_invoked']);self.assertEqual(proof['source']['producer_library_sha256'],'f'*64)
        before_index=copy.deepcopy(self.index);again=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(again['counts']['compatible_records_published'],0);self.assertEqual(self.index,before_index);self.assertEqual(self.calls,1)
    def test_republication_uses_original_native_source_not_an_intermediate_chain(self):
        self.prepare(component=self.component());source,_=self.entry()
        self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        intermediate=self.gpu/'automatic-game-inputs/static-native-variants'/('e'*64)/source.relative_to(source.parents[1])
        intermediate.unlink()
        current=self.prepare(component=self.component('d'*64),identity={'library_sha256':'d'*64})
        self.assertEqual(current['counts']['compatible_records_published'],1);self.assertEqual(self.calls,1)
        _,entry=self.entry();self.assertEqual(entry['compilation_contract']['producer_library_sha256'],'f'*64)
    def test_current_record_damage_repairs_from_retained_compatible_payload(self):
        self.prepare(component=self.component());source,_=self.entry()
        self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        target=self.gpu/'automatic-game-inputs/static-native-variants'/('e'*64)/source.relative_to(source.parents[1]);good=target.read_bytes();target.write_bytes(b'bad')
        current=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(current['counts']['compatible_records_repaired'],1);self.assertEqual(self.calls,1)
        self.assertEqual(target.read_bytes(),good);self.assertEqual(next(target.parent.glob('*.retired-*')).read_bytes(),b'bad')
        target.unlink();current=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(current['counts']['compatible_records_repaired'],1);self.assertEqual(self.calls,1)
    def test_changed_compiler_domain_or_unregistered_old_code_cannot_publish_compatibility(self):
        self.prepare(component=self.component());source,_=self.entry();original=source.read_bytes()
        current=self.prepare(component=self.component('e'*64,module='6'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(current['counts']['prepared'],1);self.assertEqual(current['counts']['compatible_records_published'],0)
        self.assertEqual(self.calls,2);self.assertEqual(source.read_bytes(),original)
        _,entry=self.entry();entry.pop('compilation_contract')
        current=self.prepare(component=self.component('d'*64),identity={'library_sha256':'d'*64})
        self.assertEqual(current['counts']['prepared'],1);self.assertEqual(current['counts']['compatible_records_published'],0);self.assertEqual(self.calls,3)
    def test_bad_source_record_or_witness_never_becomes_compatible_native_output(self):
        self.prepare(component=self.component());source,entry=self.entry();good=source.read_bytes();source.write_bytes(b'corrupt retained native record')
        # Damage the exact immutable provenance too; a healthy separate copy
        # is now intentionally sufficient to recover a mutable runtime slot.
        tool.producer_record_path(source.parents[2],entry['compilation_contract']).write_bytes(b'corrupt immutable producer')
        current=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(current['counts']['prepared'],1);self.assertEqual(current['counts']['compatible_records_published'],0)
        self.assertEqual(self.calls,2);self.assertEqual(source.read_bytes(),b'corrupt retained native record')
        _,entry=self.entry();entry['compilation_contract']['schema']=True
        current=self.prepare(component=self.component('d'*64),identity={'library_sha256':'d'*64})
        self.assertEqual(current['counts']['prepared'],1);self.assertEqual(current['counts']['compatible_records_published'],0);self.assertEqual(self.calls,3)
    def test_wrong_actual_code_or_ABI_declared_contract_refused_before_publication(self):
        for change in ({'library_sha256':'0'*64},{'module_consumer_sha256':'0'*64},{'serialization_abi':'0'*64}):
            component=self.component();component['native_compilation_domains'].update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):self.prepare(component=component)
        self.assertEqual(self.calls,0);self.assertFalse(list(self.gpu.rglob('*.bbsv')))
    def test_compatible_publication_checkpoint_failure_is_fatal_and_resumable(self):
        self.prepare(component=self.component());before=json.loads((self.root/'index.json').read_text())
        def failed(path,value):
            if path==self.root/'index.json':raise OSError('authored publication checkpoint failure')
            atomic_json(path,value)
        with self.assertRaisesRegex(OSError,'authored publication checkpoint failure'):
            self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64},atomic_json=failed)
        self.assertEqual(self.calls,1);self.assertEqual(json.loads((self.root/'index.json').read_text()),before)
        self.index=before
        current=self.prepare(component=self.component('e'*64),identity={'library_sha256':'e'*64})
        self.assertEqual(current['counts']['compatible_records_published'],1)
        self.assertEqual(current['counts']['unindexed_adopted'],1);self.assertEqual(self.calls,1)
    def test_complete_native_record_and_original_pipeline_manifest(self):
        before={p:p.read_bytes()for p in self.f.game.rglob('*')if p.is_file()};r=self.prepare()
        self.assertEqual(r['counts']['prepared'],1);self.assertEqual(self.calls,1)
        self.assertFalse(r['bulk_runtime_preload']);self.assertFalse(r['descriptors_synthesized'])
        path,entry=self.entry();tool.verify_record(path,entry,self.source.target['identity'],self.source.unit['profile']['reference']['sha256'],'f'*64)
        recipe=json.loads(Path(entry['pipeline_input']).read_text())
        self.assertEqual(recipe['stages'][0]['program_hash'],'0000000000005678')
        self.assertEqual(recipe['stages'][0]['cache_local_permutation'],0)
        old=Path(self.source.unit['key']['reference']['path']).read_bytes();new=Path(recipe['key']['reference']['path']).read_bytes()
        self.assertEqual(old[:8],new[:8]);self.assertEqual(old[16:],new[16:])
        self.assertEqual(before,{p:p.read_bytes()for p in before})
    def test_warm_publication_reuses_without_another_compiler_child(self):
        self.prepare();r=self.prepare();self.assertEqual(r['counts']['reused'],1);self.assertEqual(self.calls,1)
    def test_unchanged_warm_publication_only_writes_the_final_index_checkpoint(self):
        self.prepare();before=copy.deepcopy(self.index);writes=[]
        def saved(path,value):
            if path==self.root/'index.json':writes.append(copy.deepcopy(value))
            atomic_json(path,value)
        r=self.prepare(atomic_json=saved)
        self.assertEqual(r['counts']['reused'],1);self.assertEqual(self.calls,1)
        self.assertEqual(self.index,before);self.assertEqual(writes,[before])
        self.assertEqual(json.loads((self.root/'index.json').read_text()),before)
    def test_new_primary_context_association_is_checkpointed_before_interruption(self):
        self.prepare();_,entry=self.entry();entry['pipeline_contexts']={}
        atomic_json(self.root/'index.json',self.index)
        def stop_after_checkpoint(path,value):
            atomic_json(path,value)
            if path==self.root/'index.json':raise RuntimeError('interrupted after real association checkpoint')
        with self.assertRaisesRegex(RuntimeError,'real association checkpoint'):
            self.prepare(atomic_json=stop_after_checkpoint)
        saved=json.loads((self.root/'index.json').read_text())
        self.assertTrue(next(iter(saved['static_variants'].values()))['pipeline_contexts'])
        self.assertEqual(self.calls,1)
        self.assertEqual(self.prepare()['counts']['reused'],1)
    def test_primary_association_index_write_failure_is_fatal_not_a_context_gap(self):
        self.prepare();_,entry=self.entry();entry['pipeline_contexts']={}
        def fail(path,value):
            if path==self.root/'index.json':raise OSError('authored index write failure')
            atomic_json(path,value)
        with self.assertRaisesRegex(RuntimeError,'association checkpoint failed'):
            self.prepare(atomic_json=fail)
    def test_missing_selection_index_adopts_only_current_native_exact_bytes(self):
        self.prepare();path,_=self.entry();before=path.read_bytes();inode=path.stat().st_ino
        self.index['static_variants']={}
        r=self.prepare();self.assertEqual(r['counts']['prepared'],1);self.assertEqual(r['counts']['unindexed_adopted'],1)
        self.assertEqual(self.calls,2);self.assertEqual(path.read_bytes(),before);self.assertEqual(path.stat().st_ino,inode)
        self.assertEqual(self.prepare()['counts']['reused'],1);self.assertEqual(self.calls,2)
    def test_unindexed_mismatch_retains_old_bytes_and_publishes_real_repair(self):
        self.prepare();path,_=self.entry();good=path.read_bytes();bad=good[:-1]+bytes([good[-1]^1]);path.write_bytes(bad)
        self.index['static_variants']={};r=self.prepare()
        self.assertEqual(r['counts']['unindexed_retired'],1);self.assertEqual(r['counts']['prepared'],1)
        self.assertEqual(path.read_bytes(),good);self.assertEqual(next(path.parent.glob('*.retired-*')).read_bytes(),bad)
        self.assertEqual(self.prepare()['counts']['reused'],1);self.assertEqual(self.calls,2)
    def test_orphan_never_hides_invalid_current_producer_receipt(self):
        self.prepare();path,_=self.entry();before=path.read_bytes();self.index['static_variants']={}
        def wrong(*args):
            result=self.native(*args);result['input_packet_sha256']='0'*64;return result
        r=self.prepare(native_runner=wrong)
        self.assertEqual(r['counts']['rejected'],1);self.assertEqual(r['counts']['unindexed_adopted'],0)
        self.assertFalse(self.index['static_variants']);self.assertEqual(path.read_bytes(),before)
    def relocated(self):
        self.prepare();newroot=self.root.with_name('relocated-modules');newgpu=self.gpu.with_name('relocated-gpu')
        shutil.copytree(self.root,newroot);shutil.copytree(self.gpu,newgpu)
        return newroot,newgpu,copy.deepcopy(self.index)
    def test_relocated_cache_reconstructs_current_inputs_without_reading_old_root(self):
        root,gpu,index=self.relocated();self.root.rename(self.root.with_name('preserved-original-modules'))
        r=self.prepare(root=root,gpu=gpu,index=index,index_path=root/'index.json')
        self.assertEqual(r['counts']['reused'],1);self.assertEqual(self.calls,1)
        recipe=json.loads(Path(r['manifest']['path']).read_text().splitlines()[0])
        self.assertTrue(Path(recipe['namespace']['cache']).is_relative_to(root))
        for s in recipe['stages']:
            self.assertTrue(Path(s['metadata']['path']).is_relative_to(root));self.assertTrue(Path(s['spirv']['path']).is_relative_to(root))
    def test_relocated_corrupt_local_bytes_are_not_hidden_by_healthy_original(self):
        root,gpu,index=self.relocated();entry=next(iter(index['static_variants'].values()))
        self.root.rename(self.root.with_name('preserved-original-modules'))
        folder=root/Path(entry['pipeline_input']).parent.name/'pipeline-cache'
        next(folder.glob('*.spv')).write_bytes(b'bad copied SPIRV')
        r=self.prepare(root=root,gpu=gpu,index=index,index_path=root/'index.json')
        self.assertEqual(r['counts']['reused'],1);self.assertEqual(self.calls,1)
        self.assertEqual(r['counts']['pipeline_contexts_repaired'],1)
        self.assertEqual(next(folder.glob('*.spv')).read_bytes(),b'bad copied SPIRV')
        self.assertFalse(list((gpu/'automatic-game-inputs/static-native-variants').rglob('*.retired-*')))
    def test_relocated_full_decoded_state_mismatch_never_becomes_same_input(self):
        root,gpu,index=self.relocated();entry=next(iter(index['static_variants'].values()))
        self.root.rename(self.root.with_name('preserved-original-modules'))
        path=root/Path(entry['pipeline_input']).parent.name/'pipeline-input.json'
        recipe=json.loads(path.read_text());recipe['key']['decoded']['unexpected-state']='changed'
        path.write_text(json.dumps(recipe));entry['pipeline_input_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
        r=self.prepare(root=root,gpu=gpu,index=index,index_path=root/'index.json')
        self.assertEqual(r['counts']['reused'],1);self.assertEqual(self.calls,1)
        self.assertEqual(r['counts']['pipeline_contexts_repaired'],1)
        self.assertEqual(json.loads(path.read_text())['key']['decoded']['unexpected-state'],'changed')

    def graphics_units(self):
        from game_pso_candidates import cache_records
        cache=self.f.p/'graphics';cache.mkdir();l=self.layout
        l.update(MaxShaderStages=6,MaxVertexBufferCount=4,MaxColorBuffers=4)
        for name,offset,size in [('stage_hashes',0,48),('vertex_buffer_formats',48,16),('num_color_attachments',64,4),('motion_vectors',68,1),('patch_control_points',72,4),('num_samples',76,4),('depth_samples',80,4)]:l['GraphicsPipelineKey.'+name]=offset;l['GraphicsPipelineKey.'+name+'.bytes']=size
        for kind,fields in [('HwFragmentRuntimeInfo',{'motion_vectors':(0,1),'num_inputs':(4,4),'num_samples':(8,4)}),('HwVertexRuntimeInfo',{'motion_vectors':(0,1)}),('SwVertexRuntimeInfo',{'step_rate_0':(0,4),'step_rate_1':(4,4)})]:
            for name,(offset,size)in fields.items():l[kind+'.'+name]=offset;l[kind+'.'+name+'.bytes']=size
        old=self.source.unit;stage=old['stages'][0];raw=Path(stage['metadata']['path']).read_bytes();_,sections=metadata_sections(raw,l)
        for program,hw,sw in [(0x1234,0,0),(0x9999,1,3)]:
            blob=bytearray(raw);ph=combine(program,0);struct.pack_into('<QQ',blob,8,ph,0)
            struct.pack_into('<II',blob,24+12+12,hw,sw);blob[24+12+24:24+12+36]=bytes(12)
            if hw==0:struct.pack_into('<I',blob,24+12+24+8,1)
            struct.pack_into('<QII',blob,sections['info_persistent_audit_only']['offset'],program,hw,sw)
            (cache/f'0x{ph:016x}.meta').write_bytes(blob);(cache/f'0x{program:016x}_0.spv').write_bytes(Path(stage['spirv']['path']).read_bytes())
        (cache/'profile.bin').write_bytes(Path(old['profile']['reference']['path']).read_bytes())
        for samples in(1,2):
            key=bytearray(128);struct.pack_into('<Q',key,0,combine(0x1234,0));struct.pack_into('<Q',key,24,combine(0x9999,0));struct.pack_into('<I',key,64,1);struct.pack_into('<II',key,76,samples,samples)
            (cache/f'graphics-{samples}.key').write_bytes(struct.pack('<II',5,0)+key+struct.pack('<I',0))
        units=[u for u in cache_records(cache,l)if u['record_type']=='offline-pso-input'];self.assertEqual(len(units),2)
        self.source.unit=units[0]
        for row in(self.source.source,self.source.target):row['identity'].update(hardware_stage='fragment',hardware_stage_value=0)
        self.source.table={(r['identity']['program_hash'],'fragment'):[r]for r in(self.source.source,self.source.target)}
        return units
    def test_all_actual_graphics_keys_share_one_exact_native_module(self):
        units=self.graphics_units();r=self.prepare(units=units)
        self.assertEqual(self.calls,1);self.assertEqual(r['recipes'],2)
        recipes=[json.loads(l)for l in Path(r['manifest']['path']).read_text().splitlines()]
        self.assertEqual({u['key']['decoded']['num_samples']for u in recipes},{1,2})
        self.assertEqual(len({u['stages'][0]['metadata']['sha256']for u in recipes}),1)
        again=self.prepare(units=units);self.assertEqual(self.calls,1);self.assertEqual(again['counts']['pipeline_contexts_reused'],2)
    def test_new_full_key_adds_pipeline_input_without_recompiling_module(self):
        units=self.graphics_units();self.prepare(units=units[:1]);r=self.prepare(units=units)
        self.assertEqual(self.calls,1);self.assertEqual(r['recipes'],2);self.assertEqual(r['counts']['pipeline_contexts_prepared'],1)
    def test_missing_context_budget_preserves_valid_native_module_for_resume(self):
        units=self.graphics_units();self.prepare(units=units[:1]);r=self.prepare(units=units,seconds=0)
        self.assertEqual(self.calls,1);self.assertEqual(r['recipes'],1);self.assertEqual(r['counts']['deferred'],1)
        self.assertEqual(self.prepare(units=units)['recipes'],2);self.assertEqual(self.calls,1)
    def test_one_corrupt_context_repairs_only_that_full_key(self):
        units=self.graphics_units();self.prepare(units=units);_,entry=self.entry();ref=list(entry['pipeline_contexts'].values())[-1]
        manifest=Path(ref['pipeline_input']);cache=manifest.parent/'pipeline-cache';key=next(cache.glob('*.key'));key.write_bytes(b'corrupt key')
        r=self.prepare(units=units);self.assertEqual(self.calls,1);self.assertEqual(r['counts']['pipeline_contexts_repaired'],1)
        self.assertEqual(r['counts']['pipeline_contexts_reused'],1);self.assertEqual(key.read_bytes(),b'corrupt key')
    def test_real_module_specialization_change_does_not_reuse_old_record(self):
        from game_pso_candidates import cache_records
        units=self.graphics_units();self.prepare(units=units)
        path=Path(self.source.unit['stages'][0]['metadata']['path']);raw=bytearray(path.read_bytes());struct.pack_into('<I',raw,24+12,12);path.write_bytes(raw)
        changed=[u for u in cache_records(path.parent,self.layout)if u['record_type']=='offline-pso-input'];self.source.unit=changed[0]
        r=self.prepare(units=changed);self.assertEqual(self.calls,2);self.assertEqual(r['counts']['prepared'],1)
    def test_corrupt_record_is_preserved_and_locally_repaired(self):
        self.prepare();path,_=self.entry();bad=path.read_bytes()[:-1];path.write_bytes(bad)
        r=self.prepare();self.assertEqual(r['counts']['prepared'],1);self.assertEqual(self.calls,2)
        old=list(path.parent.glob('*.retired-*'));self.assertEqual(len(old),1);self.assertEqual(old[0].read_bytes(),bad)
    def test_compile_budget_defers_without_publication(self):
        r=self.prepare(seconds=0);self.assertEqual(r['counts']['deferred'],1);self.assertEqual(self.calls,0)
        self.assertFalse(list(self.gpu.rglob('*.bbsv')))
    def test_missing_native_capability_does_not_try_to_construct_or_compile(self):
        r=self.prepare(capabilities={});self.assertEqual(r['status'],'unavailable');self.assertEqual(self.calls,0)
    def test_wrong_native_input_receipt_never_becomes_a_runtime_record(self):
        def wrong(*args):
            result=self.native(*args);result['input_packet_sha256']='0'*64;return result
        r=self.prepare(native_runner=wrong);self.assertEqual(r['counts']['rejected'],1)
        self.assertFalse(list(self.gpu.rglob('*.bbsv')))
    def test_record_is_bound_to_actual_code_profile_and_compiler(self):
        self.prepare();path,entry=self.entry();target=self.source.target['identity'];profile=self.source.unit['profile']['reference']['sha256']
        for identity,p,c in ((dict(target,code_sha256='0'*64),profile,'f'*64),(target,'0'*64,'f'*64),(target,profile,'0'*64)):
            with self.assertRaises(ValueError):tool.verify_record(path,entry,identity,p,c)
    def test_extra_manifest_checksum_is_not_a_ready_boolean(self):
        r=self.prepare();source=self.f.p/'original.jsonl';source.write_text('')
        wrong=dict(r['manifest'],sha256='0'*64);destination=self.f.p/'combined.jsonl'
        with self.assertRaises(ValueError):tool.append_manifest(source,wrong,destination,lambda:None)
        self.assertFalse(destination.exists())

if __name__=='__main__':unittest.main()
