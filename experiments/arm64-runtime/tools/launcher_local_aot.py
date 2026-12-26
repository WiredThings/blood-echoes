"""Prepare local Metal libraries at the original launcher's final exec boundary.

The original scripts still own mods, patches, language, networking and restarts.
This wrapper takes their final executable/arguments, prepares only shader caches,
then execs the same executable with the same arguments and exit-code semantics.
"""
from pathlib import Path
import json, os, signal, stat, sys, time
from contextlib import contextmanager

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
LOCAL_PREFIX = 'BB_MTL_LOCAL_AOT_'
OPTION_PREFIXES = ('BB_MTL_', 'BB_LAYER_', 'BB_PC_', 'BB_GUEST_')
VALIDATION_OPTIONS = ('MTL_SHADER_VALIDATION','MTL_SHADER_VALIDATION_ENABLE_PIPELINES',
                      'MTL_SHADER_VALIDATION_DISABLE_PIPELINES','MTL_DEBUG_LAYER')
_pending_signal = 0
PREPARATION_PHASES = frozenset(('archive-policy', 'local-libraries', 'fixed-helpers',
    'game-preparation', 'source-view', 'static-catalog', 'capture-receipt',
    'candidate-scan', 'new-local-libraries', 'new-pso-keys', 'record-pso-keys', 'repair-pso-keys',
    'module-inputs', 'geometry-inputs', 'static-variant-inputs', 'complete-pso', 'local-finalize'))


def _phase_message(phase, event, started=None, outcome=None):
    # Only internal enums and a duration are emitted. Logging failures must not
    # replace the original preparation result or exception (including signals).
    try:
        message = dict(phase=phase, event=event)
        if started is not None:
            message['seconds'] = round(max(0.0, time.monotonic()-started), 6)
            message['outcome'] = outcome
        print('Metal preparation phase: '+json.dumps(message, sort_keys=True), flush=True)
    except Exception:
        pass


@contextmanager
def preparation_phase(phase):
    if phase not in PREPARATION_PHASES:
        raise ValueError('unknown internal preparation phase')
    started = time.monotonic()
    _phase_message(phase, 'start')
    outcome = 'raised'
    try:
        yield
        outcome = 'returned'
    finally:
        _phase_message(phase, 'end', started, outcome)


def regular(path, *, parent=None, code_profile=None):
    path = Path(path).absolute()
    if path != path.resolve(strict=True):
        raise ValueError('linked or noncanonical startup input')
    info = path.stat()
    owners=(0,os.getuid())if code_profile is not None else(os.getuid(),)
    if code_profile is not None:code_profile.code(path)
    if not stat.S_ISREG(info.st_mode) or info.st_uid not in owners:
        raise ValueError('startup input must be an owned regular file')
    if parent is not None and not path.is_relative_to(parent):
        raise ValueError('startup input outside isolated development root')
    return path


def launcher_inputs(arguments, environment, project, runtime_profile=None):
    """Read the existing native CLI; never select, create or copy a save."""
    if not arguments or arguments[0].startswith('--'):
        raise ValueError('expected original launcher boot argument')
    options = {}
    for key in ('--content-profile', '--patches', '--app0', '--user'):
        positions = [i for i, arg in enumerate(arguments) if arg == key]
        if len(positions) != 1 or positions[0]+1 >= len(arguments):
            raise ValueError('missing or repeated original launcher option: '+key)
        options[key] = arguments[positions[0]+1]
    shared = runtime_profile.data_root/'out'if runtime_profile is not None else project.parent
    inputs = {'boot': regular(arguments[0], parent=shared),
              'content_profile': regular(options['--content-profile'], parent=shared),
              'patches': regular(options['--patches'], parent=shared),
              'settings': regular(environment['BB_CONFIG'], parent=runtime_profile.data_root if runtime_profile is not None else shared)}
    # --app0 may be the original script's temporary merged mod view. Its contents
    # are already represented by the final boot/content/patch artifacts above.
    # Preserve the path exactly for exec; do not resolve/copy/rename the user path.
    if environment.get('BB_RENDERER') != 'metal' or environment.get('BB_ARM_LAUNCHER_COMPAT') != '1':
        raise ValueError('local startup preparation requires the isolated native Metal selection')
    if not environment.get('BB_GPU_PROCESS') or not environment.get('BB_GPU_USER_DIR'):
        raise ValueError('original native GPU selection is missing')
    return inputs


