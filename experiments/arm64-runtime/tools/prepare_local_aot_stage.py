#!/usr/bin/env python3
"""New host-local component stage; preserve the previous stage byte-for-byte."""
from pathlib import Path
import argparse,ast,hashlib,json,os,shutil,stat,time

PRIVATE_PROJECT=Path('/Users/Shared/BloodEchoesDevelopment/arm64-runtime-prototype')
TOOLS=('fex_component.py','fex_launch.py','fex_container.py','cpu_code_map.py','bbcpu_resume_catalog.py','bbcpu_launch.py','bbcpu_compile_schedule.py','image_preparation_products.py','code_registration.py','tool_environment_registration.py','recipe_preparation_schedule.py','recipe_proof_store.py','resource_parse_products.py','compilation_domains.py','module_product_schedule.py','module_source_products.py','texture_binding_request.py','pso_startup_schedule.py','pso_selected_schedule.py','startup_change_journal.py','incremental_file_hashes.py','launcher_fixed_helpers.py','launcher_local_aot.py','local_aot_policy.py','local_metal_builder.py','metal_library_protocol.py','metal_library_container.py',
       'warm_archive_manifest.py','warm_product_inventory.py','gpu_candidate_identity.py','native_observer.py','native_vm_observer.py',
       'qa_memory_policy.py','qa_build_guard.py','paged_metal_requests.py',
       'launcher_game_pso.py','game_pso_component.py','game_pso_candidates.py',
       'prepare_game_psos.py','game_pso_batch.py','game_pso_queue.py','game_pso_admission.py','game_pso_progress_identity.py','game_pso_owned_audit.py',
       'inventory_shader_cache.py','decode_shader_cache.py','game_shader_catalog.py',
       'launcher_game_catalog.py','launcher_game_modules.py','full_game_catalog.py',
       'gnm_shader_metadata.py','static_program_links.py','complete_pipeline_inputs.py',
       'game_module_inputs.py','static_variant_inputs.py','launcher_static_variants.py','static_variant_store.py','fetch_projection_inputs.py','owned_geometry_inputs.py',
       'game_pso_geometry_adapter.py','geometry_packet_admission.py','complete_geometry_psos.py','run_game_module_contracts.py','game_module_admission.py',
       'prepare_fetch_capture_receipt.py','run_owned_geometry_contracts.py','launcher_source_view.py',
       'cache_retention.py','game_companion_modules.py','prepare_module_metadata.py','quick_restart_preparation.py','launcher_runtime_profile.py')
SUPPORT={'vendor/blood_echoes/loader/prepare.py':'scripts/prepare.py',
         'vendor/blood_echoes/loader/game_check.py':'scripts/game_check.py'}
LEGACY_RENDER_LOG='        echo "Metal: direct Metal API, ARM64 host, Rosetta game, shared no-copy buffers"\n'
FEX_RENDER_LOG='''        if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 ]]; then
            echo "Metal: direct Metal API, ARM64 host, FEX game runtime, shared no-copy buffers"
        else
            echo "Metal: direct Metal API, ARM64 host, Rosetta game, shared no-copy buffers"
        fi
'''
def runtime_log_revision(text):
    if text.count(LEGACY_RENDER_LOG)>1:raise ValueError('ambiguous runtime log revision')
    return text.replace(LEGACY_RENDER_LOG,FEX_RENDER_LOG,1)
