"""Exact 27-row component closures, including unsorted real package roles."""
from pathlib import Path
import copy,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_launch as launch

class Roles(unittest.TestCase):
 def setUp(self):
  self.stage=Path('/current/stage');self.origin=Path('/original/producer');self.host=self.stage/'bin/gpu-metal/libbbgpu.dylib'
  self.roles=['bin/Bloodborne Game.app/Contents/MacOS/bb-probe-metal','bin/fex-disk-tools/bbcpu-scan',*['deps-metal-arm64/lib/lib%02d.dylib'%i for i in range(21)],'bin/gpu-metal/libbbgpu.dylib']
  self.code={str(self.stage/p)for p in self.roles}
  self.inputs=[['/data/out/'+n,('%02x'%i)*32]for i,n in enumerate(('boot-linked.bin','eboot.elf','patches.bin'),1)]+[[str(self.stage/p),('%02x'%(i+10))*32]for i,p in enumerate(self.roles)]
  self.actual=[[str(self.origin/Path(p).relative_to(self.stage))if p in self.code else p,sha]for p,sha in self.inputs]
  self.contract=dict(schema=1,kind='normal-host-export-compatibility-v1',host_library_sha256=self.inputs[-1][1],compilation_domain='ab'*32)
 def record(self,schema):
  normalized=[['host-export',str(Path(p).relative_to(self.origin)),self.contract['compilation_domain']]if schema==3 and p==str(self.origin/'bin/gpu-metal/libbbgpu.dylib')else
   ['component',str(Path(p).relative_to(self.origin)),sha]if Path(p).is_relative_to(self.origin)else['input',p,sha]for p,sha in self.actual]
  result=dict(schema=schema,inputs=normalized,actual_inputs=copy.deepcopy(self.actual))
  if schema==3:result['host_export_contract']=dict(self.contract)
  return result
 def compatible(self,record,current=None):
  selected=self.inputs if current is None else current
  contract={**self.contract,'host_library_sha256':next(sha for path,sha in selected if path==str(self.host))}
  return launch.compatible_export_record(record,selected,self.stage,self.code,host=self.host,contract=contract)
 def test_canonical_role_order_ignores_both_actual_and_normalized_row_order(self):
  self.assertEqual(len(self.inputs),27)
  expected=launch.export_inputs(self.inputs,self.stage,self.code,host=self.host,contract=self.contract)
  self.assertEqual(expected,launch.export_inputs(list(reversed(self.inputs)),self.stage,self.code,host=self.host,contract=self.contract))
  for schema in(2,3):
   row=self.record(schema);row['actual_inputs'].reverse();row['inputs']=row['inputs'][9:]+row['inputs'][:9]
   self.assertTrue(self.compatible(row),schema)
 def test_legacy_schema1_is_a_complete_role_bijection(self):
  self.assertTrue(launch.legacy_export_matches(list(reversed(self.actual)),self.inputs,self.stage,self.code))
 def test_duplicate_extra_missing_or_changed_actual_roles_refuse_every_schema(self):
  for schema in(2,3):
   for change in('duplicate','extra','missing','role','digest','noncomponent-path','mixed-origin'):
    row=self.record(schema);actual=row['actual_inputs']
    if change=='duplicate':actual[-2]=actual[-3][:]
    elif change=='extra':actual.append(['/other/input','ff'*32])
    elif change=='missing':actual.pop()
    elif change=='role':actual[-2][0]='/original/producer/deps-metal-arm64/lib/unregistered.dylib'
    elif change=='digest':actual[-2][1]='ff'*32
    elif change=='noncomponent-path':actual[0][0]='/different/boot-linked.bin'
    else:actual[-2][0]='/different/producer/deps-metal-arm64/lib/lib20.dylib'
    with self.subTest(schema=schema,change=change):self.assertFalse(self.compatible(row))
 def test_normalized_rows_cannot_contradict_or_duplicate_original_producer_roles(self):
  for schema in(2,3):
   for change in('duplicate','extra','missing','digest','CPU-reclassified-input'):
    row=self.record(schema);normalized=row['inputs']
    if change=='duplicate':normalized[-2]=normalized[-3][:]
    elif change=='extra':normalized.append(['component','extra','ff'*32])
    elif change=='missing':normalized.pop()
    elif change=='digest':normalized[-2][2]='ff'*32
    else:
     normalized[3]=['input',row['actual_inputs'][3][0],row['actual_inputs'][3][1]]
    with self.subTest(schema=schema,change=change):self.assertFalse(self.compatible(row))
 def test_current_duplicate_roles_refuse_before_schedule_is_created(self):
  for changed in(self.inputs+[self.inputs[-1]],self.inputs[:-1]+[self.inputs[-2]]):
   with self.assertRaisesRegex(ValueError,'duplicate'):launch.export_inputs(changed,self.stage,self.code,host=self.host,contract=self.contract)
 def test_old_host_signature_can_change_only_under_its_original_valid_contract(self):
  row=self.record(3);current=copy.deepcopy(self.inputs);current[-1][1]='ff'*32
  self.assertTrue(self.compatible(row,current))
  row['host_export_contract']['host_library_sha256']='00'*32;self.assertFalse(self.compatible(row,current))
  row=self.record(3);row['host_export_contract']['compilation_domain']='cd'*32;self.assertFalse(self.compatible(row,current))
  self.assertFalse(self.compatible(self.record(2),current))
 def test_CPU_scanner_or_real_input_hash_changes_do_not_become_metadata_only(self):
  for index in(0,1,2,3,4,5,25):
   current=copy.deepcopy(self.inputs);current[index][1]='ff'*32
   for schema in(2,3):
    with self.subTest(schema=schema,index=index):self.assertFalse(self.compatible(self.record(schema),current))

if __name__=='__main__':unittest.main()
