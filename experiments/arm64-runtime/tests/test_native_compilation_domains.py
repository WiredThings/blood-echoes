"""Compatibility input partitioning never replaces actual native admission."""
from pathlib import Path
import copy,hashlib,json,struct,sys,tempfile,unittest
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from compilation_domains import NATIVE_DOMAINS_KIND,native_domains,pipeline_context,split_manifest
from quick_restart_preparation import (game_component_identity,gpu_preparation_contract,
 REVIEWED_MODULE_ADMISSION_SCHEDULE_ALIASES,REVIEWED_PSO_ADMISSION_SCHEDULE_ALIASES)
from game_module_admission import compiler_identity
from game_pso_progress_identity import layout_abi_identity
from warm_archive_manifest import make_manifest
from build_pso_compilation_contract import (PHI,REVIEWED_PHI,RAW_V7_ABI,source_identity,compiled_partitions,
 cache_domain_identities,writer_compatible_identity,_DETACHMENT_CACHE_TRANSITIONS,_WRITER_CACHE_TRANSITIONS)
from gpu_candidate_identity import MODULE_STATIC_LINKAGE,PSO_STATIC_LINKAGE,detached_module_edges,identify_static_module
from game_pso_component import load,module_linkage,module_worker_identity

class NativeDomains(unittest.TestCase):
 def test_exact_worker_admission_edits_preserve_only_the_warm_schedule(self):
  def identity(tools):return gpu_preparation_contract(dict(schema=1,runtime_tools=tools))
  for aliases in (REVIEWED_MODULE_ADMISSION_SCHEDULE_ALIASES,REVIEWED_PSO_ADMISSION_SCHEDULE_ALIASES):
   current={name:sha for name,sha in aliases}
   previous={name:sha for (name,_),sha in aliases.items()}
   self.assertEqual(identity(current),identity(previous))
   for name in current:
    self.assertNotEqual(identity(dict(current,**{name:'a'*64})),identity(previous))

 def test_reviewed_detachment_transition_requires_exact_native_domain_and_v7_abi(self):
  actual={role:dict(kind=kind,identity=current)
          for role,(kind,current,_)in _DETACHMENT_CACHE_TRANSITIONS.items()}
  original={role:previous for role,(_,_,previous)in _DETACHMENT_CACHE_TRANSITIONS.items()}
  self.assertEqual(cache_domain_identities(actual,RAW_V7_ABI),original)
  self.assertEqual(cache_domain_identities(actual,'f'*64),{k:v['identity']for k,v in actual.items()})
  for role in actual:
   changed={**actual,role:{**actual[role],'identity':'d'*64}}
   self.assertEqual(cache_domain_identities(changed,RAW_V7_ABI),{**original,role:'d'*64})
   changed={**actual,role:{**actual[role],'kind':'unreviewed'}}
   self.assertEqual(cache_domain_identities(changed,RAW_V7_ABI),{**original,role:actual[role]['identity']})

 def test_writer_only_transition_requires_reviewed_normal_domain_and_abi(self):
  for (kind,identity),expected in _WRITER_CACHE_TRANSITIONS.items():
   proof=dict(kind=kind,identity=identity)
   self.assertEqual(writer_compatible_identity(proof,RAW_V7_ABI),expected)
   self.assertEqual(writer_compatible_identity(proof,'f'*64),identity)
   self.assertEqual(writer_compatible_identity(dict(proof,kind='unknown'),RAW_V7_ABI),identity)
   self.assertEqual(writer_compatible_identity(dict(proof,identity='d'*64),RAW_V7_ABI),'d'*64)
   pipeline_kind,_,previous=_DETACHMENT_CACHE_TRANSITIONS['pipeline']
   if kind==pipeline_kind:
    domains=dict(pipeline=proof,module=dict(kind='unrelated',identity='b'*64))
    self.assertEqual(cache_domain_identities(domains,RAW_V7_ABI),dict(pipeline=previous,module='b'*64))

 def setUp(self):
  self.layout=dict(pointer_bytes=8,little_endian=True,profile_fields=['one'],renderer_loaded=False,cached_code_registered=False)
  self.abi=layout_abi_identity(self.layout)
  self.domains=dict(schema=1,kind=NATIVE_DOMAINS_KIND,pipeline='1'*64,module='2'*64,serialization_abi=self.abi,library_sha256='3'*64,worker_sha256='4'*64,module_consumer_sha256='5'*64,source_witness_sha256='6'*64)
  self.context=dict(library_sha256='3'*64,worker_sha256='4'*64,layout_sha256='7'*64,runner_sha256='8'*64,cohort='9'*64,options_identity='a'*64,artifact_cache_dir='/private/owned/cache')
 def manifest(self,domains=None,library=None,options=None):
  domain=self.domains if domains is None else domains
  library=domain['library_sha256']if library is None else library
  return make_manifest(translator_artifacts={'gpu_library':'/actual-library'},game_artifacts={'boot':'/actual-boot'},options=options or{},profile={'ABI':'actual'},identity_reader=lambda p:dict(sha256=library if p=='/actual-library'else'b'*64,bytes=1024),native_domains=domain)[1]
 def test_signing_or_location_does_not_turn_into_a_shader_input(self):
  previous=split_manifest(self.manifest())
  current=dict(self.domains,library_sha256='c'*64,worker_sha256='d'*64,module_consumer_sha256='e'*64)
  after=split_manifest(self.manifest(current))
  self.assertEqual(previous['compilation_token'],after['compilation_token'])
  self.assertNotEqual(previous['selection_token'],after['selection_token'])
  self.assertEqual(after['selection_manifest']['actual_translator']['gpu_library']['sha256'],'c'*64)
  changed=dict(self.context,library_sha256='c'*64,worker_sha256='d'*64,layout_sha256='e'*64,runner_sha256='f'*64)
  self.assertEqual(pipeline_context(self.context,self.domains,self.layout),pipeline_context(changed,current,self.layout))
  component=lambda d:dict(worker_sha256=d['worker_sha256'],module_consumer_sha256=d['module_consumer_sha256'],native_compilation_domains=d)
  self.assertEqual(compiler_identity(component(self.domains),'3'*64,self.layout,'9'*64),compiler_identity(component(current),'c'*64,self.layout,'9'*64))
 def test_Phi_affects_modules_without_discarding_unchanged_pipeline_inputs(self):
  changed=dict(self.domains,module='b'*64)
  self.assertEqual(split_manifest(self.manifest())['compilation_token'],split_manifest(self.manifest(changed))['compilation_token'])
  component=dict(worker_sha256='4'*64,module_consumer_sha256='5'*64,native_compilation_domains=self.domains)
  before=compiler_identity(component,'3'*64,self.layout,'9'*64)
  component['native_compilation_domains']=changed
  self.assertNotEqual(before,compiler_identity(component,'3'*64,self.layout,'9'*64))
 def test_real_pipeline_implementation_or_options_still_invalidate(self):
  base=split_manifest(self.manifest())['compilation_token']
  self.assertNotEqual(base,split_manifest(self.manifest(dict(self.domains,pipeline='c'*64)))['compilation_token'])
  for options in ({'BB_MTL_STRICT_FLOAT':'1'},{'unknown-new-compile-setting':'x'}):
   self.assertNotEqual(base,split_manifest(self.manifest(options=options))['compilation_token'])
  self.assertEqual(base,split_manifest(self.manifest(options={'BB_MTL_GPU_TIMING':'1'}))['compilation_token'])
 def test_actual_code_and_ABI_mismatch_are_refused(self):
  for change in ({'library_sha256':'f'*64},{'worker_sha256':'f'*64},{'serialization_abi':'f'*64},{'schema':True},{'unknown':1}):
   with self.subTest(change=change),self.assertRaises(ValueError):pipeline_context(self.context,dict(self.domains,**change),self.layout)
  with self.assertRaises(ValueError):split_manifest(self.manifest(library='a'*64))
  with self.assertRaises(ValueError):native_domains(self.domains,library='3'*64,worker='4'*64,module='f'*64)
 def test_complete_effective_context_and_legacy_behavior_are_retained(self):
  projected=pipeline_context(self.context,self.domains,self.layout)
  for key in('cohort','options_identity','artifact_cache_dir'):
   changed=dict(self.context,**{key:'changed'})
   self.assertNotEqual(projected,pipeline_context(changed,self.domains,self.layout))
  self.assertEqual(pipeline_context(dict(self.context,new_native_control='on'),self.domains,self.layout)['new_native_control'],'on')
  self.assertEqual(pipeline_context(self.context,None,self.layout),self.context)
  a=self.manifest();a.pop('native_domains');a['schema']=1;b=copy.deepcopy(a);b['translator']['gpu_library']['sha256']='a'*64
  self.assertNotEqual(split_manifest(a)['compilation_token'],split_manifest(b)['compilation_token'])
 def test_only_exact_reviewed_IR_bodies_have_downstream_equivalence(self):
  a,b=sorted(REVIEWED_PHI)
  self.assertEqual(source_identity(PHI,a,'pipeline'),source_identity(PHI,b,'pipeline'))
  self.assertNotEqual(source_identity(PHI,a,'module'),source_identity(PHI,b,'module'))
  self.assertNotEqual(source_identity(PHI,a,'pipeline'),source_identity(PHI,'f'*64,'pipeline'))
  self.assertEqual(source_identity('actual-pipeline.cpp',a,'pipeline'),a)
 def test_real_object_partitions_keep_wire_reader_and_compiler_changes_separate(self):
  objects=['@build/CMakeFiles/bb-gpu-gcn-compiler.dir/compiler.cpp.o',
           '@build/CMakeFiles/bb-gpu-typed-wire.dir/wire.cpp.o',
           '@build/CMakeFiles/bbgpu.dir/video_core/pipeline_cache_core_serialization.cpp.o']
  names=('compiler.cpp','wire.cpp','cache.cpp')
  args=dict(commands={obj:'clang++ -fPIC'for obj in objects},
   dependencies={obj:{name,'abi.h'}for obj,name in zip(objects,names)},
   files={name:'a'*64 for name in (*names,'abi.h')},compiler={},compiler_information={})
  original=compiled_partitions(**args)
  for name,role in zip(names,('gcn_compiler','typed_wire','runtime_reader')):
   changed=compiled_partitions(**dict(args,files=dict(args['files'],**{name:'b'*64})))
   self.assertEqual({key for key in original if changed[key]!=original[key]},{role})
  after=compiled_partitions(**dict(args,files=dict(args['files'],**{'abi.h':'c'*64})))
  self.assertTrue(all(after[key]!=original[key]for key in original))
  with self.assertRaises(ValueError):compiled_partitions(**dict(args,commands={objects[0]:'clang++'}))

 def test_split_reader_uses_actual_new_object_and_keeps_the_registration_input(self):
  renderer='@build/CMakeFiles/bbgpu.dir/video_core/'
  register=renderer+'pipeline_cache_core_serialization.cpp.o'
  reader=renderer+'pipeline_cache_runtime_warmup.cpp.o'
  objects={'@build/CMakeFiles/bb-gpu-gcn-compiler.dir/compiler.o':'compiler.cpp',
           '@build/CMakeFiles/bb-gpu-typed-wire.dir/wire.o':'wire.cpp',
           register:'serialize.cpp',reader:'warmup.cpp'}
  args=dict(commands={obj:'clang++ -fPIC'for obj in objects},
            dependencies={obj:{name}for obj,name in objects.items()},
            files={name:'a'*64 for name in objects.values()},compiler={},compiler_information={})
  legacy=compiled_partitions(**args)
  split=compiled_partitions(**args,reader_split=True)
  self.assertEqual(set(legacy),set(split))
  self.assertNotEqual(legacy['runtime_reader'],split['runtime_reader'])
  self.assertEqual(split,compiled_partitions(**dict(args,files=dict(args['files'],**{'serialize.cpp':'b'*64})),reader_split=True))
  with self.assertRaisesRegex(ValueError,'normal runtime reader object required'):
   compiled_partitions(**dict(args,commands={obj:cmd for obj,cmd in args['commands'].items()if obj!=reader}),reader_split=True)

 def test_whole_component_provenance_is_not_an_ordinary_preparation_input(self):
  component=dict(library_sha256='3'*64,worker_sha256='4'*64,module_consumer_sha256='5'*64,
   layout_sha256='a'*64,source_layout_sha256='a'*64,library='bin/actual-role',schema=1,
   automatic_capture_schema=1,native_compilation_domains=self.domains)
  current=copy.deepcopy(component);changed=dict(self.domains,library_sha256='b'*64,worker_sha256='c'*64,module_consumer_sha256='d'*64,source_witness_sha256='e'*64)
  current.update(library_sha256='b'*64,worker_sha256='c'*64,module_consumer_sha256='d'*64,
   layout_sha256='f'*64,source_layout_sha256='f'*64,native_compilation_domains=changed)
  base=game_component_identity(component,self.domains)
  self.assertEqual(base,game_component_identity(current,changed))
  self.assertEqual(base,game_component_identity(dict(current,catalogue_scoped_source_schema=1),changed))
  self.assertEqual(base,game_component_identity(dict(current,pso_worker_linkage=PSO_STATIC_LINKAGE),changed))
  self.assertIsNone(game_component_identity(component,None))
  for patch in ({'automatic_capture_schema':2},{'unknown_future_control':'changed'},{'library':'bin/other-role'},
                {'catalogue_scoped_source_schema':2},{'pso_worker_linkage':'unreviewed'}):
   self.assertNotEqual(base,game_component_identity(dict(component,**patch),self.domains))
  for field in ('pipeline','module','serialization_abi'):
   d=dict(self.domains,**{field:'f'*64});c=dict(component,native_compilation_domains=d)
   self.assertNotEqual(base,game_component_identity(c,d))
  with self.assertRaises(ValueError):game_component_identity(current,self.domains)
  with self.assertRaises(ValueError):game_component_identity(dict(component,library_sha256='f'*64),self.domains)

 def test_detached_partitions_require_real_worker_and_exclude_renderer_objects(self):
  units={'bb-gpu-gcn-compiler':'compiler.cpp','bb-gpu-typed-wire':'wire.cpp',
         'bb-gpu-module-support':'support.cpp','game-preparation-host-services':'host.cpp',
         'game-module-preparer':'game_module_preparer.mm'}
  objects={f'@build/CMakeFiles/{target}.dir/{source}.o':source for target,source in units.items()
           if target in ('bb-gpu-gcn-compiler','bb-gpu-typed-wire')}
  objects.update({f'@build/CMakeFiles/{target}.dir@runtime/src/{source}.o':source
                  for target,source in units.items() if target not in ('bb-gpu-gcn-compiler','bb-gpu-typed-wire')})
  worker=next(name for name in objects if name.endswith('/game_module_preparer.mm.o'))
  commands={name:'["clang++"]' for name in objects}
  commands[worker]='["clang++", "-DBB_MODULE_STATIC_COMPILER=1"]'
  dependencies={name:{source,'abi.h'} for name,source in objects.items()}
  files={name:'a'*64 for name in (*units.values(),'abi.h','renderer.cpp')}
  def partitions(commands=commands,files=files):
   return compiled_partitions(commands=commands,dependencies=dependencies,files=files,
     compiler={},compiler_information={},detached=True)
  baseline=partitions()
  self.assertEqual(set(baseline),{'gcn_compiler','typed_wire','module_support','worker_host','module_worker'})
  self.assertEqual(partitions(files=dict(files,**{'renderer.cpp':'b'*64})),baseline)
  self.assertNotEqual(partitions(files=dict(files,**{'compiler.cpp':'b'*64})),baseline)
  self.assertTrue(all(partitions(files=dict(files,**{'abi.h':'b'*64}))[key]!=value for key,value in baseline.items()))
  for changed in ({**commands,worker:'["clang++"]'},
                  {**commands,worker:'["clang++", "-DBB_MODULE_STATIC_COMPILER=1", "-DBB_MODULE_DIAGNOSTIC=1"]'},
                  {**commands,'@build/CMakeFiles/bbgpu.dir@runtime/src/runtime.cpp.o':'["clang++"]'}):
   with self.subTest(changed=changed),self.assertRaises(ValueError):partitions(changed)

 def test_detached_actual_MachO_requires_exact_dependency_families(self):
  with tempfile.TemporaryDirectory() as td:
   worker=Path(td)/'game-module-preparer';worker.write_bytes(struct.pack('<4I',0xfeedfacf,0x0100000c,0,2))
   fmt='/opt/homebrew/lib/libfmt.12.dylib';xxhash='/opt/homebrew/lib/libxxhash.0.dylib';system='/usr/lib/libSystem.B.dylib'
   def query(edges):
    return patch('gpu_candidate_identity.output',return_value=f'{worker}:\n'+
     ''.join(f'\t{edge} (compatibility version 1.0.0, current version 1.0.0)\n' for edge in edges))
   with query([fmt,xxhash,system]):self.assertEqual(detached_module_edges(worker),([fmt,xxhash,system],{'fmt':fmt,'xxhash':xxhash}))
   for edges in ([fmt,system],[fmt,xxhash,'@rpath/libbbgpu.dylib'],[fmt,xxhash,'/usr/lib/libbbgpu.dylib'],
                 [fmt,xxhash,fmt],[fmt,xxhash,'/tmp/unrelated.dylib']):
    with self.subTest(edges=edges),query(edges),self.assertRaises(ValueError):detached_module_edges(worker)
   worker.write_bytes(struct.pack('<4I',0xfeedfacf,0x01000007,0,2))
   with query([fmt,xxhash,system]),self.assertRaises(ValueError):detached_module_edges(worker)

 def test_detached_package_identity_checks_exact_frozen_roles_without_renderer(self):
  with tempfile.TemporaryDirectory() as td:
   stage=Path(td).resolve();worker=stage/'bin/game-module-preparer';worker.parent.mkdir()
   worker.write_bytes(struct.pack('<4I',0xfeedfacf,0x0100000c,0,2))
   deps=stage/'deps-metal-arm64/lib';deps.mkdir(parents=True)
   fmt=deps/'libfmt.12.2.0.dylib';xxhash=deps/'libxxhash.0.8.4.dylib'
   fmt.write_bytes(b'fixture fmt');xxhash.write_bytes(b'fixture xxhash')
   frozen={str(p.relative_to(stage)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (worker,fmt,xxhash)}
   component=dict(module_worker_linkage=MODULE_STATIC_LINKAGE)
   native=dict(component,frozen_runtime=frozen);profile=SimpleNamespace(bundle=SimpleNamespace(native=native))
   def query(fmt_path):
    edges=[f'@loader_path/../deps-metal-arm64/lib/{fmt_path}',f'@loader_path/../deps-metal-arm64/lib/{xxhash.name}']
    return patch('gpu_candidate_identity.output',return_value=f'{worker}:\n'+
     ''.join(f'\t{edge} (compatibility version 1.0.0, current version 1.0.0)\n' for edge in edges))
   with query(fmt.name),patch('gpu_candidate_identity.subprocess.run')as sign:
    identity=module_worker_identity(worker,stage,component,runtime_profile=profile)
    self.assertEqual(identity['module_worker_linkage'],MODULE_STATIC_LINKAGE)
    self.assertNotIn('library',identity)
    self.assertEqual([call.args[0][-1] for call in sign.call_args_list],list(map(str,(worker,fmt,xxhash))))
    wrong=dict(frozen,**{str(fmt.relative_to(stage)):'0'*64})
    with self.assertRaises(ValueError):identify_static_module(worker,stage,wrong)
    with self.assertRaises(ValueError):identify_static_module(worker,stage,{k:v for k,v in frozen.items()if k!=str(xxhash.relative_to(stage))})
   with self.assertRaises(ValueError):module_linkage({},profile)
   with self.assertRaises(ValueError):module_linkage(component,None)
   with self.assertRaises(ValueError):module_linkage(dict(module_worker_linkage=None),profile)

 def test_detached_private_worker_requires_matching_qa_native_manifest(self):
  with tempfile.TemporaryDirectory(dir='/private/tmp') as td:
   stage=Path(td).resolve()
   worker=stage/'bin/game-module-preparer'
   component=dict(module_worker_linkage=MODULE_STATIC_LINKAGE)
   frozen={'bin/game-module-preparer':'a'*64}
   native=dict(component,schema=1,production=False,game_runtime='arm64',frozen_runtime=frozen)
   manifest=stage/'NATIVE-METAL.json'
   manifest.write_text(json.dumps(native))
   with patch('gpu_candidate_identity.identify_static_module',return_value=component) as verify:
    self.assertEqual(module_worker_identity(worker,stage,component),component)
    verify.assert_called_once_with(worker,stage,frozen)
   self.assertEqual(module_linkage(component,None,stage=stage),MODULE_STATIC_LINKAGE)
   for invalid in (dict(native,production=True),dict(native,game_runtime='fex-arm64'),
                   {k:v for k,v in native.items() if k!='module_worker_linkage'}):
    manifest.write_text(json.dumps(invalid))
    with self.assertRaises(ValueError):module_linkage(component,None,stage=stage)

 def test_resume_still_verifies_frozen_module_bytes_without_rechecking_unused_worker(self):
  with tempfile.TemporaryDirectory() as td:
   stage=Path(td).resolve()
   roles=dict(worker='bin/game-pso-preparer',module_consumer='bin/game-module-preparer',
              library='bin/gpu-metal-arm64/libbbgpu.dylib',layout='native-runtime-inputs/layout.json',
              source_root='native-runtime-inputs/layout-source')
   component=dict(roles,schema=1,kind='blood-echoes-game-pso-component',enabled=True,production=True,
                  module_worker_linkage=MODULE_STATIC_LINKAGE,coherent_renderer=True,diagnostic_only=False)
   for name,role in roles.items():
    path=stage/role
    if name=='source_root':
     path.mkdir(parents=True);continue
    path.parent.mkdir(parents=True,exist_ok=True);path.write_text(name)
    component[name+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
   component['native_compilation_domains']=dict(self.domains,library_sha256=component['library_sha256'],
    worker_sha256=component['worker_sha256'],module_consumer_sha256=component['module_consumer_sha256'])
   (stage/'GAME-PSO-COMPONENT.json').write_text(json.dumps(component))
   profile=SimpleNamespace(bundle=SimpleNamespace(stage=stage,local={},
     native=dict(module_worker_linkage=MODULE_STATIC_LINKAGE)),
     native_identity=lambda _:dict(library=str(stage/roles['library']),library_sha256=component['library_sha256']))
   with patch('game_pso_component.load_canonical_layout',return_value=self.layout), \
        patch('game_pso_component.module_worker_identity',return_value={}) as verify:
    self.assertEqual(load(stage,runtime_profile=profile,verify_module_worker=False)['module_consumer'],
                     stage/roles['module_consumer'])
    verify.assert_not_called()
    load(stage,runtime_profile=profile)
    verify.assert_called_once()
    (stage/roles['module_consumer']).write_text('changed')
    with self.assertRaisesRegex(ValueError,'packaged module consumer changed'):
     load(stage,runtime_profile=profile,verify_module_worker=False)

if __name__=='__main__':unittest.main()