HOOK='''# Native-runtime component preparation happens after the original patch/mod
# pipeline, before either game process exists. The wrapper execs this same probe.
if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 && ${BB_RENDERER:-} == metal ]]; then
    local_metal_startup=$PWD/tools/macos/local_metal_startup.py
    [[ -f $local_metal_startup ]] || { echo "STOP: native Metal preparation component is missing" >&2; exit 1; }
    probe_args=("$local_metal_startup" "$probe" "${probe_args[@]}")
    probe=$PYTHON
fi
'''
ORIGINAL_IMAGES='''"$PYTHON" scripts/prepare.py "$game" --out "$out"
"$PYTHON" scripts/link_libc.py "$game" --out "$out"
"$PYTHON" scripts/link_modules.py "$game" --out "$out"
'''
IMAGE_HOOK='''# Reuse original image/link products before ordinary or F3 preparation.
if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 && ${BB_RENDERER:-} == metal ]]; then
    "$PYTHON" tools/macos/local_metal_startup.py --prepare-images "$game" --out "$out"
else
'''+ORIGINAL_IMAGES+'''fi
'''
ORIGINAL_TRANSLATION='''        "$PYTHON" scripts/chinese_translation.py inspect --language "$BB_CHINESE_LANGUAGE" \\
            --folder "$BB_CHINESE_TRANSLATION_DIR" >"$out/chinese-translation-check.json" || {
            cat "$out/chinese-translation-check.json" >&2; exit 1;
        }
'''
LEGACY_TRANSLATION_HOOK='''        # Share the launcher's managed-asset confirmation across Play and F3.
        if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 && ${BB_RENDERER:-} == metal ]]; then
            "$PYTHON" native-runtime-tools/image_preparation_products.py --prepare-translation \\
                --language "$BB_CHINESE_LANGUAGE" --folder "$BB_CHINESE_TRANSLATION_DIR" >"$out/chinese-translation-check.json"
        else
'''+ORIGINAL_TRANSLATION.split(' || {\n',1)[0]+'''
        fi || {
            cat "$out/chinese-translation-check.json" >&2; exit 1;
        }
'''
TRANSLATION_HOOK='''        # The combined Mod entry below confirms assets before original merging.
        if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 && ${BB_RENDERER:-} == metal ]]; then
            :
        else
'''+ORIGINAL_TRANSLATION.split(' || {\n',1)[0]+'''
        fi || {
            cat "$out/chinese-translation-check.json" >&2; exit 1;
        }
'''
ORIGINAL_MODS=r'''game=$("$PYTHON" scripts/mods.py "$game" --out "$out" \
    --mods-dir "${BB_MODS_DIR:-$data/mods}" --config "${BB_MODS_CONFIG:-$data/mods.json}" \
    "${translation_args[@]}")
# A private merged view lasts for this launch, including restarts. Cleanup only our own view.
if [[ $game != "$(realpath "$original_game")" ]]; then
    mod_game=$game
    trap '"$PYTHON" -c '\''import shutil,sys; shutil.rmtree(sys.argv[1])'\'' "$mod_game"' EXIT
fi
'''
MODS_HOOK=r'''# An unchanged confirmed Mod view is shared across Play and F3.
if [[ ${BB_ARM_LAUNCHER_COMPAT:-0} == 1 && ${BB_RENDERER:-} == metal ]]; then
    game=$("$PYTHON" native-runtime-tools/image_preparation_products.py --prepare-mods "$game" --out "$out" \
        --mods-dir "${BB_MODS_DIR:-$data/mods}" --config "${BB_MODS_CONFIG:-$data/mods.json}" \
        "${translation_args[@]}")
else
'''+ORIGINAL_MODS.split('# A private merged view',1)[0]+r'''fi
# Only the original per-launch temporary fallback belongs to this EXIT trap.
if [[ $game != "$(realpath "$original_game")" && $game == "$out"/mod-game-* ]]; then
    mod_game=$game
    trap '"$PYTHON" -c '\''import shutil,sys; shutil.rmtree(sys.argv[1])'\'' "$mod_game"' EXIT
fi
'''
ORIGINAL_TRANSLATION_LOG='Chinese Retranslation: verified GOTY assets; Chinese '
SELECTED_TRANSLATION_LOG='Chinese Retranslation: selected GOTY assets; Chinese '

def image_preparation_revision(text):
    if text.count(LEGACY_TRANSLATION_HOOK)>1:raise ValueError('duplicate legacy translation hook')
    text=text.replace(LEGACY_TRANSLATION_HOOK,ORIGINAL_TRANSLATION,1)
    if ORIGINAL_TRANSLATION in text or TRANSLATION_HOOK in text:
        if ORIGINAL_MODS not in text and MODS_HOOK not in text:
            raise ValueError('combined managed entry requires the exact original Mod anchor')
    if text.count(IMAGE_HOOK)>1:raise ValueError('duplicate image preparation hook')
    if IMAGE_HOOK not in text:
        if text.count(ORIGINAL_IMAGES)>1:raise ValueError('ambiguous original image preparation')
        text=text.replace(ORIGINAL_IMAGES,IMAGE_HOOK,1)
    if text.count(TRANSLATION_HOOK)>1:raise ValueError('duplicate managed translation hook')
    if TRANSLATION_HOOK not in text:
        if text.count(ORIGINAL_TRANSLATION)>1:raise ValueError('ambiguous original translation inspection')
        text=text.replace(ORIGINAL_TRANSLATION,TRANSLATION_HOOK,1)
    if text.count(MODS_HOOK)>1:raise ValueError('duplicate Mod reuse hook')
    if MODS_HOOK not in text:
        if text.count(ORIGINAL_MODS)>1:raise ValueError('ambiguous original Mod entry')
        text=text.replace(ORIGINAL_MODS,MODS_HOOK,1)
    return text.replace(ORIGINAL_TRANSLATION_LOG,SELECTED_TRANSLATION_LOG,1)

def original_image_preparation(text):
    if text.count(IMAGE_HOOK)>1:raise ValueError('duplicate image preparation hook')
    if text.count(TRANSLATION_HOOK)>1:raise ValueError('duplicate managed translation hook')
    if text.count(LEGACY_TRANSLATION_HOOK)>1:raise ValueError('duplicate legacy translation hook')
    if text.count(MODS_HOOK)>1:raise ValueError('duplicate Mod reuse hook')
    return text.replace(IMAGE_HOOK,ORIGINAL_IMAGES,1).replace(TRANSLATION_HOOK,ORIGINAL_TRANSLATION,1).replace(LEGACY_TRANSLATION_HOOK,ORIGINAL_TRANSLATION,1).replace(MODS_HOOK,ORIGINAL_MODS,1).replace(SELECTED_TRANSLATION_LOG,ORIGINAL_TRANSLATION_LOG,1)
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def owned_dir(path):
    path=Path(path).absolute()
    if path!=path.resolve(strict=True)or not path.is_dir()or path.stat().st_uid!=os.getuid():
        raise ValueError('owned canonical directory required')
    return path
