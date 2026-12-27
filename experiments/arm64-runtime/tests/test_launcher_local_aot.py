"""Original launcher exec/identity contracts; authored files, no game resources."""
from pathlib import Path
import hashlib, importlib.util, json, os, signal, subprocess, sys, tempfile, time, unittest

TOOLS = Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0, str(TOOLS))
from launcher_local_aot import prepare_launch


class Startup(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()/'prototype'
        self.root.mkdir()
        self.gpu = self.root/'state/gpu'; self.gpu.mkdir(parents=True)
        self.inputs = self.root/'state/inputs'; self.inputs.mkdir()
        self.backend = self.root/'backend'; self.backend.mkdir()
        (self.backend/'gpu').write_text('authored GPU code path; verifier mocked')
        for name in ['boot', 'content', 'patches', 'settings', 'runtime']:
            (self.inputs/name).write_text(name)
        self.args = [str(self.inputs/'boot'), '--content-profile', str(self.inputs/'content'),
                     '--patches', str(self.inputs/'patches'), '--app0', '/original/merged view',
                     '--user', '/original/normal save', '--timeout', '0', '--strict-imports']
        self.env = {'BB_CONFIG':str(self.inputs/'settings'), 'BB_RENDERER':'metal',
                    'BB_ARM_LAUNCHER_COMPAT':'1', 'BB_GPU_PROCESS':str(self.backend/'gpu'),
                    'BB_GPU_USER_DIR':str(self.gpu), 'BB_THD_TOKEN':'authored-secret',
                    'BB_ARM_RESTART_NONCE':'authored-nonce', 'BB_LANGUAGE':'11',
                    'BB_MTL_DIRECT_COPY':'1', 'BB_MTL_COMPILE_AUDIT':'1',
                    'BB_MTL_LOCAL_AOT_BUILD_ID':'old', 'BB_MTL_LOCAL_AOT_COHORT':'old'}
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def identity(self, **kw):
        self.calls.append(('identity', kw))
        token = hashlib.sha256(b''.join(Path(v).read_bytes() for v in kw['game_artifacts'].values())).hexdigest()
        return {'BB_MTL_ARCHIVE_COMPATIBILITY_ID':token}, {'token':token}

    def policy(self, **kw):
        self.calls.append(('policy', kw))
        return {'BB_MTL_LOCAL_AOT_MODE':'record'}, {'status':'record', 'builder_invoked':False}

    def run_prepare(self, *, policy=None, observe=None, env=None):
        return prepare_launch(str(self.inputs/'runtime'), self.args, env or self.env,
            project=self.root, archive_prepare=self.identity, local_prepare=policy or self.policy,
            observe=observe or (lambda:dict(locked=False, pressure=1, swap_mib=100)))

    def test_default_prepares_auto_and_preserves_original_contract(self):
        before = dict(self.env); original = list(self.args)
        env, report = self.run_prepare()
        self.assertEqual(self.calls[1][1]['mode'], 'auto')
        self.assertEqual(env['BB_THD_TOKEN'], self.env['BB_THD_TOKEN'])
        self.assertEqual(env['BB_ARM_RESTART_NONCE'], self.env['BB_ARM_RESTART_NONCE'])
        self.assertEqual(env['BB_LANGUAGE'], '11')
        self.assertNotIn('BB_MTL_LOCAL_AOT_BUILD_ID', env)
        self.assertNotIn('BB_MTL_LOCAL_AOT_COHORT', env)
        self.assertEqual(self.env, before); self.assertEqual(self.args, original)
        opts = self.calls[0][1]['options']
        self.assertEqual(opts, {'BB_MTL_DIRECT_COPY':'1'})
        self.assertNotIn('authored-secret', json.dumps(report))

    def test_final_cache_hit_does_not_hide_initial_library_compilation(self):
        calls=[]
        def libraries(**kw):
            calls.append(kw)
            return {},dict(status='prepared',built=2 if len(calls)==1 else 0,
                           skipped=1 if len(calls)==1 else 3,requests=3)
        _,result=prepare_launch(str(self.inputs/'runtime'),self.args,self.env,project=self.root,
            archive_prepare=self.identity,local_prepare=libraries,
            observe=lambda:dict(locked=False,pressure=1,swap_mib=100),
            fixed_helper_prepare=lambda **kw:({},dict(status='completed')),
            game_prepare=lambda **kw:dict(status='completed',preparation=dict(status='completed')))
        self.assertEqual(len(calls),2)
        self.assertEqual(result['initial_local_work'],dict(built=2,skipped=1,requests=3))
        self.assertEqual(result['local']['built'],0)
        self.assertEqual(result['local']['skipped'],3)

    def test_explicit_off_does_not_inspect_files_or_services(self):
        env = {'BB_MTL_LOCAL_AOT_MODE':'off'}
        def fail(**kw): raise AssertionError('off performed work')
        result, report = prepare_launch('/nonexistent', [], env, project=self.root,
            archive_prepare=fail, local_prepare=fail, observe=fail)
        self.assertEqual(report['status'], 'off'); self.assertEqual(result, env)

    def test_prior_child_capture_selection_is_not_inherited(self):
        env=dict(self.env,BB_FETCH_CAPTURE_ROOT='/old/root',BB_FETCH_CAPTURE_GAME_ROOT='/old/game')
        result,_=self.run_prepare(env=env)
        self.assertNotIn('BB_FETCH_CAPTURE_ROOT',result)
        self.assertNotIn('BB_FETCH_CAPTURE_GAME_ROOT',result)
        self.assertEqual(env['BB_FETCH_CAPTURE_ROOT'],'/old/root')

    def test_current_verified_capture_map_reaches_same_final_exec_environment(self):
        current={'BB_FETCH_CAPTURE_ROOT':str(self.gpu/'automatic-game-inputs/runtime'),
                 'BB_FETCH_CAPTURE_GAME_ROOT':'/current/selected game'}
        def prepared(**kw):return {'BB_MTL_LOCAL_AOT_MODE':'load'},{'status':'prepared'}
        def game(**kw):return dict(status='empty',capture_environment=current)
        result,_=prepare_launch(str(self.inputs/'runtime'),self.args,self.env,project=self.root,
            archive_prepare=self.identity,local_prepare=prepared,
            observe=lambda:dict(locked=False,pressure=1,swap_mib=100),game_prepare=game,
            fixed_helper_prepare=lambda **kw:({},dict(status='completed')))
        self.assertEqual({k:result[k]for k in current},current)
        self.assertEqual(result['BB_THD_TOKEN'],self.env['BB_THD_TOKEN'])

    def test_capture_phase_cannot_override_original_network_or_restart_environment(self):
        def prepared(**kw):return {},{'status':'prepared'}
        with self.assertRaisesRegex(ValueError,'unexpected runtime capture'):
            prepare_launch(str(self.inputs/'runtime'),self.args,self.env,project=self.root,
                archive_prepare=self.identity,local_prepare=prepared,
                observe=lambda:dict(locked=False,pressure=1,swap_mib=100),
                game_prepare=lambda **kw:dict(status='empty',capture_environment={'BB_THD_TOKEN':'replace'}),
                fixed_helper_prepare=lambda **kw:({},dict(status='completed')))

    def test_final_patch_changes_compatibility_cohort(self):
        _, a = self.run_prepare()
        (self.inputs/'patches').write_text('different actual patch payload')
        _, b = self.run_prepare()
        self.assertNotEqual(a['cohort'], b['cohort'])

    def test_does_not_select_or_create_save_directories(self):
        self.run_prepare()
        self.assertFalse((self.root/'savedata').exists())
        self.assertFalse(any('save' in k for k in self.calls[0][1]['game_artifacts']))

    def test_duplicate_original_options_rejected(self):
        self.args += ['--patches', str(self.inputs/'patches')]
        with self.assertRaises(ValueError): self.run_prepare()
        self.assertEqual(self.calls, [])

    def test_linked_boot_refused(self):
        link=self.inputs/'linked';link.symlink_to(self.inputs/'boot');self.args[0]=str(link)
        with self.assertRaises(ValueError): self.run_prepare()

    def test_formal_gpu_path_refused(self):
        self.env['BB_GPU_USER_DIR']=str(self.root)
        with self.assertRaises(ValueError): self.run_prepare()

    def test_warning_pressure_continues(self):
        _, report=self.run_prepare(observe=lambda:dict(locked=False,pressure=2,swap_mib=100))
        self.assertEqual(report['status'],'record')

    def test_lock_and_severe_pressure_do_not_start_builder(self):
        for sample in [dict(locked=True,pressure=1,swap_mib=100),dict(locked=False,pressure=4,swap_mib=100)]:
            self.calls.clear()
            with self.assertRaises(RuntimeError):self.run_prepare(observe=lambda:sample)
            self.assertEqual(self.calls,[])

    def test_total_swap_budget_survives_preparation_boundary(self):
        samples=iter([dict(locked=False,pressure=1,swap_mib=100),dict(locked=False,pressure=2,swap_mib=2149)])
        with self.assertRaises(RuntimeError):self.run_prepare(observe=lambda:next(samples))

    def test_toolchain_absence_is_visible_source_fallback(self):
        def missing(**kw):return {'BB_MTL_LOCAL_AOT_MODE':'record'}, {'status':'source-fallback','reason':'toolchain unavailable'}
        env,report=self.run_prepare(policy=missing)
        self.assertEqual(report['status'],'source-fallback')
        self.assertEqual(env['BB_MTL_LOCAL_AOT_MODE'],'record')

    def test_safety_stop_is_not_swallowed_as_source_fallback(self):
        def stopped(**kw):return {},{'status':'stopped'}
        with self.assertRaises(RuntimeError):self.run_prepare(policy=stopped)

    def test_exec_retains_arguments_signals_and_original_restart_statuses(self):
        # OFF isolates exec semantics from compiler/toolchain tests. The wrapper
        # must never translate 75/76 into its own meaning or leave a child shell.
        helper=TOOLS/'launcher_local_aot.py'
        for status in [0, 74, 75, 76, 134]:
            body='import sys,json; print(json.dumps(sys.argv[1:])); sys.exit('+str(status)+')'
            args=['-c',body,'space value','--user','unmodified path']
            env=dict(os.environ,BB_MTL_LOCAL_AOT_MODE='off')
            result=subprocess.run([sys.executable,str(helper),sys.executable,*args],
                                  env=env,capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode,status,result.stderr)
            self.assertEqual(json.loads(result.stdout.splitlines()[-1]),args[2:])

    def test_stop_during_preparation_reaps_owned_unresponsive_compiler(self):
        for number in [signal.SIGTERM,signal.SIGINT]:
            with self.subTest(number=number):
                pid_file=self.root/('compiler-'+str(number)+'.pid')
                child='import os,signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);open('+repr(str(pid_file))+',"w").write(str(os.getpid()));time.sleep(60)'
                bootstrap=('import sys;sys.path.insert(0,'+repr(str(TOOLS))+');'
                    'import launcher_local_aot as h,local_metal_builder as b;'
                    'from pathlib import Path;'
                    'Guard=type("Guard",(),{"check":lambda self,**kw:None});'
                    'h.prepare_launch=lambda *a,**kw:b.FixedRunner(Path('+repr(str(self.root))+')).run([sys.executable,"-c",'+repr(child)+'],60,Guard());'
                    'h.cli()')
                proc=subprocess.Popen([sys.executable,'-c',bootstrap,'ignored-native','authored-boot'],
                                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
                child_pid=None
                try:
                    deadline=time.monotonic()+5
                    while not pid_file.exists() and proc.poll()is None and time.monotonic()<deadline:time.sleep(.01)
                    self.assertTrue(pid_file.exists(),'owned fake compiler did not start')
                    child_pid=int(pid_file.read_text())
                    started=time.monotonic();os.kill(proc.pid,number)
                    stdout,stderr=proc.communicate(timeout=2.8)
                    self.assertEqual(proc.returncode,-number,stderr.decode())
                    self.assertLess(time.monotonic()-started,2.8)
                    with self.assertRaises(ProcessLookupError):os.kill(child_pid,0)
                finally:
                    if proc.poll()is None:proc.kill();proc.wait()
                    if child_pid is not None:
                        try:os.killpg(child_pid,signal.SIGKILL)
                        except ProcessLookupError:pass


    def test_packaged_code_root_can_move_without_moving_data(self):
        stage=Path(self.temp.name).resolve()/'Extracted QA stage'; stage.mkdir()
        cpu=stage/'cpu';cpu.write_text('authored CPU')
        gpu=stage/'gpu';gpu.write_text('authored GPU')
        env=dict(self.env,BB_GPU_PROCESS=str(gpu))
        result,report=prepare_launch(str(cpu),self.args,env,project=self.root,execution_root=stage,
            archive_prepare=self.identity,local_prepare=self.policy,
            observe=lambda:dict(locked=False,pressure=1,swap_mib=100))
        self.assertEqual(self.calls[0][1]['backend_root'],stage)
        self.assertEqual(self.calls[1][1]['gpu_root'],str(self.gpu))
        self.assertEqual(result['BB_GPU_USER_DIR'],str(self.gpu))

    def test_packaged_code_root_never_expands_data_root(self):
        stage=Path(self.temp.name).resolve()/'Stage';stage.mkdir()
        cpu=stage/'cpu';cpu.write_text('cpu');gpu=stage/'gpu';gpu.write_text('gpu')
        data=stage/'state/gpu';data.mkdir(parents=True)
        env=dict(self.env,BB_GPU_PROCESS=str(gpu),BB_GPU_USER_DIR=str(data))
        with self.assertRaises(ValueError):
            prepare_launch(str(cpu),self.args,env,project=self.root,execution_root=stage,
                archive_prepare=self.identity,local_prepare=self.policy,
                observe=lambda:dict(locked=False,pressure=1,swap_mib=100))
        self.assertEqual(self.calls,[])

    def test_unrelated_code_outside_declared_roots_refused(self):
        outside=Path(self.temp.name).resolve()/'outside';outside.write_text('cpu')
        with self.assertRaises(ValueError):
            prepare_launch(str(outside),self.args,self.env,project=self.root,
                archive_prepare=self.identity,local_prepare=self.policy,
                observe=lambda:dict(locked=False,pressure=1,swap_mib=100))
        self.assertEqual(self.calls,[])


    def test_fex_plan_precedes_metal_and_only_exists_for_selected_component(self):
        import contextlib, io
        from unittest.mock import patch
        import launcher_local_aot as h
        import fex_launch
        for selected in (False, True):
            marker = self.backend/'FEX-COMPONENT.json'
            if selected: marker.write_text('{}')
            output = io.StringIO()
            with patch.dict(h.os.environ, {'BB_CPU_BACKEND':'fex'}), \
                 patch.object(h, 'prepare_launch', return_value=({'BB_CPU_BACKEND':'fex'}, dict(status='prepared'))), \
                 patch.object(fex_launch, 'prepare', return_value=('author-native', {'BB_CPU_BACKEND':'fex'}, dict(backend='fex')) ) as cpu, \
                 patch.object(h.os, 'execve', side_effect=RuntimeError('author exec boundary')), \
                 contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, 'author exec boundary'):
                    h.main(['author-native','author-boot'], execution_root=self.backend)
            lines = output.getvalue().splitlines()
            if selected:
                self.assertEqual(json.loads(lines[0].split(': ',1)[1]), dict(backend='fex'))
                self.assertTrue(lines[0].startswith('CPU preparation planned: '))
                self.assertTrue(lines[1].startswith('Metal local preparation: '))
                self.assertTrue(lines[2].startswith('CPU local preparation: '))
                self.assertEqual(cpu.call_count, 1)
            else:
                self.assertFalse(any(x.startswith('CPU preparation planned: ') for x in lines))
                cpu.assert_not_called()

    def test_f3_missing_hint_uses_current_record_mode_without_preparation_workers(self):
        def record(**values):
            self.assertEqual(values['mode'],'record')
            return {'BB_MTL_LOCAL_AOT_MODE':'record'},dict(status='record',builder_invoked=False)
        def forbidden(**values): self.fail('unexpected F3 bulk preparation')
        env={**self.env,'BB_QUICKLOAD_PENDING':'1','BB_RESTART_SUPERVISED':'1',
             'BB_ONLINE':'0','BB_FETCH_CAPTURE_ROOT':'stale'}
        actual,report=prepare_launch(str(self.inputs/'runtime'),self.args,env,project=self.root,
            archive_prepare=self.identity,local_prepare=record,fixed_helper_prepare=forbidden,
            game_prepare=forbidden,observe=lambda:dict(locked=False,pressure=1,swap_mib=0))
        self.assertEqual(report['game_pso']['status'],'f3-runtime-source-fallback')
        self.assertNotIn('BB_FETCH_CAPTURE_ROOT',actual)
        self.assertNotIn('BB_MTL_LOCAL_AOT_BUILD_ID',actual)

    def test_gpu_warm_hit_still_runs_current_fex_admission_before_exec(self):
        import contextlib, io
        from unittest.mock import patch
        import launcher_local_aot as h
        import fex_launch
        (self.backend/'FEX-COMPONENT.json').write_text('{}')
        report=dict(status='prepared',game_pso=dict(status='unchanged-preparation-schedule-reused'))
        for refused in (False,True):
            with patch.dict(h.os.environ,{'BB_CPU_BACKEND':'fex'}), \
                 patch.object(h,'prepare_launch',return_value=({'BB_CPU_BACKEND':'fex'},report)), \
                 patch.object(fex_launch,'prepare',side_effect=ValueError('current CPU refused') if refused else None,
                     return_value=('current-CPU',{'BB_CPU_BACKEND':'fex'},dict(backend='fex')))as cpu, \
                 patch.object(h.os,'execve',side_effect=RuntimeError('author exec boundary'))as execute, \
                 contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(ValueError if refused else RuntimeError,'current CPU refused'if refused else'author exec boundary'):
                    h.main(['current-CPU','original-boot'],execution_root=self.backend)
                self.assertEqual(cpu.call_count,1)
                self.assertFalse(cpu.call_args.kwargs['reuse_session'])
                if refused:execute.assert_not_called()
                else:self.assertEqual(execute.call_args.args[0],'current-CPU')

    def test_main_reports_only_actual_nonsecret_incremental_counters(self):
        import contextlib,io
        from unittest.mock import patch
        import launcher_local_aot as h
        for present in (False,True):
            report=dict(status='prepared')
            if present:
                counts=dict(hashed_files=0,hashed_bytes=0,reused_files=123,journal_reused=True,token='must-not-log',negative=-1)
                report['game_pso']=dict(status='completed',scan=dict(automatic_static_inputs=dict(
                    source_hashes=counts,source_view=dict(source_hashes=counts,snapshot_hashes=counts))))
                report['game_pso']['scan']['automatic_modules']=dict(
                    counts=dict(native_attempts=203,native_completed=202,secret='must-not-log',invalid_existing=-1),
                    typed_companions=dict(counts=dict(native_attempts=0)),
                    finished_module_reuse=dict(verified_generic=12,verified_geometry=2,current_input_bytes=256,secret='must-not-log'))
            output=io.StringIO()
            with patch.object(h,'prepare_launch',return_value=({'SECRET_TOKEN':'must-not-log'},report)),patch.object(h.os,'execve',side_effect=RuntimeError('author exec boundary')),contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError,'author exec boundary'):h.main(['author-native','author-boot'])
            text=output.getvalue();self.assertNotIn('must-not-log',text)
            visible=json.loads(text.split('Metal local preparation: ',1)[1].splitlines()[0])
            if present:
                self.assertEqual(visible['generic_modules'],dict(native_attempts=203,native_completed=202))
                self.assertEqual(visible['typed_modules'],dict(native_attempts=0))
                self.assertEqual(visible['finished_module_reuse'],dict(verified_generic=12,verified_geometry=2,current_input_bytes=256))
                self.assertEqual(set(visible['incremental_inputs']),{'source','snapshot','catalogue'})
                for row in visible['incremental_inputs'].values():self.assertEqual(row,dict(hashed_files=0,hashed_bytes=0,reused_files=123,journal_reused=True))
            else:
                for key in ('incremental_inputs','generic_modules','typed_modules','finished_module_reuse'):self.assertNotIn(key,visible)


