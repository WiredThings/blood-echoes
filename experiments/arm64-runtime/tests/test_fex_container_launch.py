"""Preparation scheduling and packaging controls; no native code execution."""
from pathlib import Path
import hashlib,json,os,struct,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_launch as launch
import fex_component as component
import fex_container as container
import prepare_local_aot_stage as stage_tool
import test_fex_launch as launch_fixture
import test_formal_fex_preparation as formal_fixture


def authored_directory(root,key):
    # Actual storage format with authored opaque bytes. This does not purport
    # to be a compiled FXCC object or substitute for native execution controls.
    native=b'N'*8192;digest=hashlib.sha256(native).digest();seeds=hashlib.sha256(b'authored seeds').digest()
    (root/('shard-'+seeds.hex()+'.becc')).write_bytes(native)
    raw=struct.pack('<8sQ32sQQQ',b'BFXDIR03',16384,bytes.fromhex(key),1,2,0)
    raw+=struct.pack('<QQ32s32sQ32sQ',len(native),4096,digest,seeds,0,bytes(32),0)
    raw+=struct.pack('<QQQQ',0,0,4096,0);raw+=hashlib.sha256(raw).digest();(root/'directory.bin').write_bytes(raw)


class Containers(unittest.TestCase):
    setUp=launch_fixture.Launch.setUp
    tearDown=launch_fixture.Launch.tearDown
    prepare=launch_fixture.Launch.prepare
    def child(self,argv,**kw):
        result=launch_fixture.Launch.child(self,argv,**kw)
        if'BB_FEX_PREPARE_PLAN'in kw['env']:authored_directory(Path(kw['env']['BB_FEX_CACHE_DIRECTORY']),self.key)
        return result
    def declare(self,value):
        self.doc['storage_schema']=value;(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
    def test_legacy_reader_does_not_attempt_optional_storage(self):
        with patch.object(launch,'prepare_container',side_effect=AssertionError('unsupported reader')):
            _,_,cold=self.prepare();_,_,warm=self.prepare()
        self.assertEqual(cold['containers'],dict(schema=0,status='legacy'));self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0))
        self.assertFalse((Path(cold['generation'])/container.INDEX_NAME).exists())
    def test_declared_reader_adopts_explicit_pack_without_rewriting_original_generation(self):
        self.declare(1);_,env,cold=self.prepare();generation=Path(cold['generation']);ready=(generation/'ready.json').read_bytes();native=(generation/'directory.bin').read_bytes()
        self.assertEqual(cold['containers']['status'],'deferred');self.assertEqual(cold['containers']['source_reads'],0)
        packed=container.prepare(generation,key=self.key,directory_receipt=json.loads(ready)['index'])
        self.assertEqual(packed['status'],'packed');self.assertEqual(packed['source_reads'],1)
        self.assertEqual(env['BB_FEX_CACHE_DIRECTORY'],str(generation));_,_,warm=self.prepare()
        self.assertEqual(warm['containers']['status'],'reused');self.assertEqual(warm['containers']['source_reads'],0)
        self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(warm['generation'],cold['generation'])
        self.assertEqual((generation/'ready.json').read_bytes(),ready);self.assertEqual((generation/'directory.bin').read_bytes(),native)
    def test_storage_support_upgrade_never_recompiles_native_products(self):
        _,_,before=self.prepare();self.declare(1);_,_,after=self.prepare()
        self.assertEqual(after['generation'],before['generation']);self.assertEqual(after['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(after['containers']['status'],'deferred')
    def test_F3_defers_first_copy_then_reuses_maintenance_publication(self):
        _,_,old=self.prepare();self.declare(1)
        def f3():return launch.prepare(self.stage/'bb-game-arm64',self.arguments,self.env,stage=self.stage,project=self.project,runner=self.child,reuse_session=True)
        _,_,first=f3();self.assertTrue(first['capture_deferred']);self.assertEqual(first['containers']['status'],'deferred')
        self.assertFalse((Path(old['generation'])/container.INDEX_NAME).exists())
        _,_,ordinary=self.prepare();self.assertEqual(ordinary['containers']['status'],'deferred')
        root=Path(old['generation'])
        container.prepare(root,key=self.key,directory_receipt=json.loads((root/'ready.json').read_text())['index'])
        _,_,repeat=f3();self.assertEqual(repeat['containers']['status'],'reused');self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0))
    def test_offline_transition_without_cpu_session_reuse_does_not_pack(self):
        _,_,cold=self.prepare()
        self.declare(1)
        self.env.update(BB_QUICKLOAD_PENDING='1',BB_ONLINE='0',BB_RESTART_SUPERVISED='1')
        _,env,report=self.prepare()
        self.assertFalse(report['same_supervisor_reused'])
        self.assertEqual(report['containers']['status'],'deferred')
        self.assertEqual(report['containers']['copied_bytes'],0)
        self.assertFalse((Path(cold['generation'])/container.INDEX_NAME).exists())
        self.assertEqual(env['BB_FEX_CACHE_DIRECTORY'],cold['generation'])

    def test_quickload_with_incomplete_producer_hint_defers_to_native(self):
        self.declare(1);_,_,cold=self.prepare()
        ready=Path(cold['generation'])/'ready.json'
        body=json.loads(ready.read_text());del body['producer'];ready.write_text(json.dumps(body))
        self.env['BB_QUICKLOAD_PENDING']='1'
        _,_,report=self.prepare()
        self.assertEqual(report['producer'],{})
        self.assertEqual(report['containers']['status'],'deferred')
        self.assertEqual(json.loads(ready.read_text()),body)

    def test_optional_envelope_failure_keeps_original_runtime_and_reports_reason(self):
        self.declare(1)
        with patch.object(launch,'prepare_container',side_effect=OSError('authored disk full')):exe,env,report=self.prepare()
        self.assertEqual(exe,str(self.stage/'bb-game-arm64'));self.assertEqual(env['BB_FEX_CACHE_DIRECTORY'],report['generation'])
        self.assertEqual(report['containers']['status'],'unavailable');self.assertIn('disk full',report['containers']['reason'])
        _,_,retry=self.prepare();self.assertEqual(retry['containers']['status'],'deferred');self.assertEqual(retry['processes'],dict(export=0,scanner=0,compiler=0))
    def test_guard_exceptions_are_not_silently_treated_as_optional_failures(self):
        self.declare(1)
        with patch.object(launch,'prepare_container',side_effect=RuntimeError('QA guard stop')):
            with self.assertRaisesRegex(RuntimeError,'QA guard stop'):self.prepare()
    def test_bad_storage_declaration_refuses_before_any_producer(self):
        for value in (True,False,2,-1,'1'):
            self.declare(value)
            with self.assertRaisesRegex(ValueError,'unsupported FEX storage schema'):self.prepare()
        self.assertFalse(self.calls)
    def test_move_retains_container_and_no_preparation_workers(self):
        self.declare(1);_,_,old=self.prepare()
        root=Path(old['generation'])
        container.prepare(root,key=self.key,directory_receipt=json.loads((root/'ready.json').read_text())['index'])
        moved=self.project/'moved-stage';self.stage.rename(moved);self.stage=moved
        _,_,repeat=self.prepare();self.assertEqual(repeat['generation'],old['generation']);self.assertEqual(repeat['containers']['status'],'reused');self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0))


class FormalContainers(unittest.TestCase):
    def test_formal_scope_has_same_storage_path_and_preserves_user_data(self):
        case=formal_fixture.FormalFex();case.setUp();self.addCleanup(case.tearDown)
        def child(argv,**kw):
            result=launch_fixture.Launch.child(case,argv,**kw)
            if 'BB_FEX_PREPARE_PLAN'in kw['env']:authored_directory(Path(kw['env']['BB_FEX_CACHE_DIRECTORY']),case.key)
            return result
        case.child=child;case.doc['storage_schema']=1
        (case.stage/'FEX-COMPONENT.json').write_text(json.dumps(case.doc));case.native['fex_component_sha256']=stage_tool.sha(case.stage/'FEX-COMPONENT.json');case.write_manifests()
        _,_,cold=case.prepare();_,_,warm=case.prepare()
        self.assertTrue(Path(cold['generation']).is_relative_to(case.data/'fex-preparation'));self.assertEqual(cold['containers']['status'],'deferred');self.assertEqual(warm['containers']['status'],'deferred')
        self.assertEqual((case.user/'keep').read_bytes(),b'author progress never read by preparation')

if __name__=='__main__':unittest.main()