def tool_api(path, function, names):
    tree=ast.parse(path.read_text());node=next((n for n in tree.body if isinstance(n,ast.FunctionDef)and n.name==function),None)
    if node is None or not set(names)<={n.arg for n in node.args.kwonlyargs}:
        raise ValueError('packaged preparation API not ready: '+function)
def validate_import_closure(tools):
    """Refuse a newly added local dependency before creating a partial stage."""
    expected=set(TOOLS)
    for name in TOOLS:
        tree=ast.parse((tools/name).read_text());imports=[]
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):imports.extend(alias.name.split('.')[0]for alias in node.names)
            elif isinstance(node,ast.ImportFrom)and node.module:imports.append(node.module.split('.')[0])
        for module in imports:
            dependency=module+'.py'
            if(tools/dependency).is_file()and dependency not in expected:
                raise ValueError('runtime preparation local dependency is not frozen: '+name+' -> '+dependency)
BOOTSTRAP_TOOLS=('launcher_runtime_profile.py','code_registration.py','incremental_file_hashes.py','startup_change_journal.py')


def bootstrap(project):
    return '''#!/usr/bin/env python3
import sys
sys.dont_write_bytecode=True
from pathlib import Path
import hashlib,json,os,stat,plistlib
def main():
    stage=Path(__file__).resolve(strict=True).parents[2]
    project=Path('''+repr(str(project))+''')
    manifest=json.loads((stage/'ARM64-LOCAL-PREPARATION.json').read_text())
    app=stage.parent.parent.parent
    formal=False
    if app.suffix=='.app'and (app/'Contents/Info.plist').is_file():
        formal=plistlib.loads((app/'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier')=='io.github.bbport.optimized'
    if not formal:
        if project!=project.resolve(strict=True)or not (project/'state').is_dir():
            raise ValueError('prepared Shared runtime/data root is unavailable')
        if manifest['runtime_project']!=str(project)or not manifest['host_local_only']:
            raise ValueError('wrong prepared runtime root')
    tools=stage/'native-runtime-tools'
    if tools!=tools.resolve(strict=True):raise ValueError('linked runtime tools')
    expected={'''+','.join(repr(name) for name in TOOLS)+'''}
    if set(manifest['runtime_tools'])!=expected:raise ValueError('incomplete runtime tool closure')
    # Only these four standard-library-only roots execute before the existing
    # complete code admission. No second package receipt or bootstrap cache.
    minimum='''+repr(BOOTSTRAP_TOOLS)+'''
    digest_files=0;digest_bytes=0
    def verified(path,digest,kind):
        if path!=path.resolve(strict=True):raise ValueError('linked bootstrap code')
        def stamp(s):return(s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
        observed=path.lstat()
        if not stat.S_ISREG(observed.st_mode)or observed.st_uid not in ((0,os.getuid())if formal else(os.getuid(),))or observed.st_nlink!=1 or observed.st_mode&0o022:
            raise ValueError(kind+' is not an owned regular file')
        with path.open('rb')as stream:
            before=os.fstat(stream.fileno());actual=hashlib.file_digest(stream,'sha256').hexdigest();after=os.fstat(stream.fileno())
        if stamp(observed)!=stamp(before)or stamp(before)!=stamp(after)or stamp(after)!=stamp(path.lstat()):
            raise ValueError(kind+' changed during bootstrap')
        if actual!=digest:raise ValueError(kind+' identity changed: '+path.name)
        return observed.st_size
    for name in (minimum if formal else manifest['runtime_tools']):
        digest_bytes+=verified(tools/name,manifest['runtime_tools'][name],'runtime tool');digest_files+=1
    support=manifest['runtime_support']
    if set(support)!={'''+','.join(repr(name)for name in SUPPORT)+'''}:
        raise ValueError('incomplete original parser closure')
    for name,digest in ({} if formal else support).items():
        digest_bytes+=verified(stage/name,digest,'original parser');digest_files+=1
    sys.path.insert(0,str(tools))
    admitted=None;launcher_runtime_profile=None
    if formal:
        trusted=[]
        for name in minimum:
            module=__import__(name[:-3])
            if Path(module.__file__).resolve().parent!=tools:
                raise ValueError('bootstrap code imported outside frozen tool closure')
            trusted.append(module)
        launcher_runtime_profile=trusted[0]
        admitted=launcher_runtime_profile.code_bundle(stage,os.environ)
        if admitted is None:raise ValueError('formal outer bundle admission unavailable')
    print('Package bootstrap verification: '+json.dumps(dict(hash_files=digest_files,hash_bytes=digest_bytes,
        complete_closure=admitted.validation_work if admitted is not None else None)),flush=True)
    if len(sys.argv)>1 and sys.argv[1]=='--prepare-images':
        import image_preparation_products
        if Path(image_preparation_products.__file__).resolve().parent!=tools:
            raise ValueError('image preparation imported outside frozen closure')
        sys.argv.pop(1)
        image_preparation_products.main(**({'admitted':admitted}if admitted is not None else{}))
        return
    import local_metal_builder,local_aot_policy,launcher_local_aot
    for module in (local_metal_builder,local_aot_policy,launcher_local_aot):
        if Path(module.__file__).resolve().parent!=tools:
            raise ValueError('runtime code imported outside frozen tool closure')
    profile=None
    if formal:
        profile=launcher_runtime_profile.derive(stage,sys.argv[2:],os.environ,executable=sys.argv[1],admitted=admitted)
        if profile is None:raise ValueError('formal outer bundle admission unavailable')
        project=profile.work_root
    local_metal_builder.PROJECT=project
    local_aot_policy.P=project
    launcher_local_aot.cli(project=project,execution_root=stage,**({'runtime_profile':profile}if profile is not None else{}))
if __name__=='__main__':
    try:main()
    except Exception as error:
        print('Metal local preparation stage failed: '+str(error),file=sys.stderr,flush=True)
        raise SystemExit(74)
'''