class PreparationBoundary(unittest.TestCase):
    def test_incomplete_warm_work_never_publishes_or_retries_a_full_build(self):
        from unittest.mock import Mock,patch
        from launcher_local_aot import _prepared
        import quick_restart_preparation as q
        for reason,expected in [('recovery-deferred','history-recovery-pending'),
                                ('pso-delta-deferred','pso-delta-pending'),
                                ('local-library-delta-pending','local-library-delta-pending')]:
            for idle in (False,True):
                env=dict(BB_GPU_USER_DIR='/gpu',BB_GPU_PROCESS='/cpu',BB_FETCH_CAPTURE_ROOT='stale')
                def lookup(**kw):
                    kw['diagnostic']['last_check']=reason
                    if not idle:kw['recovery_local'].update(BB_MTL_LOCAL_AOT_MODE='load')
                fail=Mock(side_effect=AssertionError('unexpected full preparation'))
                with self.subTest(reason=reason,idle=idle),patch.object(q,'binding',return_value={}),patch.object(
                        q,'prepared_warm',side_effect=lookup),patch.object(q,'publish') as publish:
                    out,report=_prepared('cpu',[],env,None,{},None,'auto',lambda **kw:({},dict(token='c')),
                        fail,lambda:dict(locked=False,pressure=1,swap_mib=0),None,None,fail,idle=idle)
                    self.assertEqual(report['game_pso']['status'],expected)
                    if idle:self.assertEqual(report['status'],'partial' if reason=='recovery-deferred' else 'unavailable')
                    else:
                        self.assertEqual(out['BB_MTL_LOCAL_AOT_MODE'],'load')
                        self.assertNotIn('BB_FETCH_CAPTURE_ROOT',out)
                        self.assertFalse(report['local']['builder_invoked'])
                    publish.assert_not_called()
                    fail.assert_not_called()

    def test_explicit_load_timeout_never_switches_to_record(self):
        from unittest.mock import Mock,patch
        from launcher_local_aot import _prepared
        import quick_restart_preparation as q
        env=dict(BB_GPU_USER_DIR='/gpu',BB_GPU_PROCESS='/cpu')
        def lookup(**kw):
            kw['diagnostic']['last_check']='local-library-delta-pending'
        fail=Mock(side_effect=AssertionError('unexpected recording fallback'))
        with patch.object(q,'binding',return_value={}),patch.object(q,'prepared_warm',side_effect=lookup):
            with self.assertRaisesRegex(RuntimeError,'explicit local Metal preparation stopped'):
                _prepared('cpu',[],env,None,{},None,'load',lambda **kw:({},dict(token='c')),
                    fail,lambda:dict(locked=False,pressure=1,swap_mib=0),None,None,fail)

    def test_isolated_boundary_runs_CPU_preparation_but_never_executes_guest(self):
        import contextlib,io
        from unittest.mock import patch
        import launcher_local_aot as h
        import fex_launch
        with tempfile.TemporaryDirectory(dir='/private/tmp') as raw:
            stage=Path(raw)/'stage';stage.mkdir();(stage/'NATIVE-METAL.json').write_text(json.dumps(dict(production=False,game_runtime='arm64')));(stage/'FEX-COMPONENT.json').write_text('{}')
            output=io.StringIO()
            with patch.dict(os.environ,{'BB_ARM_QA_PREPARATION_ONLY':'1','BB_CPU_BACKEND':'fex'}),patch.object(h,'prepare_launch',return_value=({'BB_CPU_BACKEND':'fex'},dict(status='prepared'))),patch.object(fex_launch,'prepare',return_value=('current-CPU',{},dict(backend='fex')))as cpu,patch.object(h.os,'execve')as execute,contextlib.redirect_stdout(output):
                h.main(['original-CPU','original-boot'],execution_root=stage)
                cpu.assert_called_once();execute.assert_not_called()
            lines=output.getvalue().splitlines();self.assertTrue(lines[-3].startswith('CPU local preparation: '))
            self.assertTrue(lines[-2].startswith('ARM preparation timing: '))
            timing=json.loads(lines[-2].split(': ',1)[1])
            self.assertGreaterEqual(timing['final_wrapper_seconds']+.000002,timing['cpu_seconds']+timing['gpu_seconds'])
            self.assertAlmostEqual(timing['end_monotonic']-timing['start_monotonic'],timing['final_wrapper_seconds'],places=5)
            event=json.loads(lines[-1].split(': ',1)[1]);self.assertEqual(event['original_executable'],'current-CPU');self.assertFalse(event['guest_started'])
    def test_formal_or_unscoped_boundary_is_refused_before_preparation(self):
        from unittest.mock import patch
        import launcher_local_aot as h
        with patch.dict(os.environ,{'BB_ARM_QA_PREPARATION_ONLY':'1'}),patch.object(h,'prepare_launch')as prepare:
            for kw in ({},{'execution_root':'/not-used','runtime_profile':object()}):
                with self.subTest(kw=kw),self.assertRaisesRegex(ValueError,'isolated development'):h.main(['CPU','boot'],**kw)
            prepare.assert_not_called()
        with tempfile.TemporaryDirectory(dir='/private/tmp') as raw:
            stage=Path(raw);(stage/'NATIVE-METAL.json').write_text(json.dumps(dict(production=True,game_runtime='fex-arm64')))
            with patch.dict(os.environ,{'BB_ARM_QA_PREPARATION_ONLY':'1'}),patch.object(h,'prepare_launch')as prepare:
                with self.assertRaisesRegex(ValueError,'isolated development'):h.main(['CPU','boot'],execution_root=stage)
                prepare.assert_not_called()

if __name__=='__main__':unittest.main()
