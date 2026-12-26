"""Export scheduling follows admitted component bytes across package moves."""
from pathlib import Path
import json,unittest
from unittest.mock import patch
import test_fex_launch as fixture
import fex_launch as launch

class ExportReuse(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 child=fixture.Launch.child
 prepare=fixture.Launch.prepare
 def records(self,schema):
  rows=[]
  for path in (self.data/'fex-preparation/effective').glob('*.json'):
   value=json.loads(path.read_text())
   if value.get('schema')==schema and 'directory'in value:rows.append((path,value))
  return rows
 def move_stage(self):
  old=self.stage;new=self.project/'moved-stage';old.rename(new);self.stage=new;self.assertFalse(old.exists());return old
 def legacy(self):
  _,_,cold=self.prepare();path,row=self.records(2)[0]
  value=dict(schema=1,directory=row['directory'],inputs=row['actual_inputs'],context=row['context'],products=row['products'])
  target=path.parent/(launch.fingerprint(dict(inputs=value['inputs'],context=value['context']))+'.json')
  target.write_text(json.dumps(value));path.unlink();return cold,target,value
 def separate_host(self):
  host=self.stage/'bin/gpu-metal/libbbgpu.dylib';host.parent.mkdir(parents=True);host.write_bytes(b'actual separately frozen host fixture')
  path=self.stage/'NATIVE-METAL.json';native=launch.read(path);native['frozen_runtime']['bin/gpu-metal/libbbgpu.dylib']=launch.sha(host);path.write_text(json.dumps(native))
 def host_contract(self,domain='ab'*32):
  host=self.stage/'bin/gpu-metal/libbbgpu.dylib'
  self.doc['host_export_contract']=dict(schema=1,kind='normal-host-export-compatibility-v1',
   host_library_sha256=launch.sha(host),compilation_domain=domain)
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
 def changed_host(self,raw=b'authored other signature with equal declared normal compilation'):
  host=self.stage/'bin/gpu-metal/libbbgpu.dylib';host.write_bytes(raw)
  path=self.stage/'NATIVE-METAL.json';native=launch.read(path);native['frozen_runtime']['bin/gpu-metal/libbbgpu.dylib']=launch.sha(host);path.write_text(json.dumps(native))
 def test_current_host_can_adopt_old_registration_then_signature_reuses_original_export(self):
  self.separate_host();_,_,cold=self.prepare();old_path,old=self.records(2)[0];before=old_path.read_bytes()
  self.host_contract();_,_,adopted=self.prepare()
  self.assertEqual(adopted['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(adopted['export_registration']['mode'],'adopted-schema-2')
  path,record=self.records(3)[0];original=path.read_bytes();old_host=record['host_export_contract']['host_library_sha256']
  self.changed_host();self.host_contract();_,_,current=self.prepare()
  self.assertEqual(current['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(current['generation'],cold['generation'])
  self.assertEqual(current['export_registration'],dict(mode='direct',migration_candidates=0))
  self.assertEqual(old_path.read_bytes(),before);self.assertEqual(path.read_bytes(),original)
  self.assertNotEqual(old_host,self.doc['host_export_contract']['host_library_sha256'])
  self.assertIn(['host-export','bin/gpu-metal/libbbgpu.dylib','ab'*32],record['inputs'])
  self.assertEqual(record['actual_inputs'][-1][1],old_host)
 def metadata_order_case(self,schema):
  self.separate_host()
  names=['libfmt','libminiz','libZydis','libZycore','libavformat','libavcodec','libswresample','libavutil','libssl','libcrypto','libvpx','libdav1d','libmp3lame','libopus','libSvtAv1Enc','libx264','libx265','libswscale','libvulkan','libxxhash','libSDL3']
  deps={}
  for name in names:
   relative='deps-metal-arm64/lib/'+name+'.dylib';path=self.stage/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(('actual '+name).encode());deps[relative]=launch.sha(path)
  self.doc['runtime_dependencies']=deps
  if schema==3:self.host_contract()
  (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime'].update(deps);(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
  _,_,cold=self.prepare();path,old=self.records(schema)[0];self.assertEqual(len(old['actual_inputs']),27)
  # Recreate the exact original pre-canonical schedule layout, including its
  # original filename identity. The product and raw producer are untouched.
  host=str(self.stage/'bin/gpu-metal/libbbgpu.dylib');old['inputs']=[
   ['host-export','bin/gpu-metal/libbbgpu.dylib',self.doc['host_export_contract']['compilation_domain']]if schema==3 and p==host else
   ['component',str(Path(p).relative_to(self.stage)),sha]if Path(p).is_relative_to(self.stage)else['input',p,sha]
   for p,sha in old['actual_inputs']]
  historical=path.parent/(launch.fingerprint(dict(schema=schema,inputs=old['inputs'],context=old['context']))+'.json');path.unlink();historical.write_text(json.dumps(old));raw=historical.read_bytes()
  self.doc['runtime_dependencies']=dict(sorted(deps.items()));(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  index=Path(cold['generation'])/'directory.bin';inode=index.stat().st_ino
  _,_,adopted=self.prepare();self.assertEqual(adopted['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(adopted['generation'],cold['generation'])
  self.assertEqual(adopted['export_registration']['mode'],'adopted-schema-'+str(schema));self.assertEqual(historical.read_bytes(),raw);self.assertEqual(index.stat().st_ino,inode)
  current=next(record for p,record in self.records(schema)if p!=historical)
  self.assertEqual(current['actual_inputs'],old['actual_inputs'])
  if schema==3:self.assertEqual(current['host_export_contract'],old['host_export_contract'])
  self.doc['runtime_dependencies']=dict(reversed(list(deps.items())));(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  with patch.object(launch,'compatible_export_record',wraps=launch.compatible_export_record):_,_,repeat=self.prepare()
  self.assertEqual(repeat['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(repeat['export_registration'],dict(mode='direct',migration_candidates=0))
 def test_27_actual_rows_schema2_metadata_order_adopts_without_export_or_index_rewrite(self):self.metadata_order_case(2)
 def test_27_actual_rows_schema3_metadata_order_preserves_original_producer(self):self.metadata_order_case(3)
 def test_network_code_and_selection_remain_export_inputs(self):
  self.separate_host();self.host_contract();self.prepare()
  module=self.project/'network.dylib';module.write_bytes(b'actual selected network implementation')
  self.env.update(BB_ONLINE='1',BB_NET_MODULE=str(module),BB_ARM_ALLOW_NETWORK='1')
  self.assertEqual(self.prepare()[2]['processes']['export'],1)
  module.write_bytes(b'changed selected network implementation');self.assertEqual(self.prepare()[2]['processes']['export'],1)

 def test_changed_host_compilation_domain_requires_new_export(self):
  self.separate_host();self.host_contract();_,_,cold=self.prepare();self.changed_host();self.host_contract('cd'*32);self.key='14'*32
  _,_,changed=self.prepare();self.assertEqual(changed['processes'],dict(export=1,scanner=1,compiler=1));self.assertNotEqual(changed['generation'],cold['generation'])
 def test_host_contract_never_relaxes_other_actual_cpu_inputs(self):
  self.separate_host();self.host_contract();self.prepare();cpu=self.stage/'bb-game-arm64';cpu.write_bytes(b'changed actual CPU translator')
  self.doc['cpu']['sha256']=launch.sha(cpu);(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  path=self.stage/'NATIVE-METAL.json';native=launch.read(path);native['frozen_runtime'][self.doc['cpu']['path']]=self.doc['cpu']['sha256'];path.write_text(json.dumps(native))
  self.key='15'*32;self.assertEqual(self.prepare()[2]['processes'],dict(export=1,scanner=1,compiler=1))
 def test_host_contract_shape_and_actual_digest_mismatch_refuse_before_export(self):
  self.separate_host();self.host_contract();good=dict(self.doc['host_export_contract'])
  for change in ({'schema':True},{'kind':'unknown'},{'host_library_sha256':'00'*32},{'compilation_domain':'not-a-digest'},{'extra':1}):
   self.doc['host_export_contract']={**good,**change};(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
   with self.subTest(change=change),self.assertRaisesRegex(ValueError,'host export contract'):self.prepare()
  self.assertFalse(self.calls)
 def test_saved_host_provenance_is_checked_without_rewriting_old_actual_digest(self):
  self.separate_host();self.host_contract();self.prepare();path,record=self.records(3)[0]
  record['host_export_contract']['host_library_sha256']='00'*32;path.write_text(json.dumps(record))
  self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_saved_compatibility_record_keeps_noncomponent_paths_exact(self):
  self.separate_host();self.host_contract();self.prepare();path,record=self.records(3)[0]
  record['actual_inputs'][0][0]='/unrelated/boot-linked.bin';path.write_text(json.dumps(record))
  self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_damaged_export_is_not_hidden_by_compatible_host(self):
  self.separate_host();self.host_contract();self.prepare();_,record=self.records(3)[0]
  Path(record['directory'],'effective.elf').write_bytes(b'corrupt compatible export');self.changed_host();self.host_contract()
  self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def legacy_host(self,change=None):
  self.separate_host();_,_,cold=self.prepare();path,row=self.records(2)[0]
  host=str(self.stage/'bin/gpu-metal/libbbgpu.dylib')
  for index,(name,digest)in enumerate(row['actual_inputs']):
   if name==host:
    i=next(i for i,value in enumerate(row['inputs'])if value==['component','bin/gpu-metal/libbbgpu.dylib',digest]);row['inputs'][i]=['input',name,digest]
  if change is not None:change(row)
  target=path.parent/(launch.fingerprint(dict(schema=2,inputs=row['inputs'],context=row['context']))+'.json')
  path.unlink();target.write_text(json.dumps(row));return cold,target,row
 def test_separately_frozen_host_moves_without_export(self):
  self.separate_host();self.prepare();self.move_stage();_,_,warm=self.prepare()
  self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(warm['export_registration'],dict(mode='direct',migration_candidates=0))
 def test_actual_old_schema2_host_classification_migrates_once_without_old_app(self):
  cold,path,old=self.legacy_host();raw=path.read_bytes();previous=self.move_stage();original=launch.owned
  def owned(p,*a,**kw):
   self.assertFalse(Path(p).is_relative_to(previous),'old app must not be reopened');return original(p,*a,**kw)
  with patch.object(launch,'owned',side_effect=owned):_,_,warm=self.prepare()
  self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(warm['generation'],cold['generation']);self.assertEqual(path.read_bytes(),raw)
  self.assertEqual(warm['export_registration']['mode'],'adopted-schema-2')
  with patch.object(launch,'compatible_export_record',wraps=launch.compatible_export_record)as validated:_,_,repeat=self.prepare()
  self.assertEqual(validated.call_count,1) # Direct lookup still checks original producer provenance.
  self.assertEqual(repeat['export_registration'],dict(mode='direct',migration_candidates=0))
 def test_schema2_migration_does_not_reclassify_arbitrary_component(self):
  def changed(row):
   for index,(name,digest)in enumerate(row['actual_inputs']):
    if name==str(self.stage/'bb-game-arm64'):
     i=next(i for i,value in enumerate(row['inputs'])if value==['component','bb-game-arm64',digest]);row['inputs'][i]=['input',name,digest]
  self.legacy_host(changed);self.move_stage();self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_schema2_migration_requires_original_actual_noncomponent_paths(self):
  self.legacy_host(lambda row:row['actual_inputs'][0].__setitem__(0,'/different-game/boot-linked.bin'))
  self.move_stage();self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_schema2_migration_requires_exact_original_schedule_name(self):
  _,path,_=self.legacy_host();path.rename(path.with_name('ff'*32+'.json'));self.move_stage();self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_schema2_migration_still_rejects_damaged_product(self):
  _,_,row=self.legacy_host();Path(row['directory'],'effective.elf').write_bytes(b'actual damaged export');self.move_stage();self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_nonrecord_json_is_recovered_by_original_export(self):
  self.prepare();path,_=self.records(2)[0];path.write_text('[]');self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_separate_host_content_and_export_context_remain_dependencies(self):
  self.separate_host();self.prepare();self.move_stage();host=self.stage/'bin/gpu-metal/libbbgpu.dylib';host.write_bytes(b'changed actual host code')
  path=self.stage/'NATIVE-METAL.json';native=launch.read(path);native['frozen_runtime']['bin/gpu-metal/libbbgpu.dylib']=launch.sha(host);path.write_text(json.dumps(native));self.assertEqual(self.prepare()[2]['processes']['export'],1)
  self.env['BB_ARM_HW_TSO']='1';self.assertEqual(self.prepare()[2]['processes']['export'],1)
 def test_package_move_reuses_export_without_old_app_or_native_workers(self):
  _,_,cold=self.prepare();self.move_stage();_,_,warm=self.prepare()
  self.assertEqual(warm['generation'],cold['generation']);self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(len(self.calls),3)
 def test_real_legacy_shape_migrates_once_without_opening_previous_app(self):
  cold,path,old=self.legacy();raw=path.read_bytes();index=Path(cold['generation'])/'directory.bin';before=index.read_bytes();previous=self.move_stage();original=launch.owned
  def owned(p,*a,**kw):
   self.assertFalse(Path(p).is_relative_to(previous),'old component must not be reopened');return original(p,*a,**kw)
  with patch.object(launch,'owned',side_effect=owned):_,_,warm=self.prepare()
  self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0));self.assertEqual(path.read_bytes(),raw);self.assertEqual(index.read_bytes(),before)
  current=self.records(2);self.assertEqual(len(current),1);self.assertEqual(current[0][1]['directory'],old['directory'])
  with patch.object(launch,'completed_export',wraps=launch.completed_export):_,_,repeat=self.prepare()
  self.assertEqual(repeat['processes'],warm['processes'])
 def test_component_dependency_content_change_requires_export(self):
  dep=self.stage/'libfoo.dylib';dep.write_bytes(b'first dependency')
  def manifest():
   self.doc['runtime_dependencies']={'libfoo.dylib':launch.sha(self.stage/'libfoo.dylib')};(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
   native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime'].update(self.doc['runtime_dependencies']);(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
  manifest();_,_,first=self.prepare();self.move_stage();(self.stage/'libfoo.dylib').write_bytes(b'new dependency');manifest();self.key='14'*32
  _,_,changed=self.prepare();self.assertEqual(changed['processes']['export'],1);self.assertNotEqual(changed['generation'],first['generation'])
 def test_noncomponent_inputs_remain_path_bound_and_all_digests_must_match(self):
  stage=Path('/new/stage');code={str(stage/'bin/cpu'),str(stage/'lib/dependency')};current=[['/data/boot','11'*32],[str(stage/'bin/cpu'),'22'*32],[str(stage/'lib/dependency'),'33'*32],['/config/Config.json','44'*32]]
  old=[['/data/boot','11'*32],['/old/stage/bin/cpu','22'*32],['/old/stage/lib/dependency','33'*32],['/config/Config.json','44'*32]]
  self.assertTrue(launch.legacy_export_matches(old,current,stage,code))
  changes=[(0,0,'/other/data/boot'),(0,1,'55'*32),(1,0,'/old/stage/bin/different'),(1,1,'55'*32),(2,0,'/another/stage/lib/dependency'),(2,1,'55'*32),(3,0,'/another/Config.json'),(3,1,'55'*32)]
  for i,j,value in changes:
   with self.subTest(index=(i,j)):
    modified=json.loads(json.dumps(old));modified[i][j]=value;self.assertFalse(launch.legacy_export_matches(modified,current,stage,code))
  self.assertIn(['input','/data/boot','11'*32],launch.export_inputs(current,stage,code));self.assertIn(['component','bin/cpu','22'*32],launch.export_inputs(current,stage,code))
 def test_legacy_migration_rejects_corrupt_completed_product(self):
  _,_,old=self.legacy();Path(old['directory'],'effective.elf').write_bytes(b'corrupt original output');self.move_stage();_,_,changed=self.prepare();self.assertEqual(changed['processes']['export'],1)
 def test_completed_product_changed_after_hash_cannot_be_reused(self):
  self.prepare();_,record=self.records(2)[0];root=Path(record['directory']);original=launch.current_product;changed=False
  def current(path,saved,**kw):
   nonlocal changed
   result=original(path,saved,**kw)
   if Path(path)==root/'pointers.txt'and result and not changed:
    changed=True;(root/'effective.elf').write_bytes(b'changed after successful check')
   return result
  with patch.object(launch,'current_product',side_effect=current):_,_,result=self.prepare()
  self.assertEqual(result['processes']['export'],1)
 def test_real_codegen_context_change_cannot_borrow_legacy_export(self):
  self.legacy();self.move_stage();self.env['BB_ARM_HW_TSO']='1';_,_,changed=self.prepare();self.assertEqual(changed['processes']['export'],1)

if __name__=='__main__':unittest.main()