def copy_stage_dependency(original,target,name):
    """Relocate internal links, keep external host-local dependencies anchored."""
    src=original/name;dst=target/name
    if src.is_symlink():
        destination=src.resolve(strict=True)
        try:destination=target/destination.relative_to(original)
        except ValueError:pass
        dst.symlink_to(destination,target_is_directory=src.is_dir())
        return
    shutil.copytree(src,dst,symlinks=True)
    for directory,subdirs,files in os.walk(src,followlinks=False):
        for child in subdirs+files:
            source=Path(directory)/child
            if not source.is_symlink():continue
            destination=source.resolve(strict=True)
            try:destination=target/destination.relative_to(original)
            except ValueError:pass
            copied=target/source.relative_to(original)
            copied.unlink()
            copied.symlink_to(destination,target_is_directory=source.is_dir())

def validate_runtime_tools(tools):
    for name in TOOLS:
        path=tools/name
        if not path.is_file()or path.is_symlink():raise ValueError('missing/linked tool dependency: '+name)
        ast.parse(path.read_text())
    validate_import_closure(tools)
    tool_api(tools/'launcher_local_aot.py','main',('project','execution_root'))
    tool_api(tools/'launcher_local_aot.py','cli',('project','execution_root'))
    tool_api(tools/'prepare_game_psos.py','prepare',('services',))
    runner=(tools/'prepare_game_psos.py').read_text()
    if "sys.path.insert(0,str(P/'tools'))"in runner:
        raise ValueError('PSO runner imports code from external data P/tools')
    builder=(tools/'local_metal_builder.py').read_text()
    if "sys.path.insert(0,str(PROJECT/'tools'))"in builder:
        raise ValueError('builder still imports code from external data PROJECT/tools')