def prepare_launch(executable, arguments, environment, *, project=PROJECT,
                   execution_root=None, archive_prepare=None, local_prepare=None, observe=None, game_prepare=None, fixed_helper_prepare=None,runtime_profile=None,source_view_prepare=None,idle=False):
    """One startup-only preparation; imports and toolchain work stay out of draws."""
    env = dict(environment)
    # A prior F3 child/cohort must not authorize capture for this new selection.
    # Only the current verified source/DSO preparation can supply these again.
    for key in ('BB_FETCH_CAPTURE_ROOT','BB_FETCH_CAPTURE_GAME_ROOT'):
        env.pop(key, None)
    explicit = env.get('BB_MTL_LOCAL_AOT_MODE')
    if explicit == 'off':
        if runtime_profile is None and execution_root is not None:
            from launcher_runtime_profile import derive
            runtime_profile=derive(execution_root,arguments,env,executable=executable)
        if runtime_profile is not None:
            runtime_profile.cpu(executable);runtime_profile.renderer(env['BB_GPU_PROCESS']);env=runtime_profile.environment(env)
        return env, dict(status='off', requested='off', builder_invoked=False)
    if explicit not in (None, '', 'auto', 'record', 'load'):
        raise ValueError('invalid local Metal preparation mode')
    if runtime_profile is None:
        from launcher_runtime_profile import derive
        runtime_profile=derive(execution_root,arguments,env,executable=executable)
    if runtime_profile is not None:
        runtime_profile.cpu(executable);runtime_profile.renderer(env['BB_GPU_PROCESS']);project=runtime_profile.work_root;env=runtime_profile.environment(env)
    project=Path(project).resolve(strict=True)
    inputs = launcher_inputs(arguments, env, project,runtime_profile)
    # The existing component stage intentionally uses a symlink to the selected
    # CPU executable. Validate its real owned target, retain the original exec path.
    code_root = Path(execution_root).resolve(strict=True) if execution_root is not None else None
    cpu = regular(Path(executable).resolve(strict=True),code_profile=runtime_profile)
    if runtime_profile is not None and str(cpu.relative_to(code_root))not in('bin/bb-probe-metal','bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal'):
        raise ValueError('formal CPU executable role mismatch')
    if not cpu.is_relative_to(project) and not (code_root and cpu.is_relative_to(code_root)):
        raise ValueError('native executable outside declared private code roots')
    selected_gpu = Path(env['BB_GPU_PROCESS']).resolve(strict=True)
    if runtime_profile is not None and selected_gpu!=code_root/'bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu':
        raise ValueError('formal selected GPU executable role mismatch')
    if selected_gpu.is_relative_to(project/'backend'):
        backend_root = project/'backend'
    elif code_root and selected_gpu.is_relative_to(code_root):
        backend_root = code_root
    else:
        raise ValueError('selected GPU outside declared private code roots')
    gpu = Path(env['BB_GPU_USER_DIR']).absolute()
    if runtime_profile is not None:runtime_profile.gpu(gpu)
    elif gpu != gpu.resolve(strict=True) or gpu == project/'state' or not gpu.is_relative_to(project/'state'):
        raise ValueError('native preparation GPU state must stay isolated')
    # A stale previous child's build_id/cohort must never authorize this launch.
    for key in tuple(env):
        if key.startswith(LOCAL_PREFIX):
            del env[key]
    options = {k:v for k,v in env.items()
               if (k=='BB_GS_DEBUG' or k in VALIDATION_OPTIONS or k.startswith(OPTION_PREFIXES)) and
               k != 'BB_MTL_ARCHIVE_COMPATIBILITY_ID' and
               not any(tag in k for tag in ('AUDIT', 'LOG', 'CAPTURE', 'FILE', 'NONCE', 'RESTART'))}
    if archive_prepare is None:
        from warm_archive_manifest import prepare_startup_archive_policy,resolve_gpu_identity
        if runtime_profile is None:archive_prepare = prepare_startup_archive_policy
        else:
            def archive_prepare(**values):
                return prepare_startup_archive_policy(**values,resolver=lambda t,r:runtime_profile.native_identity(t),manifest_builder=runtime_profile.archive_manifest)
    # Share one bounded, authenticated builder session across this launch's
    # initial/fixed-helper/final library checks. The PSO controller still owns
    # its separate native record/load phases and full final admission.
    from contextlib import ExitStack
    with ExitStack() as cleanup:
        if runtime_profile is not None:
            from warm_archive_manifest import native_validation_scope
            cleanup.enter_context(native_validation_scope(runtime_profile))
        if local_prepare is None:
            import tempfile
            from local_aot_policy import prepare as policy_prepare
            from local_metal_builder import PreparationSession,NativeToolchain,FixedRunner,Safety
            from native_observer import NativeObserver
            from launcher_runtime_profile import preparation_memory_policy
            from qa_build_guard import require_no_games
            from launcher_runtime_profile import work
            scratch=cleanup.enter_context(tempfile.TemporaryDirectory(prefix='library-session-',dir=work(project,runtime_profile)))
            session=PreparationSession(Path(scratch),runtime_profile=runtime_profile)
            cleanup.callback(session.close)
            safety_observer=NativeObserver();cleanup.callback(safety_observer.close)
            guard=Safety(safety_observer,require_no_games,preparation_memory_policy(runtime_profile))
            def local_prepare(**values):
                def builder(root,cohort,**build_options):
                    with guard.build_scope():
                        return session.build(root,cohort,guard=guard,
                            toolchain_factory=lambda:NativeToolchain(FixedRunner(Path(scratch))),
                            progress=lambda v:print('Metal preparation work: '+__import__('json').dumps(v),flush=True),**build_options)
                return policy_prepare(builder=builder,**values)
        if observe is None:
            from native_observer import NativeObserver
            observer=NativeObserver();cleanup.callback(observer.close)
            observe=observer.system
        return _prepared(executable, arguments, env, project, inputs, options,
                         explicit, archive_prepare, local_prepare, observe, backend_root, code_root, game_prepare, fixed_helper_prepare,runtime_profile,source_view_prepare=source_view_prepare,**({"idle":True} if idle else {}))


