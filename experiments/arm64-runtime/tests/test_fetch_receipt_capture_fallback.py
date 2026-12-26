"""Real receipt publisher + full Python prepare path; no native/game/build."""
from pathlib import Path
import contextlib,io,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import prepare_fetch_capture_receipt as p
import test_launcher_game_pso_automatic as automatic
from test_fetch_compile_producer import fixture
from test_game_shader_catalog import sfo

class CaptureFallback(unittest.TestCase):
 def setup_capture(self):
  f=automatic.Entry();f.setUp();self.addCleanup(f.tearDown);backend=f.stage/'library';backend.write_bytes(b'original authored backend');args=fixture(f.root,backend)
  source=f.component['source_root'];(source/'shader_recompiler').mkdir(parents=True);original=Path(p.__file__).resolve().parents[1]/'vendor/metal_api/shadps4/shader_recompiler/runtime_info.h';(source/'shader_recompiler/runtime_info.h').write_bytes(original.read_bytes())
  f.component['automatic_capture_schema']=1;capture=f.gpu/('automatic-game-inputs/runtime-'+'b'*64);capture.mkdir(mode=0o700,parents=True);data=p.receipt(**args,runtime_source_root=source)[0];p.publish(capture,data);backend.write_bytes(b'changed actual authored backend')
  context=dict(game_root=args['game_root'],catalog=args['catalog'],index=args['index'],report=dict(status='authored'),capture_root=capture)
  return f,args,capture,data,context
 def prepare(self,f,context,**kwargs):
  with contextlib.redirect_stdout(io.StringIO()):return f.prepare(prepared_inputs=context,capture_configure=p.configure_capture,**kwargs)
 def test_bad_old_receipt_does_not_block_normal_module_path_or_lend_capture_root(self):
  f,args,capture,data,context=self.setup_capture();bad=b'original damaged receipt bytes';(capture/p.RECEIPT).write_bytes(bad);calls=[]
  def normal_modules(current,**kwargs):calls.append(dict(current));return dict(status='prepared',geometry_resolver=None)
  result=self.prepare(f,context,module_prepare=normal_modules);self.assertEqual(result['status'],'empty');self.assertEqual(result['capture_environment'],{});self.assertEqual(len(calls),1);self.assertNotIn('capture_root',calls[0]);self.assertNotIn('capture_root',context);self.assertEqual((capture/p.RECEIPT).read_bytes(),bad)
  report=result['scan']['automatic_runtime_capture'];self.assertEqual(report['status'],'unavailable');self.assertTrue(report['original_preserved']);self.assertEqual(report['reason'],'original-receipt-publication-refused')
 def test_missing_old_marker_is_not_fabricated_and_preparation_continues(self):
  f,args,capture,data,context=self.setup_capture();(capture/p.MARKER_NAME).unlink();calls=[]
  def normal_modules(current,**kwargs):calls.append(current.copy());return dict(status='prepared',geometry_resolver=None)
  result=self.prepare(f,context,module_prepare=normal_modules);self.assertEqual(result['status'],'empty');self.assertEqual(result['capture_environment'],{});self.assertNotIn('capture_root',calls[0]);self.assertFalse((capture/p.MARKER_NAME).exists());self.assertEqual((capture/p.RECEIPT).read_bytes(),data)
 def test_current_configured_capture_is_the_only_typed_root(self):
  f,args,capture,data,context=self.setup_capture();calls=[]
  def modules(current,**kwargs):calls.append(current.copy());return dict(status='prepared',geometry_resolver=None)
  result=self.prepare(f,context,module_prepare=modules);self.assertEqual(calls[0]['capture_root'],capture);self.assertEqual(result['capture_environment'],{'BB_FETCH_CAPTURE_ROOT':str(capture),'BB_FETCH_CAPTURE_GAME_ROOT':str(args['game_root'])})
 def test_mismatched_configured_binding_cannot_lend_stale_root_or_environment(self):
  f,args,capture,data,context=self.setup_capture();calls=[]
  def modules(current,**kwargs):calls.append(current.copy());return dict(status='prepared',geometry_resolver=None)
  def wrong(**kw):return dict(status='configured',capture_environment={'BB_FETCH_CAPTURE_ROOT':str(capture/'wrong'),'BB_FETCH_CAPTURE_GAME_ROOT':str(args['game_root'])})
  with contextlib.redirect_stdout(io.StringIO()):result=f.prepare(prepared_inputs=context,capture_configure=wrong,module_prepare=modules)
  self.assertEqual(result['capture_environment'],{});self.assertNotIn('capture_root',calls[0]);self.assertEqual((capture/p.RECEIPT).read_bytes(),data)
 def test_real_game_validation_error_is_not_swallowed_or_marked_local_refusal(self):
  f,args,capture,data,context=self.setup_capture();(args['game_root']/'sce_sys/param.sfo').write_bytes(sfo('01.00'))
  with self.assertRaises(ValueError)as caught:self.prepare(f,context)
  self.assertNotIsInstance(caught.exception,p.PublicationRefused);self.assertEqual((capture/p.RECEIPT).read_bytes(),data)
if __name__=='__main__':unittest.main()