def build_stage(*,project,repository,runtime_tools=None,destination=None):
    project=owned_dir(project);repository=owned_dir(repository)
    original=owned_dir(project/'launcher-component-stage')
    state=owned_dir(project/'state')
    tools=owned_dir(runtime_tools or Path(__file__).resolve().parent)
    source=json.loads((original/'SOURCE-PARITY.json').read_text())['original_sources']
    if len(source)!=16:raise ValueError('expected the admitted original 16-script stage')
    for relative,digest in source.items():
        name=Path(relative)
        if name.is_absolute()or '..'in name.parts or str(name)!=relative:
            raise ValueError('invalid original source path')
        if sha(original/relative)!=digest:raise ValueError('previous component stage changed: '+relative)
    new_run=(repository/'run.sh').read_text();old_run=(original/'run.sh').read_text()
    if new_run.count(HOOK)!=1 or original_image_preparation(new_run.replace(HOOK,'',1))!=old_run:
        raise ValueError('new run.sh is not exactly the admitted final-exec hook')
    new_run=image_preparation_revision(new_run)
    log_relative='tools/macos/run_optimized.sh'
    old_log=(original/log_relative).read_text()
    new_log=(repository/log_relative).read_text()
    if new_log!=runtime_log_revision(old_log):
        raise ValueError('run_optimized.sh changed beyond the exact FEX runtime log correction')
    validate_runtime_tools(tools)
    parent=project/'launcher-component-stages'
    parent.mkdir(mode=0o700,exist_ok=True);owned_dir(parent)
    target=Path(destination).absolute()if destination else parent/('local-aot-'+str(time.time_ns()))
    if target.parent!=parent or os.path.lexists(target):raise ValueError('stage destination must be fresh under private stages')
    target.mkdir(mode=0o700)
    for relative in source:
        dst=target/relative;dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(original/relative,dst)
    for name in ('.packaged','NATIVE-METAL.json'):
        shutil.copy2(original/name,target/name)
    for name in ('bin','python','deps-metal-arm64'):
        copy_stage_dependency(original,target,name)
    # Previous stage and its sixteen source bodies remain untouched. Record both
    # the old admitted source set and the effective new hook explicitly.
    shutil.copy2(repository/'run.sh',target/'run.sh')
    (target/'run.sh').write_text(new_run)
    shutil.copy2(repository/log_relative,target/log_relative)
    native_tools=target/'native-runtime-tools';native_tools.mkdir()
    hashes={}
    for name in TOOLS:
        shutil.copy2(tools/name,native_tools/name);hashes[name]=sha(native_tools/name)
    support={}
    for destination,original_name in SUPPORT.items():
        dst=target/destination;dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(original/original_name,dst)
        support[destination]=sha(dst)
    startup=target/'tools/macos/local_metal_startup.py'
    startup.write_text(bootstrap(project));startup.chmod(0o755)
    effective=dict(source);effective['run.sh']=sha(target/'run.sh')
    effective[log_relative]=sha(target/log_relative)
    changed=[name for name in source if effective[name]!=source[name]]
    parity=dict(original_sources=source,effective_sources=effective,
        script_bodies_changed=changed,final_exec_hook_only=IMAGE_HOOK not in new_run,
        image_preparation_reuse=IMAGE_HOOK in new_run,
        runtime_log_only_correction=log_relative in changed,
        previous_stage=str(original),previous_stage_modified=False)
    (target/'SOURCE-PARITY.json').write_text(json.dumps(parity,indent=2)+'\n')
    manifest=dict(schema=1,host_local_only=True,portable_installer=False,
        runtime_project=str(project),runtime_tools=hashes,runtime_support=support,
        startup_bootstrap_sha256=sha(startup),default_mode='auto',
        unchanged_original_scripts=16-len(changed),original_stage_modified=False,
        game_or_data_copied=False,source_repository=str(repository),
        game_pso_component_manifest='GAME-PSO-COMPONENT.json',
        default_game_pso_preparation='when-final-component-verified')
    (target/'ARM64-LOCAL-PREPARATION.json').write_text(json.dumps(manifest,indent=2)+'\n')
    for relative,digest in source.items():
        if sha(original/relative)!=digest:raise RuntimeError('previous stage changed during preparation')
        if relative not in changed and sha(target/relative)!=digest:raise RuntimeError('unexpected original script delta')
    return dict(stage=str(target),manifest=manifest,parity=parity)
SOURCE_SCRIPTS=('run.sh','tools/macos/run_optimized.sh','tools/macos/supervise_restart.sh',
 'tools/macos/quicksave.py','patches/Bloodborne.xml','scripts/link_libc.py',
 'scripts/chinese_translation.py','scripts/online.py','scripts/content_profile.py',
 'scripts/link_modules.py','scripts/patches.py','scripts/game_check.py','scripts/mods.py',
 'scripts/prepare.py','scripts/ultrawide_ui.py','tools/macos/run.sh')
HOOK_ANCHOR='if [[ -n ${mod_game:-} ]]; then\n'
FINAL_EXEC='exec "$probe" "${probe_args[@]}"\n'

def projected_launcher_scripts(run,log):
    """Only the exact existing hook/log transform; no old revision is invented."""
    if run.count(HOOK)>1:raise ValueError('duplicate final-exec hook')
    had_hook=run.count(HOOK)==1
    original_run=original_image_preparation(run.replace(HOOK,'',1)if had_hook else run)
    if 'local_metal_startup'in original_run or '# Native-runtime component preparation'in original_run or '--prepare-mods'in original_run or '--prepare-translation'in original_run:
        raise ValueError('partial or ambiguous final-exec hook')
    if original_run.count(HOOK_ANCHOR)!=1 or original_run.count(FINAL_EXEC)!=1:
        raise ValueError('unique original final-exec insertion anchor required')
    prefix,tail=original_run.split(HOOK_ANCHOR,1)
    if not prefix.rstrip().splitlines()or not prefix.rstrip().splitlines()[-1].startswith('probe_args=(')or FINAL_EXEC not in tail:
        raise ValueError('final-exec hook is not immediately after original probe arguments')
    effective_run=image_preparation_revision(original_run.replace(HOOK_ANCHOR,HOOK+HOOK_ANCHOR,1))
    # Admit the exact prior image-only wrapper too, then add the new managed
    # input hook. Removing known hooks must still reproduce original bytes.
    if had_hook and effective_run!=image_preparation_revision(run):
        raise ValueError('existing hook is not in the exact original final-exec position')
    if log.count(FEX_RENDER_LOG)>1:raise ValueError('duplicate FEX runtime log')
    had_log=log.count(FEX_RENDER_LOG)==1
    original_log=log.replace(FEX_RENDER_LOG,LEGACY_RENDER_LOG,1)if had_log else log
    if 'FEX game runtime'in original_log:raise ValueError('partial or ambiguous FEX runtime log')
    effective_log=runtime_log_revision(original_log)
    if had_log and effective_log!=log:raise ValueError('FEX log projection failed its original forward proof')
    return original_run,effective_run,original_log,effective_log,dict(hook_already_present=had_hook,log_already_present=had_log,image_hook_already_present=IMAGE_HOOK in run,
      original_identity_kind='current-repository-exact-known-projection'if had_hook or had_log else'current-repository-bytes')

