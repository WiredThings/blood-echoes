"""Exact extracted predicates and reviewed old reader; authored native files."""
from pathlib import Path
import ast,copy,hashlib,json,sys,types,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import module_product_schedule as schedule
import game_module_admission as admission
import test_module_product_schedule as fixture
F=Path(__file__).parent/'fixtures/module-admission-v1'
HASHES=json.loads((F/'sha256.json').read_text())

class Domains(unittest.TestCase):
 setUp=fixture.Products.setUp
 tearDown=fixture.Products.tearDown
 def create(self):
  # These migration controls replay the reviewed, exact extraction revision.
  # The new selected-entry reader has a different actual validation identity;
  # its refusal to adopt these shortcuts is checked separately below.
  actual=schedule.file_sha;current=hashlib.sha256(Path(admission.__file__).read_bytes()).hexdigest()
  # This fixture explicitly represents the historical extraction, not today's
  # expanded tessellation producer. Its actual source reader is still identical.
  import game_module_inputs as inputs
  text=Path(inputs.__file__).read_text();old=(F/'game_module_inputs.py.txt').read_text()
  def functions(source):return {n.name:ast.dump(n,include_attributes=False)for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)}
  now,prior=functions(text),functions(old)
  for name in ('source_code','_source_product_inputs','_validate_source_product','_decode_source'):
   self.assertEqual(now[name],prior[name])
  actual_inputs=hashlib.sha256(text.encode()).hexdigest()
  def reviewed(path,*args,**kw):
   value=actual(path,*args,**kw);name=Path(path).name
   if name=='game_module_admission.py'and value[0]==current:return schedule.SEPARATED_VALIDATORS[name],value[1]
   if name=='game_module_inputs.py'and value[0]==actual_inputs:return schedule.SEPARATED_VALIDATORS[name],value[1]
   return value
  with patch.object(schedule,'file_sha',side_effect=reviewed):return fixture.Products.create(self)

 def test_predicates_identical_except_reviewed_selected_source_and_import_ownership(self):
  def functions(text):
   return {n.name:ast.get_source_segment(text,n)for n in ast.parse(text).body if isinstance(n,ast.FunctionDef)}
  text=Path(admission.__file__).read_text();current=functions(text)
  self.assertNotEqual(hashlib.sha256(text.encode()).hexdigest(),schedule.SEPARATED_VALIDATORS['game_module_admission.py'])
  groups={'game_pso_candidates.py':('directory',),'complete_pipeline_inputs.py':('file_sha',),
   'static_variant_inputs.py':('program_marker_equivalent',),'run_game_module_contracts.py':('canonical_packet','validate_call'),
   'launcher_game_modules.py':('verify_existing_module','_ref_identity','compiler_identity','module_input_identity',
    'stage_input_identity','indexed_stage_module','verify_projection_association','projection_row')}
  for file,names in groups.items():
   old=(F/(file+'.txt')).read_text();self.assertEqual(hashlib.sha256(old.encode()).hexdigest(),HASHES[file])
   for name in names:
    previous=functions(old)[name].replace('  from static_variant_inputs import program_marker_equivalent\n','').replace(' from complete_geometry_psos import verify_receipt',' from geometry_packet_admission import verify_receipt').replace(' from complete_geometry_psos import verify_stage_binding',' from geometry_packet_admission import verify_stage_binding')
    actual=current[name]
    # Inline the two extracted helpers for comparison. Require their precise
    # call sites, default byte reader and original validation predicates.
    if name=='canonical_packet':
     helper,body=current['_read_module_inputs'].split('\n',1)
     self.assertEqual(helper,'def _read_module_inputs(packet_path, p, catalog, *, source_products=None, read=checked_bytes):')
     doc,body=body.split('\n',1)
     self.assertTrue(doc.strip().startswith('"""') and doc.strip().endswith('"""'))
     body=body.replace('same_selected_source(proof,verified)','verified==proof')
     body=body.replace('total=0;held={}','total=0').replace('data,_=read(','data,_=checked_bytes(')
     body=body.replace(';held[key]=data','').removesuffix(';return held')
     actual=actual.replace(' _read_module_inputs(packet_path, p, catalog, source_products=source_products)\n return p',body+';return p')
    if name=='validate_call':
     actual=actual.replace(',*,read=checked_bytes):','):').replace(' actual,_=read(',' actual,_=checked_bytes(').removesuffix('\n return actual')
    if name=='stage_input_identity':
     helper,body=current['_stage_input_identity'].split('\n',1)
     self.assertEqual(helper,'def _stage_input_identity(unit,stage,static_identity,layout,game_identity,meta,legacy_key=False):')
     actual=actual.replace(' return _stage_input_identity(unit,stage,static_identity,layout,game_identity,meta,legacy_key)',body)
    if name=='compiler_identity':
     # A new, explicitly witnessed domain is tested by the actual-code/ABI
     # positive/negative matrix. Keep this historical extraction control on
     # the complete unchanged legacy branch, not a fabricated current hash.
     node=ast.parse(actual).body[0];old_node=ast.parse(previous).body[0]
     self.assertEqual(len(node.body),3)
     self.assertEqual(ast.unparse(node.body[0]),"domains = component.get('native_compilation_domains')")
     self.assertEqual(ast.unparse(node.body[1].test),'domains is not None')
     node.body=[node.body[-1]]
     self.assertEqual(ast.dump(node,include_attributes=False),ast.dump(old_node,include_attributes=False))
     continue
    self.assertEqual(actual,previous)
  self.assertEqual(schedule.PREVIOUS_V4_READER,HASHES['module_product_schedule.py'])
  self.assertEqual(schedule.PREVIOUS_V4_VALIDATORS,{n:HASHES[n]for n in schedule.PREVIOUS_V4_VALIDATORS})

 def test_current_selected_source_reader_requires_full_admission_before_new_proofs(self):
  old,context=self.old();current=fixture.Products.create(self)
  self.assertFalse(current.reuse_native('generic-module',self.entry,context))
  self.assertIsNone(current.packet(self.uid,self.entry))
  self.assertEqual(current.compatible_hits,0)

 def old(self,*,kind='generic-module',change=None,committed=True):
  path=F/'module_product_schedule.py.txt';text=path.read_text()
  self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),schedule.PREVIOUS_V4_READER)
  module=types.ModuleType('reviewed_module_v4');module.__file__=str(Path(schedule.__file__))
  exec(compile(text,str(path),'exec'),module.__dict__)
  actual=module.file_sha
  def historical(path,*a,**kw):
   name=Path(path).name
   return (HASHES[name],0)if name in HASHES else actual(path,*a,**kw)
  with patch.object(module,'file_sha',side_effect=historical):
   old=module.ModuleProducts(root=self.root,source=self.source,compiler='a'*64,catalog=self.catalog,check=lambda:None)
  old.source_token=dict(author='journal');old.source_queried=True
  with patch.object(module,'query',side_effect=lambda *a:schedule.query(*a)),patch.object(module,'unchanged',side_effect=lambda *a:self.history):
   context=dict(input_id=self.uid,nonce='authored-nonce',cohort='a'*64,hardware_stage='compute')
   attempt=old.begin_native(kind,self.entry,context,[self.packet,self.case/'input/spec.bin',self.case/'output/result.json',self.case/'output/module.spv'])
   if committed:self.assertTrue(old.record_native(attempt))
   old.record(self.uid,self.entry);self.assertTrue(old.publish())
  if change:
   saved=json.loads(old.path.read_text());change(saved['body']);saved['sha256']=schedule.digest(saved['body']);old.path.write_text(json.dumps(saved));old.path.chmod(0o600)
  return old,context

 def test_known_v4_reuses_native_without_old_scan_or_full_validator_and_preserves_old_file(self):
  old,context=self.old();raw=old.path.read_bytes();stamp=old.path.stat();current=self.create()
  with patch.object(Path,'glob',side_effect=AssertionError('historical ledger search')):
   self.assertTrue(current.reuse_native('generic-module',self.entry,context))
   self.assertEqual(current.compatible_reads,1);self.assertEqual(current.compatible_hits,1)
   self.assertTrue(current.publish())
  self.assertEqual(old.path.read_bytes(),raw);self.assertEqual(old.path.stat(),stamp)
  fresh=self.create()
  with patch.object(fresh,'_compatible_v4',side_effect=AssertionError('migration repeated')):
   self.assertTrue(fresh.reuse_native('generic-module',self.entry,context))

 def test_source_packet_migration_keeps_actual_frozen_file_checks(self):
  old,_=self.old();self.assertIsNotNone(self.create().packet(self.uid,self.entry))
  (self.case/'input/spec.bin').write_bytes(b'corrupt actual input')
  with self.assertRaises(ValueError):self.create().packet(self.uid,self.entry)

 def test_discovery_runner_and_report_edits_preserve_current_namespace(self):
  self.old();current=self.create();actual=schedule.file_sha
  for name in ('launcher_game_modules.py','run_game_module_contracts.py','run_owned_geometry_contracts.py','complete_geometry_psos.py'):
   def changed(path,*args,**kw):return ('0'*64,0)if Path(path).name==name else actual(path,*args,**kw)
   with patch.object(schedule,'file_sha',side_effect=changed):self.assertEqual(self.create().binding,current.binding)

 def test_every_actual_reader_dependency_and_decoder_change_refuses_adoption(self):
  old,context=self.old();actual=schedule.file_sha
  for name in schedule.VALIDATORS:
   def changed(path,*args,**kw):return ('0'*64,0)if Path(path).name==name else actual(path,*args,**kw)
   with patch.object(schedule,'file_sha',side_effect=changed):
    current=self.create();self.assertFalse(current.reuse_native('generic-module',self.entry,context));self.assertEqual(current.compatible_reads,0)
  with patch('module_source_products.decoder_identity',return_value='0'*64):self.assertFalse(self.create().reuse_native('generic-module',self.entry,context))

 def test_unknown_old_binding_reader_or_damaged_envelope_does_not_authorize(self):
  for change in (lambda b:b['producer'].__setitem__('reader_source_sha256','0'*64),
    lambda b:b['binding']['validators'].__setitem__('launcher_game_modules.py','0'*64)):
   old,context=self.old(change=change);self.assertFalse(self.create().reuse_native('generic-module',self.entry,context));old.path.unlink()
  old,context=self.old();saved=json.loads(old.path.read_text());saved['sha256']='0'*64;old.path.write_text(json.dumps(saved));old.path.chmod(0o600)
  self.assertFalse(self.create().reuse_native('generic-module',self.entry,context))

 def test_missing_uncommitted_native_and_changed_context_or_leaf_refuse(self):
  old,context=self.old(committed=False);self.assertFalse(self.create().reuse_native('generic-module',self.entry,context));old.path.unlink()
  old,context=self.old()
  for field in ('input_id','hardware_stage','nonce','cohort'):
   self.assertFalse(self.create().reuse_native('generic-module',self.entry,{**context,field:'changed'}))
  path=self.case/'output/module.spv';path.write_bytes(b'damaged native output')
  self.assertFalse(self.create().reuse_native('generic-module',self.entry,context))

 def test_typed_old_proofs_still_require_current_full_typed_key_and_validator(self):
  old,context=self.old(kind='typed-module');self.assertTrue(self.create().reuse_native('typed-module',self.entry,context))
  actual=schedule.file_sha
  def changed(path,*args,**kw):return ('0'*64,0)if Path(path).name=='game_companion_modules.py'else actual(path,*args,**kw)
  with patch.object(schedule,'file_sha',side_effect=changed):self.assertFalse(self.create().reuse_native('typed-module',self.entry,context))

 def test_source_epoch_loss_or_change_during_publication_stays_fatal_to_reuse(self):
  old,context=self.old();self.history=False;self.assertFalse(self.create().reuse_native('generic-module',self.entry,context))
  self.history=True;current=self.create();self.assertTrue(current.reuse_native('generic-module',self.entry,context));self.history=False
  with self.assertRaises(ValueError):current.publish()

if __name__=='__main__':unittest.main()
