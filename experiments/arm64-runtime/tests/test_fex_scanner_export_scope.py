"""Scanner remains admitted/rescanned but cannot invalidate runtime export."""
from pathlib import Path
import copy,json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import fex_launch as launch
import test_fex_launch as fixture
import test_fex_static_scan_output_reuse as scan_fixture
import test_fex_export_role_bijection as roles_fixture


class ExportScope(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 child=fixture.Launch.child
 prepare=fixture.Launch.prepare
 scanner_changed=scan_fixture.ScanOutputReuse.scanner_changed
 def test_new_scanner_reuses_same_export_then_rescans_and_reuses_outputs(self):
  _,_,cold=self.prepare();effective=self.data/'fex-preparation/effective'
  registration=next(p for p in effective.glob('*.json')if len(p.stem)==64);saved=launch.read(registration);before=registration.read_bytes()
  original_scanner=next(v for p,v in saved['actual_inputs']if p==str(self.stage/'bbcpu-scan'))
  self.assertFalse(any(row[1]=='bbcpu-scan'for row in saved['inputs']))
  self.scanner_changed()
  with patch.object(launch,'catalog',side_effect=AssertionError('identical completed output reparsed')):_,_,report=self.prepare()
  self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=0));self.assertEqual(report['generation'],cold['generation'])
  self.assertEqual(registration.read_bytes(),before)
  self.assertNotEqual(original_scanner,self.doc['scanner']['sha256'])
  self.assertEqual(next(v for p,v in launch.read(registration)['actual_inputs']if p==str(self.stage/'bbcpu-scan')),original_scanner)
  self.assertEqual(self.prepare()[2]['processes'],dict(export=0,scanner=0,compiler=0))
 def test_old_scanner_bound_registration_adopts_once_with_original_provenance(self):
  self.prepare();effective=self.data/'fex-preparation/effective';current=next(p for p in effective.glob('*.json')if len(p.stem)==64);record=launch.read(current)
  original=next(v for p,v in record['actual_inputs']if p==str(self.stage/'bbcpu-scan'))
  record['inputs']=launch._canonical_export_rows(record['inputs']+[['component','bbcpu-scan',original]])
  old=effective/(launch.fingerprint(dict(schema=record['schema'],inputs=record['inputs'],context=record['context']))+'.json')
  old.write_text(json.dumps(record));current.unlink();before=old.read_bytes();self.scanner_changed()
  _,_,report=self.prepare();self.assertEqual(report['processes'],dict(export=0,scanner=1,compiler=0))
  self.assertEqual(report['export_registration']['mode'],'adopted-schema-2');self.assertEqual(old.read_bytes(),before)
  self.assertEqual(launch.read(current)['actual_inputs'],record['actual_inputs'])
  self.assertEqual(self.prepare()[2]['export_registration'],dict(mode='direct',migration_candidates=0))
 def test_unadmitted_scanner_change_stops_before_reuse(self):
  self.prepare();(self.stage/'bbcpu-scan').write_bytes(b'corrupt outside component')
  with self.assertRaises(ValueError):self.prepare()


class OriginalRoleProof(unittest.TestCase):
 setUp=roles_fixture.Roles.setUp
 record=roles_fixture.Roles.record
 def match(self,record,current=None):
  selected=self.inputs if current is None else current
  return launch.compatible_export_record(record,selected,self.stage,self.code,host=self.host,contract=self.contract,scanner=self.stage/self.roles[1])
 def test_only_exact_scanner_raw_identity_is_removed_under_all_original_schemas(self):
  changed=copy.deepcopy(self.inputs);changed[4][1]='ff'*32
  for schema in (2,3):self.assertTrue(self.match(self.record(schema),changed))
  self.assertTrue(launch.legacy_export_matches(self.actual,changed,self.stage,self.code,scanner=self.stage/self.roles[1]))
  for i in (0,1,2,3,5,25):
   changed=copy.deepcopy(self.inputs);changed[i][1]='ff'*32
   for schema in (2,3):self.assertFalse(self.match(self.record(schema),changed),(schema,i))
 def test_original_scanner_row_cannot_contradict_actual_or_change_role_origin(self):
  for schema in (2,3):
   for change in ('normalized-sha','extra-scanner','wrong-origin','wrong-role','malformed-sha'):
    record=self.record(schema)
    if change=='normalized-sha':record['inputs'][4][2]='ff'*32
    elif change=='extra-scanner':record['actual_inputs'].append(record['actual_inputs'][4][:])
    elif change=='wrong-origin':record['actual_inputs'][4][0]='/other/original/'+self.roles[1]
    elif change=='wrong-role':record['actual_inputs'][4][0]=str(self.origin/'different-scan')
    else:record['actual_inputs'][4][1]='invalid'
    self.assertFalse(self.match(record),(schema,change))
 def test_current_duplicate_scanner_is_not_removed_as_noise(self):
  with self.assertRaisesRegex(ValueError,'one actual downstream scanner'):
   launch.export_inputs(self.inputs+[self.inputs[4]],self.stage,self.code,scanner=self.stage/self.roles[1])
 def test_CPU_or_dependency_cannot_be_declared_the_scanner_role(self):
  for name in (self.roles[0],self.roles[2],self.roles[-1]):
   with self.assertRaisesRegex(ValueError,'exact admitted downstream scanner'):
    launch.export_inputs(self.inputs,self.stage,self.code,scanner=self.stage/name)


if __name__=='__main__':unittest.main()