def _prepared(executable, arguments, env, project, inputs, options, mode,
              archive_prepare, local_prepare, observe, backend_root, code_root, game_prepare, fixed_helper_prepare=None,runtime_profile=None,source_view_prepare=None,idle=False):
    from launcher_runtime_profile import kw,preparation_memory_policy
    qa_protection=preparation_memory_policy(runtime_profile)is not None
    before = observe()
    if qa_protection and (before['locked'] or before['pressure'] == 4):
        raise RuntimeError('locked or severe pressure before local Metal preparation')
    with preparation_phase('archive-policy'):
        updates, identity = archive_prepare(enabled=True, engine='arm64',
            selected_executable=Path(env['BB_GPU_PROCESS']), backend_root=backend_root,
            game_artifacts=inputs, options=options,
            profile={'engine':'arm64', 'namespace':'arm64-srt1',
                     'profile_abi':'SPV10-meta7-key5-msl3'})
    env.update(updates)
    cohort = identity['token']
    from quick_restart_preparation import binding as restart_binding
    restart = restart_binding(executable=executable, arguments=arguments, environment=env,
        cohort=cohort, stage=code_root, archive_identity=identity,**kw(runtime_profile),**({"idle":True} if idle else {}))
    # Test the original same-supervisor receipt BEFORE ordinary library/helper
    # batches. A miss cannot authorize reuse of an earlier selection.
    if restart is not None and env.get('BB_QUICKLOAD_PENDING')=='1' and mode in (None,'','auto','load'):
        from quick_restart_preparation import f3_offline_predecessor,prepared_local
        f3_binding=restart
        previous=prepared_local(bound=restart,environment=env,gpu=env['BB_GPU_USER_DIR'],**kw(runtime_profile))
        if previous is None and env.get('BB_ONLINE')=='0' and 'patches' in inputs:
            predecessor=f3_offline_predecessor(restart,inputs['patches'])
            if predecessor is not None:
                previous=prepared_local(bound=predecessor,environment=env,gpu=env['BB_GPU_USER_DIR'],**kw(runtime_profile))
                if previous is not None:f3_binding=predecessor
        if previous is not None:
            if game_prepare is None:
                from launcher_game_pso import prepare as game_prepare
            with preparation_phase('game-preparation'):
                reused=game_prepare(project=project,execution_root=code_root,arguments=arguments,
                    environment={**env,**previous},cohort=cohort,options=options,observe=observe,
                    restart_binding=f3_binding,resume_only=True,**kw(runtime_profile))
            if reused is not None and reused.get('status')=='same-supervisor-f3-schedule-reused':
                capture=reused.get('capture_environment',{})
                if set(capture)-{'BB_FETCH_CAPTURE_ROOT','BB_FETCH_CAPTURE_GAME_ROOT'}:
                    raise ValueError('unexpected runtime capture environment')
                after=observe()
                if qa_protection and (after['locked']or after['pressure']==4 or after['swap_mib']-before['swap_mib']>2048):
                    raise RuntimeError('protection after F3 preparation reuse')
                env.update(previous);env.update(capture)
                if f3_binding is not restart:
                    reused=dict(reused,offline_menu_patch_transition=True)
                    print('F3 preparation reuse: exact offline menu patch transition',flush=True)
                return env,dict(schema=1,status='prepared',requested=mode or 'auto',
                    local=dict(status='prepared',builder_invoked=False,same_supervisor_reused=True),
                    game_pso=reused,fixed_helpers=dict(status='same-supervisor-reused'),
                    cohort=cohort,before=before,after=after,original_arguments_preserved=True,
                    formal_data_modified=False)
    def runtime_fallback(reason):
        # Incomplete scheduling evidence never authorizes stale
        # capture roots, build IDs or completion receipts cross a miss.
        for name in ('BB_FETCH_CAPTURE_ROOT','BB_FETCH_CAPTURE_GAME_ROOT'):
            env.pop(name,None)
        updates,local=local_prepare(mode='record',gpu_root=env['BB_GPU_USER_DIR'],
            cohort=cohort,engine='arm64',graphics=True,**kw(runtime_profile))
        if local.get('status')!='record' or local.get('builder_invoked') is not False:
            raise ValueError('unexpected recording policy')
        env.update(updates)
        after=observe()
        if qa_protection and (after['locked'] or after['pressure']==4 or after['swap_mib']-before['swap_mib']>2048):
            raise RuntimeError('protection after recording selection')
        return env,dict(status='record',requested=mode or 'auto',local=local,
            game_pso=dict(status=reason),cohort=cohort,before=before,after=after,
            original_arguments_preserved=True,formal_data_modified=False)
    if (env.get('BB_QUICKLOAD_PENDING')=='1' and env.get('BB_ONLINE')=='0'
            and env.get('BB_RESTART_SUPERVISED')=='1' and mode in (None,'','auto','load')):
        return runtime_fallback('f3-runtime-source-fallback')
    # Ordinary Play can reuse the same completed work across supervisors, but
    # only with continuous source/product history and the current registered
    # compiler environment. It never inherits F3's checkpoint/offline behavior.
    from quick_restart_preparation import prepared_warm,warm_anchor,publish,publish_warm,allow_idle_handoff
    def reuse_check():
        sample=observe()
        if qa_protection and (sample['locked']or sample['pressure']==4 or sample['swap_mib']-before['swap_mib']>2048):
            raise RuntimeError('protection during unchanged preparation reuse')
    prepared_source=None;prepared_anchor=None;prepared_ready=None;source_check_after=0
    def source_check():
        nonlocal source_check_after
        now=time.monotonic()
        if now>=source_check_after:reuse_check();source_check_after=now+.25
    def original_source(*,catalogue_scoped=None,**values):
        if source_view_prepare is not None:return source_view_prepare(**values)
        from launcher_source_view import prepare_automatic_source
        supported=(runtime_profile is not None and
                   runtime_profile.bundle.local.get('catalogue_scoped_source_schema')==1)
        return prepare_automatic_source(catalogue_scoped=supported and catalogue_scoped is not False,**values)
    def confirmed_source(result,check):
        from startup_change_journal import unchanged
        from quick_restart_preparation import source_scope
        from launcher_game_catalog import file_sha
        snapshot=result.get('_snapshot_history')if result is not None else None
        if result is not None and prepared_anchor is not None and snapshot is not None and str(result['game_root'])in snapshot['roots']and source_scope(prepared_anchor['binding'])==prepared_anchor['scope']and unchanged(prepared_anchor['journal'],prepared_anchor['scope']['roots'])and unchanged(snapshot['journal'],snapshot['roots'])and file_sha(Path(result['game_root']).parent/'READY.json',check)[0]==prepared_ready:
            return dict(source=prepared_anchor,snapshot=snapshot,game_root=str(result['game_root']),
                        snapshot_ready_sha256=prepared_ready,source_kind=result.get('source_kind'),
                        source_identity=result.get('source_identity'))
        return None
    def prepare_current_source(*,catalogue_scoped=None):
        nonlocal prepared_source,prepared_anchor,prepared_ready
        from startup_change_journal import unchanged
        from quick_restart_preparation import source_scope
        cached=confirmed_source(prepared_source,source_check)
        if cached is not None and (catalogue_scoped is None or
                                  bool(cached['source_kind'])==catalogue_scoped):return cached
        current=warm_anchor(restart)
        if current is None:return None
        with preparation_phase('source-view'):
            prepared_source=original_source(catalogue_scoped=catalogue_scoped,
                project=project,gpu_root=env['BB_GPU_USER_DIR'],stage=code_root,
                arguments=arguments,environment=env,check=source_check,**kw(runtime_profile))
        reuse_check()
        if source_scope(current['binding'])!=current['scope']or not unchanged(current['journal'],current['scope']['roots']):return None
        prepared_anchor=current
        view=Path(prepared_source['game_root'])
        from launcher_game_catalog import file_sha
        prepared_ready=file_sha(view.parent/'READY.json',source_check)[0]
        return confirmed_source(prepared_source,source_check)
    def revalidate_source(context):
        proof=prepare_current_source(catalogue_scoped='source_kind' in context)
        if proof is None or proof['game_root']!=context['game_root']or proof['snapshot_ready_sha256']!=context['snapshot_ready_sha256']:return None
        if proof['source_kind']!=context.get('source_kind')or proof['source_identity']!=context.get('source_identity'):return None
        return dict(source=proof['source'],snapshot=proof['snapshot'])
    def reuse_prepared_source(**values):
        nonlocal prepared_source
        result=prepared_source;prepared_source=None
        if confirmed_source(result,values['check'])is not None:return result
        return original_source(**values)
    def prepare_library_delta(local, keys):
        from local_metal_builder import build
        expected = (local['BB_MTL_LOCAL_AOT_BUILD_ID'], local['BB_MTL_LOCAL_AOT_ENVIRONMENT_ID'])
        with preparation_phase('new-local-libraries'):
            result = build(local['BB_MTL_LOCAL_AOT_ROOT'], cohort, enabled=True,
                           new_requests=keys, expected_local=expected, **kw(runtime_profile))
        if result.get('status') == 'stopped' and result.get('stop_kind') != 'time-budget':
            raise RuntimeError('local Metal preparation stopped: ' + result.get('error', 'unspecified stop'))
        return result

    if restart is not None and env.get('BB_QUICKLOAD_PENDING')!='1'and mode in(None,'','auto','load'):
        diagnostic={};recovery_local={}
        lookup_started=time.monotonic()
        schedule=prepared_warm(bound=restart,environment=env,gpu=env['BB_GPU_USER_DIR'],check=reuse_check,diagnostic=diagnostic,source_revalidate=revalidate_source,source_prepare=prepare_current_source,
            prepare_library_delta=prepare_library_delta,allow_pso_delta=mode in(None,'','auto'),
            recovery_seconds=(5.0 if idle else 2.0) if mode in (None,'','auto') else None,recovery_local=recovery_local,
            **({'foreground':True} if not idle and runtime_profile is not None and mode in (None,'','auto')
                and env.get('BB_ARM_IDLE_MAINTENANCE')=='1' and allow_idle_handoff(runtime_profile,'gpu') else {}))
        diagnostic['lookup_seconds']=round(time.monotonic()-lookup_started,6)
        print('Metal preparation reuse: '+json.dumps(dict(status='accepted'if schedule is not None else'miss',**diagnostic),sort_keys=True),flush=True)
        if idle and schedule is None:
            return env,dict(status='partial' if diagnostic.get('last_check')=='recovery-deferred' else 'unavailable',
                            diagnostic=diagnostic)
        if schedule is None and diagnostic.get('last_check')=='recovery-deferred':
            if recovery_local:
                for name in ('BB_FETCH_CAPTURE_ROOT','BB_FETCH_CAPTURE_GAME_ROOT'):
                    env.pop(name,None)
                reuse_check()
                env.update(recovery_local)
                return env,dict(schema=1,status='recovery-pending',requested=mode or 'auto',
                    local=dict(status='load',reason='validated-per-key',builder_invoked=False),
                    game_pso=dict(status='history-recovery-pending'),cohort=cohort,
                    before=before,after=observe(),original_arguments_preserved=True,formal_data_modified=False)
            return runtime_fallback('history-recovery-pending')
        if schedule is not None:
            if game_prepare is None:
                from launcher_game_pso import prepare as game_prepare
            with preparation_phase('game-preparation'):
                reused=game_prepare(project=project,execution_root=code_root,arguments=arguments,
                    environment={**env,**schedule['local']},cohort=cohort,options=options,observe=observe,
                    warm_schedule=schedule,resume_only=True,**kw(runtime_profile))
            if reused is not None and reused.get('status')=='pso-delta-pending':
                return runtime_fallback('pso-delta-pending')
            if reused is not None and reused.get('status')in('unchanged-preparation-schedule-reused','required-artifacts-repaired','required-keys-prepared'):
                reuse_check();env.update(schedule['local']);env.update(reused['capture_environment'])
                reused['restart_schedule_published']=not idle and publish(bound=restart,context=schedule['context'],
                    gpu=env['BB_GPU_USER_DIR'],check=reuse_check,local_environment=env,**kw(runtime_profile))
                delta = schedule.get('_warm_library_delta')
                after = observe()
                if delta is not None and qa_protection and (after['locked'] or after['pressure'] == 4
                        or after['swap_mib'] - before['swap_mib'] > 2048):
                    raise RuntimeError('protection after incremental local Metal preparation')
                local_result = (dict(status='prepared',builder_invoked=True,incremental_requests=True,**delta)
                                if delta is not None else
                                dict(status='prepared',builder_invoked=False,unchanged_schedule_reused=True))
                return env,dict(schema=1,status='prepared',requested=mode or 'auto',
                    local=local_result,
                    game_pso=reused,fixed_helpers=dict(status='unchanged-schedule-reused'),cohort=cohort,
                    before=before,after=after,original_arguments_preserved=True,formal_data_modified=False)
    if idle:
        return env,dict(status='unavailable')
    anchor=warm_anchor(restart)
    with preparation_phase('local-libraries'):
        updates, report = local_prepare(mode=mode or 'auto', gpu_root=env['BB_GPU_USER_DIR'],
                                       cohort=cohort, engine='arm64', graphics=True,**kw(runtime_profile))
    env.update(updates)
    # Finalization has its own report; retain the first pass's actual work so
    # a final cache hit does not hide compilation earlier in the same launch.
    initial_local_work={k:report[k]for k in('built','skipped','reused_products','repaired_products','requests')if type(report.get(k))is int and report[k]>=0}
    if fixed_helper_prepare is None:
        from launcher_fixed_helpers import prepare as fixed_helper_prepare
    with preparation_phase('fixed-helpers'):
        helper_updates, helper_report = fixed_helper_prepare(project=project, execution_root=code_root,
            arguments=arguments, environment=env, cohort=cohort, options=options, observe=observe,
            mode=mode or 'auto', local_prepare=local_prepare, protection_baseline=before,**kw(runtime_profile))
    env.update(helper_updates)
    if 'local' in helper_report:
        report = helper_report['local']
    game_report = dict(status='deferred', reason='local toolchain is not ready')
    restart_context = None
    if report['status'] in ('prepared', 'record', 'source-fallback') and mode != 'record':
        if game_prepare is None:
            from launcher_game_pso import prepare as game_prepare
        with preparation_phase('game-preparation'):
            game_kwargs = dict(project=project, execution_root=code_root,
                arguments=arguments, environment=env, cohort=cohort, options=options, observe=observe)
            game_kwargs.update(kw(runtime_profile))
            if prepared_source is not None or source_view_prepare is not None:game_kwargs['source_view_prepare']=reuse_prepared_source
            if restart is not None:game_kwargs['restart_binding'] = restart
            game_report = game_prepare(**game_kwargs)
        restart_context = game_report.pop('_restart_context', None)
        capture = game_report.get('capture_environment', {})
        if set(capture)-{'BB_FETCH_CAPTURE_ROOT','BB_FETCH_CAPTURE_GAME_ROOT'}:
            raise ValueError('unexpected runtime capture environment')
        env.update(capture)
        # Candidate record requests may have extended this cohort. Reuse the
        # same policy to get the latest validated final exec build identity.
        queue_report=game_report.get('preparation',{})
        if queue_report.get('budget_deferred')is True and mode in(None,'','auto'):
            # Its exact pending queue/products remain on disk. Do not start a
            # second unbudgeted whole-library pass after the queue exhausted
            # its preparation window. Runtime retains per-library/key checks
            # and source compilation for missing results; publish no ready proof.
            print('Metal preparation deferred: '+__import__('json').dumps(dict(
                reason=queue_report.get('error','preparation time budget'),
                completed=queue_report.get('completed',0),remaining=queue_report.get('not_visited'),
                products_retained=True,runtime_source_fallback=True)),flush=True)
        elif 'preparation' in game_report:
            with preparation_phase('local-finalize'):
                updates, report = local_prepare(mode=mode or 'auto', gpu_root=env['BB_GPU_USER_DIR'],
                                               cohort=cohort, engine='arm64', graphics=True,**kw(runtime_profile))
            env.update(updates)
    after = observe()
    # Preserve the entire preparation interval's cumulative budget. The builder
    # owns its continuous severe/burst checks; this boundary does not reset it.
    if qa_protection and (after['locked'] or after['pressure'] == 4 or after['swap_mib']-before['swap_mib'] > 2048):
        raise RuntimeError('protection after local Metal preparation')
    if report['status'] in ('stopped', 'failed-protection'):
        raise RuntimeError('local Metal preparation stopped ('+str(report.get('stop_kind','protection'))+'): '+str(report.get('error','unspecified stop')))
    # Toolchain absence is a deliberate, visible source fallback supplied by the
    # policy, not a fatal game/launcher failure or a fabricated completed build.
    if report['status'] not in ('record', 'prepared', 'source-fallback'):
        raise RuntimeError('local Metal preparation refused: '+report['status'])
    if restart is not None and restart_context is not None and report['status']=='prepared':
        from quick_restart_preparation import publish
        def restart_check():
            sample=observe()
            if qa_protection and (sample['locked'] or sample['pressure']==4 or sample['swap_mib']-before['swap_mib']>2048):
                raise RuntimeError('protection during F3 preparation receipt')
        try:
            published=publish(bound=restart, context=restart_context, gpu=env['BB_GPU_USER_DIR'], check=restart_check,
                    local_environment=env,**kw(runtime_profile))
            game_report['restart_schedule_published']=published is True
            game_report['warm_schedule_published']=publish_warm(anchor=anchor,context=restart_context,
                gpu=env['BB_GPU_USER_DIR'],local_environment=env,check=restart_check,source_revalidate=revalidate_source)
        except (ValueError,OSError,KeyError,TypeError):
            pass # Optional scheduling hint cannot replace a completed original launch.
    manifest = dict(schema=1, status=report['status'], requested=mode or 'auto',
                    local=report, initial_local_work=initial_local_work, game_pso=game_report, fixed_helpers=helper_report, cohort=cohort, before=before, after=after,
                    original_arguments_preserved=True, formal_data_modified=False)
    return env, manifest


