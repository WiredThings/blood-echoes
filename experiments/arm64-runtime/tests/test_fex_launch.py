import hashlib,json,os,struct,subprocess,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_launch as launch
from unittest.mock import patch

class Launch(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='fex-launch-',dir='/private/tmp');self.project=Path(self.temp.name);self.stage=self.project/'stage';self.stage.mkdir()
  self.data=self.project/'state/case';self.out=self.data/'out';self.out.mkdir(parents=True)
  for name in('boot-linked.bin','eboot.elf','patches.bin'):(self.out/name).write_bytes(name.encode())
  self.doc=dict(schema=1,backend='fex',development_only=True,runtime_dependencies={})
  for role,name in(('cpu','bb-game-arm64'),('scanner','bbcpu-scan')):
   (self.stage/name).write_bytes(name.encode());self.doc[role]=dict(path=name,sha256=launch.sha(self.stage/name))
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc));(self.stage/'NATIVE-METAL.json').write_text(json.dumps(dict(game_runtime='arm64',production=False,frozen_runtime={self.doc[role]['path']:self.doc[role]['sha256']for role in('cpu','scanner')})))
  self.env=dict(BB_CPU_BACKEND='fex',BB_DATA_DIR=str(self.data),BB_THD_TOKEN='private-token',BB_QUICKSAVE='1',BB_RESTART_NONCE='original-supervisor');self.arguments=[str(self.out/'boot-linked.bin'),'--patches',str(self.out/'patches.bin')];self.calls=[];self.key='12'*32
 def tearDown(self):self.temp.cleanup()
 def child(self,argv,**kw):
  self.calls.append((argv,kw['env']));self.assertNotIn('BB_THD_TOKEN',kw['env']);env=kw['env']
  if'BB_FEX_EXPORT_ROOT'in env:
   output=Path(env['BB_FEX_EXPORT_ROOT']);output.mkdir()
   (output/'effective.elf').write_bytes(b'authored effective input');(output/'pointers.txt').write_text('0x0\n')
   (output/'effective-input.json').write_text(json.dumps(dict(effective_identity=self.key,resume_entries=[],excluded_code_slots=[])))
   identity=dict(key_sha256=self.key)
   if hasattr(self,'capture_layout'):identity['capture_storage']=self.capture_layout
   (output/'cpu-cache-environment.json').write_text(json.dumps(identity))
   digest='13'*32;file_id=int.from_bytes(bytes.fromhex(digest)[:8],'little')
   manifest=dict(source=str(self.out/'boot-linked.bin'),identity_sha256=digest,file_id=f'{file_id:x}',image_bytes=16384,sections=[[0,8192]],eligible_bytes=8192)
   (output/'cpu-code-manifest.json').write_text(json.dumps(manifest))
  elif Path(argv[0]).name=='bbcpu-scan':
   (Path(argv[2])/'functions.tsv').write_text('address\tsize\n0x0\t16\n0x1000\t32\n')
   (Path(argv[2])/'entries.tsv').write_text('address\tfunction\tkind\n0x8\t0x0\tcontinuation\n0x1010\t0x1000\tdirect-target\n')
  else:
   self.assertIn('BB_FEX_PREPARE_PLAN',env);root=Path(env['BB_FEX_CACHE_DIRECTORY']);(root/'directory.bin').write_bytes(b'authored metadata, not native-execution proof')
   return subprocess.CompletedProcess(argv,0,json.dumps(dict(event='done',backend='fex',guest_executed=False,cached_entries=2,preparation_policy=self.doc.get('preparation_policy',1)))+'\n','')
  return subprocess.CompletedProcess(argv,0,'','')
 def prepare(self):return launch.prepare(self.stage/'bb-game-arm64',self.arguments,self.env,stage=self.stage,project=self.project,runner=self.child)
 def test_cold_then_warm_uses_original_role_and_no_workers(self):
  exe,env,cold=self.prepare();self.assertEqual(exe,str(self.stage/'bb-game-arm64'));self.assertEqual(cold['processes'],dict(export=1,scanner=1,compiler=1))
  self.assertEqual(env['BB_THD_TOKEN'],self.env['BB_THD_TOKEN']);self.assertEqual(env['BB_RESTART_NONCE'],self.env['BB_RESTART_NONCE']);self.assertEqual(env['BB_QUICKSAVE'],'1');self.assertNotIn('BB_RECOMP_LIB',env)
  _,_,warm=self.prepare();self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertFalse(warm['effective_exported']);self.assertEqual(len(self.calls),3)
 def replace_exporter(self,storage):
  self.capture_layout=storage
  cpu=self.stage/self.doc['cpu']['path']
  cpu.write_bytes(b'authored exporter with layout '+str(storage).encode())
  self.doc['cpu']['sha256']=launch.sha(cpu)
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  native=self.stage/'NATIVE-METAL.json';row=json.loads(native.read_text())
  row['frozen_runtime'][cpu.name]=self.doc['cpu']['sha256']
  native.write_text(json.dumps(row))
 def write_capture(self,root,name,address,*,proof=True,**changes):
  manifest=json.loads(next((self.data/'fex-preparation/effective').glob('*/cpu-code-manifest.json')).read_text())
  path=root/('cpu-code-'+name+'.map')
  ident=int(manifest['file_id'],16)
  raw=struct.pack('<QIQ',2**64-1,2**32-1,ident)+manifest['source'].encode()+b'\0'
  raw+=b'\0'*((-len(raw))%4)+struct.pack('<QI',ident,address)
  path.write_bytes(raw)
  if proof:path.with_suffix('.json').write_text(json.dumps({**manifest,**changes}))
  return path
 def plan_entries(self,generation):
  record=launch.read(generation/'ready.json')
  raw=(generation/('plan-'+record['plan_sha256']+'.bin')).read_bytes()
  return {row[0] for row in struct.iter_unpack('<Q',raw[16:])}
 def test_new_layout_never_enumerates_product_payload_for_captures(self):
  self.capture_layout=1
  with patch.object(launch.capture_journal,'query',side_effect=AssertionError('fresh root queried product history')):
   _,env,cold=self.prepare()
   root=Path(cold['generation']);captures=Path(env['BB_FEX_CAPTURE_DIRECTORY_V2'])
   self.assertEqual(root.parent.name,'products-v2');self.assertEqual(captures,root.parents[1]/'captures'/self.key)
   self.assertEqual(Path(env['BB_FEX_CAPTURE_ROOT']),root)
   self.assertFalse((root.parents[1]/'products'/self.key).exists())
   for i in range(40):(root/f'native-payload-{i}.fexshard').write_bytes(b'authored non-capture')
   self.write_capture(captures,'valid',0x200)
   self.write_capture(captures,'no-proof',0x208,proof=False)
   self.write_capture(captures,'wrong-guest',0x218,eligible_bytes=1)
   original_scandir=launch.os.scandir
   def scan(path,*args,**kwargs):
    self.assertNotEqual(Path(path),root,'product payload directories are not capture inputs')
    return original_scandir(path,*args,**kwargs)
   with patch.object(launch.os,'scandir',side_effect=scan):
    _,_,warm=self.prepare()
    _,_,unchanged=self.prepare()
   self.assertEqual(warm['capture_inventory']['entries_scanned'],5)
   self.assertEqual(warm['capture_inventory']['journal_queries'],0)
   self.assertEqual(unchanged['capture_inventory']['entries_scanned'],0)
   self.assertEqual(unchanged['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertIn(0x200,self.plan_entries(root))
  self.assertNotIn(0x208,self.plan_entries(root))
  self.assertNotIn(0x218,self.plan_entries(root))
 def test_new_exporter_adopts_existing_legacy_machine_products(self):
  _,old_env,old=self.prepare();root=Path(old['generation']);index=root/'directory.bin'
  self.assertNotIn('BB_FEX_CAPTURE_DIRECTORY_V2',old_env)
  self.assertEqual(root.parent.name,'products')
  old_index=launch.state(index)
  self.replace_exporter(1)
  _,env,adopted=self.prepare()
  self.assertTrue(adopted['effective_exported'])
  self.assertEqual(adopted['processes'],dict(export=1,scanner=0,compiler=0))
  self.assertEqual(adopted['generation'],old['generation'])
  self.assertEqual(launch.state(index),old_index)
  self.assertFalse((root.parents[1]/'products-v2').exists())
  self.assertEqual(Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']),root.parents[1]/'captures'/self.key)
 def test_several_legacy_roots_resume_without_publishing_partial_capture_states(self):
  self.replace_exporter(1)
  _,env,cold=self.prepare();new=Path(cold['generation'])
  before=(new/'ready.json').read_bytes()
  for n in range(3):
   old=new.parents[1]/'products'/('%064x'%(n+1));old.mkdir()
   self.write_capture(old,'old-writer',0x200+n*8)
  self.write_capture(Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']),'modern',0x218)
  for count in (2,1):
   _,_,report=self.prepare()
   self.assertEqual(len(report['capture_inventory']['pending_legacy']),count)
   self.assertTrue(report['capture_deferred'])
   self.assertEqual((new/'ready.json').read_bytes(),before)
   self.assertEqual(report['processes']['compiler'],0)
  _,_,complete=self.prepare()
  self.assertFalse(complete['capture_deferred'])
  self.assertTrue({0x200,0x208,0x210,0x218}.issubset(self.plan_entries(new)))
  _,_,warm=self.prepare()
  self.assertEqual(warm['capture_inventory']['full_scans'],0)
 def test_rollback_legacy_capture_remains_visible_beside_selected_v2(self):
  self.replace_exporter(1)
  _,env,cold=self.prepare();new=Path(cold['generation'])
  self.write_capture(Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']),'modern',0x200)
  self.replace_exporter(0)
  self.env['BB_FEX_CAPTURE_DIRECTORY_V2']='/foreign/inherited/value'
  _,env,rolled=self.prepare();legacy=Path(rolled['generation'])
  self.assertEqual(legacy.parent.name,'products')
  self.assertNotIn('BB_FEX_CAPTURE_DIRECTORY_V2',env)
  self.write_capture(legacy,'old-writer',0x208)
  self.replace_exporter(1)
  _,_,readopted=self.prepare()
  self.assertEqual(Path(readopted['generation']),new)
  self.assertTrue({0x200,0x208}.issubset(self.plan_entries(new)))
  self.assertTrue((legacy/'directory.bin').is_file())
  self.assertTrue((legacy/'cpu-code-old-writer.map').is_file())
 def test_older_export_receipt_cannot_authorize_new_layout(self):
  self.env['BB_FEX_CAPTURE_DIRECTORY_V2']='/foreign/inherited/value'
  _,env,old=self.prepare()
  self.assertNotIn('BB_FEX_CAPTURE_DIRECTORY_V2',env)
  root=Path(old['generation'])
  effective=next((root.parents[1]/'effective').glob('*/cpu-cache-environment.json'))
  effective.write_text(json.dumps(dict(key_sha256=self.key,capture_storage=1)))
  _,env,again=self.prepare()
  self.assertTrue(again['effective_exported'])
  self.assertEqual(again['generation'],old['generation'])
  self.assertNotIn('BB_FEX_CAPTURE_DIRECTORY_V2',env)
 def test_f3_keeps_split_writer_and_defers_capture_discovery(self):
  self.capture_layout=1
  _,env,cold=self.prepare()
  captures=Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']);self.write_capture(captures,'f3',0x200)
  with patch.object(launch,'observed_captures',side_effect=AssertionError('F3 searched capture inventories')):
   _,env,restart=launch.prepare(self.stage/'bb-game-arm64',self.arguments,self.env,stage=self.stage,
                                project=self.project,runner=self.child,reuse_session=True)
  self.assertTrue(restart['capture_deferred'])
  self.assertEqual(Path(env['BB_FEX_CAPTURE_DIRECTORY_V2']),captures)
  self.assertEqual(restart['processes'],dict(export=0,scanner=0,compiler=0))
  self.prepare()
  self.assertIn(0x200,self.plan_entries(Path(cold['generation'])))
 def test_root_metadata_and_empty_capture_reuse_ready_without_scan_or_workers(self):
  events=[]
  def query(roots,previous=None,**kwargs):
   if len(roots)!=1 or Path(roots[0]).name!=self.key or kwargs.get('code_roots',False):return None
   root=Path(roots[0]);s=root.stat();known=[]if previous is None else previous['events']
   return dict(schema=1,complete=True,pins={str(root):[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'authored-volume','/']},
    cursor=100,next_cursor=100,events=[list(e)for e in events],unchanged=previous is not None and all(e in known for e in events),code_roots=False)
  with patch.object(launch.capture_journal,'query',side_effect=query):
   _,_,cold=self.prepare();self.prepare();root=Path(cold['generation']);index=root/'directory.bin'
   pin=launch.state(index);raw=index.read_bytes();capture=root/'cpu-code-new-empty.map';capture.write_bytes(b'')
   events.extend([[root.stat().st_dev,1,0x20400,str(root)],[root.stat().st_dev,2,0x10100,str(capture)]])
   original_scandir=launch.os.scandir
   def scoped_scandir(path,*args,**kwargs):
    if Path(path)==root:raise AssertionError('prepared native payload directory was enumerated')
    return original_scandir(path,*args,**kwargs)
   with patch.object(launch.os,'scandir',side_effect=scoped_scandir):_,_,again=self.prepare()
  self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(len(self.calls),3)
  self.assertFalse(again['effective_exported']);self.assertEqual(again['generation'],cold['generation'])
  self.assertEqual(again['capture_inventory']['root_metadata_events'],1)
  self.assertEqual(again['capture_inventory']['event_reuses'],1)
  self.assertEqual(again['capture_inventory']['changed_capture_names'],1)
  self.assertEqual(again['capture_inventory']['full_scans'],0)
  self.assertEqual(again['capture_inventory']['entries_scanned'],0)
  self.assertEqual(index.read_bytes(),raw);self.assertEqual(launch.state(index),pin)
 def test_incremental_plan_inserts_offsets_into_original_canonical_spans(self):
  _,_,cold=self.prepare()
  generation=Path(cold['generation'])
  record=launch.read(generation/'ready.json')
  key=record['plan_sha256']
  original=(generation/('plan-'+key+'.bin')).read_bytes()
  entries=[row[0] for row in struct.iter_unpack('<Q',original[16:])]
  additions={1,2,9,0x1001,0x1100,entries[0]}
  with patch.object(launch,'capture_entries',return_value=additions):
   updated=launch.incremental_plan(generation,record,record['static_plan_identity'],{},[])
  expected=sorted(set(entries)|additions)
  self.assertEqual(updated,b'BFXPLAN1'+struct.pack('<'+'Q'*(len(expected)+1),len(expected),*expected))
  self.assertEqual((generation/('plan-'+key+'.bin')).read_bytes(),original)
 def relocate_index_hint(self):
  _,_,cold=self.prepare();root=Path(cold['generation']);path=root/'directory.bin';ready=root/'ready.json';record=json.loads(ready.read_text());record['index']['state'][0]=str(root/'previous-root-directory.bin');ready.write_text(json.dumps(record));return root,path,ready
 def test_relocated_index_is_fully_hashed_once_then_current_pin_is_retained(self):
  root,index,ready=self.relocate_index_hint();reads=[];sha=launch.sha
  def hashed(path):
   if Path(path)==index:reads.append(str(path))
   return sha(path)
  with patch.object(launch,'sha',side_effect=hashed):
   _,_,first=self.prepare();self.assertEqual(reads,[str(index)])
   self.assertEqual(json.loads(ready.read_text())['index']['state'],launch.state(index))
   _,_,second=self.prepare();self.assertEqual(reads,[str(index)])
  self.assertEqual(first['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(second['processes'],first['processes'])
 def test_changed_index_cannot_be_adopted_by_refreshing_its_hint(self):
  root,index,ready=self.relocate_index_hint();raw=index.read_bytes();before=index.stat();index.write_bytes(bytes([raw[0]^1])+raw[1:]);os.utime(index,ns=(before.st_atime_ns,before.st_mtime_ns))
  _,_,report=self.prepare();self.assertEqual(report['processes']['compiler'],1)
 def test_new_capture_without_new_plan_entries_also_keeps_current_index_pin(self):
  root,index,ready=self.relocate_index_hint();(root/'cpu-code-empty.map').write_bytes(b'')
  _,_,first=self.prepare();self.assertEqual(first['processes']['compiler'],0)
  self.assertEqual(json.loads(ready.read_text())['index']['state'],launch.state(index))
  sha=launch.sha
  def no_index_hash(path):
   self.assertNotEqual(Path(path),index,'unchanged current index must retain its full-read pin')
   return sha(path)
  with patch.object(launch,'sha',side_effect=no_index_hash):self.prepare()
 def test_product_refresh_is_explicit_and_keeps_original_digest(self):
  root,index,ready=self.relocate_index_hint();saved=json.loads(ready.read_text())['index'];before=json.loads(json.dumps(saved));self.assertTrue(launch.current_product(index,saved));self.assertEqual(saved,before)
  self.assertTrue(launch.current_product(index,saved,refresh=True));self.assertEqual(saved['state'],launch.state(index));self.assertEqual(saved['sha256'],before['sha256'])
 def test_index_changed_after_full_read_does_not_publish_a_renewed_hint(self):
  root,index,ready=self.relocate_index_hint();before=ready.read_bytes();original=launch.current_product;changed=False
  def checked(path,saved,**kwargs):
   nonlocal changed
   result=original(path,saved,**kwargs)
   if Path(path)==index and kwargs.get('refresh')and result and not changed:
    changed=True;raw=index.read_bytes();index.write_bytes(bytes([raw[0]^1])+raw[1:])
   return result
  with patch.object(launch,'current_product',side_effect=checked):self.prepare()
  self.assertEqual(ready.read_bytes(),before)
 def test_patch_change_and_switch_back_reuses_old_generation(self):
  _,_,first=self.prepare();patch=self.out/'patches.bin';before=patch.read_bytes();patch.write_bytes(b'changed actual code');self.key='14'*32
  _,_,second=self.prepare();self.assertNotEqual(first['generation'],second['generation'])
  patch.write_bytes(before);self.key='12'*32;_,_,again=self.prepare();self.assertEqual(again['generation'],first['generation']);self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0))
 def test_ui_and_unrelated_settings_do_not_recompile(self):
  self.prepare();self.env.update(BB_SHOW_FPS='0',BB_VOLUME='0',BB_UI_LANGUAGE='ja');_,_,again=self.prepare();self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0))
 def test_real_codegen_environment_invalidates_registration(self):
  self.prepare();self.env['BB_ARM_HW_TSO']='1';_,_,again=self.prepare();self.assertTrue(again['effective_exported'])
 def test_gpu_cache_work_is_deferred_only_in_cpu_preparation(self):
  self.env.update(BB_PIPELINE_CACHE='1',BB_MTL_PERSIST_WARM_ARCHIVE='1',BB_MTL_RELEASE_WARM_ARCHIVE='0',BB_GUEST_HOOKS='1',BB_LAYER_READ_TRAPS='1')
  original=dict(self.env);_,runtime,_=self.prepare()
  for _,child in self.calls:
   self.assertEqual(child['BB_PIPELINE_CACHE'],'0');self.assertEqual(child['BB_MTL_PERSIST_WARM_ARCHIVE'],'0');self.assertEqual(child['BB_MTL_RELEASE_WARM_ARCHIVE'],'1')
   self.assertEqual(child['BB_GUEST_HOOKS'],'1');self.assertEqual(child['BB_LAYER_READ_TRAPS'],'1')
  self.assertEqual(self.env,original)
  for key in('BB_PIPELINE_CACHE','BB_MTL_PERSIST_WARM_ARCHIVE','BB_MTL_RELEASE_WARM_ARCHIVE'):self.assertEqual(runtime[key],original[key])
  self.env.update(BB_PIPELINE_CACHE='0',BB_MTL_PERSIST_WARM_ARCHIVE='0')
  self.assertEqual(self.prepare()[2]['processes'],dict(export=0,scanner=0,compiler=0))
 def test_repair_request_runs_only_native_incremental_producer(self):
  _,_,first=self.prepare();root=Path(first['generation']);(root/'repair-requests.bin').write_bytes(struct.pack('<Q',0));_,_,again=self.prepare();self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=1));self.assertFalse((root/'repair-requests.bin').exists());self.assertTrue(list(root.glob('repair-processed-*')))
 def test_repair_only_preserves_directory_and_acknowledges_exact_request(self):
  self.doc['preparation_policy']=3
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  _,_,first=self.prepare()
  root=Path(first['generation']);repair=root/'repair-requests.bin';repair.write_bytes(struct.pack('<Q',0))
  previous=launch.read(root/'ready.json')
  prepare=self.child
  append=False
  def repair_child(argv,**kw):
   env=kw['env']
   if 'BB_FEX_REPAIR_REQUEST_SHA256'not in env:return prepare(argv,**kw)
   self.calls.append((argv,env))
   plan,directory,request=(env[name]for name in launch.REPAIR_PROOF_ENV)
   self.assertEqual((plan,directory,request),(previous['plan_sha256'],previous['index']['sha256'],launch.sha(repair)))
   if append:
    with repair.open('ab')as stream:stream.write(struct.pack('<Q',2))
   done=dict(event='done',backend='fex',guest_executed=False,cached_entries=2,preparation_policy=3,
             repair_only=True,repaired_shards=1,compiled_shards=0,compiled=0,repair_request_sha256=request)
   return subprocess.CompletedProcess(argv,0,json.dumps(done)+'\n','')
  self.child=repair_child
  _,guest,again=self.prepare()
  self.assertTrue(again['producer']['repair_only'])
  self.assertEqual(launch.read(root/'ready.json')['index'],previous['index'])
  self.assertTrue(repair.exists())
  self.assertTrue(set(launch.REPAIR_PROOF_ENV).isdisjoint(guest))
  self.assertEqual(self.prepare()[2]['processes']['compiler'],0)
  with repair.open('ab')as stream:stream.write(struct.pack('<Q',1))
  append=True
  self.assertEqual(self.prepare()[2]['processes']['compiler'],1)
  self.assertNotIn('repair_ack',launch.read(root/'ready.json'))
  append=False
  self.assertEqual(self.prepare()[2]['processes']['compiler'],1)
  self.assertEqual(self.prepare()[2]['processes']['compiler'],0)
 def test_repair_only_does_not_use_a_damaged_directory_as_proof(self):
  self.doc['preparation_policy']=3
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  _,_,first=self.prepare()
  root=Path(first['generation'])
  (root/'directory.bin').write_bytes(b'changed directory')
  (root/'repair-requests.bin').write_bytes(struct.pack('<Q',0))
  self.assertEqual(self.prepare()[2]['processes'],dict(export=0,scanner=0,compiler=1))
  self.assertTrue(set(launch.REPAIR_PROOF_ENV).isdisjoint(self.calls[-1][1]))
 def test_corrupt_index_does_not_delete_old_products(self):
  _,_,first=self.prepare();root=Path(first['generation']);(root/'unrelated-cache').write_bytes(b'keep');(root/'directory.bin').write_bytes(b'damaged');_,_,again=self.prepare();self.assertEqual(again['processes']['compiler'],1);self.assertEqual((root/'unrelated-cache').read_bytes(),b'keep')
 def test_incomplete_or_corrupt_scan_is_repaired_locally(self):
  _,_,first=self.prepare();root=Path(first['generation']);(root/'scan/functions.tsv').write_text('broken');_,_,again=self.prepare();self.assertEqual(again['processes']['scanner'],1);self.assertEqual(again['processes']['compiler'],0);self.assertTrue(list(root.glob('scan-previous-*')))
 def relocated_scan_hint(self):
  _,_,cold=self.prepare();scan=Path(cold['generation'])/'scan';receipt=scan/'completed.json';record=json.loads(receipt.read_text())
  for name in ('functions.tsv','entries.tsv'):record[name]['state'][0]=str(scan/'previous-location'/name)
  receipt.write_text(json.dumps(record));return scan,receipt,record
 def test_relocated_scan_is_hashed_once_and_keeps_current_pins(self):
  scan,receipt,before=self.relocated_scan_hint();reads=[];sha=launch.sha
  def hashed(path):
   if Path(path).parent==scan:reads.append(Path(path).name)
   return sha(path)
  with patch.object(launch,'sha',side_effect=hashed):
   _,_,first=self.prepare();self.assertEqual(reads,['functions.tsv','entries.tsv'])
   current=json.loads(receipt.read_text())
   for name in ('functions.tsv','entries.tsv'):
    self.assertEqual(current[name]['state'],launch.state(scan/name));self.assertEqual(current[name]['sha256'],before[name]['sha256'])
   _,_,repeat=self.prepare();self.assertEqual(reads,['functions.tsv','entries.tsv'])
  self.assertEqual(first['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(repeat['processes'],first['processes'])
 def test_relocated_scan_with_changed_bytes_still_requires_scanner(self):
  scan,_,_=self.relocated_scan_hint();path=scan/'entries.tsv';old=path.stat();raw=path.read_bytes();path.write_bytes(bytes([raw[0]^1])+raw[1:]);os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns))
  _,_,report=self.prepare();self.assertEqual(report['processes']['scanner'],1)
 def test_scan_changed_after_full_hash_is_not_renewed(self):
  scan,receipt,_=self.relocated_scan_hint();before=receipt.read_bytes();original=launch.current_product;changed=False
  def checked(path,saved,**kwargs):
   nonlocal changed
   result=original(path,saved,**kwargs)
   if Path(path)==scan/'entries.tsv'and kwargs.get('refresh')and result and not changed:
    changed=True;(scan/'functions.tsv').write_bytes(b'changed after the completed digest')
   return result
  with patch.object(launch,'current_product',side_effect=checked):_,_,report=self.prepare()
  self.assertEqual(report['processes']['scanner'],1)
  previous=next(scan.parent.glob('scan-previous-*'));self.assertEqual((previous/'completed.json').read_bytes(),before)
 def test_reject_other_backend_unfrozen_role_and_other_executable(self):
  self.env['BB_CPU_BACKEND']='bbcpu'
  with self.assertRaises(ValueError):self.prepare()
  self.env['BB_CPU_BACKEND']='fex';(self.stage/'bbcpu-scan').write_bytes(b'changed')
  with self.assertRaises(ValueError):self.prepare()

if __name__=='__main__':unittest.main()
