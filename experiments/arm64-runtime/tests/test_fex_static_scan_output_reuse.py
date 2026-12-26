"""Scanner byte changes rescan; identical completed output reuses native plan."""
from pathlib import Path
import copy,json,struct,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_fex_launch as fixture
import fex_launch as launch

class ScanOutputReuse(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 child=fixture.Launch.child
 prepare=fixture.Launch.prepare
 def cold(self,legacy=False):
  _,_,report=self.prepare();root=Path(report['generation']);ready=root/'ready.json';row=launch.read(ready)
  if legacy:
   descriptor=next(launch.read(p)for p in(self.data/'fex-preparation/effective').glob('*/effective-input.json')if launch.read(p)['effective_identity']==self.key)
   row['static_plan_identity']=launch.static_plan_input_identity(descriptor,launch.read(root/'scan/completed.json'),legacy=True)
   ready.write_text(json.dumps(row))
  return root,ready,copy.deepcopy(row)
 def scanner_changed(self):
  scanner=self.stage/'bbcpu-scan';scanner.write_bytes(b'new normal scanner, equivalent authored output')
  self.doc['scanner']['sha256']=launch.sha(scanner);(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(self.doc))
  native=launch.read(self.stage/'NATIVE-METAL.json');native['frozen_runtime']['bbcpu-scan']=self.doc['scanner']['sha256'];(self.stage/'NATIVE-METAL.json').write_text(json.dumps(native))
 def test_scanner_change_repeats_actual_scan_without_reparsing_unchanged_plan_or_compiler(self):
  root,ready,row=self.cold();index=launch.state(root/'directory.bin');self.scanner_changed()
  with patch.object(launch,'catalog',side_effect=AssertionError('unchanged outputs must not rebuild static catalogue')):
   _,_,report=self.prepare()
  self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=0));self.assertEqual(report['generation'],str(root))
  self.assertEqual(launch.read(ready)['static_plan_identity'],row['static_plan_identity']);self.assertEqual(launch.state(root/'directory.bin'),index)
  self.assertEqual(launch.read(root/'scan/completed.json')['scanner_sha256'],self.doc['scanner']['sha256'])
 def test_legacy_same_scanner_migrates_from_current_completed_record_without_table_parse(self):
  root,ready,row=self.cold(legacy=True);index=launch.state(root/'directory.bin')
  with patch.object(launch,'catalog',side_effect=AssertionError('legacy migration parsed full tables')):_,_,report=self.prepare()
  self.assertEqual(report['processes'],dict(export=0,scanner=0,compiler=0));self.assertNotEqual(launch.read(ready)['static_plan_identity'],row['static_plan_identity'])
  self.assertEqual(launch.read(ready)['producer'],row['producer']);self.assertEqual(launch.state(root/'directory.bin'),index)
 def test_legacy_changed_scanner_migrates_only_after_matching_new_completed_outputs(self):
  root,ready,row=self.cold(legacy=True);self.scanner_changed()
  with patch.object(launch,'catalog',side_effect=AssertionError('identical completed scan caused full parse')):_,_,report=self.prepare()
  self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=0));self.assertNotEqual(launch.read(ready)['static_plan_identity'],row['static_plan_identity'])
  with patch.object(launch,'catalog',side_effect=AssertionError('repeat parsed tables')):_,_,again=self.prepare()
  self.assertEqual(again['processes'],dict(export=0,scanner=0,compiler=0))
 def test_changed_output_with_new_eligible_entry_rebuilds_and_compiles_changed_plan(self):
  root,ready,row=self.cold(legacy=True);self.scanner_changed();original=self.child
  def changed(argv,**kw):
   result=original(argv,**kw)
   if Path(argv[0]).name=='bbcpu-scan':
    path=Path(argv[2])/'entries.tsv';path.write_text(path.read_text()+'0x200\t0x0\tdirect-target\n')
   return result
  self.child=changed
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:_,_,report=self.prepare()
  self.assertEqual(rebuilt.call_count,1);self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=1));current=launch.read(ready)
  self.assertNotEqual(current['static_plan_identity'],row['static_plan_identity']);self.assertNotEqual(current['plan_sha256'],row['plan_sha256'])
 def test_no_original_completed_proof_does_not_infer_legacy_migration(self):
  root,ready,row=self.cold(legacy=True);(root/'scan/completed.json').unlink();self.scanner_changed()
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:_,_,report=self.prepare()
  self.assertEqual(rebuilt.call_count,1);self.assertEqual(report['processes']['scanner'],1);self.assertEqual(report['processes']['compiler'],0)
 def test_forged_original_scanner_or_table_digest_does_not_adopt_legacy_key(self):
  for field in ('scanner_sha256','functions.tsv','entries.tsv'):
   with self.subTest(field=field):
    root,ready,row=self.cold(legacy=True);path=root/'scan/completed.json';receipt=launch.read(path)
    if field=='scanner_sha256':receipt[field]='0'*64
    else:receipt[field]['sha256']='0'*64
    path.write_text(json.dumps(receipt));self.scanner_changed()
    with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:self.prepare()
    self.assertEqual(rebuilt.call_count,1)
    # Reset this current generation before the next authored negative.
    self.key=f'{int(self.key,16)+1:064x}';self.env['FEX_NEGATIVE_CASE']=field
 def test_new_key_and_changed_output_both_keep_actual_product_integrity_checks(self):
  root,ready,row=self.cold();self.scanner_changed();(root/'directory.bin').write_bytes(b'corrupt actual native index')
  _,_,report=self.prepare();self.assertEqual(report['processes']['scanner'],1);self.assertEqual(report['processes']['compiler'],1)

 def test_changed_functions_table_is_an_actual_plan_input(self):
  root,ready,row=self.cold(legacy=True);self.scanner_changed();original=self.child
  def changed(argv,**kw):
   result=original(argv,**kw)
   if Path(argv[0]).name=='bbcpu-scan':
    path=Path(argv[2])/'functions.tsv';path.write_text(path.read_text()+'0x200\t16\n')
   return result
  self.child=changed
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:_,_,report=self.prepare()
  self.assertEqual(rebuilt.call_count,1);self.assertEqual(report['processes']['compiler'],1)
  self.assertNotEqual(launch.read(ready)['static_plan_identity'],row['static_plan_identity'])
 def test_effective_resume_exclusion_inputs_cannot_be_removed_by_output_migration(self):
  root,ready,row=self.cold(legacy=True);original=self.child
  def changed(argv,**kw):
   result=original(argv,**kw)
   if 'BB_FEX_EXPORT_ROOT'in kw['env']:
    path=Path(kw['env']['BB_FEX_EXPORT_ROOT'])/'effective-input.json';descriptor=launch.read(path)
    descriptor['excluded_code_slots']=[[0x1000,32]];path.write_text(json.dumps(descriptor))
   return result
  self.child=changed;self.env['FEX_CHANGED_INPUT']='1'
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:_,_,report=self.prepare()
  self.assertEqual(rebuilt.call_count,1);self.assertEqual(report['processes']['compiler'],1)
  self.assertNotEqual(launch.read(ready)['static_plan_identity'],row['static_plan_identity'])
 def test_malformed_completed_schema_repeats_scanner_and_retains_old_receipt(self):
  root,ready,row=self.cold(legacy=True);path=root/'scan/completed.json';receipt=launch.read(path);receipt['schema']=True;path.write_text(json.dumps(receipt));before=path.read_bytes()
  with patch.object(launch,'catalog',wraps=launch.catalog)as rebuilt:_,_,report=self.prepare()
  self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=0));self.assertEqual(rebuilt.call_count,1)
  self.assertTrue(any((p/'completed.json').read_bytes()==before for p in root.glob('scan-previous-*')))
  self.assertIs(type(launch.read(path)['schema']),int)

if __name__=='__main__':unittest.main()