def _timing_identity(runtime_profile,env,report):
    """Only pre-admitted code identities and short opaque correlation tags."""
    import hashlib,plistlib,re
    tags={}
    nonce=env.get('BB_ARM_SESSION_NONCE','')
    if re.fullmatch('[0-9a-f]{32}',nonce):
        tags['session']=hashlib.sha256(('timing-v1/'+nonce).encode()).hexdigest()[:16]
    for name,value in (('gpu_key',report.get('cohort')),('cpu_key',Path(env.get('BB_FEX_CACHE_DIRECTORY','')).name)):
        if isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value):tags[name]=value[:16]
    if runtime_profile is not None:
        bundle=runtime_profile.bundle
        tags['native_digest']=hashlib.sha256(json.dumps(bundle.native['frozen_runtime'],
            sort_keys=True,separators=(',',':')).encode()).hexdigest()
        try:
            with (bundle.app/'Contents/Info.plist').open('rb') as stream:
                version=plistlib.load(stream).get('CFBundleShortVersionString')
            if isinstance(version,str) and re.fullmatch('[0-9.]{1,32}',version):tags['version']=version
        except (AttributeError,OSError,ValueError,plistlib.InvalidFileException):
            pass
    return tags


def main(argv=None, *, project=PROJECT, execution_root=None,runtime_profile=None):
    launch_start=time.monotonic()
    preparation_only=os.environ.get('BB_ARM_QA_PREPARATION_ONLY','0')
    if preparation_only not in('0','1'):
        raise ValueError('invalid QA preparation boundary selection')
    if preparation_only=='1':
        if runtime_profile is not None or execution_root is None:
            raise ValueError('preparation-only boundary requires an isolated development component')
        from bbcpu_launch import private,read
        code=private(execution_root);native=read(code/'NATIVE-METAL.json')
        if native.get('production')is not False or native.get('game_runtime')!='arm64':
            raise ValueError('preparation-only boundary requires an isolated development component')
    selected_cpu=os.environ.get('BB_CPU_BACKEND','fex')
    if selected_cpu not in('fex','bbcpu'):raise ValueError('unsupported selected CPU backend')
    argv = sys.argv[1:] if argv is None else argv
    if len(argv)<2:
        raise ValueError('expected original executable and native launcher arguments')
    if selected_cpu=='bbcpu' or (execution_root is not None and (Path(execution_root)/'FEX-COMPONENT.json').is_file()):
        print('CPU preparation planned: '+json.dumps(dict(backend=selected_cpu)),flush=True)
    executable, arguments = argv[0], argv[1:]
    gpu_start=time.monotonic()
    env, report = prepare_launch(executable, arguments, os.environ, project=project, execution_root=execution_root,runtime_profile=runtime_profile)
    gpu_end=time.monotonic()
    if _pending_signal:
        raise KeyboardInterrupt
    # Never emit the inherited environment: it may contain the original QA token.
    visible={k:report[k]for k in ('status','requested')if k in report}
    if report.get('local',{}).get('reason'):visible['reason']=report['local']['reason']
    if report.get('initial_local_work'):visible['initial_local_libraries']=report['initial_local_work']
    if 'game_pso'in report:visible['game_pso']=report['game_pso'].get('status')
    if 'fixed_helpers'in report:visible['fixed_helpers']=report['fixed_helpers'].get('status')
    publication=report.get('game_pso',{}).get('restart_schedule_published')
    if type(publication)is bool:visible['f3_schedule_published']=publication
    warm_publication=report.get('game_pso',{}).get('warm_schedule_published')
    if type(warm_publication)is bool:visible['warm_schedule_published']=warm_publication
    coverage=report.get('game_pso',{}).get('completion_coverage_counts')
    if isinstance(coverage,dict)and set(coverage)=={'required','scheduled_reused','native_hits','native_built'}and all(type(v)is int and v>=0 for v in coverage.values()):visible['completed_preparation']=coverage
    recovery=report.get('game_pso',{}).get('native_recovery')
    if isinstance(recovery,dict):visible['native_recovery']=recovery
    pso_delta=report.get('game_pso',{}).get('pso_delta')
    if isinstance(pso_delta,dict):visible['pso_delta']=pso_delta
    health=report.get('game_pso',{}).get('startup_health',{})
    if isinstance(health,dict)and set(health)=={'observations','coalesced','forced'}and all(type(v)is int and v>=0 for v in health.values()):visible['startup_health']=health
    static=report.get('game_pso',{}).get('scan',{}).get('automatic_static_inputs',{})
    view=static.get('source_view',{})
    counts={}
    for name,value in (('source',view.get('source_hashes')),('snapshot',view.get('snapshot_hashes')),('catalogue',static.get('source_hashes'))):
        if isinstance(value,dict):
            counts[name]={k:value[k]for k in('hashed_files','hashed_bytes','reused_files')if type(value.get(k))is int and value[k]>=0}
            if type(value.get('journal_reused'))is bool:counts[name]['journal_reused']=value['journal_reused']
    if counts:visible['incremental_inputs']=counts
    local=report.get('local',{})
    visible_local={k:local[k]for k in('built','skipped','reused_products','repaired_products','requests','request_tree_scans')if type(local.get(k))is int and local[k]>=0}
    if type(local.get('persistent_audit_reused'))is bool:visible_local['persistent_audit_reused']=local['persistent_audit_reused']
    if local.get('same_supervisor_reused')is True:visible_local['same_supervisor_reused']=True
    if local.get('unchanged_schedule_reused')is True:visible_local['unchanged_schedule_reused']=True
    if local.get('incremental_requests') is True:visible_local['incremental_requests']=True
    if isinstance(local.get('toolchain_registration'),dict):visible_local['toolchain_registration']=local['toolchain_registration']
    if visible_local:visible['local_libraries']=visible_local
    modules=report.get('game_pso',{}).get('scan',{}).get('automatic_modules',{})
    typed=modules.get('typed_companions',{}).get('counts',{})
    module_counts={k:typed[k]for k in('inventory_records','native_attempts','native_completed','verified_target_products','verified_target_reuses','verified_existing','required_target_keys','verified_required_products','initial_verified_required_products','unresolved_static_stage_records','verified_generic_target_coverage','native_validation_reuses','initial_verified_generic_target_coverage','required_total_target_keys','verified_required_target_coverage','unresolved_required_target_keys','typed_only_unresolved_target_keys','compatible_product_reuses','source_replay_attempts','source_replay_completed','source_inventory_attempts','source_inventory_completed','portable_source_candidates','source_inventory_hint_reuses','source_peer_index_reads','source_peer_metadata_bytes','source_peer_route_reads','source_peer_receipt_matches','source_peer_replay_attempts','source_peer_replay_completed')if type(typed.get(k))is int and typed[k]>=0}
    if modules.get('typed_companions',{}).get('historical_capture_inventory_skipped')is True:module_counts['historical_capture_inventory_skipped']=True
    if module_counts:visible['typed_modules']=module_counts
    # Generic/geometry work is a separate producer path. Typed native_attempts=0
    # must not hide generic compilation or invent zeroes on a bypassed phase.
    generic=modules.get('counts',{})
    generic_counts={k:generic[k]for k in('records','native_attempts','native_completed','verified_existing','invalid_existing','repaired_existing','exact_source_reuses','legacy_projection_reuses','geometry_recipes_ready')if type(generic.get(k))is int and generic[k]>=0}
    if generic_counts:visible['generic_modules']=generic_counts
    finished=modules.get('finished_module_reuse',{})
    finished_counts={k:finished[k]for k in('namespace_discoveries','index_reads','index_metadata_reuses','metadata_bytes','candidate_attempts','candidate_refusals','candidate_contract_refusals','verified_products','verified_generic','verified_geometry','same_phase_reuses','current_input_bytes','registered_products','history_queries','index_history_queries','validation_history_queries','direct_validation_reads','direct_validation_bytes','root_budget_deferred','candidate_budget_deferred','index_refusals','discovery_refusals')if type(finished.get(k))is int and finished[k]>=0}
    if finished_counts:visible['finished_module_reuse']=finished_counts
    if runtime_profile is not None:
        from launcher_runtime_profile import code_validation_work
        from gpu_candidate_identity import verification_work
        visible['startup_validation']=dict(package=runtime_profile.bundle.validation_work,
            code_digests=code_validation_work(),native_verifiers=verification_work(),**runtime_profile.preparation_work)
    print('Metal local preparation: '+json.dumps(visible,sort_keys=True),flush=True)
    if runtime_profile is not None:
        # Explicit temporary Shared-only metadata request, applied after all
        # preparation/identity work. Never changes compilation, saves or input.
        from texture_binding_request import apply as texture_diagnostic
        env, diagnostic = texture_diagnostic(env)
        if diagnostic is not None:
            print('Texture binding capture: '+json.dumps(diagnostic,sort_keys=True),flush=True)
    selected_cpu=env.get('BB_CPU_BACKEND','fex')
    if selected_cpu not in('fex','bbcpu'):raise ValueError('unsupported selected CPU backend')
    cpu_started=time.monotonic()
    if selected_cpu=='bbcpu':
        # All original image/resource/Metal/save/restart preparation stays
        # above. Admit the independent CPU execution role only at exec; no FEX
        # execution library is loaded by this path or used as its fallback.
        from bbcpu_launch import prepare as prepare_cpu
        executable,env,cpu_report=prepare_cpu(executable,arguments,env,stage=execution_root,project=project,**({'runtime_profile':runtime_profile}if runtime_profile is not None else{}))
        print('CPU local preparation: '+json.dumps(cpu_report,sort_keys=True),flush=True)
    elif execution_root is not None and (Path(execution_root)/'FEX-COMPONENT.json').is_file():
        from fex_launch import prepare as prepare_cpu
        game_report=report.get('game_pso',{})
        # GPU preparation can survive the menu patch change. FEX still uses
        # the exact CPU input and network selection for the replacement run.
        same_session=(game_report.get('status')=='same-supervisor-f3-schedule-reused'
                      and not game_report.get('offline_menu_patch_transition'))
        executable,env,cpu_report=prepare_cpu(executable,arguments,env,stage=execution_root,project=project,reuse_session=same_session,**({'runtime_profile':runtime_profile}if runtime_profile is not None else{}))
        print('CPU local preparation: '+json.dumps(cpu_report,sort_keys=True),flush=True)
        if (runtime_profile is not None and env.get('BB_ARM_IDLE_MAINTENANCE')=='1'
                and env.get('BB_QUICKLOAD_PENDING')!='1'):
            _remember_fex(runtime_profile,env,cpu_report)
    # This window ends before exec. It excludes Mod/image preparation,
    # native process startup and game loading. Never print tokens or argv.
    ended=time.monotonic()
    native=runtime_profile.bundle.native if runtime_profile is not None else {}
    revision=native.get('source_revision','')
    timing=dict(schema=1,pid=os.getpid(),parent=os.getppid(),backend=selected_cpu,
        revision=revision if isinstance(revision,str) and len(revision)==40 and all(c in '0123456789abcdef' for c in revision) else None,
        quickload=env.get('BB_QUICKLOAD_PENDING')=='1',online=env.get('BB_ONLINE')=='1',
        start_monotonic=launch_start,end_monotonic=ended,
        gpu_seconds=round(gpu_end-gpu_start,6),cpu_seconds=round(ended-cpu_started,6),
        final_wrapper_seconds=round(ended-launch_start,6),**_timing_identity(runtime_profile,env,report))
    print('ARM preparation timing: '+json.dumps(timing,sort_keys=True),flush=True)
    if preparation_only=='1':
        print('QA preparation boundary: '+json.dumps(dict(status='completed-before-execution',guest_started=False,original_executable=executable),sort_keys=True),flush=True)
        return
    os.execve(executable, [executable, *arguments], env)


