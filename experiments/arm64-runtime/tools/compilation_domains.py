"""Compile identity vs launch provenance. Digests are NOT artifact admission.

This is shared by the actual manifest/builder paths; native per-input keys remain
intact. Retained library adoption validates the original full native request.
Unknown options remain in compatibility, explicitly marked for field audit.
"""
import hashlib,json,re

HEX=re.compile(r'[0-9a-f]{64}')
NATIVE_DOMAINS_KIND='normal-CMake-native-compilation-domains-v1'
NATIVE_DOMAIN_FIELDS=frozenset(('schema','kind','pipeline','module','serialization_abi',
 'library_sha256','worker_sha256','module_consumer_sha256','source_witness_sha256'))

def native_domains(value,*,library,worker,module=None,abi=None):
 """Validate a package-time normal-build witness against CURRENT actual code.

 Source dependencies are confirmed during packaging, never rescanned here.
 These digests are compatibility identities, not a replacement code authority.
 """
 if not isinstance(value,dict)or set(value)!=NATIVE_DOMAIN_FIELDS or type(value['schema'])is not int or value['schema']!=1 or value['kind']!=NATIVE_DOMAINS_KIND:raise ValueError('normal native code domain contract required')
 if any(not isinstance(value[k],str)or not HEX.fullmatch(value[k])for k in NATIVE_DOMAIN_FIELDS-{'schema','kind'}):raise ValueError('complete native code domain identities required')
 if value['library_sha256']!=library or value['worker_sha256']!=worker or(module is not None and value['module_consumer_sha256']!=module):raise ValueError('native code domain differs from actual code')
 if abi is not None and value['serialization_abi']!=abi:raise ValueError('native code domain serialization ABI differs')
 return value

def pipeline_context(context,domains,layout):
 """Only completed native pipeline work uses this narrower code domain."""
 if domains is None:return context
 from game_pso_progress_identity import layout_abi_identity
 native_domains(domains,library=context['library_sha256'],worker=context['worker_sha256'],abi=layout_abi_identity(layout))
 # Actual native code/load-edge admission still precedes this projection.
 # Python input/result readers are independently bound by recipe protocols.
 return {**{k:v for k,v in context.items()if k not in('worker_sha256','library_sha256','layout_sha256','runner_sha256')},
  'native_pipeline_domain':domains['pipeline'],'serialization_abi':domains['serialization_abi']}
# The native worker/DSO, ABI, actual input manifest, concrete compiler options,
# local toolchain/environment and artifact bytes are separate Schedule fields.
# These are the Python input/admission/scheduling protocols for that proof.
# Whole-bundle admission still checks EVERY frozen tool before invocation.
PSO_SCHEDULE_PROTOCOLS=frozenset(('prepare_game_psos.py','game_pso_queue.py','game_pso_admission.py',
 'compilation_domains.py',
 'game_pso_progress_identity.py','game_pso_owned_audit.py','decode_shader_cache.py',
 'pso_startup_schedule.py','startup_change_journal.py','incremental_file_hashes.py',
 'launcher_game_catalog.py','recipe_preparation_schedule.py','resource_parse_products.py',
 'local_metal_builder.py'))

# Recipes compare the complete CURRENT unit and mutation-sensitive byte proofs
# for its exact native inputs/outputs. They do not replay source discovery,
# decoding, or a whole-tree journal. The full-batch Schedule still binds those
# protocols; changing them must not discard independently verified recipes.
# File/directory/digest proof helpers now live in recipe_preparation_schedule.py,
# whose complete bytes remain bound here; catalogue discovery is not replayed.
PSO_RECIPE_PROTOCOLS=PSO_SCHEDULE_PROTOCOLS-frozenset((
 'game_pso_queue.py',
 'decode_shader_cache.py','pso_startup_schedule.py',
 'startup_change_journal.py','incremental_file_hashes.py','launcher_game_catalog.py'))

METAL_LIBRARY_PRODUCER = 'local_metal_builder.py'
METAL_LIBRARY_PROTOCOL = 'metal_library_protocol.py'


def _split_library_role(roles):
 return (roles - {METAL_LIBRARY_PRODUCER}) | {METAL_LIBRARY_PROTOCOL}


