"""Same-supervisor F3 scheduling hint, never an artifact or source authority."""
from contextlib import nullcontext
from pathlib import Path
import hashlib,json,os,re,shlex,sqlite3,stat,subprocess,time
from launcher_game_catalog import directory,file_sha,digest,read_ready,write_json
from game_pso_owned_audit import checked_bytes

HEX32=re.compile(r'[0-9a-f]{32}')
HEX64=re.compile(r'[0-9a-f]{64}')
WARM_MAX_BYTES=8*1024*1024
WARM_INTERNAL=frozenset(('_warm_source_refreshed','_warm_product_history_recovered','_warm_binding_migrated','_warm_payload_digest','_warm_native_recovery','_warm_runtime_records_refreshed','_warm_library_delta','_warm_pso_delta','_warm_pso_captures','_warm_pso_library_builder','_warm_pso_library_pending','_warm_pso_extended','_warm_pso_repaired'))

# These run before/after GPU preparation in the original launcher. The actual
# resulting boot/content/settings and GPU cohort remain in the warm binding.
# Formal profile admission checks fex_component.py before binding; CPU
# preparation also runs independently after GPU reuse. Its role validation is
# not a shader compiler input. Unknown tools and all other fields stay bound.
NON_GPU_PREPARATION_TOOLS=frozenset(('image_preparation_products.py',
    # Stores optional per-recipe hints on a preparation miss; never a compiler
    # or a dependency of an already completed source/product warm schedule.
    'recipe_proof_store.py',
    # Decoded-source storage only serves a preparation miss. Current source
    # decoder/freezer code and actual native compiler identities stay bound.
    'module_source_products.py',
    'bbcpu_launch.py','bbcpu_compile_schedule.py','bbcpu_resume_catalog.py',
    'fex_launch.py','fex_container.py','cpu_code_map.py','fex_component.py'))

# run_manifest dispatches the already selected, fully keyed native units. It
# cannot change source generation, native options or the required input set.
# Whole-package admission still checks its current bytes, and a preparation
# miss still uses the current queue. Do not bind its paging/reporting code to
# already completed GPU work. Unknown tools remain dependencies.
GPU_DISPATCH_TOOLS=frozenset(('game_pso_queue.py','launcher_game_pso.py',
    'launcher_local_aot.py','launcher_runtime_profile.py','cache_retention.py'))
# These admitted entry/orchestration files do not compile shader bytes. Bind
# the required preparation workflow, not their reporting/path/signature code.
# A change to required stages, input discovery or accepted completion semantics
# MUST update this protocol (and any newly required component capability).
# Concrete producers/decoders, unknown tools, sources, compile options and the
# normal native domains remain separate dependencies below. F3 stays byte-bound.
GPU_FLOW_PROTOCOL='required-inputs-and-static-runtime-records-v3'
# Preserve the on-disk v3 identity of the last byte-bound controller (31225c2c).
# This is a fixed wire value, never a list of allowed builds. Bump GPU_FLOW_PROTOCOL
# for changes to module coverage, recipe selection or acceptance of completed work.
MODULE_FLOW_V3='51252d9ef9733b066fbc728531ca93d326ca9ca9704319bcc1f00c843ef09f89'

# This reader schedules already completed work; it does not generate MSL,
# descriptors or machine code. Package admission still verifies its CURRENT
# bytes. Change this protocol when the saved binding/inventory interpretation
# changes, not for queue, diagnostics or runtime-output bookkeeping edits.
GPU_HINT_PROTOCOL='warm-preparation-schedule-v1'
REVIEWED_HINT_PREDECESSORS={
    'warm-preparation-schedule-v1':('401df1608be483acfab65ef54c10e4e9a7f637eff8af67e0048c4813ee70804a',)}

# Exact emitted SOURCE-PARITY documents for the reversible translation check
# hook. No compiler/parser/merger, patch, image or selected asset bytes change.
# Only ordinary GPU scheduling uses this alias; F3 still binds CURRENT code
# and supervisor, and all actual source/product history checks remain active.
REVIEWED_SOURCE_SCHEDULE_ALIASES={
    'ff28984cc498d02f10e132f25dc10643f9d88354301efa6ec9782b8c126f54cb':
    'e850c2e7489f991ad4f8470296a93050f2728292a6174535eab19ad1c2296999',
    # Same original merge policy and final source bytes; retain the admitted
    # sparse view across launches instead of rebuilding its temporary links.
    '06bb4d0e9a4eb1b258eb2078b68489ee2f804cbafe8dc1f5abafb578eba14c44':
    'e850c2e7489f991ad4f8470296a93050f2728292a6174535eab19ad1c2296999'}

# This exact entry change only dispatches a previously completed schedule after
# ORIGINAL current-source confirmation. Option collection, native inputs and
# all compiler/producer code are unchanged. Unknown entry revisions stay bound;
# package/F3 identity continues to use the full actual CURRENT bytes.
REVIEWED_ENTRY_SCHEDULE_ALIASES={
    '456a01c6df88a71843c84cdea92c2dced0fff6f6bccb11650fbbe426bb7dee1a':
    '13add9cfa48a9df80967c785e7ee5c4b1f8200c7d2a527b367ae9c1aa62753bc'}

# Exact reviewed journal transport changes, never shader inputs. Complete
# histories remain required, including distinct overlapping old event IDs.
# The lossless envelope expands decoded capacity, not the wire/hint budget.
REVIEWED_JOURNAL_SCHEDULE_ALIASES={
    # Longer FullHistory replay and late-event rejection, same compiler inputs.
    'e591ff33b4b3e1927f9a690af46934af9b58a87b62768f98b1b337204dabbc12':
    'fcef1d291f22e76039a3811cccfbc51584f12eee48151451ae8d59f2168071ea',
    # Optional closing cursor for code receipts only. Same native query and overlap.
    'f9ea758d7bb39084a128578d603304bf5527c0f4856891039baa1763f6676fd2':
    'fcef1d291f22e76039a3811cccfbc51584f12eee48151451ae8d59f2168071ea',
    # Same roots, complete-history/flush gates and exact event tuples; only
    # independent stream history waits overlap. No compiler or ABI change.
    'd513829736308397b09823a28944c7943fec3e2706bdeec4bbe9d4382f7a339b':
    'fcef1d291f22e76039a3811cccfbc51584f12eee48151451ae8d59f2168071ea',
    '03f7d58977b50e3aaee8b3768e0ae215bc19f7cef05b1a1d642b5fa81bfe4ec0':
    'fcef1d291f22e76039a3811cccfbc51584f12eee48151451ae8d59f2168071ea',
    'ee60e2c1a8f403093d1d2dc3cb0a15bbd088175718e6f8bc1cc7de2be7acce4b':
    'fcef1d291f22e76039a3811cccfbc51584f12eee48151451ae8d59f2168071ea'}

# Pure reader dispatch: the SAME complete index validation runs before any row
# is used; an unchanged product history no longer consumes inventory rows.
REVIEWED_INVENTORY_SCHEDULE_ALIASES={
    # Same format and limits. Report the actual size on publication failure.
    '8d79af7cab758b62f956a7d7a0c1911668a8d02f084a0c7cb5e953ee4f367ed5':
    '0aa910c99dd7632aa425009c50132af7f95ff6541f2aa90a1bb755e3d0b174c2',
    # Private damaged-index retention/republication only; reader/schema same.
    '6ce0d619b24829154dd5d48845f23a03c6dd4822f1a2bba24f8ee9d43d58f56b':
    '0aa910c99dd7632aa425009c50132af7f95ff6541f2aa90a1bb755e3d0b174c2',
    # Enumerate the same authenticated rows only after product history fails.
    '67819e30654ff18d7a88a7f459391694b6bffc634ca9869bc258acbc0d9afbe3':
    '0aa910c99dd7632aa425009c50132af7f95ff6541f2aa90a1bb755e3d0b174c2',
    '44e6c49a710f182394083c45e5f24592c27a681a8ef1a1163b68bc95a289d3a6':
    '0aa910c99dd7632aa425009c50132af7f95ff6541f2aa90a1bb755e3d0b174c2'}

# Exact reviewed source-view proof transport only: same source selection,
# original merger, readonly byte proof, and native journal/ABI rules. The
# larger envelope retains complete native history instead of truncating it.
# Package and F3 still bind current bytes; unknown revisions stay distinct.
REVIEWED_SOURCE_VIEW_SCHEDULE_ALIASES={
    # Verified source descriptor clone construction only; source byte proof,
    # snapshot contents/schema and compiler inputs remain unchanged.
    'da3cf6d316938499d5ecef8415df3bc5fad4cafd03d5376f1d5c5602b0981ad2':
    'e19b4502b32044dbb2b6b250a4ce7756196f82007c541608fd07bd9f5ff20462',
    # First complete base namespace/leaf verification closes its original
    # BEFORE history and can reuse it within this preparation. Source proof,
    # selected bytes, compiler inputs and native admission are unchanged.
    '646110b5ee3a34ae50d1c08280752694afe974220b4c54c6290f018f6551d3c9':
    'e19b4502b32044dbb2b6b250a4ce7756196f82007c541608fd07bd9f5ff20462',
    '8ce840ad787e564ea46534338eb6139df3d7add215459685a71cf0eef6e11238':
    'e19b4502b32044dbb2b6b250a4ce7756196f82007c541608fd07bd9f5ff20462'}

# Exact readers of the same event tuples, now accepting the bounded lossless
# envelope. No source hash, dependency set, recipe or artifact admission changed.
# Closing an unchanged app-code history interval renews only the cursor.
# Current source bytes, native load edges and compiler inputs are still verified.
REVIEWED_EVENT_READER_ALIASES={
    ('code_registration.py','a2fe525165e4b871e60e4b1abc0144942209b171e3ec8a86759f688bf2f81d53'):
    'ce7ee23c155d986ae3c324774b240e5717a0d8e8f2f9b38f847b80e7005f4df6',
    ('incremental_file_hashes.py','e24629718e4c633281b093c4697fc6b89a8a0af9c761fa8f14d632413e74e438'):
    '416956b211da40f7d831b39ff5488dc97a2192f619586e0165a45a9ef84dff9c',
    ('pso_selected_schedule.py','9534b8e35f5ef733729077919f8db6ae0841d5488649a0a1ab4d5795fe53f242'):'7865d83f5971ed2273b1aaf8a0ec80589e15444936ee2f656fb95db08ecc1d26',
    ('incremental_file_hashes.py','9d37fc60f09302a38b7a11994c5a9132265e229dc21e8703e981e9a3417f7a16'):'416956b211da40f7d831b39ff5488dc97a2192f619586e0165a45a9ef84dff9c',
    ('pso_selected_schedule.py','5e0afee85b01b93b2112e247ded7c94323daf6ac34a3625c6168b8eb729248a1'):'7865d83f5971ed2273b1aaf8a0ec80589e15444936ee2f656fb95db08ecc1d26',
}

# Exact recipe-proof storage only: original row/hash/input/native checks and
# compiler read set are unchanged. Keep unknown readers distinct; whole-bundle
# admission still verifies current bytes before invoking this transport.
REVIEWED_RECIPE_STORE_ALIASES={
    ('recipe_preparation_schedule.py','6774e9d0ff8eeb1c9c67f152eb62bef9f3cc1670ee9fa7db6b5349b3e6ff599b'):'d87cfb34e29573a627e730a62b027f075773d3b332b1f25076c71f73a223751e',
    ('resource_parse_products.py','a01baf106d6ba0710396c4ee55ea26e43e68aeb196e837410699cdea46aca9ef'):'ced894add21d6d9d8ad6ee2d52b49705322f40325f663a2b837760aae0570212',
    ('recipe_preparation_schedule.py','f150324971e887e97da46a2cb0a3c44dbbe5b0c979ece44376cc15fa50677cd1'):'d87cfb34e29573a627e730a62b027f075773d3b332b1f25076c71f73a223751e',
}

RECIPE_STORE_TRANSPORT_SHA='ff594ca107e2d9a52b52ab139854e057933c5202df5205a1607671fa4ef3acd8'

def recipe_reader_identity(code):
    if not isinstance(code,dict)or code.get('kind')!='per-recipe-input-protocols'or not isinstance(code.get('files'),dict):return code
    from launcher_runtime_profile import code_bytes
    actual=code_bytes(Path(__file__).with_name('recipe_proof_store.py'),limit=4*1024*1024,content=False)[1]['sha256']
    files={name:REVIEWED_RECIPE_STORE_ALIASES.get((name,value),value)for name,value in code['files'].items()}
    if actual!=RECIPE_STORE_TRANSPORT_SHA:files['recipe_proof_store.py']=actual
    return dict(code,files=files)

# Only ordinary GPU scheduling may keep its prior identity for this exact
# selected-entry admission change. No compiler input/output changed; the
# previous stricter proof remains sufficient for unchanged inputs. Actual
# package, F3 and ModuleProducts validator identities still bind current bytes.
REVIEWED_SELECTED_SOURCE_SCHEDULE_ALIASES={
    '149b153912c35f6c865a821000b1e6e947c03076a1c5792f34dba8f56a822f3b':
    'dd0a4ff11d5f1613b9243bf45b5bb4a19b0d30b925e92e0c45f22a1b2c28174e'}

# Optional output-only repair dispatch, using the same completed manifest and
# unchanged original queue config/runner. Required inputs and native authority
# are unchanged; package/F3 bind current bytes, unknown revisions stay distinct.
REVIEWED_REQUIRED_RECOVERY_ALIASES={
    ('launcher_game_pso.py','e885f55a5a369d4d2f30589954b499d46a79590550dc91d290a04830f3fafc88'):
    'd520cabcd332963e093c764c4e3105df55474934d1434fa220e6bf799485e21d',
    ('launcher_local_aot.py','11aec43e6ffaf66678aac819c1180ab7148ebb5e91f952c2a0424db79cb8a119'):
    '13add9cfa48a9df80967c785e7ee5c4b1f8200c7d2a527b367ae9c1aa62753bc'}

# Exact formal Mod path-role addition only. It admits the original sealed
# producer output, without changing any selected byte, source/native reader,
# compiler, or GPU result. Package and F3 retain full current code identity.
REVIEWED_FORMAL_PATH_SCHEDULE_ALIASES={
    '4c87c41bb39d17af11f67fdb3a34ce2822fdc8c559561def238fbb478938bd21':'a3994a7119cc737827cbe410aaac970f054e4d578474dd386ef20930e972656b'}

# These revisions change where the detached worker is admitted. The formal
# resume does not start it, and the full path keeps its native verification.
# Preserve the previous schedule only for these exact source changes; a
# later change to required module preparation still changes the proof key.
REVIEWED_MODULE_ADMISSION_SCHEDULE_ALIASES={
    # Only filters impossible peer routes and shares same-pass index checks.
    # Frozen source and native replay remain mandatory for selected candidates.
    ('game_companion_modules.py','b0a0bb603915234ca97f7953f2968b91104790425ca7c605c2d488811646afe4'):
    'd82b273ba0708cff7902f89cda62288fe87bde4ba82621254608ef39411ff49b',
    # Count-only wrappers yield the original items in order. No changes to
    # compiler inputs, admission or completion. Keep unrelated edits distinct.
    ('game_companion_modules.py','70fad602f52c627ae68145392ff638bd345bcfc6decff924568d2adbe5e9b083'):
    'd82b273ba0708cff7902f89cda62288fe87bde4ba82621254608ef39411ff49b',
    ('game_pso_component.py','d9196be64f023e463293860261a3959976784d7da76e308116410743affe5875'):
    '98fa290c48008e191a28d55df3e79a78c8e077f837cef34db1f6256b554e628d',
    # Cross-selection typed companion proof shares journal calls for already
    # admitted read sets. Complete inputs, native verification and publication
    # of previously completed schedules retain the same compiler contract.
    ('game_companion_modules.py','d0203be24a8be6cff20ad0fee57262b1abc72af99eb492a2f454c683c7302323'):
    'd82b273ba0708cff7902f89cda62288fe87bde4ba82621254608ef39411ff49b',
    # Only selected delta dispatch and same-phase source-history reuse.
    # Completed manifests, native inputs and publication checks remain valid.
    ('launcher_static_variants.py','ff5f48a81c34cd40a51a7b46f40bcfb8662c3a11a9113790018b95a7c146e8b1'):
    '6844725841cbc20366faf171acb5e0dd661da1445e1eeea5f96125224b65f205',
    ('module_product_schedule.py','cba36744a2063ad7ecec289c9dcc670600f62cee308ee9d746139cdc51a69672'):
    'ba8d7824a5c39d8fd1d5fbf95ae33b4f464dd8f672b29b4c9fd9f9806a4d972f'}

# Only completed warm schedules. This exact change switches code admission and
# the worker load-edge observer; the queue, inputs, recipe and output proofs
# stay the same. Current native roles and compiler namespaces are independent.
REVIEWED_PSO_ADMISSION_SCHEDULE_ALIASES={
    ('game_pso_component.py','f8c905143701e16fa1df7ebdf7a8863b29b935bfa9e5f60bc3fbad425d564ceb'):
    '98fa290c48008e191a28d55df3e79a78c8e077f837cef34db1f6256b554e628d',
    ('prepare_game_psos.py','36b9eb4da158fed2ccb333d6aa4e6ca8913dff0be79224e784b477f5d548c160'):
    '1b6f4088db173f96f5525fda8a44db0f08d9e0d29adb1bbcc1dd06fba349a224',
    ('gpu_candidate_identity.py','a2dddca0cc7ba9f88bc8086092471185ef8736ef38ae63480a5eadab3e8f1b61'):
    '0c28288df932cb12bfe070f1e60484d4b0672e1df3c490097568a92dae975f31'}

def repair_queue_tool_identity(value):
    # This exact edit only dispatches selected repairs under a verified local
    # library interval. Normal queue proofs and actual native checks are unchanged.
    if value=='be00aa71902ab90919f9be1b9243850899f48f2ba5e96b422f2b437022f02a2e':
        return '36b9eb4da158fed2ccb333d6aa4e6ca8913dff0be79224e784b477f5d548c160'
    return value

def _gpu_tool_identity(name,value):
    if name=='prepare_game_psos.py':value=repair_queue_tool_identity(value)
    value=REVIEWED_REQUIRED_RECOVERY_ALIASES.get((name,value),value)
    value=REVIEWED_MODULE_ADMISSION_SCHEDULE_ALIASES.get((name,value),value)
    value=REVIEWED_PSO_ADMISSION_SCHEDULE_ALIASES.get((name,value),value)
    if name=='game_module_admission.py':return REVIEWED_SELECTED_SOURCE_SCHEDULE_ALIASES.get(value,value)
    if name in ('resource_parse_products.py','recipe_preparation_schedule.py'):return REVIEWED_RECIPE_STORE_ALIASES.get((name,value),value)
    if name in ('incremental_file_hashes.py','pso_selected_schedule.py','code_registration.py'):return REVIEWED_EVENT_READER_ALIASES.get((name,value),value)
    # Only this reviewed cursor-maintenance change has identical compiler
    # semantics. Actual tool registration still binds the new rule bytes,
    # re-identifies the tools on migration and checks both IDs on reuse.
    if name=='tool_environment_registration.py' and value=='e6729e80a184b2e0f82f388fafe458f795e305bdb49fed974932983fb00d615e':
        return 'b3001747d1cb6bb820e5081da54e638541860218649047b86506c2527b4cf7e7'
    if name=='quick_restart_preparation.py':return digest(dict(protocol=GPU_HINT_PROTOCOL))
    if name=='launcher_local_aot.py':return REVIEWED_ENTRY_SCHEDULE_ALIASES.get(value,value)
    if name=='startup_change_journal.py':return REVIEWED_JOURNAL_SCHEDULE_ALIASES.get(value,value)
    if name=='warm_product_inventory.py':return REVIEWED_INVENTORY_SCHEDULE_ALIASES.get(value,value)
    if name=='launcher_source_view.py':return REVIEWED_SOURCE_VIEW_SCHEDULE_ALIASES.get(value,value)
    if name=='launcher_runtime_profile.py':return REVIEWED_FORMAL_PATH_SCHEDULE_ALIASES.get(value,value)
    return value