def cli(*, project=None, execution_root=None,runtime_profile=None):
    global _pending_signal
    def interrupted(number, frame):
        global _pending_signal
        if _pending_signal:
            return
        _pending_signal=number
        # FixedRunner's finally reaps its owned compiler group before returning.
        raise KeyboardInterrupt
    previous={s:signal.signal(s,interrupted)for s in (signal.SIGTERM,signal.SIGINT)}
    try:
        if project is None and execution_root is None:
            main()
        else:
            main(project=PROJECT if project is None else project, execution_root=execution_root,**({'runtime_profile':runtime_profile}if runtime_profile is not None else{}))
    except KeyboardInterrupt:
        if not _pending_signal:raise SystemExit(130)
    except Exception as error:
        print('Metal local preparation failed: '+str(error), file=sys.stderr, flush=True)
        # Ordinary failure; never emit reserved original launcher restart codes.
        raise SystemExit(74)
    finally:
        for number,handler in previous.items():signal.signal(number,handler)
        if _pending_signal:
            number=_pending_signal
            signal.signal(number,signal.SIG_DFL)
            os.kill(os.getpid(),number)



# The idle child has no session authority. Only selectors for an exact,
# already exported FEX image survive a Play. Never persist argv or login data.
_FEX_SWITCHES = frozenset(('BB_ARM_RESOURCE_HOOKS','BB_ARM_EXTRA_HEAPS',
    'BB_ARM_EXTRA_HEAPS_FRESH','BB_ARM_PACKED_VENEERS','BB_GAME_MENU',
    'BB_GPU_LIFETIME','BB_LIFETIME_HEAP_HISTORY_PRIORITY',
    'BB_ARM_PAYLOAD_GATE','BB_ARM_RESOURCE_FAST','BB_ARM_RESOURCE_LEAF',
    'BB_ARM_HW_TSO','BB_ARM_RAW_PREWRITE','BB_ARM_ALLOW_NETWORK','BB_ONLINE',
    'BB_ARM_CPU_CODEMAP','BB_FREE_CHECK','BB_LABEL_TRAP','BB_GUEST_HOOK_TRAPS'))