def pso_schedule_identity(admitted_tools):
 if not isinstance(admitted_tools,dict) or not PSO_SCHEDULE_PROTOCOLS <= set(admitted_tools):
  raise ValueError('complete admitted PSO protocols required')
 split = METAL_LIBRARY_PROTOCOL in admitted_tools
 # Whole-package admission still verifies the producer. A completed recipe
 # depends on the exact request/compiler protocol and the verified library
 # bytes, independently of how those bytes were queued or published.
 names = _split_library_role(PSO_SCHEDULE_PROTOCOLS) if split else PSO_SCHEDULE_PROTOCOLS
 selected = {name: admitted_tools[name] for name in sorted(names)}
 if any(not isinstance(admitted_tools[name],str) or not HEX.fullmatch(admitted_tools[name])
        for name in names | {METAL_LIBRARY_PRODUCER}):
  raise ValueError('actual admitted PSO protocol bytes required')
 return dict(schema=2 if split else 1,kind='pso-scheduling-protocols',files=selected)


def recipe_schedule_identity(schedule):
 """Project an admitted full contract, preserving legacy exact bindings."""
 if (not isinstance(schedule,dict) or set(schedule)!={'schema','kind','files'}
     or type(schedule['schema']) is not int or schedule['schema'] not in (1,2)
     or schedule['kind']!='pso-scheduling-protocols'):
  raise ValueError('supported full PSO scheduling contract required')
 files=schedule['files']
 split = schedule['schema'] == 2
 full = _split_library_role(PSO_SCHEDULE_PROTOCOLS) if split else PSO_SCHEDULE_PROTOCOLS
 recipes = _split_library_role(PSO_RECIPE_PROTOCOLS) if split else PSO_RECIPE_PROTOCOLS
 if (not isinstance(files,dict) or set(files)!=full
     or any(not isinstance(v,str) or not HEX.fullmatch(v) for v in files.values())):
  raise ValueError('complete admitted PSO protocol bytes required')
 return dict(schema=2,kind='per-recipe-input-protocols',files={name:files[name] for name in sorted(recipes)})


def current_pso_schedule_identity(tools):
 """Apply the same boundaries to the actual loaded private-QA tools."""
 from pathlib import Path
 from game_pso_owned_audit import checked_bytes
 import os
 root=Path(tools).absolute()
 if root!=root.resolve(strict=True) or not root.is_dir():
  raise ValueError('canonical loaded tools required')
 names = PSO_SCHEDULE_PROTOCOLS
 if os.path.lexists(root/METAL_LIBRARY_PROTOCOL):
  names = names | {METAL_LIBRARY_PROTOCOL}
 values={}
 for name in names:
  raw,_=checked_bytes(root/name,limit=4*1024*1024)
  values[name]=hashlib.sha256(raw).hexdigest()
 return pso_schedule_identity(values)

# Audited execution-only consumers: mtl_scheduler.mm, mtl_render_list.mm,
# mtl_runtime.mm. These affect residency/fences/staging, not source generation.
EXECUTION_OPTIONS=frozenset(('BB_MTL_PRECISE_RESIDENCY','BB_MTL_COALESCE_BARRIERS',
 'BB_MTL_HOT_STAGING_REUSE','BB_MTL_GPU_TIMING',
 # mtl_pso_cache.mm persist_enabled changes serialization only; the concrete
 # compile options/descriptor are separately keyed. FinishMainPreparation only
 # flushes/releases archive objects. ShaderCompiler's LibraryMemo retains live
 # functions, without changing their actual MSL, options or native identity.
 'BB_MTL_PERSIST_WARM_ARCHIVE','BB_MTL_RELEASE_WARM_ARCHIVE','BB_MTL_LIBRARY_REUSE',
 # BufferCache installs guest freshness callbacks and CPU read protections;
 # remote live-payload code checks those protections at use. Neither flag is
 # read by shader/source generation or PSO descriptor construction. Actual
 # source bytes, full native keys and runtime resource checks remain separate.
 'BB_GUEST_HOOKS','BB_LAYER_READ_TRAPS'))
# Actual source/function compilation controls read by mtl_shader.mm and
# PsoCache's native compatibility options. Keep concrete values, including unset
# vs explicitly supplied values; unknown future controls are never dropped.
COMPILE_OPTIONS=frozenset(('BB_MTL_STRICT_FLOAT','BB_MTL_RELAXED_MATH',
 'BB_MTL_VERTEX_MATH','BB_MTL_RELAX_VERTEX','BB_MTL_FRAGMENT_UNIFORMS','BB_MTL_COPY_PAIR','BB_GS_DEBUG','BB_MTL_TWO_LEVEL_BDA',
 'MTL_SHADER_VALIDATION','MTL_SHADER_VALIDATION_ENABLE_PIPELINES',
 'MTL_SHADER_VALIDATION_DISABLE_PIPELINES','MTL_DEBUG_LAYER'))