# Exact generated bootstrap change only adds the admitted proof-store role to
# its closure check. Dispatch, compiler inputs and option collection are equal.
REVIEWED_BOOTSTRAP_SCHEDULE_ALIASES={
    'a0d7df2b3f93693f48fc268d76534692806603ff81cbefe96120e609d5cc28d5':
    '900560e9f65115187f072ef5fb8aa5f60074ac1e0edfd74c1d69984abb847095'}

def _gpu_manifest_fields(manifest):
    if 'startup_bootstrap_sha256'not in manifest:return manifest
    value=manifest['startup_bootstrap_sha256']
    return dict(manifest,startup_bootstrap_sha256=REVIEWED_BOOTSTRAP_SCHEDULE_ALIASES.get(value,value))

def game_component_identity(component,domains):
 """Ordinary preparation inputs from an ALREADY admitted normal component.

 Actual role/layout bytes were confirmed by RuntimeProfile.archive_manifest.
 Its normal-domain object is passed through, rather than reading code/layout
 again here. F3 and native admission retain their separate actual byte hashes.
 """
 from compilation_domains import native_domains,digest
 from gpu_candidate_identity import PSO_STATIC_LINKAGE
 if domains is None:return None
 if not isinstance(component,dict)or component.get('native_compilation_domains')!=domains:raise ValueError('same admitted native compilation declaration required')
 native_domains(domains,library=component.get('library_sha256'),worker=component.get('worker_sha256'),module=component.get('module_consumer_sha256'))
 actual_fields={'library_sha256','worker_sha256','module_consumer_sha256','layout_sha256','source_layout_sha256','native_compilation_domains'}
 if type(component.get('catalogue_scoped_source_schema')) is int and component['catalogue_scoped_source_schema']==1:
    actual_fields.add('catalogue_scoped_source_schema')
 if component.get('pso_worker_linkage')==PSO_STATIC_LINKAGE:
    actual_fields.add('pso_worker_linkage')
 projected={k:v for k,v in component.items()if k not in actual_fields}
 projected['native_compilation_domains']={k:domains[k]for k in('pipeline','module','serialization_abi')}
 return digest(dict(schema=1,kind='admitted-game-component-compilation-inputs',component=projected))

def _gpu_compilation_manifest(manifest):
    """Use build-confirmed producer semantics, retaining actual code admission.

    The source writer computes these contracts from its held source bytes.
    Complete packaging confirms the declaration against the staged code; the
    launcher admits the actual hashes independently. No AST parsing, directory
    discovery or new persisted validation cache belongs on this warm path.
    Legacy manifests continue to bind the whole tools. A source-proof meaning
    change must version its protocol; catalogue production bodies remain bound.
    """
    if 'gpu_preparation_code_contracts'not in manifest:return manifest
    declared=manifest['gpu_preparation_code_contracts']
    tools=manifest['runtime_tools']
    try:
        if (not isinstance(declared,dict)or set(declared)!={'schema','tools'}
            or type(declared['schema'])is not int or declared['schema']not in(1,2)):return None
        rows=declared['tools']
        expected={'launcher_game_catalog.py','launcher_source_view.py'}
        if declared['schema']==2:expected.add('static_variant_store.py')
        if not isinstance(rows,dict)or set(rows)!=expected:return None
        if declared['schema']==2:
            storage=rows['static_variant_store.py']
            if(not isinstance(storage,dict)or set(storage)!={'kind','source_sha256'}
               or storage['kind']!='verified-native-static-record-storage-v1'):return None
        compiler=rows['launcher_game_catalog.py'];source=rows['launcher_source_view.py']
        if (not isinstance(compiler,dict)or set(compiler)!={'kind','source_sha256','compiler_identity'}
            or compiler['kind']!='static-catalogue-compiler-ast-v1'
            or not isinstance(compiler['compiler_identity'],str)or not HEX64.fullmatch(compiler['compiler_identity'])
            or not isinstance(source,dict)or set(source)!={'kind','source_sha256'}
            or source['kind']!='original-merge-readonly-source-proof-v1'):return None
        for name,row in rows.items():
            if name not in tools or row['source_sha256']!=tools[name]:return None
        projected=dict(tools)
        projected['launcher_game_catalog.py']=digest(dict(schema=1,kind=compiler['kind'],compiler_identity=compiler['compiler_identity']))
        projected['launcher_source_view.py']=digest(dict(schema=1,kind=source['kind']))
        if declared['schema']==2:
            projected['static_variant_store.py']=digest(dict(schema=1,kind=storage['kind']))
            # Only a complete, admitted set of independent source and module
            # readers can use the flow protocol. Keep their own identities,
            # the raw package manifest and F3 binding intact.
            if 'launcher_game_modules.py' in tools and 'module_product_schedule.py' in tools:
                from module_product_schedule import VALIDATORS
                if all(name in tools for name in VALIDATORS):
                    projected['launcher_game_modules.py']=MODULE_FLOW_V3
        # This admitted capability changes which source proof can be routed.
        # The selected catalogue and actual compiler domains remain bound.
        fields={'gpu_preparation_code_contracts'}
        if type(manifest.get('catalogue_scoped_source_schema')) is int and manifest['catalogue_scoped_source_schema']==1:
            fields.add('catalogue_scoped_source_schema')
        return {**{k:v for k,v in manifest.items()if k not in fields},'runtime_tools':projected}
    except(KeyError,TypeError,ValueError):return None

def _gpu_dispatch_roles(tools):
    from compilation_domains import METAL_LIBRARY_PROTOCOL, METAL_LIBRARY_PRODUCER
    # Only packages that admit the real reader/compiler role may drop the
    # producer's discovery, batching and storage code from a warm proof.
    return GPU_DISPATCH_TOOLS | ({METAL_LIBRARY_PRODUCER} if METAL_LIBRARY_PROTOCOL in tools else set())


def gpu_preparation_contract(manifest):
    """Project an already-admitted manifest; never replace package admission.

    Unsupported/legacy manifests retain the complete old manifest digest.
    A distinct warm schema below prevents reinterpreting old saved proofs.
    """
    if not isinstance(manifest,dict)or type(manifest.get('schema'))is not int or manifest['schema']!=1:return None
    tools=manifest.get('runtime_tools')
    if not isinstance(tools,dict)or not tools:return None
    if any(not isinstance(k,str)or not isinstance(v,str)or not HEX64.fullmatch(v)for k,v in tools.items()):return None
    manifest=_gpu_compilation_manifest(manifest)
    if manifest is None:return None
    tools=manifest['runtime_tools']
    # The bootstrap already passed actual package/code admission before this
    # function. Its output bytes are transport, not a shader/compiler input;
    # boot/content/settings, required readers and the actual cohort stay bound.
    excluded = NON_GPU_PREPARATION_TOOLS | _gpu_dispatch_roles(tools)
    projected={**{k:v for k,v in manifest.items()if k!='startup_bootstrap_sha256'},'runtime_tools':{k:_gpu_tool_identity(k,v)
        for k,v in tools.items()if k not in excluded}}
    return digest(dict(schema=2,kind='gpu-preparation-manifest',flow_protocol=GPU_FLOW_PROTOCOL,manifest=projected))

def gpu_preparation_predecessors(manifest):
    """Exact old contracts only; no cache-directory search or loose equivalence."""
    if gpu_preparation_contract(manifest)is None or 'quick_restart_preparation.py'not in manifest['runtime_tools']:return []
    current=gpu_preparation_contract(manifest)
    manifest=_gpu_compilation_manifest(_gpu_manifest_fields(manifest))
    if manifest is None:return []
    manifest={k:v for k,v in manifest.items()if k!='startup_bootstrap_sha256'}
    result=[]
    # Exact old scopes calculated from TODAY's admitted tools only. This
    # adopts an old queue-bound proof once without searching cache directories
    # or guessing prior queue versions. Changed native/source/product checks
    # and all other current fields remain required by load_warm().
    scopes=(NON_GPU_PREPARATION_TOOLS|_gpu_dispatch_roles(manifest['runtime_tools']),NON_GPU_PREPARATION_TOOLS)
    for excluded in scopes:
        for reviewed in (None,*REVIEWED_HINT_PREDECESSORS.get(GPU_HINT_PROTOCOL,())):
            tools={k:_gpu_tool_identity(k,v)for k,v in manifest['runtime_tools'].items()if k not in excluded}
            if reviewed is not None:tools['quick_restart_preparation.py']=reviewed
            identity=digest(dict(schema=2,kind='gpu-preparation-manifest',flow_protocol=GPU_FLOW_PROTOCOL,manifest={**manifest,'runtime_tools':tools}))
            if identity!=current and identity not in result:result.append(identity)
    return result