def _remember_fex(profile,env,report):
    from launcher_game_catalog import digest,write_json
    from quick_restart_preparation import HEX64
    try:
        generation=Path(report['generation'])
        if (generation.parent!=profile.data_root/'fex-preparation'/'products-v2'
                or not HEX64.fullmatch(generation.name)):return
        flags={k:env[k] for k in _FEX_SWITCHES if env.get(k) in ('0','1')}
        body=dict(key=generation.name,flags=flags,schema=1)
        write_json(profile.work_root/'idle-fex.json',dict(body=body,sha256=digest(body)))
    except (OSError,ValueError,KeyError,TypeError):
        pass # Optional scheduling information never blocks Play.

def _idle_fex(profile,cpu,args,env,check):
    from quick_restart_preparation import _private_hint,HEX64
    from fex_launch import prepare
    hint=profile.work_root/'idle-fex.json'
    if not hint.exists():return dict(status='no-selection')
    job=_private_hint(hint,8192)['body']
    flags=job['flags']
    if (job['schema']!=1 or not HEX64.fullmatch(job['key']) or
            not isinstance(flags,dict) or set(flags)-_FEX_SWITCHES or
            any(v not in ('0','1')for v in flags.values())):
        raise ValueError('invalid idle selectors')
    stage=profile.bundle.stage
    child=profile.environment(dict(env,**flags))
    if flags.get('BB_ONLINE')=='1':
        # Compiler identity only. No login, endpoints, or guest execution.
        child.update(BB_NET_MODULE=str(stage/'bin/gpu-net/libbbnet.dylib'),BB_NET_BACKEND='thd')
    updated=0
    for i in range(8):
        check()
        _,_,rep=prepare(cpu,args,child,stage=stage,project=profile.work_root,
                        runtime_profile=profile,idle_key=job['key'])
        work=rep['capture_inventory']
        updated+=rep['processes']['compiler']
        if 'capacity' in work:return dict(status='capacity',batches=updated)
        if work.get('pending_legacy'):return dict(status='partial',batches=updated)
        if not work.get('pending_entries'):return dict(status='ready',batches=updated)
    return dict(status='partial',batches=updated)