def digest(value):
 return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def split_manifest(manifest):
 if not isinstance(manifest,dict)or type(manifest.get('schema'))is not int or manifest['schema']not in(1,2):raise ValueError('complete manifest required')
 fields={'schema','translator','game','options','profile'}|({'native_domains'}if manifest['schema']==2 else set())
 if set(manifest)!=fields:raise ValueError('complete manifest fields required')
 if not manifest['translator']or not manifest['game']or not manifest['profile']:raise ValueError('missing witnessed manifest identity')
 for group in('translator','game'):
  for row in manifest[group].values():
   if set(row)!={'sha256','bytes'}or not isinstance(row['sha256'],str)or not HEX.fullmatch(row['sha256'])or type(row['bytes'])is not int or row['bytes']<=0:raise ValueError('actual manifest byte identity required')
 options=manifest['options']
 if not isinstance(options,dict)or any(not isinstance(k,str)or not isinstance(v,str)for k,v in options.items()):raise ValueError('concrete option strings required')
 compiler=dict(schema=2,kind='gpu-compilation-compatibility',translator=manifest['translator'],
  profile=manifest['profile'],options={k:v for k,v in options.items()if k not in EXECUTION_OPTIONS})
 selection=dict(schema=1,kind='launch-selection-provenance',game=manifest['game'],
  execution_options={k:v for k,v in options.items()if k in EXECUTION_OPTIONS})
 if manifest['schema']==2:
  if set(manifest['translator'])!={'gpu_library'}:raise ValueError('normal domain requires the actual selected GPU library')
  domains=manifest['native_domains']
  native_domains(domains,library=manifest['translator']['gpu_library']['sha256'],worker=domains.get('worker_sha256')if isinstance(domains,dict)else None)
  selection['actual_translator']=compiler.pop('translator')
  selection['normal_native_build_witness']=domains
  compiler.update(schema=3,native_pipeline_domain=domains['pipeline'],serialization_abi=domains['serialization_abi'])
 return dict(compilation_token=digest(compiler),compilation_manifest=compiler,
  selection_token=digest(selection),selection_manifest=selection,
  unclassified_options=sorted(set(options)-EXECUTION_OPTIONS-COMPILE_OPTIONS),artifact_authority=False)

def library_product_key(request,build_id):
 """Full real MSL/options/build identity, separate from original cohort/key.

 Preserve native v1 entry semantics and v2 full-library semantics. Verify the
 ORIGINAL native key first; this portable product key never authorizes import.
 """
 from metal_library_protocol import REQUEST_FIELDS,LIBRARY_REQUEST_FIELDS,INVARIANT_REQUEST_FIELDS,derive_key,RECIPE,LIBRARY_RECIPE,INVARIANT_RECIPE
 schema=request.get('schema');expected={1:REQUEST_FIELDS,2:LIBRARY_REQUEST_FIELDS,3:INVARIANT_REQUEST_FIELDS}.get(schema)if type(schema)is int else None
 if expected is None or set(request)!=expected:raise ValueError('complete supported native library request required')
 if any(not isinstance(v,str)for k,v in request.items()if k not in('schema','preserve_invariance')):raise ValueError('concrete native request values required')
 if schema==3 and (type(request['preserve_invariance'])is not bool or not request['preserve_invariance']):raise ValueError('explicit native invariant option required')
 if request['recipe']!={1:RECIPE,2:LIBRARY_RECIPE,3:INVARIANT_RECIPE}[schema]:raise ValueError('actual native recipe required')
 for value in(request['cohort'],request['source_sha256'],build_id):
  if not isinstance(value,str)or not HEX.fullmatch(value):raise ValueError('bounded compilation identity required')
 if derive_key(request)!=request['key']:raise ValueError('original full native key mismatch')
 # Cohort, key and locations remain provenance. All other native request
 # fields are retained; do not invent equivalence for source or options.
 inputs={k:v for k,v in request.items()if k not in('cohort','key')}
 return digest(dict(schema=1,kind='metal-library-product',inputs=inputs,toolchain_build_id=build_id))
