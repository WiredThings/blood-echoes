"""Admitted formal roles on ordinary local paths, no native game execution."""
from pathlib import Path
import copy,json,os,sys,unittest
from unittest.mock import patch
from test_formal_runtime_profile import Formal
from test_fex_launch import Launch
import fex_launch as launch
import fex_component as kit
import prepare_local_aot_stage as stage_tool

class FormalFex(Formal):
 def setUp(self):
  super().setUp()
  scanner=self.stage/kit.SCANNER;scanner.parent.mkdir(parents=True);scanner.write_bytes(b'author decoder')
  deps={}
  with patch.object(kit,'capabilities',return_value=dict(preparation_policy=1,storage_schema=0)):self.doc=kit.declaration(self.stage,deps)
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  self.native.update(fex_preparation='auto',fex_component_sha256=stage_tool.sha(self.stage/'FEX-COMPONENT.json'))
  self.native['frozen_runtime'][kit.SCANNER]=stage_tool.sha(scanner);self.write_manifests()
  self.out=self.data/'out';(self.out/'eboot.elf').write_bytes(b'author original ELF')
  self.calls=[];self.key='12'*32
  self.env.update(BB_CPU_BACKEND='fex',BB_THD_TOKEN='private-token')
 child=Launch.child
 def prepare(self,**kw):
  scope=self.scope()
  return launch.prepare(self.stage/kit.CPU[0],self.args,self.env,stage=self.stage,project=scope.work_root,runner=self.child,runtime_profile=scope,**kw)
 def publish_host_contract(self,**change):
  host='bin/gpu-metal/libbbgpu.dylib'
  self.doc['host_export_contract']=dict(schema=1,kind='normal-host-export-compatibility-v1',
   host_library_sha256=stage_tool.sha(self.stage/host),compilation_domain='ab'*32,**change)
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  self.native['fex_component_sha256']=stage_tool.sha(self.stage/'FEX-COMPONENT.json');self.write_manifests()
 def test_formal_host_signing_compatibility_keeps_actual_admission_and_original_native_generation(self):
  self.publish_host_contract();_,_,first=self.prepare()
  host='bin/gpu-metal/libbbgpu.dylib';(self.stage/host).write_bytes(b'changed actual admitted host signing')
  self.native['frozen_runtime'][host]=stage_tool.sha(self.stage/host);self.publish_host_contract()
  _,_,again=self.prepare();self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertEqual(again['generation'],first['generation']);self.assertEqual((self.user/'keep').read_bytes(),b'author progress never read by preparation')
 def test_formal_host_contract_wrong_actual_role_is_rejected_before_producer(self):
  self.publish_host_contract();self.doc['host_export_contract']['host_library_sha256']='00'*32
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc));self.native['fex_component_sha256']=stage_tool.sha(self.stage/'FEX-COMPONENT.json');self.write_manifests()
  with self.assertRaisesRegex(ValueError,'differs from actual host'):self.prepare()
  self.assertFalse(self.calls)
 def test_formal_preparation_uses_existing_roles_and_warm_reuses(self):
  _,env,cold=self.prepare();self.assertEqual(cold['processes'],dict(export=1,scanner=1,compiler=1))
  self.assertTrue(Path(cold['generation']).is_relative_to(self.data/'fex-preparation'))
  _,_,warm=self.prepare();self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertEqual(env['BB_THD_TOKEN'],'private-token');self.assertEqual((self.user/'keep').read_bytes(),b'author progress never read by preparation')
 def test_f3_reuses_index_then_ordinary_handles_new_capture(self):
  _,_,first=self.prepare();root=Path(first['generation'])
  (root/'cpu-code-777.map').write_bytes(b'not a real map; ordinary captures reject explicitly')
  _,_,f3=self.prepare(reuse_session=True);self.assertTrue(f3['capture_deferred']);self.assertEqual(f3['processes'],dict(export=0,scanner=0,compiler=0))
  _,_,normal=self.prepare();self.assertFalse(normal['capture_deferred']);self.assertEqual(normal['processes']['compiler'],0)
 def test_f3_does_not_bypass_index_corruption_or_repair(self):
  _,_,first=self.prepare();root=Path(first['generation']);(root/'directory.bin').write_bytes(b'corrupt')
  _,_,repaired=self.prepare(reuse_session=True);self.assertEqual(repaired['processes']['compiler'],1)
  (root/'repair-requests.bin').write_bytes(b'12345678');_,_,again=self.prepare(reuse_session=True);self.assertEqual(again['processes']['compiler'],1)
 def test_online_to_never_prepared_offline_defers_capture_and_compilation(self):
  self.capture_layout=1
  self.env.update(BB_ONLINE='1',BB_ARM_ALLOW_NETWORK='1',BB_NET_MODULE=str(self.stage/'bin/gpu-net/libbbnet.dylib'))
  _,_,online=self.prepare()
  self.key='34'*32
  self.env.update(BB_ONLINE='0',BB_QUICKLOAD_PENDING='1',BB_RESTART_SUPERVISED='1',BB_ARM_ALLOW_NETWORK='0')
  for name in ('BB_NET_MODULE','BB_THD_TOKEN'):self.env.pop(name,None)
  (self.out/'patches.bin').write_bytes(b'offline image')
  with patch.object(launch,'observed_captures',side_effect=AssertionError('capture search on F3')):
   _,env,f3=self.prepare()
  self.assertNotEqual(f3['generation'],online['generation'])
  self.assertEqual(f3['processes'],dict(export=1,scanner=0,compiler=0))
  self.assertEqual(f3['preparation_state'],'runtime-admission-only')
  self.assertNotIn('BB_THD_TOKEN',env)
  self.assertTrue(f3['capture_deferred'])
  root=Path(f3['generation']);self.assertFalse((root/'ready.json').exists())
  self.assertEqual(Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']).name,self.key)
  self.assertEqual(env['BB_FEX_CACHE_DIRECTORY'],str(root))
  self.env.pop('BB_QUICKLOAD_PENDING')
  _,_,ordinary=self.prepare()
  self.assertEqual(ordinary['processes'],dict(export=0,scanner=1,compiler=1))
  self.assertEqual(ordinary['generation'],f3['generation'])
 def test_quickload_does_not_ack_repairs_or_depend_on_scan_registration(self):
  _,_,cold=self.prepare();root=Path(cold['generation'])
  (root/'scan/completed.json').unlink()
  pending=root/'repair-requests.bin';pending.write_bytes(b'12345678')
  original=(root/'ready.json').read_bytes()
  self.env.update(BB_QUICKLOAD_PENDING='1',BB_RESTART_SUPERVISED='1',BB_ONLINE='0')
  _,_,f3=self.prepare()
  self.assertEqual(f3['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertEqual(pending.read_bytes(),b'12345678')
  self.assertEqual(original,(root/'ready.json').read_bytes())
 def test_online_input_uses_actual_network_module_and_switch_back(self):
  self.prepare();self.env.update(BB_ONLINE='1',BB_ARM_ALLOW_NETWORK='1',BB_NET_MODULE=str(self.stage/'bin/gpu-net/libbbnet.dylib'))
  self.key='14'*32;_,_,online=self.prepare();self.assertTrue(online['effective_exported'])
  self.env['BB_ONLINE']='0';self.key='12'*32;_,_,offline=self.prepare();self.assertFalse(offline['effective_exported'])
 def test_online_default_gate_matches_native_policy_and_records_module(self):
  self.env.update(BB_ONLINE='1',BB_NET_MODULE=str(self.stage/'bin/gpu-net/libbbnet.dylib'))
  self.env.pop('BB_ARM_ALLOW_NETWORK',None);self.prepare()
  registrations=list((self.data/'fex-preparation/effective').glob('*.json'))
  docs=[json.loads(path.read_text())for path in registrations if path.name!='input-register.json']
  self.assertEqual(len(docs),1);self.assertTrue(docs[0]['context']['network_enabled'])
  module=self.stage/'bin/gpu-net/libbbnet.dylib'
  self.assertIn(['component','bin/gpu-net/libbbnet.dylib',stage_tool.sha(module)],docs[0]['inputs'])
  self.env['BB_ARM_ALLOW_NETWORK']='0';_,_,disabled=self.prepare();self.assertTrue(disabled['effective_exported'])
 def test_actual_formal_component_cannot_use_private_scope(self):
  with self.assertRaises(ValueError):launch.component(self.stage)
 def test_formal_package_move_keeps_export_and_original_cache_root(self):
  _,_,first=self.prepare();old=self.app;new=self.root/'Moved Blood Echoes.app';old.rename(new);self.app=new;self.stage=new/'Contents/Resources/bbport'
  self.env['BB_GPU_PROCESS']=str(self.stage/'bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu')
  _,_,repeat=self.prepare();self.assertFalse(old.exists());self.assertEqual(repeat['generation'],first['generation']);self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertEqual((self.user/'keep').read_bytes(),b'author progress never read by preparation');self.assertEqual((self.base/'old-cache').read_bytes(),b'keep old cache')
 def test_formal_online_package_move_keeps_actual_network_module_identity(self):
  self.env.update(BB_ONLINE='1',BB_NET_MODULE=str(self.stage/'bin/gpu-net/libbbnet.dylib'))
  _,_,first=self.prepare();new=self.root/'Moved Blood Echoes.app';self.app.rename(new);self.app=new;self.stage=new/'Contents/Resources/bbport'
  self.env.update(BB_GPU_PROCESS=str(self.stage/'bin/Bloodborne Metal.app/Contents/MacOS/bb-gpu'),BB_NET_MODULE=str(self.stage/'bin/gpu-net/libbbnet.dylib'))
  _,_,repeat=self.prepare();self.assertEqual(repeat['generation'],first['generation']);self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0))
 def test_descriptor_tamper_and_unknown_role_rejected(self):
  self.doc['scanner']['path']='bin/other';(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  self.native['fex_component_sha256']=stage_tool.sha(self.stage/'FEX-COMPONENT.json');self.write_manifests()
  with self.assertRaisesRegex(ValueError,'role path mismatch'):self.scope()
 def test_formal_effective_directory_link_is_refused_before_write(self):
  root=self.data/'fex-preparation';root.mkdir();(root/'effective').symlink_to(self.user,target_is_directory=True)
  with self.assertRaises(ValueError):self.prepare()
  self.assertEqual(list(self.user.iterdir()),[self.user/'keep'])
 def test_formal_preparation_progress_overlap_refused(self):
  self.args[self.args.index('--user')+1]=str(self.data/'fex-preparation')
  with self.assertRaises(ValueError):self.prepare()

if __name__=='__main__':unittest.main()