def _idle_view(stage,env,work):
    """Only select an existing, sealed original Mod view. Never build one."""
    from quick_restart_preparation import _private_hint
    from image_preparation_products import mod_selection
    from launcher_runtime_profile import code_bytes,original_app0
    from startup_change_journal import unchanged
    from launcher_game_catalog import digest
    game=Path(env['BB_GAME_DIR']);data=Path(env['BB_DATA_DIR'])
    last=env.get('BB_CHINESE_TRANSLATION_DIR')if env.get('BB_CHINESE_SOURCE')=='community' else None
    enabled=env.get('BB_MODS_ENABLED','1')
    if enabled=='0' and not last:return game
    parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])['effective_sources']
    root=work/'mod-views-v1'
    if not root.is_dir() or root!=root.resolve(strict=True):raise ValueError('no original Mod view')
    # Recompute selection. Never take a path outside this launcher from a hint.
    import itertools
    for path in itertools.islice(root.glob('selection-*.json'),32):
        try:
            body=_private_hint(path,1024*1024)['body']
            binding,scope=mod_selection(game=game,mods=env['BB_MODS_DIR'],config=env['BB_MODS_CONFIG'],
                enabled=enabled,last=last,rules=parity['scripts/mods.py'],translation=body['binding']['translation'])
            if body['binding']!=binding or body['scope']!=scope or path.name!='selection-'+digest(binding)+'.json':continue
            view=game
            roots=body['source_roots']
            if not isinstance(roots,list)or not 0<len(roots)<=16:continue
            if body['view'] is not None:
                rel=Path(body['view'])
                if rel.is_absolute()or len(rel.parts)!=2 or '..'in rel.parts:continue
                view=root/'generations'/rel
                if view!=view.resolve(strict=True):continue
                original_app0(data,game,view)
                roots=sorted(set(roots+[str(view)]))
            if unchanged(body['journal'],roots):return view
        except (OSError,KeyError,TypeError,ValueError):continue
    raise ValueError('unconfirmed original Mod view')