def process(pid):
    result=subprocess.run(['/bin/ps','-p',str(pid),'-o','ppid=','-o','uid=','-o','lstart=','-o','command='],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=2,
        env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'})
    if result.returncode or len(result.stdout)>4096:raise ValueError('restart parent unavailable')
    parts=result.stdout.decode('utf-8').strip().split(None,7)
    if len(parts)!=8 or int(parts[1])!=os.getuid():raise ValueError('restart parent identity')
    command=shlex.split(parts[7])
    if len(command)<2 or command[0]not in('bash','/bin/bash'):raise ValueError('restart parent shell')
    return dict(pid=pid,parent=int(parts[0]),start=' '.join(parts[2:7]),role=Path(command[1]).name,script=command[1])

def process_cwd(pid,*,code_owners=None):
    result=subprocess.run(['/usr/sbin/lsof','-a','-p',str(pid),'-d','cwd','-Fpn'],
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=2,
        env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'})
    if result.returncode or len(result.stdout)>4096:raise ValueError('restart cwd unavailable')
    lines=result.stdout.decode('utf-8').splitlines()
    # Darwin emits the mandatory file-descriptor field even with -Fpn.
    # Accept exactly one observed cwd for this PID, never another fd/name.
    if len(lines)!=3 or lines[0]!='p'+str(pid) or lines[1]!='fcwd' or not lines[2].startswith('n'):raise ValueError('restart cwd envelope')
    if code_owners is None:return directory(lines[2][1:])
    path=Path(lines[2][1:]).absolute();info=path.lstat()
    if path!=path.resolve(strict=True)or not stat.S_ISDIR(info.st_mode)or info.st_uid not in code_owners:raise ValueError('restart code cwd identity')
    return path

def supervisor(stage,probe=process,cwd_probe=process_cwd,*,expected_parity_sha=None,runtime_profile=None):
    stage=runtime_profile.code(stage)if runtime_profile is not None else directory(stage)
    code_args={'code_owners':(0,os.getuid())}if runtime_profile is not None else{}
    raw,_=checked_bytes(stage/'SOURCE-PARITY.json',limit=1024*1024,**code_args)
    if expected_parity_sha is not None and hashlib.sha256(raw).hexdigest()!=expected_parity_sha:raise ValueError('restart original script manifest changed')
    parity=json.loads(raw)['effective_sources']
    def original(pid,relative):
        parent=probe(pid)
        if parent['pid']!=pid or parent['script']not in(relative,str(stage/relative)):
            raise ValueError('restart parent script is not from selected stage')
        cwd=process_cwd(pid,**code_args)if runtime_profile is not None and cwd_probe is process_cwd else cwd_probe(pid)
        if (runtime_profile.code(cwd)if runtime_profile is not None else directory(cwd))!=stage:raise ValueError('restart parent cwd differs from selected stage')
        if runtime_profile is not None:
            from launcher_runtime_profile import code_bytes
            script_sha=code_bytes(runtime_profile.code(stage/relative),limit=4*1024*1024,content=False)[1]['sha256']
        else:script_sha=file_sha(stage/relative)[0]
        if script_sha!=parity[relative]:raise ValueError('original restart script changed')
        if probe(pid)!=parent:raise ValueError('restart parent changed while observing origin')
        return parent
    parent=probe(os.getppid())
    if parent['role']=='run.sh':
        parent=original(os.getppid(),'run.sh')
        parent=original(parent['parent'],'tools/macos/supervise_restart.sh')
    else:parent=original(os.getppid(),'tools/macos/supervise_restart.sh')
    if parent['role']!='supervise_restart.sh':raise ValueError('original restart supervisor unavailable')
    return dict(pid=parent['pid'],start=parent['start'])

def binding(*,executable,arguments,environment,cohort,stage,archive_identity,probe=process,cwd_probe=process_cwd,runtime_profile=None,idle=False):
    """Full current launch identity, computed again; no receipt supplies identity."""
    # Online may REGISTER completed GPU preparation. Only the original
    # supervisor's offline F3 child may RESUME it (checked again below). Online
    # credentials/mode are never restored; full actual boot/patch/settings and
    # compile identities still have to match, otherwise use normal preparation.
    if stage is None or (not idle and environment.get('BB_RESTART_SUPERVISED')!='1') or environment.get('BB_ARM_LAUNCHER_COMPAT')!='1' or environment.get('BB_ONLINE')not in('0','1'):return None
    nonces=[environment.get(k,'')for k in('BB_ARM_SESSION_NONCE','BB_ARM_RESTART_NONCE')]
    if idle:
        if runtime_profile is None or any(nonces):return None
    elif not all(HEX32.fullmatch(n)for n in nonces):return None
    try:
        from launcher_source_view import recipe
        root=runtime_profile.code(stage)if runtime_profile is not None else directory(stage);files={}
        code_args={'code_owners':(0,os.getuid())}if runtime_profile is not None else{}
        for name in('GAME-PSO-COMPONENT.json','NATIVE-METAL.json','ARM64-LOCAL-PREPARATION.json','SOURCE-PARITY.json'):
            raw=checked_bytes(root/name,limit=1024*1024,**code_args)[0]
            files[name]=hashlib.sha256(raw).hexdigest()
            if name=='ARM64-LOCAL-PREPARATION.json':
                manifest=json.loads(raw);contract=gpu_preparation_contract(manifest)
                if contract is not None:files[name]=dict(sha256=files[name],gpu_preparation=contract,
                    gpu_preparation_predecessors=gpu_preparation_predecessors(manifest))
            elif name=='GAME-PSO-COMPONENT.json':
                # archive_manifest already confirmed the CURRENT actual
                # component/code/layout. Reuse its admitted declaration instead
                # of rereading those files just to form a scheduling identity.
                contract=game_component_identity(json.loads(raw),archive_identity['manifest'].get('native_domains'))
                if contract is not None:files[name]=dict(sha256=files[name],gpu_preparation=contract)
        current=dict(archive_identity['manifest']['game'])
        if set(current)!={'boot','content_profile','patches','settings'}:return None
        args=list(arguments);args[args.index('--app0')+1]='<original-final-overlay>'
        selection=json.loads(json.dumps(recipe(root,environment,runtime_profile),default=str,sort_keys=True))
        if runtime_profile is not None:
            from launcher_runtime_profile import code_bytes
            cpu_sha=code_bytes(runtime_profile.code(Path(executable).resolve(strict=True)),limit=256*1024*1024,content=False)[1]['sha256']
        else:cpu_sha=file_sha(Path(executable).resolve(strict=True))[0]
        value=dict(schema=1,supervisor=None if idle else supervisor(root,probe,cwd_probe,expected_parity_sha=files['SOURCE-PARITY.json'],runtime_profile=runtime_profile),nonce_identity=None if idle else digest(nonces),cohort=cohort,
            stage=str(root),cpu=dict(path=str(Path(executable).resolve(strict=True)),sha256=cpu_sha),
            component_files=files,final_inputs=current,arguments=args,selection=selection,
            gpu_root=str(Path(environment['BB_GPU_USER_DIR']).resolve(strict=True)))
        return dict(identity=digest(value),value=value)
    except(ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):return None

def _path(gpu,bound):
    if not HEX64.fullmatch(bound['identity']) or digest(bound['value'])!=bound['identity']:raise ValueError('restart binding digest')
    root=directory(Path(gpu)/'automatic-game-inputs')
    return root/('f3-prepared-'+bound['identity']+'.json')

def f3_offline_predecessor(bound,patches):
    """Reproduce the prior online patch identity for this exact menu change."""
    import struct
    # Bloodborne GOTY 01.09, built-in Skip Online/Offline Choice. This changes
    # the title-screen selection callback, with no shader or GPU state change.
    offset=0x01f39030-0x400000
    menu=bytes.fromhex('554889e5534883ec184889fb488d05ed2d80034889042448897424084889e6e87c0c01004889d84883c4185b5dc3')
    try:
        value=bound['value'];actual=value['final_inputs']['patches']
        raw,_=checked_bytes(patches,limit=8*1024*1024,expected=actual['sha256'])
        if len(raw)!=actual['bytes'] or len(raw)<24:return None
        magic,base,count=struct.unpack_from('<8sQQ',raw)
        if magic!=b'BBPATCH2' or base!=0x400000 or not 0<count<=(len(raw)-24)//17:return None
        cursor=24;omit=None
        for _ in range(count):
            start=cursor
            address,size=struct.unpack_from('<QQ',raw,cursor)
            cursor+=16+size
            if size==0 or cursor>len(raw):return None
            if address<offset+len(menu) and offset<address+size:
                if address!=offset or size!=len(menu) or raw[start+16:cursor]!=menu or omit is not None:return None
                omit=(start,cursor)
        if cursor!=len(raw) or omit is None:return None
        start,end=omit
        old=raw[:16]+struct.pack('<Q',count-1)+raw[24:start]+raw[end:]
        final_inputs=dict(value['final_inputs'],patches=dict(bytes=len(old),sha256=hashlib.sha256(old).hexdigest()))
        value=dict(value,final_inputs=final_inputs)
        return dict(identity=digest(value),value=value)
    except(OSError,ValueError,KeyError,TypeError,struct.error):return None

_STATIC_CONTEXT_AUTHORITY=object()
_STATIC_CONTEXT_FIELDS=('generation','identity','game_root','ready_sha256','snapshot_ready_sha256')

def _static_context_binding(context):
    value={key:str(context[key])for key in _STATIC_CONTEXT_FIELDS}
    if 'source_kind' not in context and 'source_identity' not in context:return value
    from launcher_source_view import CATALOGUE_SOURCE_KIND
    identity=context.get('source_identity')
    if context.get('source_kind')!=CATALOGUE_SOURCE_KIND or not isinstance(identity,str)or not HEX64.fullmatch(identity):
        raise ValueError('restart scoped source identity')
    return dict(value,source_kind=CATALOGUE_SOURCE_KIND,source_identity=identity)

class _StaticContextProof:
    """Only a successful current product-history check may issue this handoff.

    It is process-local scheduling evidence, never a serialized ready flag or
    an artifact admission. The original product/source checks still close the
    interval after capture; native code continues to check actual keys/bytes.
    """
    __slots__=('gpu','context','roots','journal')
    def __init__(self,authority,*,gpu,context,products):
        if authority is not _STATIC_CONTEXT_AUTHORITY:raise ValueError('private static context authority')
        roots=products['scope']['roots']
        if any(str(context[k])not in roots for k in ('generation','game_root')):
            raise ValueError('static context outside confirmed product history')
        self.gpu=str(directory(gpu))
        self.context=_static_context_binding(context)
        # Copy the accepted evidence, not mutable caller-owned dictionaries.
        self.roots=tuple(roots)
        self.journal=json.loads(json.dumps(products['journal']))

class _Context(dict):
    """JSON stays the original context; process-local evidence is an attribute."""
    def __init__(self,value,proof):
        super().__init__(value);self._static_context_proof=proof


class _WarmSchedule(dict):
    # Attributes cannot arrive from JSON, and never enter WARM_INTERNAL hints.
    def __init__(self,schedule,proof):
        super().__init__(schedule);self._static_context_proof=proof
        self['context']=_Context(self['context'],proof)


_STATIC_HISTORY_AUTHORITY=object()


class _StaticHistoryProof:
    __slots__=('gpu','context','histories')
    def __init__(self,authority,*,gpu,context,histories):
        if authority is not _STATIC_HISTORY_AUTHORITY:raise ValueError('private static history authority')
        self.gpu=str(directory(gpu));self.context=_static_context_binding(context)
        self.histories=json.loads(json.dumps(histories))

    def verify(self,check):
        from startup_change_journal import unchanged
        for interval in self.histories:
            check()
            if not unchanged(interval['journal'],interval['roots']):raise ValueError('static history changed')


class _StaticHistoryHandoff:
    """Single-use authority from this call's BEFORE-history check to reads.

    Never serialized. The underlying proof still closes the complete interval
    AFTER capture/publication; this only removes an adjacent middle query.
    """
    __slots__=('_proof','_gpu','_context')
    def __init__(self,authority,proof):
        if authority is not _STATIC_HISTORY_AUTHORITY or type(proof)is not _StaticHistoryProof:
            raise ValueError('private static history handoff authority')
        self._proof=proof;self._gpu=proof.gpu;self._context=dict(proof.context)

    def consume(self,proof,context,gpu):
        if (self._proof is None or self._proof is not proof or self._gpu!=str(directory(gpu))
            or self._context!=_static_context_binding(context)):
            raise ValueError('static history handoff differs from current read')
        self._proof=None


def _confirmed_static_context(context,gpu,products):
    # Call only AFTER _products_current accepted these exact products/context.
    return _StaticContextProof(_STATIC_CONTEXT_AUTHORITY,gpu=gpu,context=context,products=products)


def _proof_histories(proof):
    from launcher_game_catalog import _CatalogueContextProof
    if type(proof)in(_CatalogueContextProof,_StaticHistoryProof):return proof.histories
    if type(proof)is not _StaticContextProof:return None
    # Preserve the BEFORE cursor, full overlap events/drop policy and original
    # volume/inode pins. Never invent a new token or widen a provider's roots.
    from startup_change_journal import event_rows
    roots=sorted([proof.context['generation'],proof.context['game_root']]);token=proof.journal
    try:
        if token.get('complete')is not True or not set(roots)<=set(proof.roots)or not set(roots)<=set(token['pins']):return None
        event_rows(token)
        projected={**token,'pins':{root:token['pins'][root]for root in roots}}
        return [dict(roots=roots,journal=projected)]
    except(ValueError,TypeError,KeyError):return None


def _check_static_proof(proof,context,gpu,check,*,history=True):
    from launcher_game_catalog import _CatalogueContextProof
    if (type(proof)not in(_StaticContextProof,_CatalogueContextProof,_StaticHistoryProof)
        or proof.gpu!=str(directory(gpu))or proof.context!=_static_context_binding(context)):
        raise ValueError('static context proof does not match selected preparation')
    if not history:return
    if type(proof)is _StaticContextProof:
        from startup_change_journal import unchanged
        check()
        if not unchanged(proof.journal,proof.roots):raise ValueError('restart static product history changed')
    else:proof.verify(check)


def _context(context,gpu,check,*,static_proof=None,history_handoff=None):
    cache=directory(Path(gpu)/'automatic-game-inputs')
    generation=directory(context['generation']);game=directory(context['game_root'])
    source=_static_context_binding(context)
    if generation.parent!=cache or game.name!='view':
        raise ValueError('restart static context outside selected preparation roots')
    if 'source_kind' in source:
        from launcher_source_view import catalogue_projection_path
        catalogue_projection_path(gpu,game,expected_identity=source['source_identity'])
    elif game.parent.parent!=cache/'source-views':
        raise ValueError('restart full source context outside selected preparation roots')
    if stat.S_IMODE(game.stat().st_mode)!=0o500:raise ValueError('restart snapshot is not readonly')
    if static_proof is None:static_proof=getattr(context,'_static_context_proof',None)
    if history_handoff is not None:
        if type(history_handoff)is not _StaticHistoryHandoff:raise ValueError('private static history handoff required')
        history_handoff.consume(static_proof,context,gpu)
    from startup_change_journal import query
    before=query([str(generation),str(game)])if static_proof is None else None
    if static_proof is None and 'source_kind' in source:
        from launcher_source_view import load_catalogue_projection
        load_catalogue_projection(gpu_root=gpu,game_root=game,
            expected_identity=source['source_identity'],expected_ready_sha256=source['snapshot_ready_sha256'],check=check)
    elif file_sha(game.parent/'READY.json',check)[0]!=context['snapshot_ready_sha256']:
        raise ValueError('restart snapshot provenance changed')
    check()
    if static_proof is None:
        # Legacy/cold callers without an original complete handoff keep the
        # ORIGINAL single full admission. It authorizes catalogue+canonical
        # snapshot metadata only, never newly claims source-content admission.
        ready=read_ready(generation,context['identity'])
        if ready is None:raise ValueError('restart static preparation is incomplete')
        if file_sha(generation/'READY.json',check)[0]!=context['ready_sha256']:raise ValueError('restart static receipt changed')
        from startup_change_journal import event_rows
        usable=isinstance(before,dict)and before.get('complete')is True and isinstance(before.get('pins'),dict)and set(before['pins'])=={str(generation),str(game)}
        if usable:
            try:event_rows(before)
            except(ValueError,TypeError,KeyError):usable=False
        if usable:
            candidate=_StaticHistoryProof(_STATIC_HISTORY_AUTHORITY,gpu=gpu,context=context,
                histories=[dict(roots=[str(generation),str(game)],journal=before)])
            candidate.verify(check);static_proof=candidate
    else:
        _check_static_proof(static_proof,context,gpu,check,history=False)
        from launcher_game_catalog import SCHEMA
        raw,_=checked_bytes(generation/'READY.json',limit=WARM_MAX_BYTES,expected=context['ready_sha256'])
        ready=json.loads(raw)
        if type(ready.get('schema'))is not int or ready['schema']!=SCHEMA or ready.get('identity')!=context['identity']:
            raise ValueError('restart static receipt identity changed')
        if history_handoff is None:_check_static_proof(static_proof,context,gpu,check)
    return _Context(dict(game_root=game,catalog=generation/'catalog.json',index=generation/'static-program-index.jsonl'),static_proof)


def _static_fence(inputs,context,gpu,check):
    proof=getattr(inputs,'_static_context_proof',None)
    if proof is None:return False
    _check_static_proof(proof,context,gpu,check)
    # Warm/legacy provider roots cover view contents but not its sibling READY.
    # Keep the original actual receipt SHA around capture/publication too.
    from launcher_game_catalog import _CatalogueContextProof
    receipt=Path(context['game_root']).parent/'READY.json'
    covered=(type(proof)in(_CatalogueContextProof,_StaticHistoryProof)and any(receipt.is_relative_to(root)for interval in proof.histories for root in interval['roots']))
    if not covered and file_sha(receipt,check)[0]!=context['snapshot_ready_sha256']:
        raise ValueError('restart snapshot provenance changed after capture')
    return True


def pending(context):
    from launcher_game_catalog import _CatalogueContextProof
    proof=context.get('_catalogue_context_proof')
    if type(proof)is _CatalogueContextProof:
        # This boundary only carries the already-issued original read-set
        # proof. Actual publication rechecks its whole BEFORE interval after
        # intervening module/local finalization work; do not query it twice.
        keys=('generation','game_root','identity','source_kind','source_identity')
        expected={key:str(context[key])for key in keys if key in context}
        if expected!={key:proof.context[key]for key in keys if key in proof.context}:
            raise ValueError('catalogue handoff differs from prepared generation')
        result=_Context(proof.context,proof)
    else:
        result=dict(generation=str(context['generation']),identity=context['identity'],game_root=str(context['game_root']),
            ready_sha256=file_sha(Path(context['generation'])/'READY.json')[0],
            snapshot_ready_sha256=file_sha(Path(context['game_root']).parent/'READY.json')[0])
        result=_static_context_binding(dict(result,**{key:context[key]for key in ('source_kind','source_identity')if key in context}))
    if context.get('static_runtime_records')is not None:result['static_runtime_records']=context['static_runtime_records']
    return result


def _static_history_reference(bound,context,gpu,inputs,check):
    """Persist the actual proof envelope outside the 16KiB F3 launch hint."""
    proof=getattr(inputs,'_static_context_proof',None);intervals=_proof_histories(proof)
    if intervals is None:return None
    _check_static_proof(proof,context,gpu,check,history=False)
    body=dict(schema=1,kind='complete-static-generation-history',binding=bound['identity'],
        context=_static_context_binding(context),histories=intervals)
    raw=(json.dumps(body,sort_keys=True,separators=(',',':'))+'\n').encode()
    if len(raw)>WARM_MAX_BYTES:return None
    sha=hashlib.sha256(raw).hexdigest();cache=directory(Path(gpu)/'automatic-game-inputs')
    path=cache/('f3-static-history-'+bound['identity']+'-'+sha+'.json')
    if os.path.lexists(path):
        info=path.lstat()
        if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:return None
        checked_bytes(path,limit=len(raw),expected=sha)
    else:write_json(path,body)
    return dict(schema=1,sha256=sha,bytes=len(raw))


def _static_history(saved,bound,gpu,check):
    """A bad/missing history cannot grant a fast path; legacy full stays safe."""
    try:
        ref=saved['static_history']
        if (not isinstance(ref,dict)or set(ref)!={'schema','sha256','bytes'}or type(ref['schema'])is not int or ref['schema']!=1
            or not isinstance(ref['sha256'],str)or not HEX64.fullmatch(ref['sha256'])
            or type(ref['bytes'])is not int or not 0<ref['bytes']<=WARM_MAX_BYTES):return None
        path=directory(Path(gpu)/'automatic-game-inputs')/('f3-static-history-'+bound['identity']+'-'+ref['sha256']+'.json')
        info=path.lstat()
        if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:return None
        raw,_=checked_bytes(path,limit=ref['bytes'],expected=ref['sha256'])
        if len(raw)!=ref['bytes']:return None
        body=json.loads(raw);context=_static_context_binding(saved['context'])
        if (set(body)!={'schema','kind','binding','context','histories'}or type(body['schema'])is not int or body['schema']!=1
            or body['kind']!='complete-static-generation-history'or body['binding']!=bound['identity']or body['context']!=context):return None
        intervals=body['histories'];generation=context['generation'];view=context['game_root'];allowed={generation,view,str(Path(view).parent)};covered=set()
        if not isinstance(intervals,list)or not 0<len(intervals)<=2:return None
        from startup_change_journal import event_rows
        for interval in intervals:
            if not isinstance(interval,dict)or set(interval)!={'roots','journal'}:return None
            roots=interval['roots'];token=interval['journal']
            if not isinstance(roots,list)or not roots or len(roots)!=len(set(roots))or not set(roots)<=allowed:return None
            if not isinstance(token,dict)or token.get('complete')is not True or not isinstance(token.get('pins'),dict)or set(token['pins'])!=set(roots):return None
            cursor=token.get('cursor')
            if type(cursor)is not int or not 0<cursor<2**64-1:return None
            if 'next_cursor'in token and(type(token['next_cursor'])is not int or not cursor<=token['next_cursor']<2**64-1):return None
            event_rows(token);covered.update(roots)
        if generation not in covered or not({view,str(Path(view).parent)}&covered):return None
        proof=_StaticHistoryProof(_STATIC_HISTORY_AUTHORITY,gpu=gpu,context=context,histories=intervals)
        proof.verify(check);return _StaticHistoryHandoff(_STATIC_HISTORY_AUTHORITY,proof)
    except(OSError,ValueError,KeyError,TypeError):return None

LOCAL_ENV=frozenset(('BB_MTL_LOCAL_AOT_MODE','BB_MTL_LOCAL_AOT_ROOT',
    'BB_MTL_LOCAL_AOT_COHORT','BB_MTL_LOCAL_AOT_BUILD_ID','BB_MTL_LOCAL_AOT_ENVIRONMENT_ID'))

def local_selection(environment,gpu,cohort):
    """Only preparation-owned fields; never restore account or game state."""
    if not isinstance(environment,dict):return None
    selected={k:v for k,v in environment.items()if k.startswith('BB_MTL_LOCAL_AOT_')}
    if set(selected)!=LOCAL_ENV or selected['BB_MTL_LOCAL_AOT_MODE']!='load':return None
    if selected['BB_MTL_LOCAL_AOT_COHORT']!=cohort:return None
    if not all(isinstance(selected[k],str)and HEX64.fullmatch(selected[k])for k in
        ('BB_MTL_LOCAL_AOT_COHORT','BB_MTL_LOCAL_AOT_BUILD_ID','BB_MTL_LOCAL_AOT_ENVIRONMENT_ID')):return None
    root=directory(selected['BB_MTL_LOCAL_AOT_ROOT'])
    if root!=directory(gpu)/'local-metal':return None
    roots=[directory(root/cohort/'requests'),directory(root/cohort/'artifacts'/selected['BB_MTL_LOCAL_AOT_BUILD_ID'])]
    return selected,roots

def warm_binding(bound):
    """Preparation identity across Play sessions, not F3/session authority.

    Start with the CURRENT admitted original launch, never a receipt-provided
    identity. Saves are represented only by the original --user argument, not
    their changing contents. Accounts and online choice are never serialized.
    """
    if not isinstance(bound,dict)or digest(bound.get('value'))!=bound.get('identity'):return None
    value=bound['value']
    if set(value)!={'schema','supervisor','nonce_identity','cohort','stage','cpu','component_files','final_inputs','arguments','selection','gpu_root'}:return None
    if type(value['schema'])is not int or value['schema']!=1:return None
    files=value['component_files']
    if not isinstance(files,dict)or set(files)!={'GAME-PSO-COMPONENT.json','NATIVE-METAL.json','ARM64-LOCAL-PREPARATION.json','SOURCE-PARITY.json'}:return None
    # This schedules GPU work only. The admitted CPU executable and the global
    # package manifest (CPU roles, source revision, etc.) are not GPU compiler
    # inputs. Current package/CPU admission still runs BEFORE binding(), and
    # actual GPU code is bound by the current cohort and GAME-PSO-COMPONENT.
    # F3 retains the FULL manifest digest in this exact current binding. Only
    # ordinary cross-Play GPU scheduling projects the audited non-GPU tools.
    stable={k:v for k,v in value.items()if k not in('supervisor','nonce_identity','cpu')}
    stable['schema']=2
    stable['component_files']={k:v for k,v in files.items()if k!='NATIVE-METAL.json'}
    parity=files['SOURCE-PARITY.json']
    if isinstance(parity,str):
        stable['component_files']['SOURCE-PARITY.json']=REVIEWED_SOURCE_SCHEDULE_ALIASES.get(parity,parity)
    local=files['ARM64-LOCAL-PREPARATION.json']
    if isinstance(local,dict):
        if set(local)not in({'sha256','gpu_preparation'},{'sha256','gpu_preparation','gpu_preparation_predecessors'}):return None
        if any(not isinstance(local.get(k),str)or not HEX64.fullmatch(local[k])for k in('sha256','gpu_preparation')):return None
        predecessors=local.get('gpu_preparation_predecessors',[])
        if not isinstance(predecessors,list)or len(predecessors)>4 or any(not isinstance(v,str)or not HEX64.fullmatch(v)for v in predecessors):return None
        # Package location is not a GPU compiler input. binding() has already
        # admitted the CURRENT stage, code closure and original supervisor.
        # F3 keeps that full stage/process binding; this ordinary scheduling
        # hint retains all sources, producer contracts and actual GPU cohort.
        stable.pop('stage')
        stable['schema']=5
        stable['component_files']['ARM64-LOCAL-PREPARATION.json']=local['gpu_preparation']
    elif not isinstance(local,str)or not HEX64.fullmatch(local):return None
    component=files['GAME-PSO-COMPONENT.json']
    if isinstance(component,dict):
        if set(component)!={'sha256','gpu_preparation'}or any(not isinstance(v,str)or not HEX64.fullmatch(v)for v in component.values()):return None
        stable['component_files']['GAME-PSO-COMPONENT.json']=component['gpu_preparation']
        stable['schema']=6
    elif not isinstance(component,str)or not HEX64.fullmatch(component):return None
    return dict(identity=digest(stable),value=stable)

def warm_predecessors(bound,stable):
    # Candidates come only from the CURRENT admitted manifest plus the reviewed
    # reader above. All actual GPU, final boot/settings/selection and source
    # identities stay byte-for-byte equal. F3 authority never uses this path.
    local=bound['value']['component_files']['ARM64-LOCAL-PREPARATION.json']
    if not isinstance(local,dict):return []
    result=[]
    for old in local.get('gpu_preparation_predecessors',[]):
        value=json.loads(json.dumps(stable['value']))
        value['component_files']['ARM64-LOCAL-PREPARATION.json']=old
        result.append(dict(identity=digest(value),value=value))
    return result

def _warm_path(gpu,bound):
    if bound is None or not HEX64.fullmatch(bound['identity'])or digest(bound['value'])!=bound['identity']:raise ValueError('warm binding digest')
    return directory(Path(gpu)/'automatic-game-inputs')/('warm-prepared-'+bound['identity']+'.json')

def compatible_binding(stable,game_root,snapshot_ready_sha256):
    """Compilation plus authenticated source OUTPUT, not a Mod recipe.

    The caller must obtain the snapshot from the ORIGINAL current source
    preparation. The index never supplies today's source or compiler identity.
    Keep every other current binding field, including unknown future fields.
    """
    if not isinstance(stable,dict)or not isinstance(stable.get('value'),dict)or digest(stable['value'])!=stable.get('identity'):raise ValueError('compatible current binding')
    if stable['value'].get('schema')not in(5,6) or not HEX64.fullmatch(snapshot_ready_sha256):raise ValueError('compatible source protocol')
    value=dict(schema=1,kind='verified-source-preparation-index',compilation={k:v for k,v in stable['value'].items()if k!='selection'},
        snapshot=dict(game_root=str(game_root),ready_sha256=snapshot_ready_sha256))
    return dict(identity=digest(value),value=value)

def _compatible_path(gpu,bound):
    if not HEX64.fullmatch(bound['identity'])or digest(bound['value'])!=bound['identity']:raise ValueError('compatible index binding')
    return directory(Path(gpu)/'automatic-game-inputs')/('source-prepared-'+bound['identity']+'.json')

def allow_idle_handoff(profile,role):
    """A failed idle repair returns to normal validation on Play.

    This progress file is only a scheduling hint. It cannot admit a cache.
    """
    try:
        path=profile.work_root/'idle-maintenance.json'
        if not os.path.lexists(path):return True
        report=json.loads(checked_bytes(path,limit=32768)[0])
        if report['schema']!=1:return False
        if role=='gpu':
            return not report['gpu'] or report['gpu'][-1]['status'] in ('partial','prepared')
        return report['fex']['status'] in ('waiting','ready','partial','no-selection')
    except (OSError,ValueError,IndexError,TypeError,KeyError,AttributeError):return False

def _private_hint(path,limit):
    info=path.lstat()
    if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:raise ValueError('private preparation hint')
    document=json.loads(checked_bytes(path,limit=limit)[0])
    if not isinstance(document,dict)or set(document)!={'body','sha256'}or not isinstance(document['body'],dict)or digest(document['body'])!=document['sha256']:raise ValueError('preparation hint checksum')
    return _VerifiedWarmHint(document,_TEMPORARY_AUTHORITY)

_TEMPORARY_AUTHORITY=object()

class _VerifiedWarmHint(dict):
    def __init__(self,value,authority):
        if authority is not _TEMPORARY_AUTHORITY:raise ValueError('private hint read authority')
        super().__init__(value)

def _temporary_inventory_claim(files,scope,context):
    return dict(schema=1,kind='complete-inventory-without-runtime-temporary-names-v1',
        inventory=digest(files),scope=digest(scope),generation=context['generation'])

def _valid_temporary_inventory_claim(claim,files,scope,context):
    return(type(claim)is dict and type(claim.get('schema'))is int
        and claim==_temporary_inventory_claim(files,scope,context))

class _PublishedInventory(dict):
    """Attributes are issued by the existing complete walk, never JSON."""
    def __init__(self,value,temporary_free,authority):
        if authority is not _TEMPORARY_AUTHORITY:raise ValueError('private inventory walk authority')
        super().__init__(value);self.temporary_free=temporary_free

class _ConfirmedProducts(dict):
    def __init__(self,value,context,authority,*,runtime_metadata=None):
        if authority is not _TEMPORARY_AUTHORITY:raise ValueError('private product hint authority')
        super().__init__(value);self.temporary_claim=_temporary_inventory_claim(value['files'],value['scope'],context)
        self.runtime_metadata=runtime_metadata if runtime_metadata is not None else {}
    def temporary_names_unregistered(self,context):
        return(_valid_temporary_inventory_claim(self.get('temporary_names'),self['files'],self['scope'],context)
            and self['temporary_names']==self.temporary_claim)

def _confirmed_products_from_hint(document,saved):
    # A caller-authored products dict/boolean cannot grant prelookup authority.
    # Restore only a claim inside the ORIGINAL fully read/checksummed hint.
    products=saved['products']
    if type(document)is _VerifiedWarmHint and document['body']['products']is products:
        saved['products']=_ConfirmedProducts(products,saved['context'],_TEMPORARY_AUTHORITY)

def _product_journal(products,token,*,runtime_metadata=None):
    updated=dict(products,journal=token)
    if type(products)is _ConfirmedProducts:
        context=dict(generation=products.temporary_claim['generation'])
        if _temporary_inventory_claim(products['files'],products['scope'],context)==products.temporary_claim:
            if runtime_metadata is None:runtime_metadata=products.runtime_metadata
            updated=_ConfirmedProducts(updated,context,_TEMPORARY_AUTHORITY,runtime_metadata=runtime_metadata)
    return updated

def remember_compatible(gpu,schedule,payload_digest):
    """Optional index of an ALREADY admitted normal record; no new audit."""
    try:
        stable=schedule['binding'];context=schedule['context']
        key=compatible_binding(stable,context['game_root'],context['snapshot_ready_sha256'])
        if not HEX64.fullmatch(payload_digest):return False
        path=_compatible_path(gpu,key)
        body=dict(schema=1,kind='verified-source-preparation-index',binding=key,warm=stable['identity'],warm_sha256=payload_digest)
        try:
            if _private_hint(path,16384)['body']==body:return True
        except(OSError,ValueError,KeyError,TypeError):pass
        from incremental_file_hashes import replaceable
        if not replaceable(path):return False
        write_json(path,dict(body=body,sha256=digest(body)));return True
    except(OSError,ValueError,KeyError,TypeError):return False

def _inventory_identity(products):
    if 'pso_additions' in products:
        return digest(dict(base=products['files'],local_additions=products.get('local_additions',{}),
                           pso_additions=products['pso_additions']))
    additions = products.get('local_additions')
    if additions is None:
        return digest(products['files'])
    return digest(dict(base=products['files'], local_additions=additions))


def _history_path(gpu,saved):
    # The event proof is for exact physical products and their SAME inventory,
    # independently of which admitted Mod recipe requests them. Compilation,
    # current sources, ABI and environments are still checked by the caller.
    products=saved['products']
    inventory=products['files'] if not {'local_additions','pso_additions'} & products.keys() else _inventory_identity(products)
    key=digest(dict(scope=products['scope'],inventory=inventory))
    return directory(Path(gpu)/'automatic-game-inputs')/('warm-inventory-history-'+key+'.json')

def _restore_product_history(gpu,saved,payload_digest):
    """Optional bounded checkpoint, bound to the EXACT original inventory."""
    try:
        if not HEX64.fullmatch(payload_digest):return
        body=_private_hint(_history_path(gpu,saved),2*1024*1024)['body']
        if set(body)-{'runtime_metadata'}!={'schema','kind','inventory','scope','journal'}or type(body['schema'])is not int or body['schema']!=1:return
        if body['kind']!='verified-product-inventory-history'or body['inventory']!=_inventory_identity(saved['products'])or body['scope']!=digest(saved['products']['scope']):return
        token=body['journal'];previous=saved['products']['journal']
        if not isinstance(token,dict)or type(token.get('schema'))is not int or token['schema']not in(1,2)or token.get('complete')is not True:return
        if token.get('pins')!=previous.get('pins')or token.get('code_roots',False)!=previous.get('code_roots',False):return
        if type(token.get('cursor'))is not int or not previous['cursor']<=token['cursor']<2**64-1:return
        from startup_change_journal import event_rows
        event_rows(token)
        metadata=body.get('runtime_metadata',{})
        if (not isinstance(metadata,dict) or len(metadata)>MAX_RUNTIME_METADATA
            or not all(_runtime_metadata_row(Path(name),saved['products']['scope'],row)
                       for name,row in metadata.items())):return
        # A checkpoint is not a success flag. The original native query below
        # must still prove its pins, continuity and every subsequent event.
        saved['products']=_product_journal(saved['products'],token,runtime_metadata=metadata)
    except(OSError,ValueError,KeyError,TypeError):pass

def _remember_product_history(gpu,saved,payload_digest):
    """After complete reuse only; never rewrite the multi-MiB inventory."""
    try:
        from startup_change_journal import checkpoint
        token=checkpoint(saved['products']['journal'])
        # Only a query completed during this SAME launch has next_cursor.
        if token is None:return False
        if not HEX64.fullmatch(payload_digest):return False
        body=dict(schema=1,kind='verified-product-inventory-history',inventory=_inventory_identity(saved['products']),
            scope=digest(saved['products']['scope']),journal=token)
        products=saved['products']
        if type(products)is _ConfirmedProducts and products.runtime_metadata:
            body['runtime_metadata']=products.runtime_metadata
        # Same bounded native query budget, plus JSON envelope/indentation.
        # Historical overlap can temporarily be larger than the usual few KiB.
        if len(json.dumps(body,separators=(',',':')).encode())>1024*1024:return False
        path=_history_path(gpu,saved)
        try:
            if _private_hint(path,2*1024*1024)['body']==body:return True
        except(OSError,ValueError,KeyError,TypeError):pass
        from incremental_file_hashes import replaceable
        if not replaceable(path):return False
        write_json(path,dict(body=body,sha256=digest(body)));return True
    except(OSError,ValueError,KeyError,TypeError):return False

def source_scope(bound):
    """Watch the actual original sources, never the save/log/data parent.

    A missing optional mod root is pinned as absent and checked on reuse, so
    adding it cannot evade history without watching the noisy data directory.
    """
    selection=bound['value']['selection'];roots=[directory(selection['base'])];optional={}
    for name in ('mods','last'):
        value=selection[name]
        if value is None or(name=='mods'and selection['enabled']!='1'):continue
        path=Path(value).absolute();exists=os.path.lexists(path);optional[str(path)]=exists
        if exists:roots.append(directory(path))
    return dict(roots=sorted({str(p)for p in roots}),optional=optional)

def warm_anchor(bound):
    """Anchor sources BEFORE the existing full preparation, not after it."""
    try:
        stable=warm_binding(bound)
        if stable is None:return None
        scope=source_scope(stable)
        from startup_change_journal import query
        token=query(scope['roots'])
        return dict(binding=stable,scope=scope,journal=token)if token is not None else None
    except(ValueError,OSError,KeyError,TypeError):return None

# Keep in sync with PsoCache and mtl_warm_archive_identity.h. Only the
# renderer's default device and the current launch options may narrow a walk.
_NATIVE_PREFIX='native-pipeline-artifacts-v1-'
_NATIVE_KEYS=('BB_MTL_STRICT_FLOAT','BB_MTL_RELAXED_MATH','BB_MTL_VERTEX_MATH',
              'BB_MTL_FRAGMENT_UNIFORMS','BB_MTL_COPY_PAIR','BB_GS_DEBUG')

def _metal_host():
    import ctypes as c
    metal=c.CDLL('/System/Library/Frameworks/Metal.framework/Metal')
    objc=c.CDLL('/usr/lib/libobjc.A.dylib')
    objc.sel_registerName.restype=metal.MTLCreateSystemDefaultDevice.restype=c.c_void_p
    def send(obj,key,kind=c.c_void_p):
        if not obj:raise ValueError('Metal device unavailable')
        return c.CFUNCTYPE(kind,c.c_void_p,c.c_void_p)(('objc_msgSend',objc))(obj,objc.sel_registerName(key))
    build=c.create_string_buffer(256)
    if c.CDLL(None).sysctlbyname(b'kern.osversion',build,c.byref(c.c_size_t(256)),None,0) or not build.value:
        raise ValueError('OS build unavailable')
    device=metal.MTLCreateSystemDefaultDevice()
    try:
        # Same stable device field as Metal::WarmArchiveGPU. Registry IDs change at boot.
        model=c.create_string_buffer(256)
        if c.CDLL(None).sysctlbyname(b'hw.model',model,c.byref(c.c_size_t(256)),None,0) or not model.value:
            raise ValueError('Mac model unavailable')
        name=send(send(device,b'name'),b'UTF8String',c.c_char_p)
        if not name:raise ValueError('Metal device name unavailable')
        return b'mac:'+model.value+b':'+name,build.value
    finally:
        if device:send(device,b'release',None)

def native_namespaces(local,environment,host):
    cohort=local['BB_MTL_LOCAL_AOT_COHORT']
    build=local.get('BB_MTL_LOCAL_AOT_BUILD_ID','')
    if not HEX64.fullmatch(cohort)or not HEX64.fullmatch(build):return ()
    relaxed=(not environment.get(_NATIVE_KEYS[0],'').startswith('1')
             and environment.get(_NATIVE_KEYS[1],'').startswith('1'))
    options=('relaxed' if relaxed else 'safe')+''.join(';'+key+'='+environment.get(key,'<unset>') for key in _NATIVE_KEYS)
    def namespace(mode):
        fields=(b'bb-metal-startup-archive-v3',cohort.encode(),*host,os.fsencode(mode))
        return _NATIVE_PREFIX+hashlib.sha256(b''.join(str(len(f)).encode()+b':'+f for f in fields)).hexdigest()
    return (namespace(options+';local-metallib-build='+build),namespace(options))

def _other_native(path,scope):
    names=scope.get('native_namespaces')
    if not names or _NATIVE_PREFIX not in str(path):return False
    for root in scope['optional']:
        metal=Path(root)/'CUSA03173/metal'
        if not path.is_relative_to(metal):continue
        parts=path.relative_to(metal).parts
        if parts[:1]==('vertex-invariant-v1',):parts=parts[1:]
        return bool(parts and parts[0].startswith(_NATIVE_PREFIX) and parts[0] not in names
                    and HEX64.fullmatch(parts[0][len(_NATIVE_PREFIX):]))
    return False


def _warm_products(gpu,bound,context,local,environment=None):
    selected=local_selection(local,gpu,bound['value']['cohort'])
    if selected is None:raise ValueError('warm local selection')
    roots=list(selected[1])+[directory(context['generation']),directory(context['game_root'])]
    # The complete required queue is derived from source/index plus actual
    # renderer cache keys/meta/SPIR-V, all watched below. Supplementary capture
    # packets are observations (including session-specific equivalent inputs),
    # not additional required PSOs. They stay on disk for the next incremental
    # pass when a real key/source changes; watching their append-only store here
    # would invalidate every Play although every required target is prepared.
    optional={}
    for path in (Path(gpu)/'cache',):
        exists=os.path.lexists(path);optional[str(path)]=exists
        if exists:roots.append(directory(path))
    scope=dict(roots=sorted({str(p)for p in roots}),optional=optional)
    if environment and environment.get('BB_MTL_ARCHIVE_COMPATIBILITY_ID')==bound['value']['cohort']:
        try:
            names=native_namespaces(selected[0],environment,_metal_host())
            metal=Path(gpu)/'cache/CUSA03173/metal'
            if names and any((parent/names[0]).is_dir()for parent in (metal,metal/'vertex-invariant-v1')):
                scope['native_namespaces']=list(names)
        except (OSError,ValueError,AttributeError):pass # Unknown device retains full verification.
    return scope

def _optional_current(scope):
    return all(os.path.lexists(p)is exists for p,exists in scope['optional'].items())

def registered_local(local,check):
    """Recover a lost tool-environment hint at its own boundary.

    A journal/registration miss is not a changed compiler. Use the ORIGINAL
    full tool/SDK identification when needed, then compare both actual IDs.
    Identical tools must not restart source discovery and the whole PSO queue.
    """
    import tempfile
    from metal_library_protocol import NativeToolchain,FixedRunner,canonical,digest as byte_digest,Refused,Stopped
    from tool_environment_registration import Registration
    class Guard:
        def check(self,**_):check()
    root=directory(local['BB_MTL_LOCAL_AOT_ROOT'])
    with tempfile.TemporaryDirectory(prefix='warm-environment-',dir=root)as scratch:
        chain=NativeToolchain(FixedRunner(Path(scratch)));registration=Registration(root);chain.registration=registration
        start=time.monotonic();accepted=False
        try:
            result=chain.identify(Guard())
            environment=(registration.active['toolchain']['environment']if registration.active is not None
                else chain.preparation_environment(Guard()))
            accepted=(result[0]==local['BB_MTL_LOCAL_AOT_BUILD_ID']
                and byte_digest(canonical(environment))==local['BB_MTL_LOCAL_AOT_ENVIRONMENT_ID'])
            return accepted
        except Stopped:raise
        except(Refused,OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):return False
        finally:
            if registration.stats['full_probes']:
                print('Metal preparation environment recovery: '+json.dumps(dict(
                    status='same-compilation-environment'if accepted else'not-reused',
                    seconds=round(time.monotonic()-start,6),registration=registration.stats,
                    shader_compilation=False,compilation_identity_matched=accepted),sort_keys=True),flush=True)

def _runtime_archive_output(path,scope):
    """Only the native renderer's mutable, compatibility-namespaced main archive.

    The prepare worker explicitly disables this archive; it builds independent
    per-recipe archives instead. Runtime validates a private copy through Metal
    and preserves/rejects unusable input itself. Repacking this optional output
    is not a change to shader inputs or to those independently verified products.
    """
    path=Path(path)
    if not re.fullmatch(r'pipelines-v3-[0-9a-f]{64}\.binaryarchive',path.name):return False
    for name in scope['roots']:
        root=Path(name)
        if root.name!='cache' or not path.is_relative_to(root):continue
        parts=path.relative_to(root).parts
        if parts[:-1]in(('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1')):return True
    return False

def _same_file_access(previous,info):
    # The producer writes 0600 while the runtime may atomically republish the
    # same bytes as 0644. Group/world read bits are not compiler inputs. Keep
    # owner, group, write/execute/special bits and the original byte checks.
    mode,uid,gid=previous
    return uid==info.st_uid and gid==info.st_gid and (mode^info.st_mode)&~0o044==0

def _runtime_progress_output(path,scope):
    """HostPreparationProgress writes a cursor/counters, not shader inputs.

    HostPreparationCursor reads only schema/preparation/after; every selected
    pipeline still passes its own archive/factory admission. Keep the exact
    native namespace, not a generic exemption for files called progress.json.
    """
    path=Path(path)
    if path.name!='progress.json'or not re.fullmatch('native-pipeline-artifacts-v1-[0-9a-f]{64}',path.parent.name):return False
    return any(path.is_relative_to(Path(root))and path.relative_to(Path(root)).parts[:-2]in
        (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1'))
        for root in scope['roots']if Path(root).name=='cache')

def _safe_runtime_progress(path,scope,previous=None):
    if not _runtime_progress_output(path,scope):return False
    path=Path(path)
    # Missing/malformed cursor means the native consumer resumes from the start;
    # it cannot make an absent/corrupt artifact pass Metal's real admission.
    if not os.path.lexists(path):directory(path.parent);return True
    s=path.lstat()
    if path!=path.resolve(strict=True)or not stat.S_ISREG(s.st_mode)or s.st_nlink!=1 or s.st_uid!=os.getuid()or s.st_mode&0o022 or not 0<=s.st_size<=16384:return False
    return previous is None or _same_file_access(previous[-3:],s)

MAX_RUNTIME_METADATA=16

def _runtime_metadata_row(path,scope,row):
    # Keep the original file type, mode and ownership rows for two exact
    # runtime outputs. Nothing here can stand in for a recipe or archive row.
    if not isinstance(row,list) or len(row) not in (4,5) or not all(
        type(v)is int and 0<=v<=0xffffffff for v in row[-3:]):
        return False
    if not stat.S_ISREG(row[-3]) or row[-3]&0o022 or row[-2]!=os.getuid():
        return False
    if _runtime_progress_output(path,scope):
        return len(row)==4 and row[0]=='runtime-progress-output'
    if (path.name!='startup-entry.json' or len(row)!=5 or row[0]!='preference'
        or not _runtime_progress_output(path.with_name('progress.json'),scope)):
        return False
    prep=path.parent.name.removeprefix('native-pipeline-artifacts-v1-')
    return (type(row[1])is dict and type(row[1].get('schema'))is int
            and row[1]==dict(schema=1,preparation=prep,verified_artifact_preference=True))

def _native_pipeline_output(path,scope,row,check,receipts=None):
    """Only appended native output generations or their validated key pointer.

    Active registered archives still take the original exact byte check. New
    shader/key/meta inputs, unknown names, directories and orphan outputs do not
    receive this exemption. The native runtime retains full factory admission.
    """
    path=Path(path)
    roots=[Path(p)for p in scope['roots']if Path(p).name=='cache']
    if row is None and re.fullmatch('native-pipeline-artifacts-v1-[0-9a-f]{64}',path.name)and any(
        path.is_relative_to(root)and path.relative_to(root).parts[:-1]in
        (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1'))for root in roots):
        # A new output namespace cannot remove an old required artifact. Its
        # files are STILL checked individually below; this exempts no input,
        # orphan, link, bad receipt, or unfinished candidate directory.
        s=path.lstat()
        return(path==path.resolve(strict=True)and stat.S_ISDIR(s.st_mode)
            and s.st_uid==os.getuid()and not s.st_mode&0o022)
    if not any(path.is_relative_to(root)and path.relative_to(root).parts[:-2]in
        (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1'))for root in roots):return None
    if not re.fullmatch('native-pipeline-artifacts-v1-[0-9a-f]{64}',path.parent.name):return None
    if path.name=='startup-entry.json'and row is None:
        from pso_startup_schedule import startup_preference
        return startup_preference(path,check)is not None
    receipt_name=re.fullmatch(r'[0-9a-f]{64}\.json',path.name)
    archive_name=re.fullmatch(r'([0-9a-f]{64})-([0-9a-f]{64})-[0-9]+-[0-9]+\.binaryarchive',path.name)
    if not receipt_name and not archive_name:return None
    registered_archive=archive_name is not None and row is not None
    if registered_archive:
        # ArtifactInput reads ONLY key.json's current immutable generation.
        # A removed/damaged superseded generation cannot invalidate that key
        # after its replacement receipt and actual bytes have been verified.
        if not isinstance(row,list)or len(row)!=6 or row[0]!='file'or not isinstance(row[1],str)or not HEX64.fullmatch(row[1])or type(row[2])is not int or row[2]<0 or any(type(v)is not int for v in row[3:]):return False
    if row is not None and not registered_archive:
        s=path.lstat()
        if row[0]!='file'or not _same_file_access(row[-3:],s):return False
    from pso_startup_schedule import native_artifact_receipt
    pointer=path if receipt_name else path.parent/(archive_name[1]+'.json')
    if receipts is None:
        receipt=native_artifact_receipt(pointer,check)
    else:
        if pointer not in receipts:
            receipts[pointer]=native_artifact_receipt(pointer,check)
        receipt=receipts[pointer]
    if receipt is None:return False
    if registered_archive:
        if receipt['archive']==path.name:
            if receipts is None:return None # original active-byte proof
            # Recovery has already read this exact archive through its pointer.
            return (row[1:3]==[receipt['archive_sha256'],receipt['archive_bytes']]
                and _same_file_access(row[3:],path.lstat()))
        if not os.path.lexists(path):return True
        s=path.lstat()
        return(path==path.resolve(strict=True)and stat.S_ISREG(s.st_mode)and s.st_nlink==1
            and _same_file_access(row[-3:],s))
    if archive_name and receipt['archive']!=path.name:
        # A generation may have been created after the saved inventory, then
        # retired before the next selection. Its absent filename is not an
        # input once the SAME key's current pointer and bytes are verified.
        # Existing unregistered or linked orphans still refuse below.
        return row is None and not os.path.lexists(path)
    if archive_name and receipt['archive_sha256']!=archive_name[2]:return False
    return True

_HOST_CAPTURE_NAME = re.compile(r'h2_([0-9a-f]{64})_[0-9a-f]{64}\.hostpso')

def _host_capture_cohort(scope):
    cohorts={Path(p).parent.name for p in scope['roots']if Path(p).name=='requests'
        and Path(p).parent.parent.name=='local-metal'and HEX64.fullmatch(Path(p).parent.name)}
    return next(iter(cohorts)) if len(cohorts)==1 else None

def _foreign_host_capture(path,scope):
    """HostKernels reads only h2_<CURRENT discovery cohort>_<key>.hostpso.

    The exact filename prefix is checked before any blob is read by the native
    bounded walker. Another cohort's observation cannot extend today's helper
    queue. Actual shader/key/meta inputs and current-cohort captures stay bound.
    """
    path=Path(path);match=_HOST_CAPTURE_NAME.fullmatch(path.name)
    if match is None:return False
    cohort=_host_capture_cohort(scope)
    if cohort is None or match[1]==cohort:return False
    if not any(Path(p).name=='cache'and path.is_relative_to(p)and len(path.relative_to(p).parts)==2 for p in scope['roots']):return False
    if not os.path.lexists(path):return True
    s=path.lstat()
    return(path==path.resolve(strict=True)and stat.S_ISREG(s.st_mode)and s.st_nlink==1
        and s.st_uid==os.getuid()and not s.st_mode&0o022)

def _new_native_host_capture(path,scope):
    """A new current helper observation is consumed by native WarmExtraPipelines.

    Python game candidates do not read this file. Native HostKernels still
    bounds the read and checks the filename digest, wire, factory inputs and
    real artifact. This path never advances a known product's byte proof.
    """
    match=_HOST_CAPTURE_NAME.fullmatch(path.name)
    if match is None or match[1]!=_host_capture_cohort(scope):return False
    if (path.parent.parent.name!='cache' or str(path.parent.parent) not in scope['roots']
            or not re.fullmatch(r'CUSA03173-metal-[A-Za-z0-9-]+',path.parent.name)):return False
    try:
        parent=directory(path.parent)
        s=path.lstat()
        return (not parent.stat().st_mode&0o022 and path==path.resolve(strict=True)
                and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.getuid()
                and not s.st_mode&0o022 and 0<s.st_size<=2048) # HostPso::MaxBytes
    except (OSError,ValueError):return False

def _safe_runtime_archive(path,scope,previous=None):
    if not _runtime_archive_output(path,scope):return False
    path=Path(path);s=path.lstat()
    if path!=path.resolve(strict=True)or not stat.S_ISREG(s.st_mode)or s.st_nlink!=1 or s.st_uid!=os.getuid()or s.st_mode&0o022 or not 0<=s.st_size<=256*1024*1024:return False
    # Legacy receipts retained their real bytes. Migrate only this exact output
    # role, retaining its write/execute permissions, owner and ordinary checks.
    if previous is not None and not _same_file_access(previous[-3:],s):return False
    return True

_RUNTIME_SHADER_TEXT_NAME=re.compile(
    r'[0-9a-f]{16}_(?:vertex|fragment|compute|tess_control|tess_eval|geometry|unknown)'
    r'(?:_tv[0-9]+|_tc[0-9]+_pl1|_te[0-9]+(?:_pl1_[0-9a-f]{16})?|_gk[0-9a-f]{16})?_[0-9a-f]{16}\.metal'
    r'(?P<temporary>\.tmp[0-9]+_[0-9]+)?')

def _new_runtime_shader_text(path,scope):
    """Native ShaderCompiler memo, never a Python recipe or archive proof."""
    match=_RUNTIME_SHADER_TEXT_NAME.fullmatch(path.name)
    if match is None:return False
    branches=(('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1'))
    if not any(path.is_relative_to(root)and path.relative_to(root).parts[:-1]in branches
               for root in map(Path,scope['roots'])if root.name=='cache'):return False
    try:
        if directory(path.parent).stat().st_mode&0o022:return False
        try:s=path.lstat()
        except FileNotFoundError:return True # Native may remove rejected text or atomically rename a temporary.
        return (match['temporary'] is None and path==path.resolve(strict=True)
                and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.getuid()
                and not s.st_mode&0o7133 and 0<s.st_size<=16*1024*1024)
    except(OSError,ValueError):return False

def _absent_runtime_temporary(path,scope):
    """Discarded writer names, never committed artifacts or missing inputs.

    Native PSO publication renames its key.candidate-pid-sequence directory.
    Metal archive serialization also leaves events for transient UUID libraries
    beside the archive. The final archive/receipt/library remains independently
    registered and checked; an existing or previously registered node is never
    exempted here.
    """
    path=Path(path)
    if os.path.lexists(path):return False
    for name in scope['roots']:
        root=Path(name)
        if not path.is_relative_to(root):continue
        if re.fullmatch(r'\.pending-[0-9]+-[0-9]+|[A-Za-z0-9_.-]+\.tmp(?:-[0-9]+-[0-9]+)?',path.name):return True
        if root.name!='cache':continue
        parts=path.relative_to(root).parts
        for prefix in (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1')):
            uuid=re.fullmatch(r'[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}\.metallib',path.name)
            candidate=(len(parts)==len(prefix)+2 and parts[:len(prefix)]==prefix
                and re.fullmatch(r'native-pipeline-artifacts-v1-[0-9a-f]{64}',parts[-2])
                and re.fullmatch(r'[0-9a-f]{64}\.candidate-[0-9]+-[0-9]+',path.name))
            # Metal also serializes transient UUID libraries beside a native
            # per-recipe archive. Their deletion is not a new shader input.
            # Only an ABSENT, unregistered name in this exact writer directory
            # is eligible; existing/registered libraries retain normal checks.
            native_uuid=(uuid and len(parts)==len(prefix)+2 and parts[:len(prefix)]==prefix
                and re.fullmatch(r'native-pipeline-artifacts-v1-[0-9a-f]{64}',parts[-2]))
            if (parts[:-1]==prefix and uuid)or native_uuid or candidate:
                try:directory(path.parent)
                except(OSError,ValueError):return False
                return True
    return False

def _runtime_temporary_prelookup_name(path,scope):
    """Reserved native cache writer names, narrower than legacy fallback.

    A request JSON/.metal, arbitrary .tmp, input key and nested unknown directory
    never qualifies. This is a name predicate only; publisher already stats
    every node, and reuse separately requires absence and a safe existing parent.
    """
    path=Path(path)
    for name in scope['roots']:
        root=Path(name)
        if root.name!='cache'or not path.is_relative_to(root):continue
        parts=path.relative_to(root).parts
        if(len(parts)==2 and re.fullmatch(r'CUSA03173-metal-[A-Za-z0-9-]+',parts[0])
           and re.fullmatch(r'[gvc]_0x[0-9a-f]+\.key\.tmp',parts[1])):return True
        for prefix in (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1')):
            if parts[:-1]==prefix and re.fullmatch(r'[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}\.metallib',path.name):return True
            if(len(parts)==len(prefix)+2 and parts[:len(prefix)]==prefix
               and re.fullmatch(r'native-pipeline-artifacts-v1-[0-9a-f]{64}',parts[-2])
               and re.fullmatch(r'(?:[0-9A-F]{8}(?:-[0-9A-F]{4}){3}-[0-9A-F]{12}\.metallib|[0-9a-f]{64}\.candidate-[0-9]+-[0-9]+|startup-entry\.json\.tmp-[0-9]+-[0-9]+)',path.name)):return True
    return False

def _inventory(scope,context,check):
    """Once after complete preparation, retain exact mutable product bytes.

    Runtime re-publishes identical captured packets/keys atomically. Only those
    files named by continuous journal events are re-read next time; never stat
    or hash every product on an ordinary hit. Source snapshot events stay strict.
    """
    from warm_product_inventory import Writer,InventoryLimit
    immutable={context['generation'],context['game_root']};rows={};total=0;next_check=0;writer=None;temporary_free=True
    try:
        for name in scope['roots']:
            if name in immutable:continue
            root=directory(name)
            for parent,dirs,files in os.walk(root,followlinks=False):
                for p in [Path(parent),*(Path(parent)/n for n in files)]:
                    if _runtime_temporary_prelookup_name(p,scope):temporary_free=False
                    if time.monotonic()>=next_check:check();next_check=time.monotonic()+.1
                    s=p.lstat()
                    if p!=p.resolve(strict=True)or s.st_uid!=os.getuid()or s.st_mode&0o022:raise ValueError('unsafe warm product')
                    if stat.S_ISDIR(s.st_mode):row=['directory',s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid]
                    elif stat.S_ISREG(s.st_mode)and s.st_nlink==1 and 0<=s.st_size<=256*1024*1024:
                        if _runtime_progress_output(p,scope):
                            if not _safe_runtime_progress(p,scope):raise ValueError('unsafe native progress output')
                            row=['runtime-progress-output',s.st_mode,s.st_uid,s.st_gid]
                        elif _runtime_archive_output(p,scope):
                            row=['runtime-archive-output',s.st_mode,s.st_uid,s.st_gid]
                        elif p.name=='startup-entry.json':
                            from pso_startup_schedule import startup_preference
                            preference=startup_preference(p,check)
                            if preference is None:raise ValueError('invalid prepared artifact preference')
                            row=['preference',preference,s.st_mode,s.st_uid,s.st_gid]
                        else:
                            # Charge only bytes actually hashed. The renderer's mutable
                            # main archives above are metadata-only, unlike recipe archives.
                            total+=s.st_size
                            if total>1024**3:raise InventoryLimit('warm product byte budget',total,1024**3)
                            row=['file',*file_sha(p),s.st_mode,s.st_uid,s.st_gid]
                    elif stat.S_ISREG(s.st_mode) and s.st_size>256*1024**2:
                        raise InventoryLimit('warm product file budget',s.st_size,256*1024**2)
                    else:raise ValueError('nonplain warm product')
                    if writer is None and len(rows)>=256:
                        writer=Writer(context,check)
                        for key,value in rows.items():writer.add(key,value)
                        rows.clear()
                    if writer is None:rows[str(p)]=row
                    else:writer.add(str(p),row)
                # Do not let os.walk silently skip linked directories.
                for n in dirs:directory(Path(parent)/n)
                dirs[:]=[n for n in dirs if not _other_native(Path(parent)/n,scope)]
        check();return _PublishedInventory(writer.finish()if writer is not None else rows,temporary_free,_TEMPORARY_AUTHORITY)
    except sqlite3.DatabaseError as error:
        raise ValueError('invalid warm product inventory')from error
    finally:
        if writer is not None:writer.close()

# Keep a small append inventory beside the immutable base descriptor. A later
# full preparation can fold it into the original inventory format.
MAX_LOCAL_ADDITIONS = 4096
# Separate append ledgers cover PSO captures/outputs and library files/shards.
# Worker page sizes never set the size of a completed selection.
PSO_NATIVE_PAGE_SIZE = 16
MAX_PSO_REPAIR_RECIPES = 16
MAX_PSO_DELTA_BYTES = 8*1024*1024
MAX_PSO_DERIVED_BYTES = 8*1024*1024
MAX_PSO_DERIVED_RECIPES = 512
_SHARDED_LIBRARY_REQUEST = re.compile(r'([0-9a-f]{64})\.(json|metal)')
_LIBRARY_OUTPUT = re.compile(r'([0-9a-f]{64})\.(json|metallib)')


def _local_delta_roles(local):
    folder = Path(local['BB_MTL_LOCAL_AOT_ROOT']) / local['BB_MTL_LOCAL_AOT_COHORT']
    return folder / 'requests', folder / 'artifacts' / local['BB_MTL_LOCAL_AOT_BUILD_ID']


def _request_key(path, requests):
    match = _SHARDED_LIBRARY_REQUEST.fullmatch(path.name)
    if match and path.parent == requests / match[1][:2]:
        return match[1]
    return None


def _local_addition_rows(products):
    rows = products.get('local_additions', {})
    if not isinstance(rows, dict) or len(rows) > MAX_LOCAL_ADDITIONS:
        raise ValueError('bounded local library additions')
    if not rows:
        return rows
    request_roots = [Path(p) for p in products['scope']['roots'] if Path(p).name == 'requests']
    if len(request_roots) != 1:
        raise ValueError('local additions require one selected request root')
    requests = request_roots[0]
    for name, row in rows.items():
        path = Path(name)
        if (not path.is_absolute() or str(path) != name or '..' in path.parts
                or not isinstance(row, list) or len(row) != 6):
            raise ValueError('invalid local addition row')
        if row[0] == 'directory':
            valid = path.parent == requests and re.fullmatch('[0-9a-f]{2}', path.name)
            valid = valid and all(type(x) is int for x in row[1:])
        else:
            output = (str(path.parent) in products['scope']['roots']
                      and path.parent.parent == requests.parent / 'artifacts'
                      and HEX64.fullmatch(path.parent.name) and _LIBRARY_OUTPUT.fullmatch(path.name))
            valid = (row[0] == 'file' and (_request_key(path, requests) or output)
                     and isinstance(row[1], str) and HEX64.fullmatch(row[1])
                     and all(type(x) is int for x in row[2:]))
        if not valid:
            raise ValueError('local addition outside selected file roles')
    return rows


def _pso_capture_path(path,scope):
    return (re.fullmatch(r'(?:[gvc]_0x[0-9a-f]{1,16}\.key|0x[0-9a-f]{16}\.meta|0x[0-9a-f]{16}_[0-9]+\.spv)',path.name) is not None
        and re.fullmatch(r'CUSA03173-metal-[A-Za-z0-9-]+',path.parent.name) is not None
        and path.parent.parent.name=='cache' and str(path.parent.parent) in scope['roots'])


def _pso_addition_rows(products):
    rows=products.get('pso_additions',{})
    if not isinstance(rows,dict) or len(rows)>MAX_LOCAL_ADDITIONS:
        raise ValueError('bounded PSO key additions')
    for name,row in rows.items():
        path=Path(name)
        scope=products['scope']
        maximum=(1024*1024 if _pso_capture_path(path,scope) else
                 (4096 if path.suffix=='.json' else 256*1024*1024) if _native_output_role(path,scope) else 0)
        if (not path.is_absolute() or str(path)!=name or '..' in path.parts
                or not isinstance(row,list) or len(row)!=6 or row[0]!='file'
                or not isinstance(row[1],str) or not HEX64.fullmatch(row[1])
                or any(type(value) is not int for value in row[2:]) or not 0<row[2]<=maximum):
            raise ValueError('invalid added PSO input or output row')
    return rows


def _plan_pso_delta(scope,unknown,previous,additions,diagnostic=None):
    keys=tuple(sorted(str(path) for path in unknown if path.suffix=='.key'))
    def refuse(reason):
        if diagnostic is not None:diagnostic['pso_delta_refusal']=reason
        return None
    if diagnostic is not None:diagnostic.update(pso_delta_keys=len(keys),pso_capture_files=len(unknown))
    if not keys or len(set(unknown))!=len(unknown) or len(unknown)>13*len(keys):
        return refuse('capture-membership')
    if len(unknown)+len(additions)>MAX_LOCAL_ADDITIONS:return refuse('append-inventory-budget')
    if any(not _pso_capture_path(path,scope) for path in unknown):return refuse('capture-role')
    for parent in {path.parent for path in unknown}:
        s=directory(parent).lstat()
        if previous(parent)!=['directory',s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid]:
            return refuse('cache-directory-changed')
    return dict(keys=keys,captures=tuple(sorted(map(str,unknown))))


def _plan_library_delta(local, unknown, previous):
    """Require an append to the exact selected shard, never a changed input."""
    requests, artifacts = _local_delta_roles(local)
    keys = {_request_key(path, requests) for path in unknown}
    keys.discard(None)
    if not 0 < len(keys) <= MAX_LOCAL_ADDITIONS//2:
        return None
    shards = {requests / key[:2] for key in keys}
    prior_outputs = {}
    expected_files = set()
    for key in keys:
        for suffix in ('.json', '.metal'):
            name = key + suffix
            path = requests / key[:2] / name
            if previous(path) is not None or previous(requests / name) is not None:
                return None
            expected_files.add(str(path))
        for suffix in ('.json', '.metallib'):
            path = artifacts / (key + suffix)
            prior_outputs[str(path)] = previous(path)
            expected_files.add(str(path))
    allowed = shards | {Path(p) for p, row in prior_outputs.items() if row is None}
    if any(not _request_key(path, requests) and path not in allowed for path in unknown):
        return None
    return dict(keys=tuple(sorted(keys)), new_shards=tuple(sorted(shards & set(unknown))),
                prior_outputs=prior_outputs, expected_files=expected_files)


def _build_library_pages(build,local,keys,check):
    """Keep the builder's page bound. Register only the exact complete union."""
    from local_metal_builder import MAX_NEW_REQUESTS
    if len(keys)<=MAX_NEW_REQUESTS:return build(local,keys)
    rows={};counts={}
    for start in range(0,len(keys),MAX_NEW_REQUESTS):
        check()
        page=keys[start:start+MAX_NEW_REQUESTS]
        result=build(local,page)
        if result.get('status')!='passed':return result
        added=result.get('added_rows')
        if not isinstance(added,dict) or len(added)!=4*len(page) or rows.keys()&added.keys():
            raise ValueError('invalid or overlapping library page')
        rows.update(added)
        for key in ('requests','request_tree_scans','built','skipped','reused_products'):
            if key in result:counts[key]=counts.get(key,0)+result[key]
    return dict(status='passed',added_rows=rows,**counts)


def _register_library_delta(products, plan, added_rows):
    if not isinstance(added_rows, dict) or set(added_rows) != plan['expected_files']:
        raise ValueError('missing or unexpected checked library additions')
    additions = dict(_local_addition_rows(products))
    for name, row in added_rows.items():
        previous = plan['prior_outputs'].get(name)
        if previous is not None:
            if previous != row:
                raise ValueError('registered library output changed')
        else:
            additions[name] = row
    for shard in plan['new_shards']:
        info = directory(shard).lstat()
        if info.st_mode & 0o022:
            raise ValueError('unsafe request shard')
        additions[str(shard)] = ['directory', info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid]
    updated = dict(products, local_additions=additions)
    _local_addition_rows(updated)
    return updated


def _products_current(products,context,check,diagnostic=None,snapshot_history=None,checkpointed=None,recoverable=None,recovered_native_rows=None,*,library_delta=None,pso_delta=None,shared_inventory=None,history_recovery=None,recovery_pass=None):
    from warm_product_inventory import plain,rows,MAX_INDEX_BYTES
    # Continuous unchanged product history needs no row. Open/hash the private
    # inventory only if a reported event actually requests a previous record.
    descriptor=products['files']
    if shared_inventory is not None and getattr(shared_inventory,'descriptor',shared_inventory)is not descriptor:
        raise ValueError('warm inventory must match the original descriptor')
    source=rows(descriptor,context,check,lazy=True)if shared_inventory is None else nullcontext(shared_inventory)
    with source as inventory:
        proof=products if type(products)is _ConfirmedProducts else None
        lookups=getattr(inventory,'lookups',0)
        checks=getattr(inventory,'full_checks',0)
        try:
            accepted=_products_current_rows(dict(products,files=inventory),context,check,diagnostic,snapshot_history,checkpointed,recoverable,recovered_native_rows,temporary_proof=proof,library_delta=library_delta,pso_delta=pso_delta,history_recovery=history_recovery,recovery_pass=recovery_pass)
            reader=getattr(inventory,'reader',None)
            # A replay can finish without looking up a base row. Still fence
            # the verified file after the final product journal, even then.
            if accepted and reader is not None and plain(reader.path,MAX_INDEX_BYTES)!=reader.pin:
                raise ValueError('warm index changed during delta replay')
            return accepted
        finally:
            if diagnostic is not None and hasattr(inventory,'full_checks'):
                full_checks=inventory.full_checks-checks
                diagnostic.update(inventory_full_checks=full_checks,inventory_row_lookups=inventory.lookups-lookups,
                    inventory_verified_bytes=descriptor['bytes']if full_checks and inventory.reader is not None else 0)

def _native_output_role(path,scope):
    if _other_native(path,scope):return False
    return (re.fullmatch(r'(?:[0-9a-f]{64}\.json|[0-9a-f]{64}-[0-9a-f]{64}-[0-9]+-[0-9]+\.binaryarchive)',path.name) is not None
        and re.fullmatch('native-pipeline-artifacts-v1-[0-9a-f]{64}',path.parent.name) is not None
        and any(Path(p).name=='cache' and path.is_relative_to(p) and path.relative_to(p).parts[:-2] in
                (('CUSA03173','metal'),('CUSA03173','metal','vertex-invariant-v1')) for p in scope['roots']))


def _repairable_native_output(path,scope,row):
    # A failed registered native OUTPUT can require repair without changing
    # any source/queue input. Unknown files, links, access changes and missing
    # namespaces never gain this exception. This grants no ready/import claim.
    path=Path(path)
    if not isinstance(row,list)or len(row)!=6 or row[0]!='file'or not isinstance(row[1],str)or not HEX64.fullmatch(row[1]):return False
    if type(row[2])is not int or row[2]<0 or any(type(v)is not int for v in row[3:]):return False
    if not _native_output_role(path,scope):return False
    directory(path.parent)
    if not os.path.lexists(path):return True
    s=path.lstat()
    return path==path.resolve(strict=True)and stat.S_ISREG(s.st_mode)and s.st_nlink==1 and _same_file_access(row[-3:],s)

def _native_recovery_row(path,scope,lookup):
    row=lookup(str(path))
    if row is not None:return row
    path=Path(path);match=re.fullmatch(r'([0-9a-f]{64})-([0-9a-f]{64})-[0-9]+-[0-9]+\.binaryarchive',path.name)
    if match is None:return None
    pointer=path.parent/(match[1]+'.json');registered=lookup(str(pointer))
    if not _repairable_native_output(pointer,scope,registered):return None
    # The key's registered pointer selects its current immutable generation.
    # Its metadata identifies a failed OUTPUT only, never valid archive bytes.
    from game_pso_owned_audit import checked_bytes
    receipt=json.loads(checked_bytes(pointer,limit=4096)[0])
    if set(receipt)!={'schema','recipe_key','preparation','archive','archive_bytes','archive_sha256'}or type(receipt['schema'])is not int or receipt['schema']!=1:return None
    if receipt['recipe_key']!=match[1]or receipt['preparation']!=path.parent.name.removeprefix('native-pipeline-artifacts-v1-')or receipt['archive']!=path.name or receipt['archive_sha256']!=match[2]:return None
    if type(receipt['archive_bytes'])is not int or not 0<receipt['archive_bytes']<=256*1024*1024:return None
    s=pointer.stat();return ['file',match[2],receipt['archive_bytes'],s.st_mode,s.st_uid,s.st_gid]

def _startup_preference_target(path,scope,previous):
    # The optional native preload selector is not a recipe dependency.
    # Neither this selector nor its prior row grants artifact admission.
    try:
        entry=json.loads(checked_bytes(path,limit=4096)[0])
        prep=entry['preparation'];key=entry['key']
        if (set(entry)!={'schema','preparation','key'} or type(entry['schema']) is not int
            or entry['schema']!=1 or not isinstance(prep,str) or not HEX64.fullmatch(prep)
            or not isinstance(key,str) or not HEX64.fullmatch(key)
            or path.name!='startup-entry.json' or path.parent.name!='native-pipeline-artifacts-v1-'+prep
            or previous!=dict(schema=1,preparation=prep,verified_artifact_preference=True)):
            return None
        pointer=path.with_name(key+'.json')
        return pointer if _native_output_role(pointer,scope) else None
    except(OSError,ValueError,KeyError,TypeError):
        return None


# A page is scheduling evidence for registered products only. New inputs,
# mutable preferences, directory identities and queued repairs are never skipped.
# These limits bound one recovery pass, not the total installed cache capacity.
RECOVERY_PAGE_BYTES=64*1024*1024
RECOVERY_PASS_BYTES=1024*1024*1024
RECOVERY_PAGE_FILES=384
# Smaller receipts can finish their namespace audit in a single launch.
RECOVERY_INDEX_MIN_ROWS=4096
# Combine the last small tail with the mandatory full namespace audit.
RECOVERY_FINAL_BUCKETS=16

class _RecoveryPaths(set):
    def __init__(self):
        super().__init__()
        self.pins={}


def _verified_generation(context,check):
    generation=Path(context['generation'])
    return (read_ready(generation,context['identity']) is not None
            and file_sha(generation/'READY.json',check)[0]==context['ready_sha256'])


def _same_recovery_roots(previous,current):
    """Only full inventory recovery can cross a change of FSEvents UUID.

    Keep the device, inode, permissions, owners and mount pinned. The old
    journal and its pages cannot prove continuity across the new interval.
    """
    if not isinstance(previous,dict) or not previous or not isinstance(current,dict) or previous.keys()!=current.keys():
        return False
    for name,old in previous.items():
        new=current[name]
        if (not isinstance(old,list) or not isinstance(new,list) or len(old)!=7 or len(new)!=7
                or old[:5]!=new[:5] or old[6]!=new[6]
                or not all(isinstance(u,str) and u for u in (old[5],new[5]))):
            return False
    return True


class _RecoveryPass:
    def __init__(self,gpu,saved,payload,seconds):
        self.path=_history_path(gpu,saved).with_name('recovery-'+payload+'.json')
        self.binding=digest(dict(schema=1,payload=payload,inventory=_inventory_identity(saved['products']),
            scope=saved['products']['scope'],binding=saved['binding']['identity']))
        self.seconds=seconds
        self.done={}
        self.pending=False
        self.anchor=None
        self.carry_anchor=False

    def prior_pages(self,current,scope):
        from startup_change_journal import query,event_rows
        try:
            body=_private_hint(self.path,2*1024*1024)['body']
            if (set(body)!={'binding','pages','journal'} or body['binding']!=self.binding
                    or not isinstance(body['pages'],dict) or len(body['pages'])>4096
                    or body['journal']['pins']!=current['pins']):return {},set()
            # The old window must overlap the fresh BEFORE token. Only the
            # exact saved overlap may be subtracted, even for older event IDs.
            delta=query(scope['roots'],body['journal'])
            if not delta or delta.get('complete')is not True or delta.get('pins')!=current['pins']:
                # If progress itself lost history, try one complete bounded
                # comparison instead of repeatedly deferring the same first page.
                self.seconds=None
                return {},set()
            if delta.get('unchanged')is True:return body['pages'],set()
            known={digest(row)for row in event_rows(body['journal'])}
            mounts={pin[0]:pin[-1]for pin in current['pins'].values()}
            dirty=set()
            for event in event_rows(delta):
                if digest(event) in known:continue
                path=Path(mounts[event[0]])/event[3].lstrip('/')
                if '..' in path.parts:return {},set()
                dirty.add(path)
            if dirty:self.anchor=body['journal']
            return (body['pages'],dirty) if dirty else ({},set())
        except (OSError,TypeError,ValueError,KeyError,IndexError,AttributeError):
            return {},set()

    def indexed(self,rows,prior,check):
        """Select unfinished buckets from the authenticated inventory.

        No directory listing or file metadata for completed buckets. These
        passes NEVER admit a schedule. The final ordinary namespace walk still
        sees unknown files, repairs and deletions and rechecks all fingerprints.
        """
        groups={}
        for i,(name,row) in enumerate(rows.items()):
            if i%512==0:check()
            if row[0]!='file':continue
            # Same family as select(), without constructing every Path.
            parent,_,leaf=name.rpartition('/')
            family=parent+'/'+leaf[:64] if HEX64.fullmatch(leaf[:64]) else name
            bucket=hashlib.sha256(os.fsencode(family)).digest()[0]
            groups.setdefault(bucket,[]).append(name)
        remaining=[b for b in sorted(groups) if f'{b}-0' not in prior]
        if len(remaining)<=RECOVERY_FINAL_BUCKETS:return None
        # Only carry existing evidence forward. Its original event cursor is
        # retained so changes to previously checked pages cannot disappear.
        self.done.update(prior)
        self.pending=True
        return [groups[b] for b in remaining]

    def select(self,paths,previous,prior,dirty,work,check,indexed=None):
        if indexed is not None:
            work.update(history_recovery_index_only=True,history_recovery_pages_reused=len(prior),
                        history_recovery_pages_checked=0,history_recovery_page_bytes=0,
                        history_recovery_pending=True,history_recovery_index_files=0)
            started=time.monotonic()
            for names in indexed:
                check()
                if work['history_recovery_pages_checked'] and time.monotonic()-started>=self.seconds:break
                page=_RecoveryPaths()
                for name in names:
                    path=Path(name)
                    if (str(path)!=name or '..'in path.parts or not any(path.is_relative_to(root) for root in paths)
                            or path!=path.resolve(strict=True)):
                        raise ValueError('unsafe indexed recovery path')
                    _pin_recovery_file(page,path,path.lstat())
                    page.add(path)
                work['history_recovery_index_files']+=len(page)
                yield from self._pages(page,previous,{},set(),work,check,started,True)
                if work['history_recovery_page_bytes']>=RECOVERY_PASS_BYTES:break
            return
        work.update(history_recovery_pages_reused=0,history_recovery_pages_checked=0,
                    history_recovery_page_bytes=0,history_recovery_pending=False)
        yield from self._pages(paths,previous,prior,dirty,work,check,None,False)

    def _pages(self,paths,previous,prior,dirty,work,check,started,index_only):
        import collections
        groups=collections.defaultdict(list)
        immediate=[]
        def family(path):
            key=path.name[:64]
            return path.parent/key if HEX64.fullmatch(key) else path
        for path in paths:
            row=previous(path)
            if not row or row[0]!='file' or path not in paths.pins:
                immediate.append(path)
                continue
            # Co-locate a native pointer with all generations of that key.
            # Hash buckets prevent an insertion from renumbering unrelated pages.
            bucket=hashlib.sha256(os.fsencode(family(path))).digest()[0]
            groups[bucket].append(path)
        yield from sorted(immediate)
        if started is None:started=time.monotonic()
        for bucket,group in sorted(groups.items()):
            group.sort(key=lambda path:(family(path),path))
            pos=0
            while pos<len(group):
                check()
                begin=pos;size=0
                while pos<len(group):
                    length=paths.pins[group[pos]][-1]
                    if (pos>begin and (pos-begin>=RECOVERY_PAGE_FILES or size+length>RECOVERY_PAGE_BYTES)
                            and family(group[pos])!=family(group[pos-1])):break
                    size+=length;pos+=1
                    if size>RECOVERY_PASS_BYTES:raise ValueError('oversized recovery page')
                page=group[begin:pos]
                name=f'{bucket}-{begin}'
                fingerprint=digest([(str(p),paths.pins[p])for p in page])
                if (prior.get(name)==fingerprint and not any(
                        p in dirty or any(parent in dirty for parent in p.parents) for p in page)):
                    self.done[name]=fingerprint
                    work['history_recovery_pages_reused']+=1
                    continue
                if (work['history_recovery_pages_checked'] and
                    (work['history_recovery_page_bytes']+size>RECOVERY_PASS_BYTES or
                     (self.seconds is not None and time.monotonic()-started>=self.seconds))):
                    self.pending=True
                    work['history_recovery_pending']=True
                    if index_only:return
                    continue
                yield from page
                # A failed file check returns from the caller, never resumes
                # this generator. The final fences still precede publication.
                self.done[name]=fingerprint
                work['history_recovery_pages_checked']+=1
                work['history_recovery_page_bytes']+=size

    def save(self,current):
        from incremental_file_hashes import replaceable
        from startup_change_journal import checkpoint
        journal=checkpoint(current)
        if not journal or not self.done or len(self.done)>4096 or not replaceable(self.path):return False
        # A dirty ancestor can invalidate even an unchanged family. Never
        # advance past those events before the final namespace comparison.
        if self.anchor is not None and self.carry_anchor:journal=self.anchor
        body=dict(binding=self.binding,pages=self.done,journal=journal)
        if len(json.dumps(body).encode())>2*1024*1024:return False
        write_json(self.path,dict(body=body,sha256=digest(body)))
        return True


def _pin_recovery_file(paths,path,s):
    if (not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o022
            or s.st_nlink!=1 or s.st_size>256*1024*1024):
        raise ValueError('nonplain warm recovery product')
    paths.pins[path]=(s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,
                      s.st_mtime_ns,s.st_ctime_ns,s.st_nlink,s.st_size)


def _recovery_paths(roots,registered,check,work,scope=None):
    """Compare the actual mutable namespace with the authenticated prior one."""
    from warm_product_inventory import MAX_ROWS
    paths=_RecoveryPaths()
    pending=list(roots)
    while pending:
        if len(paths)+len(pending)>MAX_ROWS:raise ValueError('warm recovery row budget')
        path=pending.pop()
        if len(paths)%256==0:check()
        s=path.lstat()
        if s.st_uid!=os.getuid() or s.st_mode&0o022:
            raise ValueError('unsafe warm recovery product')
        if stat.S_ISDIR(s.st_mode):
            with os.scandir(path)as entries:
                for entry in entries:
                    if (scope and entry.name.startswith(_NATIVE_PREFIX) and entry.is_dir(follow_symlinks=False)
                            and _other_native(Path(entry.path),scope)):continue
                    pending.append(Path(entry.path))
                    if len(paths)+len(pending)>=MAX_ROWS:raise ValueError('warm recovery row budget')
        else:
            _pin_recovery_file(paths,path,s)
            work['history_recovery_scan_bytes']+=s.st_size
        paths.add(path)
    work['history_recovery_scan_paths']=len(paths)
    for name in registered:
        path=Path(name)
        if str(path)!=name or '..'in path.parts or not any(path.is_relative_to(root)for root in roots):
            raise ValueError('registered product outside mutable recovery scope')
        paths.add(path)
        if len(paths)>MAX_ROWS:raise ValueError('warm recovery row budget')
    work['history_recovery_compare_paths']=len(paths)
    return paths


def _products_current_rows(products,context,check,diagnostic=None,snapshot_history=None,checkpointed=None,recoverable=None,recovered_native_rows=None,*,temporary_proof=None,library_delta=None,pso_delta=None,history_recovery=None,recovery_pass=None):
    def at(stage,path=None):
        if diagnostic is not None:
            diagnostic['product_check']=stage
            if path is not None:diagnostic['product_event_id']=digest(str(path))
    from startup_change_journal import query,unchanged,event_rows
    at('journal-query')
    scope=products['scope'];old=products['journal']
    current=query(scope['roots'],old)if history_recovery is None else history_recovery
    if current is None:return False
    additions = _local_addition_rows(products)
    key_additions = _pso_addition_rows(products)
    descriptor=getattr(products['files'],'descriptor',{})
    bound_proof=(type(temporary_proof)is _ConfirmedProducts and temporary_proof['scope']==scope
        and temporary_proof['files']==getattr(products['files'],'descriptor',products['files'])
        and _temporary_inventory_claim(temporary_proof['files'],scope,context)==temporary_proof.temporary_claim)
    original_metadata=temporary_proof.runtime_metadata if bound_proof and descriptor.get('storage')=='sqlite-v1' else {}
    runtime_metadata=dict(original_metadata)
    def remember_metadata(path,row):
        if (bound_proof and descriptor.get('storage')=='sqlite-v1' and len(runtime_metadata)<MAX_RUNTIME_METADATA
            and _runtime_metadata_row(path,scope,row)):
            runtime_metadata[str(path)]=row
    base_rows=products['files']
    unknown = []
    preference_targets=[]
    def previous(path):
        name = str(path)
        if name in additions:
            return additions[name]
        if name in key_additions:
            return key_additions[name]
        if name in runtime_metadata:
            if diagnostic is not None:
                diagnostic['runtime_metadata_reused']=diagnostic.get('runtime_metadata_reused',0)+1
            return runtime_metadata[name]
        return base_rows.get(name)
    temporary_allowed=bound_proof and temporary_proof.temporary_names_unregistered(context)
    def accepted(token):
        if checkpointed is not None and token.get('next_cursor')is not None:
            checkpointed['journal']=token
            if runtime_metadata!=original_metadata:checkpointed['runtime_metadata']=runtime_metadata
        return True
    view=Path(context['game_root']);generation=Path(context['generation']);next_check=0
    def periodic_check():
        nonlocal next_check
        now=time.monotonic()
        if now>=next_check:
            check()
            next_check=now+.1
    snapshot_proved=snapshot_history is not None and str(view)in snapshot_history['roots']
    receipts=None;recovery_work=None
    if history_recovery is None:
        if current.get('unchanged')is True:at('accepted');return accepted(current)
        known={json.dumps(r,separators=(',',':'))for r in event_rows(old)};paths=set()
        mounts={}
        for pin in old['pins'].values():
            if pin[0]in mounts and mounts[pin[0]]!=pin[-1]:return False
            mounts[pin[0]]=pin[-1]
        cloned=False
        for event in event_rows(current):
            if json.dumps(event,separators=(',',':'))in known:continue
            relative=Path(event[3].lstrip('/'))
            if '..'in relative.parts or event[0]not in mounts:return False
            path=Path(mounts[event[0]])/relative
            # APFS also marks the source directory of a clone. Only accept
            # ItemIsDir | ItemCloned alone, with the entire generation verified.
            if path==generation and event[2]==0x420000:
                cloned=True
            else:paths.add(path)
        if cloned:
            at('static-clone-verification',generation)
            if not _verified_generation(context,check):return False
            if diagnostic is not None:diagnostic['static_clone_verified']=True
    else:
        at('history-recovery-inventory')
        if recovery_pass is None or not snapshot_proved or current.get('complete')is not True or not _same_recovery_roots(old.get('pins'),current.get('pins',{})):
            return False
        from itertools import chain
        recovery_work={}if diagnostic is None else diagnostic
        recovery_work.update(history_recovery_scan_bytes=0,history_recovery_file_hashes=0,history_recovery_native_archives=0)
        if hasattr(base_rows,'all_rows'):base_rows=base_rows.all_rows(periodic_check)
        recovery_work['history_recovery_index_rows']=len(base_rows)
        roots=[Path(name)for name in scope['roots']if Path(name)not in(view,generation)]
        prior,dirty=recovery_pass.prior_pages(current,scope)
        indexed=None
        if recovery_pass.seconds is not None and len(base_rows)>=RECOVERY_INDEX_MIN_ROWS:
            indexed=recovery_pass.indexed({**base_rows,**runtime_metadata,**key_additions,**additions},prior,periodic_check)
        if indexed is None:
            paths=_recovery_paths(roots,chain(base_rows,additions,key_additions,runtime_metadata),check,recovery_work,scope)
        else:
            recovery_pass.carry_anchor=True
            recovery_work.update(history_recovery_scan_paths=0,history_recovery_compare_paths=0)
            paths=roots
        receipts={}
    native_check=periodic_check if receipts is not None else check
    for path in paths:
        if path==generation or path.is_relative_to(generation):at('static-input-changed',path);return False
    if not snapshot_proved:
        for path in paths:
            if path==view or path.is_relative_to(view):at('snapshot-history',path);return False
    if recovery_work is not None and recovery_pass is not None:
        paths=recovery_pass.select(paths,previous,prior,dirty,recovery_work,check,indexed)
    for path in paths:
        at('event-scope',path)
        # Only the original complete source-view validation supplies this
        # interval. Other product bytes retain their original checks below.
        if snapshot_proved and(path==view or path.is_relative_to(view)):continue
        periodic_check()
        if _other_native(path,scope) or _foreign_host_capture(path,scope):continue
        # ArtifactReplace's progress temporary is never a published input.
        if (re.fullmatch(r'progress\.json\.tmp-[0-9]+-[0-9]+',path.name)
            and _runtime_progress_output(path.with_name('progress.json'),scope)
            and not os.path.lexists(path)):
            if directory(path.parent).stat().st_mode&0o022:return False
            at('absent-runtime-progress-temporary',path)
            continue
        if(temporary_allowed and _runtime_temporary_prelookup_name(path,scope)
           and not os.path.lexists(path)):
            parent=directory(path.parent)
            if parent.stat().st_mode&0o022:return False
            at('absent-runtime-temporary',path)
            continue
        row=previous(path)
        if row is None and recovered_native_rows is not None and str(path)in recovered_native_rows:
            row=recovered_native_rows[str(path)]
            if not _repairable_native_output(path,scope,row):return False
        try:output=_native_pipeline_output(path,scope,row,native_check,receipts)
        except(OSError,ValueError,KeyError,TypeError):
            if recoverable is None:raise
            row=_native_recovery_row(path,scope,previous)
            if not _repairable_native_output(path,scope,row):raise
            output=False
        if output is not None:
            at('native-output-pointer',path)
            if not output:
                if recoverable is not None and row is None:row=_native_recovery_row(path,scope,previous)
                if recoverable is None or len(recoverable)>=64 or not _repairable_native_output(path,scope,row):return False
                recoverable.add(str(path))
            continue
        if _runtime_progress_output(path,scope):
            at('native-progress-output',path)
            if row is not None and row[0]not in('file','runtime-progress-output'):return False
            if not _safe_runtime_progress(path,scope,row):return False
            remember_metadata(path,row)
            continue
        if _runtime_archive_output(path,scope):
            at('runtime-archive-output',path)
            if row is not None and row[0]not in('file','runtime-archive-output'):return False
            if not _safe_runtime_archive(path,scope,row):return False
            continue
        if row is None:
            # The generated MSL text can appear during a scene or selected
            # preparation. Only a newly observed memo is exempt from recipe
            # discovery. Previously registered bytes and actual archive proof
            # remain checked. ShaderCompiler still owns ParseCache/BuildLibrary.
            if _new_runtime_shader_text(path,scope):
                if diagnostic is not None:
                    diagnostic['runtime_shader_text_events']=diagnostic.get('runtime_shader_text_events',0)+1
                continue
            if _new_native_host_capture(path,scope):
                if diagnostic is not None:
                    diagnostic['native_host_capture_events']=diagnostic.get('native_host_capture_events',0)+1
                continue
            # These private native writers' uncommitted temporary names are
            # never input. Ignore only an exact known shape AND absent node.
            if _absent_runtime_temporary(path,scope):continue
            at('unregistered-event',path)
            if library_delta is None and pso_delta is None:return False
            if len(unknown)>=2*MAX_LOCAL_ADDITIONS:
                at('delta-event-budget',path)
                return False
            unknown.append(path)
            continue
        s=path.lstat()
        if (recovery_work is None or row[0]!='file')and path!=path.resolve(strict=True):return False
        if row[0]=='directory':
            if row!=['directory',s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid]:return False
        elif row[0]=='file':
            at('file-identity-and-bytes',path)
            if not stat.S_ISREG(s.st_mode)or s.st_nlink!=1 or s.st_size!=row[2]or not _same_file_access(row[3:],s):return False
            if recovery_work is not None:
                recovery_work['history_recovery_file_hashes']+=1
                actual=file_sha(path,periodic_check)
            else:actual=file_sha(path)
            if list(actual)!=row[1:3]:return False
        elif row[0]=='preference':
            if not stat.S_ISREG(s.st_mode)or s.st_nlink!=1 or row[2:]!=[s.st_mode,s.st_uid,s.st_gid]:return False
            at('startup-preference',path)
            target=_startup_preference_target(path,scope,row[1])
            if target is None:return False
            remember_metadata(path,row)
            preference_targets.append(target)
        else:return False
    if diagnostic is not None and preference_targets:
        # An output's own event still reaches native recovery above. The
        # renderer revalidates the preferred receipt and actual archive bytes.
        diagnostic['startup_preference_events']=len(preference_targets)
        repair_paths={Path(name) for name in set(recoverable or ())|set(recovered_native_rows or ())}
        repair_branches={path.parent.parent for path in repair_paths if _native_output_role(path,scope)}
        if repair_branches:
            diagnostic['unrelated_startup_preference_events']=sum(
                target.parent.parent not in repair_branches for target in preference_targets)
    plan = pso_plan = None
    if unknown:
        captures=[path for path in unknown if pso_delta is not None and _pso_capture_path(path,scope)]
        if captures:
            pso_plan=_plan_pso_delta(scope,captures,previous,key_additions,diagnostic)
            if pso_plan is None:return False
        library_paths=set(unknown)-set(captures)
        if library_paths:
            if library_delta is None:return False
            plan=_plan_library_delta(library_delta['local'],library_paths,previous)
            if plan is None:
                if diagnostic is not None:diagnostic['library_delta_refusal']='unknown-or-incomplete-request-set'
                return False
    if recovery_work is not None:
        recovery_work['history_recovery_native_archives']=sum(receipt is not None for receipt in receipts.values())
    check();at('final-journal')
    if not unchanged(current,scope['roots']):
        if recovery_work is not None:recovery_work['history_recovery_fence']='products'
        return False
    if snapshot_proved and not unchanged(snapshot_history['journal'],snapshot_history['roots']):
        if recovery_work is not None:recovery_work['history_recovery_fence']='snapshot'
        return False
    if plan is not None:
        new_rows = len(plan['expected_files']) + len(plan['new_shards'])
        new_rows -= sum(row is not None for row in plan['prior_outputs'].values())
        if len(additions) + new_rows > MAX_LOCAL_ADDITIONS:
            return False
        library_delta['plan'] = plan
    if pso_plan is not None:
        pso_delta.update(pso_plan)
    if history_recovery is None and (plan is not None or pso_plan is not None):
        return True
    return accepted(current)

def publish_warm(*,anchor,context,gpu,local_environment,check=lambda:None,source_revalidate=None):
    """Persist completed scheduling, without granting artifact import rights."""
    from warm_product_inventory import InventoryLimit
    stage='source'
    def failed(reason,**detail):
        print('Metal warm schedule: '+json.dumps(dict(status='not-published',stage=stage,reason=reason,**detail)),flush=True)
        return False
    try:
        if anchor is None:return failed('no-anchor')
        bound=anchor['binding'];scope=source_scope(bound)
        from startup_change_journal import query,unchanged
        snapshot_history=None
        if scope!=anchor['scope']or not unchanged(anchor['journal'],scope['roots']):
            if source_revalidate is None:return failed('source-changed')
            recovery=source_revalidate(context)
            if recovery is None:return failed('source-revalidation')
            anchor=recovery['source'];snapshot_history=recovery['snapshot']
            if anchor['binding']!=bound or anchor['scope']!=scope or not _optional_current(scope)or not unchanged(anchor['journal'],scope['roots']):return failed('source-history')
            if snapshot_history is None or context['game_root']not in snapshot_history['roots']or not unchanged(snapshot_history['journal'],snapshot_history['roots']):return failed('snapshot-history')
        stage='context'
        static_inputs=_context(context,gpu,check)
        selected=local_selection(local_environment,gpu,bound['value']['cohort'])
        if selected is None:return failed('local-selection')
        stage='scope'
        products=_warm_products(gpu,bound,context,selected[0],local_environment);token=query(products['roots']);check()
        if token is None:return failed('product-journal')
        stage='inventory'
        files=_inventory(products,context,check)
        if not unchanged(token,products['roots']):return failed('products-changed')
        product_record=dict(scope=products,journal=token,files=files)
        if type(files)is _PublishedInventory and files.temporary_free:
            product_record['temporary_names']=_temporary_inventory_claim(files,products,context)
        payload=dict(schema=1,kind='unchanged-preparation-schedule',binding=bound,context=context,
            source=anchor,products=product_record,local=selected[0],artifact_authority=False)
        stage='receipt'
        payload_digest=digest(payload)
        document=dict(body=payload,sha256=payload_digest)
        size=len(json.dumps(document,sort_keys=True,separators=(',',':')).encode())+1
        if size>WARM_MAX_BYTES:raise InventoryLimit('warm receipt byte budget',size,WARM_MAX_BYTES)
        if source_scope(bound)!=scope or not unchanged(anchor['journal'],scope['roots']):return failed('source-fence')
        if snapshot_history is not None and not unchanged(snapshot_history['journal'],snapshot_history['roots']):return failed('snapshot-fence')
        if getattr(static_inputs,'_static_context_proof',None)is not None:_static_fence(static_inputs,context,gpu,check)
        stage='write'
        write_json(_warm_path(gpu,bound),document)
        remember_compatible(gpu,payload,payload_digest);return True
    except InventoryLimit as error:return failed(**error.detail)
    except(ValueError,OSError,KeyError,TypeError)as error:
        return failed(type(error).__name__,errno=getattr(error,'errno',None))

def prepared_warm(*,bound,environment,gpu,check=lambda:None,tool_check=registered_local,diagnostic=None,source_revalidate=None,source_prepare=None,prepare_library_delta=None,allow_pso_delta=False,recovery_seconds=None,recovery_local=None,foreground=False,publish_restart=None):
    """Cross-session scheduling reuse; never restore quickload, mode or tokens."""
    try:
        def at(stage):
            if diagnostic is not None:diagnostic['last_check']=stage
        at('current-binding')
        if environment.get('BB_QUICKLOAD_PENDING')=='1':return None
        stable=warm_binding(bound)
        if stable is None or stable['value']['gpu_root']!=str(directory(gpu)):return None
        at('receipt-file');candidate=stable;path=_warm_path(gpu,stable);compatible=None;index=None;key=None
        if not os.path.lexists(path):
            for predecessor in warm_predecessors(bound,stable):
                prior=_warm_path(gpu,predecessor)
                if os.path.lexists(prior):candidate=predecessor;path=prior;break
            else:path=None
        if path is None:
            if source_prepare is None:return None
            at('current-source-confirmation');compatible=source_prepare()
            if compatible is None or compatible['source']['binding']!=stable:return None
            if compatible['source']['scope']!=source_scope(stable):return None
            key=compatible_binding(stable,compatible['game_root'],compatible['snapshot_ready_sha256'])
            at('compatible-source-index');index=_private_hint(_compatible_path(gpu,key),16384)['body']
            if set(index)!={'schema','kind','binding','warm','warm_sha256'}or type(index['schema'])is not int or index['schema']!=1 or index['kind']!='verified-source-preparation-index'or index['binding']!=key:return None
            if not HEX64.fullmatch(index['warm'])or not HEX64.fullmatch(index['warm_sha256']):return None
            path=directory(Path(gpu)/'automatic-game-inputs')/('warm-prepared-'+index['warm']+'.json')
        at('receipt-structure');document=_private_hint(path,WARM_MAX_BYTES)
        saved={k:v for k,v in document['body'].items()if k not in WARM_INTERNAL}
        if compatible is not None:
            if document['sha256']!=index['warm_sha256']:return None
            candidate=saved['binding']
            if candidate['identity']!=index['warm']or digest(candidate['value'])!=candidate['identity']:return None
            if compatible_binding(candidate,saved['context']['game_root'],saved['context']['snapshot_ready_sha256'])!=key:return None
        if saved.get('schema')!=1 or saved.get('kind')!='unchanged-preparation-schedule'or saved.get('binding')!=candidate or saved.get('artifact_authority')is not False:return None
        _confirmed_products_from_hint(document,saved)
        saved['_warm_payload_digest']=document['sha256']
        _restore_product_history(gpu,saved,document['sha256'])
        if candidate!=stable:
            if saved['source']['binding']!=candidate:return None
            if compatible is None:
                saved.update(binding=stable,source={**saved['source'],'binding':stable},_warm_binding_migrated=True)
                if diagnostic is not None:diagnostic['scheduler_contract_adopted']=True
            else:
                saved.update(binding=stable,source=compatible['source'],_warm_binding_migrated=True,_warm_source_refreshed=True)
                if diagnostic is not None:diagnostic['compatible_selection_adopted']=True
        at('source-scope');scope=source_scope(stable);source=saved['source']
        if source['binding']!=stable:return None
        at('local-selection');selected=local_selection(saved['local'],gpu,stable['value']['cohort'])
        if selected is None or saved['local']!=selected[0]:return None
        at('product-scope');products=_warm_products(gpu,stable,saved['context'],selected[0],environment)
        if products!=saved['products']['scope']or not _optional_current(products):return None
        from startup_change_journal import query,unchanged
        at('source-history')
        snapshot_history=compatible['snapshot']if compatible is not None else None
        if compatible is not None and(snapshot_history is None or str(saved['context']['game_root'])not in snapshot_history['roots']or not unchanged(snapshot_history['journal'],snapshot_history['roots'])):return None
        product_diagnostic={}if diagnostic is None else diagnostic
        def recover_source():
            nonlocal snapshot_history,source
            # Recover only through the caller's ORIGINAL complete source-view
            # preparation. A fresh history token alone proves no source bytes.
            if source_revalidate is None:return False
            recovery=source_revalidate(saved['context'])
            if recovery is None:return False
            refreshed=recovery['source'];snapshot_history=recovery['snapshot']
            if refreshed['binding']!=stable or refreshed['scope']!=source_scope(stable)or not _optional_current(refreshed['scope']):return False
            if not unchanged(refreshed['journal'],refreshed['scope']['roots']):return False
            if snapshot_history is None or str(saved['context']['game_root'])not in snapshot_history['roots']or not unchanged(snapshot_history['journal'],snapshot_history['roots']):return False
            source=refreshed
            saved.update(source=refreshed,_warm_source_refreshed=True)
            if diagnostic is not None:diagnostic['source_revalidated']=True
            return True
        # A partial pass already has its own journal. Replaying the failed
        # interval again can time out or switch paths halfway through recovery.
        # Presence only requests full verification. prior_pages validates reuse.
        pending=source_revalidate is not None and os.path.lexists(
            _RecoveryPass(gpu,saved,document['sha256'],recovery_seconds).path)
        if pending or source['scope']!=scope or not _optional_current(scope)or not unchanged(source['journal'],scope['roots']):
            if not recover_source():return None
        # A managed Play may leave inventory work to the idle owner. Never
        # synthesize a success receipt, publish F3, or advance the cursor here.
        managed = foreground and candidate==stable and recovery_local is not None
        def handoff_local():
            if not managed:return False
            if not tool_check(selected[0],check) or not unchanged(source['journal'],scope['roots']):return False
            check()
            recovery_local.update(selected[0])
            return True
        def handoff_history():
            if not handoff_local():return False
            if diagnostic is not None:
                diagnostic.update(history_recovery_pending=True,history_recovery_handoff=True,
                                  history_recovery_scan_paths=0,history_recovery_pages_checked=0)
            at('recovery-deferred')
            return True
        if pending and handoff_history():return None
        at('product-history-and-bytes')
        product_checkpoint={};recoverable=set()if isinstance(saved['context'].get('required_manifest'),dict)else None
        delta = {'local': selected[0]} if prepare_library_delta is not None else None
        pso = {} if allow_pso_delta and candidate==stable and recoverable is not None else None
        recovered_history=False
        from warm_product_inventory import rows
        # Keep the checked base reader for this launch only. Both passes
        # still replay product history and revalidate the affected files.
        with rows(saved['products']['files'],saved['context'],check,lazy=True)as inventory:
            def current(history_recovery=None,recovery_pass=None):
                return _products_current(saved['products'],saved['context'],check,product_diagnostic,snapshot_history,
                    product_checkpoint,recoverable,library_delta=delta,pso_delta=pso,shared_inventory=inventory,
                    history_recovery=history_recovery,recovery_pass=recovery_pass)
            accepted=not pending and current()
            if not accepted and product_diagnostic.get('product_check')=='snapshot-history' and snapshot_history is None:
                if not recover_source():return None
                accepted=current()
            if pending or (not accepted and product_diagnostic.get('product_check')=='journal-query'):
                # Keep the failed stage even when a subsequent query has
                # changed product_check. Never log paths, tokens or exception text.
                def recovery_miss(reason):
                    product_diagnostic['recovery_reason']=reason
                    return None
                if snapshot_history is None and not recover_source():return recovery_miss('source-unconfirmed')
                if handoff_history():return None
                at('recover-product-history')
                # Start a new interval before checking any product bytes.
                # Recovery proves the prior inventory plus exact new inputs;
                # only completed incremental preparation may publish additions.
                fresh=query(products['roots'])
                if fresh is None:return recovery_miss('fresh-journal-unavailable')
                if not _same_recovery_roots(saved['products']['journal'].get('pins'),fresh.get('pins',{})):
                    return recovery_miss('product-roots-changed')
                if not _verified_generation(saved['context'],check):
                    return recovery_miss('static-generation-changed')
                pages=_RecoveryPass(gpu,saved,document['sha256'],recovery_seconds)
                if not current(fresh,pages):
                    return recovery_miss(product_diagnostic.get('pso_delta_refusal') or
                        product_diagnostic.get('library_delta_refusal') or product_diagnostic.get('product_check','inventory'))
                at('recovery-source-fence')
                if not unchanged(source['journal'],scope['roots']):return recovery_miss('source-changed')
                if pages.pending:
                    # Never publish failed native keys as verified progress.
                    # If durable progress is unavailable the normal repair path wins.
                    if recoverable:return recovery_miss('native-repair-pending')
                    if not pages.save(fresh):return recovery_miss('checkpoint-unavailable')
                    # Only the renderer's per-key, receipt-checked library
                    # loader can run. Never publish a schedule or capture roots.
                    if recovery_local is not None and candidate==stable and tool_check(selected[0],check):
                        recovery_local.update(selected[0])
                    at('recovery-deferred')
                    return None
                at('recovery-checkpoint')
                from startup_change_journal import checkpoint as compact_history
                compact=compact_history(product_checkpoint['journal'])
                if compact is None:return recovery_miss('final-checkpoint-unavailable')
                saved['products']=_product_journal(saved['products'],compact,runtime_metadata=product_checkpoint.get('runtime_metadata'))
                # This token is consumed. Only a later library postcheck may
                # supply another product checkpoint for this launch.
                product_checkpoint.clear()
                saved['_warm_product_history_recovered']=True
                recovered_history=True;accepted=True
                if diagnostic is not None:diagnostic['product_history_recovered']=True
            if not accepted:return None
            keys = pso.get('keys') if pso else None
            # On managed Play, build only the captured libraries for a small
            # batch. Leave PSO discovery and publication to the idle owner.
            # A pending launch imports by key and never advances the journal.
            can_defer = managed and not recoverable and not recovered_history and not saved.get('_warm_source_refreshed')
            plan = delta.get('plan') if delta is not None else None
            defer_pso = bool(keys) and can_defer
            library_only = plan is not None and (recovered_history or not keys)
            if library_only or (defer_pso and plan is not None and len(keys)<=PSO_NATIVE_PAGE_SIZE):
                if recoverable:
                    return None
                at('new-local-library-requests')
                result = _build_library_pages(prepare_library_delta,selected[0],plan['keys'],check)
                if result.get('status') != 'passed':
                    if diagnostic is not None:diagnostic['local_library_delta_status'] = result.get('status')
                    if result.get('status')=='stopped' and result.get('stop_kind')=='time-budget':
                        if can_defer:handoff_local()
                        at('local-library-delta-pending')
                    return None
                at('local-library-delta-register')
                updated = _register_library_delta(saved['products'], plan, result.get('added_rows'))
                if diagnostic is not None:diagnostic['local_library_delta_requests'] = len(plan['keys'])
            if defer_pso:
                at('pso-delta-handoff-check')
                if not handoff_local():return None
                if diagnostic is not None:diagnostic.update(pso_delta_keys=len(keys),pso_delta_handoff=True)
                # F3 needs only the independently checked static context and
                # immutable library roots. Never publish the pending warm plan.
                if publish_restart is not None and len(keys)<=PSO_NATIVE_PAGE_SIZE:
                    published=publish_restart(saved['context'],selected[0])
                    if diagnostic is not None:diagnostic['restart_schedule_published']=published
                at('pso-delta-deferred')
                return None
            if library_only:
                # Replay from the original cursor with exactly the verified new
                # rows. This also sees concurrent writes and the builder's own
                # output events. Never accept a new cursor over an unknown event.
                at('local-library-delta-postcheck')
                post = {}
                if (not unchanged(source['journal'],scope['roots'])
                        or not _products_current(updated,saved['context'],check,post,snapshot_history,product_checkpoint,shared_inventory=inventory)
                        or not product_checkpoint):
                    if diagnostic is not None:diagnostic['local_library_delta_postcheck'] = post
                    return None
                saved['products'] = updated
                saved['_warm_library_delta'] = {k:result[k] for k in
                    ('requests','request_tree_scans','built','skipped','reused_products','library_containers','toolchain_registration') if k in result}
                if diagnostic is not None:
                    diagnostic['local_library_delta_postcheck'] = post
        if plan is None or keys:
            at('registered-tool-environment')
            if not tool_check(selected[0],check):return None
        if keys:
            if recoverable:return None
            saved['_warm_pso_delta']=keys
            saved['_warm_pso_captures']=pso['captures']
            if prepare_library_delta is not None:saved['_warm_pso_library_builder']=prepare_library_delta
            if plan is not None and not recovered_history:saved['_warm_pso_library_pending']=True
            at('new-pso-keys-pending')
            if diagnostic is not None:diagnostic['pso_delta_keys']=len(keys)
            return _WarmSchedule(saved,None)
        if product_checkpoint:
            from startup_change_journal import checkpoint as compact_history
            compact=compact_history(product_checkpoint['journal'])
            if compact is not None:
                saved['products']=_product_journal(saved['products'],compact,runtime_metadata=product_checkpoint.get('runtime_metadata'))
            elif plan is not None:
                at('local-library-delta-checkpoint')
                return None
        if recoverable:
            saved['_warm_native_recovery']=sorted(recoverable)
            if diagnostic is not None:diagnostic['native_outputs_need_repair']=len(recoverable)
        proof=_confirmed_static_context(saved['context'],gpu,saved['products'])
        check();at('accepted');return _WarmSchedule(saved,proof)
    except(ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as error:
        if diagnostic is not None:
            diagnostic['failure_type']=type(error).__name__
            if isinstance(error,OSError):diagnostic['failure_errno']=error.errno
        return None

def _configure_capture(gpu,cohort,context,component,backend,configure_capture,runtime_profile):
    root=directory(Path(gpu)/'automatic-game-inputs'/('runtime-'+cohort))
    report=configure_capture(root=root,**context,backend=Path(backend),runtime_source_root=component['source_root'],**({'code_owners':(0,os.getuid())}if runtime_profile is not None else{}))
    capture=report['capture_environment']
    if capture!={'BB_FETCH_CAPTURE_ROOT':str(root),'BB_FETCH_CAPTURE_GAME_ROOT':str(context['game_root'])}:return None
    return capture

def _reuse_report(status,capture,**fields):
    return dict(status=status,capture_environment=capture,
        anticipatory_scan_and_warmup_skipped=True,artifact_authority=False,runtime_full_key_checks_retained=True,
        runtime_cache_import_allowed=False,actual_final_read_admission=False,full_final_pso_ready=False,
        static_registry_rescanned=False,original_arguments_preserved=True,**fields)

def resume_warm(*,schedule,gpu,component,backend,cohort,check,configure_capture,runtime_profile=None,recovered_native_rows=None):
    try:
        if schedule is not None and (schedule.get('_warm_native_recovery') or schedule.get('_warm_pso_delta')):return None
        if schedule is None or component.get('automatic_capture_schema')!=1 or schedule['binding']['value']['cohort']!=cohort:return None
        if 'source_kind' in schedule['context'] and component.get('catalogue_scoped_source_schema')!=1:return None
        proof=getattr(schedule,'_static_context_proof',None)
        if proof is None and recovered_native_rows is not None:
            # Local repair changed registered OUTPUTS since the accepted warm
            # schedule. Confirm those events with the original recovery checks
            # before issuing a new static handoff; old output history cannot
            # silently authenticate the repaired generation.
            products=schedule['products'];checkpoint={}
            if not _products_current(products,schedule['context'],check,checkpointed=checkpoint,recovered_native_rows=recovered_native_rows):return None
            if checkpoint:
                schedule['products']=_product_journal(products,checkpoint['journal'],runtime_metadata=checkpoint.get('runtime_metadata'))
            proof=_confirmed_static_context(schedule['context'],gpu,schedule['products'])
        context=_context(schedule['context'],gpu,check,static_proof=proof)
        runtime_records_report=None
        if component.get('native_compilation_domains')is not None:
            # Ordinary bindings may share a compile-compatible signature. The
            # native runtime still requires CURRENT actual-library wire headers.
            # Old hints without a source-record declaration take one normal
            # preparation, never a silent loss of static precompiled coverage.
            from launcher_static_variants import resume_runtime_records
            previous=schedule['context'].get('static_runtime_records')
            current,runtime_records_report=resume_runtime_records(previous,gpu=gpu,component=component,cohort=cohort,check=check)
            if current!=previous:
                schedule['context']['static_runtime_records']=current
                schedule['_warm_runtime_records_refreshed']=True
        capture=_configure_capture(gpu,cohort,context,component,backend,configure_capture,runtime_profile)
        if capture is None:return None
        from startup_change_journal import query,unchanged,checkpoint as compact_source
        source=schedule['source'];products=schedule['products']
        if source_scope(schedule['binding'])!=source['scope']or not _optional_current(products['scope']):return None
        product_checkpoint={};inventory_work={}
        # Preserve the final source check after capture setup. Only its own
        # pre-stream watermark can shorten replay on a later ordinary launch.
        if not isinstance(source['journal'],dict):return None
        observed=None
        if recovered_native_rows is not None or not schedule.get('_warm_payload_digest'):
            # Repair and fresh queues retain the original source fence. Only
            # a loaded, checksummed warm receipt needs cursor maintenance.
            if not unchanged(source['journal'],source['scope']['roots']):return None
        else:
            observed=query(source['scope']['roots'],source['journal'])
            if observed is None or observed.get('unchanged')is not True:return None
        if not _products_current(products,schedule['context'],check,diagnostic=inventory_work,checkpointed=product_checkpoint,recovered_native_rows=recovered_native_rows):return None
        if product_checkpoint:
            schedule['products']=_product_journal(products,product_checkpoint['journal'],runtime_metadata=product_checkpoint.get('runtime_metadata'))
        checkpointed=False
        payload_digest=schedule.get('_warm_payload_digest')
        refreshed_runtime=schedule.get('_warm_runtime_records_refreshed')is True
        extended=schedule.get('_warm_pso_extended') is True
        repaired=schedule.get('_warm_pso_repaired') is True
        if extended or repaired:
            from game_pso_queue import fingerprint
            manifest=schedule['context']['required_manifest']
            if fingerprint(Path(manifest['path']),check)!=manifest['sha256']:return None
        refresh=(schedule.get('_warm_source_refreshed')is True or schedule.get('_warm_product_history_recovered')is True or schedule.get('_warm_binding_migrated')is True
                 or refreshed_runtime or '_warm_library_delta' in schedule or extended or repaired)
        # Amortize metadata writes. Never replace another launch's newer
        # selection for optional cursor maintenance. The full stored record
        # remains readable by older launchers, including exact overlap rows.
        token=compact_source(observed)if observed is not None else None
        previous=source['journal']
        advance=bool(token and not token['code_roots'] and token['pins']==previous.get('pins')
                     and type(previous.get('cursor'))is int and observed.get('cursor')==previous['cursor']
                     and token['cursor']-previous['cursor']>=4096)
        if refresh or advance:
            # Optional hint maintenance AFTER original capture/context and
            # product checks. It cannot turn a failed recovery into admission.
            from incremental_file_hashes import replaceable
            refreshed={k:v for k,v in schedule.items()if k not in WARM_INTERNAL}
            try:
                path=_warm_path(gpu,schedule['binding'])
                if advance:
                    refreshed['source']=dict(source,journal=token)
                if extended and payload_digest:
                    if schedule.get('_warm_binding_migrated'):
                        if os.path.lexists(path):raise ValueError('newer selection already published')
                    elif _private_hint(path,WARM_MAX_BYTES)['sha256']!=payload_digest:
                        raise ValueError('selected input schedule superseded')
                if not refresh and _private_hint(path,WARM_MAX_BYTES)['sha256']!=payload_digest:
                    raise ValueError('source checkpoint superseded')
                if replaceable(path)and len(json.dumps(refreshed,sort_keys=True,separators=(',',':')).encode())+128<=WARM_MAX_BYTES:
                    payload_digest=digest(refreshed)
                    write_json(path,dict(body=refreshed,sha256=payload_digest));checkpointed=True
            except(OSError,ValueError,TypeError):pass
        if extended and not checkpointed:return None
        if checkpointed or not refresh:
            remember_compatible(gpu,schedule,payload_digest)
            _remember_product_history(gpu,schedule,payload_digest)
        inventory_work={k:v for k,v in inventory_work.items()if k.startswith('inventory_')}
        if inventory_work:print('Metal preparation inventory: '+json.dumps(inventory_work,sort_keys=True),flush=True)
        refreshed_proof=_confirmed_static_context(schedule['context'],gpu,schedule['products'])
        if type(schedule['context'])is _Context:schedule['context']._static_context_proof=refreshed_proof
        else:schedule['context']=_Context(schedule['context'],refreshed_proof)
        return _reuse_report('unchanged-preparation-schedule-reused',capture,
            static_runtime_records=runtime_records_report,
            source_revalidated=schedule.get('_warm_source_refreshed')is True,source_history_checkpointed=checkpointed)
    except(ValueError,OSError,KeyError,TypeError):return None

def _same_supervisor(bound,probe,cwd_probe,runtime_profile):
    value=bound['value']
    return supervisor(value['stage'],probe,cwd_probe,expected_parity_sha=value['component_files']['SOURCE-PARITY.json'],
                      runtime_profile=runtime_profile)==value['supervisor']

def _f3_receipt(bound,environment,gpu,probe,cwd_probe,runtime_profile):
    if environment.get('BB_ONLINE')!='0' or environment.get('BB_RESTART_SUPERVISED')!='1' or environment.get('BB_ARM_LAUNCHER_COMPAT')!='1':return None
    nonces=[environment.get(k,'')for k in('BB_ARM_SESSION_NONCE','BB_ARM_RESTART_NONCE')]
    if not all(HEX32.fullmatch(n)for n in nonces)or digest(nonces)!=bound['value']['nonce_identity']:return None
    if bound['value']['gpu_root']!=str(directory(gpu)):return None
    if not _same_supervisor(bound,probe,cwd_probe,runtime_profile):return None
    path=_path(gpu,bound);info=path.lstat()
    if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:return None
    saved=json.loads(checked_bytes(path,limit=16384)[0])
    if not isinstance(saved,dict) or saved.get('schema')!=1 or saved.get('kind')!='same-supervisor-f3-preparation-schedule' or saved.get('binding')!=bound or saved.get('artifact_authority')is not False or saved.get('source_contents_revalidated')is not False:return None
    return saved

def prepared_local(*,bound,environment,gpu,probe=process,cwd_probe=process_cwd,runtime_profile=None):
    """Front-loaded F3 hint; changed/unobservable products use normal policy.

    The original completed builder publishes this, not a child-supplied env.
    Runtime still admits actual libraries/PSOs by their full native keys.
    """
    if bound is None or environment.get('BB_QUICKLOAD_PENDING')!='1':return None
    try:
        saved=_f3_receipt(bound,environment,gpu,probe,cwd_probe,runtime_profile)
        if saved is None:return None
        local=saved.get('local_preparation')
        if not isinstance(local,dict):return None
        legacy=set(local)=={'environment','journal'}
        if not legacy and(set(local)!={'schema','environment','journal','prepared_roots'}or type(local['schema'])is not int or local['schema']!=2):return None
        if not isinstance(local['environment'],dict)or set(local['environment'])!=LOCAL_ENV:return None
        current=local_selection(local['environment'],gpu,bound['value']['cohort'])
        if current is None:return None
        from startup_change_journal import unchanged
        roots=current[1]if legacy else current[1][1:]
        if not legacy and local['prepared_roots']!=list(map(str,roots)):return None
        # Runtime captures append future compilation requests while the game
        # runs. They do not change the already-prepared immutable libraries.
        # F3 reuses those libraries; ordinary Play still audits both request
        # and artifact roots and prepares newly captured work. This hint never
        # replaces the runtime's actual source/key/library admission.
        if not unchanged(local['journal'],roots):return None
        return dict(current[0])
    except(ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):return None

def publish(*,bound,context,gpu,check=lambda:None,probe=process,cwd_probe=process_cwd,runtime_profile=None,local_environment=None,pso_pending=False):
    try:
        if bound is None or not _same_supervisor(bound,probe,cwd_probe,runtime_profile):return False
        static_inputs=_context(context,gpu,check)
        path=_path(gpu,bound)
        # F3 consumes only the original static context. Ordinary warm's full
        # static-runtime publication records are not F3 inputs and can exceed
        # this hint's existing 16 KiB reader/writer budget. Preserve those in
        # the warm schedule; never silently disable F3 by copying them here.
        static_context=_static_context_binding(context)
        payload=dict(schema=1,kind='same-supervisor-f3-preparation-schedule',binding=bound,context=static_context,
            artifact_authority=False,source_contents_revalidated=False)
        if pso_pending:payload['pso_pending']=True
        if local_environment is not None:
            current=local_selection(local_environment,gpu,bound['value']['cohort'])
            if current is not None:
                from startup_change_journal import query
                roots=current[1][1:]
                journal=query(roots);check()
                if journal is not None:payload['local_preparation']=dict(schema=2,environment=current[0],journal=journal,prepared_roots=list(map(str,roots)))
        reference=_static_history_reference(bound,context,gpu,static_inputs,check)
        if reference is not None:payload['static_history']=reference
        if len(json.dumps(payload,sort_keys=True,separators=(',',':')).encode())>16384:return False
        if getattr(static_inputs,'_static_context_proof',None)is not None:_static_fence(static_inputs,context,gpu,check)
        if not _same_supervisor(bound,probe,cwd_probe,runtime_profile):return False
        write_json(path,payload)
        return True
    except(ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):return False

def resume(*,bound,environment,gpu,component,backend,cohort,check,configure_capture,probe=process,cwd_probe=process_cwd,runtime_profile=None):
    if bound is None or environment.get('BB_QUICKLOAD_PENDING')!='1' or component.get('automatic_capture_schema')!=1:return None
    try:
        if bound['value']['cohort']!=cohort:return None
        saved=_f3_receipt(bound,environment,gpu,probe,cwd_probe,runtime_profile)
        if saved is None:return None
        if 'source_kind' in saved['context'] and component.get('catalogue_scoped_source_schema')!=1:return None
        handoff=_static_history(saved,bound,gpu,check)
        proof=handoff._proof if handoff is not None else None
        context=_context(saved['context'],gpu,check,static_proof=proof,history_handoff=handoff)
        capture=_configure_capture(gpu,cohort,context,component,backend,configure_capture,runtime_profile)
        if capture is None:return None
        if not _same_supervisor(bound,probe,cwd_probe,runtime_profile):return None
        if proof is None:
            reference=_static_history_reference(bound,saved['context'],gpu,context,check)
            if reference is not None:
                refreshed={**saved,'static_history':reference}
                if len(json.dumps(refreshed,sort_keys=True,separators=(',',':')).encode())<=16384:write_json(_path(gpu,bound),refreshed)
        if getattr(context,'_static_context_proof',None)is not None:_static_fence(context,saved['context'],gpu,check)
        return _reuse_report('same-supervisor-f3-schedule-reused',capture,pso_pending=saved.get('pso_pending') is True,
            dynamic_capture_gap='changed-or-new-code-outside-verified-static-registry-is-not-captured')
    except(ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):return None