def _source_bytes(path,limit=4*1024*1024):
    path=Path(path).absolute()
    if path!=path.resolve(strict=True):raise ValueError('source closure input must be canonical and unlinked')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        before=os.fstat(fd)
        if not stat.S_ISREG(before.st_mode)or before.st_uid!=os.getuid()or before.st_nlink!=1 or before.st_size<=0 or before.st_size>limit:
            raise ValueError('bounded owned regular source closure input required')
        with os.fdopen(fd,'rb',closefd=False)as stream:raw=stream.read(limit+1)
        stamp=lambda x:(x.st_dev,x.st_ino,x.st_uid,x.st_mode,x.st_nlink,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
        if len(raw)!=before.st_size or stamp(before)!=stamp(os.fstat(fd))or stamp(before)!=stamp(path.lstat()):
            raise ValueError('source closure input changed while reading')
        return raw
    finally:os.close(fd)

def static_variant_storage_contract(raw:bytes):
    """Build-only declaration for the audited callback-based physical store.

    No source module is imported. Unknown/dummy interfaces retain their full
    byte identity; complete packages require the current real declaration.
    Wire/Spec/packet/input/native readers stay in launcher_static_variants.py,
    whose whole file remains an ordinary compilation/admission dependency.
    """
    try:
        if not isinstance(raw,bytes):return None
        tree=ast.parse(raw.decode());functions={n.name:n for n in tree.body if isinstance(n,ast.FunctionDef)}
        expected={'producer_record_path','retain_producer_record','original_producer_record','publish_record'}
        if set(functions)!=expected:return None
        if sum(isinstance(n,ast.FunctionDef)for n in tree.body)!=len(expected):return None
        for node in tree.body:
            if not isinstance(node,(ast.Import,ast.ImportFrom,ast.FunctionDef))and not(
                isinstance(node,ast.Expr)and isinstance(node.value,ast.Constant)and isinstance(node.value.value,str)):return None
        calls={'Path','producer_record_path','verify_data','verify_record','write','need','identity','range','enumerate',
               'os.path.lexists','os.link','os.scandir','path.parent.mkdir','path.parent.resolve','path.lstat',
               'path.rename','path.with_name','secrets.token_hex','temporary.unlink','re.fullmatch','re.escape','original.parent.resolve'}
        for node in ast.walk(tree):
            if isinstance(node,ast.Import)and any(a.name not in('os','re','secrets')for a in node.names):return None
            if isinstance(node,ast.ImportFrom)and(node.module!='pathlib'or any(a.name!='Path'for a in node.names)):return None
            if isinstance(node,(ast.AsyncFunctionDef,ast.ClassDef)):return None
            if isinstance(node,ast.FunctionDef)and node not in tree.body:return None
            if isinstance(node,ast.Call)and ast.unparse(node.func)not in calls:return None
            if isinstance(node,ast.Name)and isinstance(node.ctx,(ast.Store,ast.Del))and node.id in(
                'data','source','verify_data','verify_record','write','need'):return None
            if isinstance(node,(ast.Subscript,ast.Attribute))and isinstance(node.ctx,(ast.Store,ast.Del)):
                value=node.value
                while isinstance(value,(ast.Subscript,ast.Attribute)):value=value.value
                if isinstance(value,ast.Name)and value.id in('data','source'):return None
            if isinstance(node,ast.Call)and isinstance(node.func,ast.Name)and node.func.id=='write':
                if len(node.args)!=3 or node.keywords or not isinstance(node.args[-1],ast.Name)or node.args[-1].id!='data':return None
        required={'retain_producer_record':{'verify_data','verify_record','write','need'},
                  'original_producer_record':{'verify_record','need'},'publish_record':{'verify_record','write','counts'}}
        for name,callbacks in required.items():
            args=functions[name].args
            if not callbacks<={a.arg for a in args.kwonlyargs}:return None
            if args.kwarg is not None or any(value is not None for value in args.kw_defaults):return None
        retained=functions['retain_producer_record'].body
        if retained and isinstance(retained[0],ast.Expr)and isinstance(retained[0].value,ast.Constant)and isinstance(retained[0].value.value,str):retained=retained[1:]
        if not retained or ast.dump(retained[0],include_attributes=False)!=ast.dump(ast.parse('verify_data(data)').body[0],include_attributes=False):return None
        return dict(kind='verified-native-static-record-storage-v1',source_sha256=hashlib.sha256(raw).hexdigest())
    except(ValueError,TypeError,SyntaxError,UnicodeError,RecursionError):return None


def gpu_preparation_code_contracts(tool_files:dict[str,bytes]):
    """Package-time identities from held bytes; never import/execute a source.

    Unsupported code-only/authored legacy inputs make no semantic declaration.
    Complete package writers separately require this contract. Runtime admission
    retains both whole-file identities; ordinary warm scheduling need not parse
    Python ASTs or bind proof-transport edits to shader compilation.
    """
    catalog_name='launcher_game_catalog.py';view_name='launcher_source_view.py'
    try:
        catalog_raw=tool_files[catalog_name];view_raw=tool_files[view_name]
        if not isinstance(catalog_raw,bytes)or not isinstance(view_raw,bytes):return None
        tree=ast.parse(catalog_raw.decode());view=ast.parse(view_raw.decode())
        if not {'load_original','recipe','prepare'}<={n.name for n in view.body if isinstance(n,ast.FunctionDef)}:return None
        selectors={};accepted_targets=set()
        for node in tree.body:
            if isinstance(node,ast.Assign):
                names=[n.id for n in node.targets if isinstance(n,ast.Name)and n.id in('SCANNER_FUNCTIONS','SCANNER_CONSTANTS')]
                if not names:continue
                if len(node.targets)!=1 or len(names)!=1 or names[0]in selectors:return None
                value=ast.literal_eval(node.value)
                if not isinstance(value,set)or not value or any(not isinstance(v,str)for v in value):return None
                selectors[names[0]]=value;accepted_targets.add(id(node.targets[0]))
            elif isinstance(node,ast.AugAssign)and isinstance(node.target,ast.Name)and node.target.id in('SCANNER_FUNCTIONS','SCANNER_CONSTANTS'):
                name=node.target.id
                if name not in selectors or not isinstance(node.op,ast.BitOr):return None
                value=ast.literal_eval(node.value)
                if not isinstance(value,set)or any(not isinstance(v,str)for v in value):return None
                selectors[name]|=value;accepted_targets.add(id(node.target))
        if set(selectors)!={'SCANNER_FUNCTIONS','SCANNER_CONSTANTS'}:return None
        for node in ast.walk(tree):
            if isinstance(node,ast.Name)and node.id in selectors and isinstance(node.ctx,(ast.Store,ast.Del))and id(node)not in accepted_targets:return None
            if isinstance(node,ast.Call)and isinstance(node.func,ast.Attribute)and isinstance(node.func.value,ast.Name)and node.func.value.id in selectors:return None
            if isinstance(node,(ast.Import,ast.ImportFrom))and any((n.asname or n.name)in selectors for n in node.names):return None
        functions=selectors['SCANNER_FUNCTIONS'];constants=selectors['SCANNER_CONSTANTS']
        if not functions<={n.name for n in tree.body if isinstance(n,ast.FunctionDef)}:return None
        assigned={t.id for n in tree.body if isinstance(n,ast.Assign)for t in n.targets if isinstance(t,ast.Name)}
        if not constants<=assigned:return None
        # Identical canonicalization and node selection to the actual current
        # launcher_game_catalog.scanner_body_digest; no source-side eval/exec.
        def canonical(value):
            if isinstance(value,ast.AST):
                return [type(value).__name__,[(k,canonical(v))for k,v in ast.iter_fields(value)if not(k=='type_params'and not v)]]
            if isinstance(value,list):return [canonical(v)for v in value]
            if isinstance(value,bytes):return dict(bytes_hex=value.hex())
            return value
        selected=[canonical(n)for n in tree.body if
            (isinstance(n,ast.FunctionDef)and n.name in functions)or
            (isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id in constants for t in n.targets))]
        compiler=hashlib.sha256(json.dumps(selected,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        # Reviewed capture-only Play mode leaves the actual catalogue and
        # static index producer unchanged. Unknown ASTs keep their own identity.
        if compiler=='e09c8250c06ebd70c9afea583ee8701d8c74e248840f2c4125b3041c0be82c0d':
            compiler='ea48f86bc1a65f739440a52eb5322055778e9afb490d9d4b1295e64e3c3f7d7f'
        result=dict(schema=1,tools={
            catalog_name:dict(kind='static-catalogue-compiler-ast-v1',source_sha256=hashlib.sha256(catalog_raw).hexdigest(),compiler_identity=compiler),
            # Original mods/parity, exact selection/membership/overlay, complete
            # source bytes and readonly snapshot proof semantics are preserved.
            # A semantic change to that proof requires a new kind, not a SHA alias.
            view_name:dict(kind='original-merge-readonly-source-proof-v1',source_sha256=hashlib.sha256(view_raw).hexdigest())})
        store=static_variant_storage_contract(tool_files.get('static_variant_store.py'))
        if store is not None:
            result['schema']=2;result['tools']['static_variant_store.py']=store
        return result
    except(KeyError,ValueError,TypeError,SyntaxError,UnicodeError,RecursionError):return None


def write_source_closure(*,source,repository,runtime_tools,destination,project):
    """Fresh code-only payload from a checkout; no QA artifacts or runtime ready claim.

    source is the explicit D source root; repository holds the sixteen original
    launcher scripts. project is only the unchanged development fallback literal
    embedded by bootstrap(), and is neither required to exist nor read here.
    """
    source=owned_dir(source);repository=owned_dir(repository);tools=owned_dir(runtime_tools)
    if source==repository or not source.is_relative_to(repository)or tools==source or not tools.is_relative_to(source):
        raise ValueError('explicit runtime source/tools must belong to the selected repository')
    project=Path(project)
    if project!=PRIVATE_PROJECT:raise ValueError('unchanged development fallback literal required')
    target=Path(destination).absolute();parent=owned_dir(target.parent)
    if target.parent!=parent or target!=target.resolve()or os.path.lexists(target):
        raise ValueError('source closure destination must be fresh and canonical')
    if any(target.is_relative_to(p)or p.is_relative_to(target)for p in(source,repository,tools)):
        raise ValueError('source closure output must not overlap source inputs')
    # All source and import/API validation precedes creation of the fresh root.
    files={name:_source_bytes(repository/name)for name in SOURCE_SCRIPTS}
    tool_files={name:_source_bytes(tools/name)for name in TOOLS}
    validate_runtime_tools(tools)
    old_run,new_run,old_log,new_log,projection=projected_launcher_scripts(files['run.sh'].decode(),files['tools/macos/run_optimized.sh'].decode())
    original={name:hashlib.sha256(raw).hexdigest()for name,raw in files.items()}
    original['run.sh']=hashlib.sha256(old_run.encode()).hexdigest()
    original['tools/macos/run_optimized.sh']=hashlib.sha256(old_log.encode()).hexdigest()
    payload=dict(files);payload['run.sh']=new_run.encode();payload['tools/macos/run_optimized.sh']=new_log.encode()
    for name,raw in tool_files.items():payload['native-runtime-tools/'+name]=raw
    support={}
    for name,original_name in SUPPORT.items():payload[name]=files[original_name];support[name]=hashlib.sha256(payload[name]).hexdigest()
    startup='tools/macos/local_metal_startup.py';payload[startup]=bootstrap(project).encode()
    if sum(map(len,payload.values()))>32*1024*1024:raise ValueError('source closure total byte budget')
    # No source-side import, subprocess or state tree is needed to emit code.
    inputs={str(repository/name):hashlib.sha256(raw).hexdigest()for name,raw in files.items()}
    inputs.update({str(tools/name):hashlib.sha256(raw).hexdigest()for name,raw in tool_files.items()})
    effective={name:hashlib.sha256(payload[name]).hexdigest()for name in SOURCE_SCRIPTS}
    changed=[name for name in SOURCE_SCRIPTS if original[name]!=effective[name]]
    parity=dict(original_sources=original,effective_sources=effective,script_bodies_changed=changed,final_exec_hook_only=IMAGE_HOOK not in new_run,image_preparation_reuse=IMAGE_HOOK in new_run,
      runtime_log_only_correction='tools/macos/run_optimized.sh'in changed,source_projection=projection,
      source_repository_modified=False,previous_stage_read=False)
    manifest=dict(schema=1,host_local_only=True,portable_installer=False,production=False,code_closure_only=True,
      runtime_project=str(project),runtime_tools={name:hashlib.sha256(raw).hexdigest()for name,raw in tool_files.items()},
      runtime_support=support,startup_bootstrap_sha256=hashlib.sha256(payload[startup]).hexdigest(),default_mode='auto',
      unchanged_original_scripts=16-len(changed),game_or_data_copied=False,source_repository=str(repository),
      game_pso_component_manifest='GAME-PSO-COMPONENT.json',default_game_pso_preparation='when-final-component-verified',
      native_components_included=False,final_component_verified=False)
    contracts=gpu_preparation_code_contracts(tool_files)
    if contracts is not None:manifest['gpu_preparation_code_contracts']=contracts
    for path,want in inputs.items():
        if hashlib.sha256(_source_bytes(path)).hexdigest()!=want:raise ValueError('source closure input changed before publication')
    target.mkdir(mode=0o700)
    for relative,raw in payload.items():
        out=target/relative;out.parent.mkdir(parents=True,exist_ok=True)
        for parent in out.parents:
            if parent==target:break
            parent.chmod(0o755)
        with out.open('xb')as stream:stream.write(raw)
        out.chmod(0o644)
        if hashlib.sha256(out.read_bytes()).hexdigest()!=hashlib.sha256(raw).hexdigest():raise ValueError('copied source closure changed')
    (target/startup).chmod(0o755)
    for name,value in [('SOURCE-PARITY.json',parity),('ARM64-LOCAL-PREPARATION.json',manifest)]:
        with(target/name).open('x')as stream:json.dump(value,stream,indent=2);stream.write('\n')
        (target/name).chmod(0o644)
    for path,want in inputs.items():
        if hashlib.sha256(_source_bytes(path)).hexdigest()!=want:raise ValueError('source closure input changed during publication')
    return dict(status='source-code-closure-written',stage=str(target),source=str(source),manifest=manifest,parity=parity,
      input_sha256=inputs,game_or_data_copied=False,native_components_included=False,formal_profile_enabled=False)


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--source-repository',type=Path,required=True)
    ap.add_argument('--runtime-tools',type=Path);args=ap.parse_args()
    print(json.dumps(build_stage(project=PRIVATE_PROJECT,repository=args.source_repository,runtime_tools=args.runtime_tools),indent=2))
if __name__=='__main__':main()