def _idle_environment(stage,source):
    from launcher_runtime_profile import owned_dir
    data=owned_dir(source['BB_DATA_DIR'])
    # Match the four fixed host options in run_optimized.sh. All selectable
    # Metal options are supplied by the launcher's current OptimizedProfile.
    env={k:v for k,v in source.items() if k in (
        'HOME','PATH','TMPDIR','PYTHONHOME','PYTHONNOUSERSITE','PYTHONDONTWRITEBYTECODE',
        'BB_DATA_DIR','BB_CONFIG','BB_GAME_DIR','BB_MODS_DIR','BB_MODS_CONFIG','BB_MODS_ENABLED',
        'BB_CHINESE_SOURCE','BB_CHINESE_LANGUAGE','BB_CHINESE_TRANSLATION_DIR','BB_USER_DIR',
        'BB_LAYER_USE_CACHE','BB_GS_DEBUG','BB_GAME_MENU') or
        (k.startswith('BB_MTL_') and v in ('0','1') and not k.startswith(LOCAL_PREFIX)
         and not any(s in k for s in ('TOKEN','SECRET','KEYCHAIN','AUDIT','CAPTURE','FILE','LOG')))}
    env.update(BB_RENDERER='metal',BB_CPU_BACKEND='fex',BB_ARM_LAUNCHER_COMPAT='1',BB_ONLINE='0',
        BB_PC_MODEL='1',BB_GUEST_IN_PLACE='1',BB_LAYER_MEMORY='1',BB_GUEST_MEMORY='host',
        BB_GPU_USER_DIR=str(data/'gpu-cache/metal1'),BB_NATIVE_GPU='1',BB_METAL_ARM64='1',
        BB_GPU_PROCESS=str(stage/'bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu'),
        BB_QUICKSAVE_PYTHON=str(stage/'python/bin/python3'),
        BB_GPU_DEPS=str(stage/'deps-metal-arm64'),PYTHON=str(stage/'python/bin/python3'))
    return env

def _idle_run(stage,env,check,save):
    from launcher_runtime_profile import code_bundle,derive,WORK
    from qa_build_guard import require_no_games
    from launcher_game_catalog import directory
    import fcntl
    check();require_no_games()
    admitted=code_bundle(stage,env)
    if admitted is None:raise ValueError('packaged engine required')
    data=directory(env['BB_DATA_DIR']);work=directory(data/WORK);out=data/'out'
    cpu=stage/'bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal'
    if not cpu.is_file():cpu=stage/'bin/bb-probe-metal'
    def inputs(view):
        args=list(map(str,(out/'boot-linked.bin','--content-profile',out/'content.bin',
            '--patches',out/'patches.bin','--app0',view,'--user',env['BB_USER_DIR'],'--timeout','0')))
        return args,derive(stage,args,env,executable=cpu,admitted=admitted)
    lock=os.open(work,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        result=dict(schema=1,revision=admitted.native['source_revision'],gpu=[],fex=dict(status='waiting'))
        check();save(result)
        try:
            args,profile=inputs(_idle_view(stage,env,work))
            for i in range(12):
                check();require_no_games()
                started=time.monotonic()
                _,report=prepare_launch(cpu,args,env,execution_root=stage,runtime_profile=profile,idle=True)
                d=report.get('diagnostic',{})
                result['gpu'].append(dict(status=report['status'],reason=d.get('last_check'),
                    game=report.get('game_pso',{}).get('status'),seconds=round(time.monotonic()-started,3),
                    prior=d.get('history_recovery_pages_reused'),checked=d.get('history_recovery_pages_checked'),
                    paths=d.get('history_recovery_scan_paths')))
                save(result)
                if report['status']!='partial':break
                time.sleep(.15)
        except Exception as exc:
            result['gpu'].append(dict(status='deferred',error=type(exc).__name__))
        check();require_no_games()
        try:
            args,profile=inputs(env['BB_GAME_DIR'])
            result['fex']=_idle_fex(profile,cpu,args,env,check)
        except Exception as exc:
            result['fex']=dict(status='deferred',error=type(exc).__name__)
        save(result)
        return result
    finally:os.close(lock)

class _IdleBudget:
    """Allow stable warnings, stop on escalation, lock or new paging."""
    def __init__(self):
        from collections import deque
        self.history=deque()
        self.previous=None
    def pause(self,sample,now):
        pressure=sample['pressure']
        swap=sample['swap_mib']
        while self.history and now-self.history[0][0]>5:self.history.popleft()
        self.history.append((now,swap))
        rise=swap-min(value for _,value in self.history)
        prior,self.previous=self.previous,pressure
        return (sample['locked'] or pressure not in (1,2) or (prior==1 and pressure==2)
                or rise>=(128 if pressure==2 else 256))

def idle_main():
    """One cancellable maintenance cycle, parent owns the stdin writer."""
    import select,threading,_thread
    from native_observer import NativeObserver
    from launcher_game_catalog import write_json
    from launcher_runtime_profile import WORK
    stage=Path(__file__).resolve().parents[1]
    if Path.cwd()!=stage:return 64
    env=_idle_environment(stage,os.environ)
    work=Path(env['BB_DATA_DIR'])/WORK
    if not (Path(env['BB_DATA_DIR'])/'out/boot-linked.bin').is_file():return 0
    os.nice(10)
    observer=NativeObserver();done=threading.Event()
    parent=os.getppid();stop=[];budget=_IdleBudget()
    def reason():
        if parent<=1 or os.getppid()!=parent or select.select([0],[],[],0)[0]:return 'play-or-quit'
        s=observer.system()
        if budget.pause(s,time.monotonic()):return 'pressure'
    def check():
        if stop:raise KeyboardInterrupt
    def watch():
        while not done.wait(.12):
            try:why=reason()
            except Exception:why='observer'
            if why:
                stop.append(why)
                _thread.interrupt_main()
                return
    def save(result):
        check()
        write_json(work/'idle-maintenance.json',result)
    watcher=threading.Thread(target=watch,daemon=True)
    try:
        if reason():return 75
        watcher.start()
        result=_idle_run(stage,env,check,save)
        return 75 if (result['gpu'][-1]['status']=='partial' or result['fex']['status']=='partial') else 0
    except KeyboardInterrupt:return 75
    except Exception:return 1
    finally:
        done.set()
        if watcher.is_alive():watcher.join()
        observer.close()

if __name__ == '__main__':
    if sys.argv[1:]==['--idle-maintenance']:raise SystemExit(idle_main())
    cli()
