"""Final current target coverage follows original full generic admissions."""
from pathlib import Path
import copy,hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[1]/'tools')]
import launcher_game_modules as m

class CompletionCoverage(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.project=Path(self.temp.name).resolve();self.gpu=self.project/'state/gpu';self.cache=self.gpu/'cache/CUSA03173-authored';self.cache.mkdir(parents=True)
  (self.cache/'profile.bin').write_bytes(b'authored profile');self.profile=hashlib.sha256(b'authored profile').hexdigest()
  self.catalog=self.project/'catalog.json';self.catalog.write_text(json.dumps(dict(game_root=str(self.project),game_identity=dict(TITLE_ID='CUSA03173'))))
  self.index=self.project/'static.jsonl';self.index.write_text('{}\n')
  self.capture=self.gpu/'automatic-game-inputs/runtime-authored';self.capture.mkdir(parents=True)
  self.layout=dict(pointer_bytes=8,little_endian=True,profile_fields=[]);self.units=[];self.rejected=set();self.invalid_native=set();self.native_calls=[];self.typed_programs=set();self.seconds=600
 def unit(self,uid,target='1',spec=None):
  return dict(record_type='offline-pso-input',recipe_blob_identity=uid,profile=dict(reference=dict(sha256=self.profile)),stages=[dict(program_hash=target*16,hardware_stage='vertex',logical_stage='vertex',permutation_hash=target*16,serialized_spec_sha256=spec or uid,metadata=dict(sha256=uid),spirv=dict(sha256='9'*64))])
 def prepare(self):
  def identity(unit,stage,*args):
   uid=stage['metadata']['sha256']
   if uid in self.rejected:raise ValueError('number-conversion-ambiguous-or-unproven')
   return uid
  def freeze(unit,stage,**kw):kw['output'].mkdir();return dict(authored_uid=stage['metadata']['sha256'])
  def native(component,path,output,*args):
   p=json.loads(path.read_text());self.native_calls.append(p['authored_uid']);output.mkdir();(output/'module.spv').write_bytes(b'authored module');(output/'result.json').write_text('{}');return dict(uid=p['authored_uid'])
  def verify(packet,result,*args):
   if packet['authored_uid']in self.invalid_native:raise ValueError('native exact target/spec receipt rejected')
  def companions(**kw):
   ready={key:dict(target_spec_sha256s=sorted(targets),facts=dict(code_sha256='8'*64),source_input_identity='7'*64,receipt='/author/validated-typed-receipt')
    for key,targets in kw['targets'].items()if key[0]in self.typed_programs}
   missing=len(kw['targets'])-len(ready)
   return dict(status='partial'if missing else'prepared',required_target_scope=True,counts=dict(required_target_keys=len(kw['targets']),initial_verified_required_products=len(ready),verified_required_products=len(ready)),gaps={'required-targets-unresolved':missing}if missing else{}),ready
  table={(u['stages'][0]['program_hash'],'vertex'):[dict(identity=dict(code_sha256='8'*64))]for u in self.units}
  with (patch.object(m,'coherent_component',return_value=dict(library_sha256='4'*64,library='/not-executed')),
   patch.object(m,'rows',return_value=[]),patch.object(m,'lookup_table',return_value=table),
   patch.object(m,'selected_units',side_effect=lambda*a,**kw:iter(self.units)),
   patch.object(m,'stage_input_identity',side_effect=identity),
   patch.object(m,'indexed_stage_module',side_effect=lambda index,uid,*a:(index['modules'].get(uid),None)),patch.object(m,'freeze_stage',side_effect=freeze),
   patch('game_companion_modules.prepare',side_effect=companions),patch('complete_geometry_psos.verify_receipt',side_effect=verify)):
   return m.prepare(dict(catalog=self.catalog,index=self.index,game_root=self.project,identity='1'*64,gpu_root=self.gpu,capture_root=self.capture),
    project=self.project,caches=[self.cache],component=dict(coherent_renderer=True,diagnostic_only=False,native_layout=self.layout,module_consumer_sha256='2'*64,backend_root=self.project),
    cohort='3'*64,selected_renderer='/not-executed',native_runner=native,seconds=self.seconds)
 def test_new_cohort_final_coverage_uses_actual_new_native_products_without_reverification(self):
  self.units=[self.unit('a'*64)]
  with patch.object(m,'verify_existing_module',side_effect=AssertionError('new native products must not be reverified for reporting')):
   report=self.prepare()
  c=report['typed_companions']['counts'];coverage=report['typed_companions']['required_target_coverage']
  self.assertEqual(c['initial_verified_generic_target_coverage'],0);self.assertEqual(c['verified_generic_target_coverage'],1)
  self.assertEqual(c['verified_required_products'],0);self.assertEqual(c['typed_only_unresolved_target_keys'],1)
  self.assertEqual(c['verified_required_target_coverage'],1);self.assertEqual(c['unresolved_required_target_keys'],0)
  self.assertEqual(coverage['status'],'prepared');self.assertTrue(coverage['generic_products_are_not_typed_companions'])
  self.assertEqual(report['typed_companions']['gaps'],{'required-targets-unresolved':1})
  self.assertEqual(len(self.native_calls),1)
 def test_one_unproven_variant_prevents_entire_same_target_coverage(self):
  self.units=[self.unit('a'*64),self.unit('b'*64)];self.rejected={'b'*64};report=self.prepare()
  c=report['typed_companions']['counts'];coverage=report['typed_companions']['required_target_coverage']
  self.assertEqual(c['required_total_target_keys'],1);self.assertEqual(c['verified_generic_target_coverage'],0)
  self.assertEqual(c['unresolved_required_target_keys'],1);self.assertEqual(coverage['remaining_reasons'],{'number-conversion-ambiguous-or-unproven':1})
  self.assertEqual(report['counts']['native_completed'],1);self.assertEqual(len(self.native_calls),1)
 def test_native_receipt_rejection_never_becomes_target_coverage(self):
  self.units=[self.unit('a'*64)];self.invalid_native={'a'*64};report=self.prepare();c=report['typed_companions']['counts']
  self.assertEqual(c['verified_generic_target_coverage'],0);self.assertEqual(c['unresolved_required_target_keys'],1)
  self.assertEqual(report['counts'].get('native_completed',0),0);self.assertEqual(len(self.native_calls),1)
 def test_distinct_current_targets_and_duplicate_draws_count_only_complete_target_groups(self):
  self.units=[self.unit('a'*64),self.unit('a'*64),self.unit('b'*64,target='2')];self.rejected={'b'*64}
  report=self.prepare();c=report['typed_companions']['counts']
  self.assertEqual(c['required_total_target_keys'],2);self.assertEqual(c['verified_required_target_coverage'],1)
  self.assertEqual(c['unresolved_required_target_keys'],1);self.assertEqual(len(self.native_calls),1)

 def test_every_distinct_same_target_input_must_pass_native_admission(self):
  self.units=[self.unit('a'*64),self.unit('b'*64)];report=self.prepare()
  self.assertEqual(report['counts']['native_completed'],2)
  self.assertEqual(report['typed_companions']['counts']['verified_generic_target_coverage'],1)
 def test_one_failed_native_input_excludes_same_target_even_with_another_valid_product(self):
  self.units=[self.unit('a'*64),self.unit('b'*64)];self.invalid_native={'b'*64};report=self.prepare()
  self.assertEqual(report['counts']['native_completed'],1)
  self.assertEqual(report['typed_companions']['counts']['verified_generic_target_coverage'],0)
  self.assertEqual(report['typed_companions']['required_target_coverage']['unresolved_targets'],1)
 def test_typed_and_generic_union_keeps_typed_only_and_overall_outcomes_separate(self):
  self.units=[self.unit('a'*64),self.unit('b'*64,target='2')];self.typed_programs={'2'*16};report=self.prepare()
  c=report['typed_companions']['counts'];coverage=report['typed_companions']['required_target_coverage']
  self.assertEqual((c['verified_required_products'],c['verified_generic_target_coverage']),(1,1))
  self.assertEqual((c['verified_required_target_coverage'],c['unresolved_required_target_keys']),(2,0))
  self.assertEqual(c['typed_only_unresolved_target_keys'],1);self.assertEqual(len(self.native_calls),1)
  self.assertEqual(report['typed_companions']['status'],'partial');self.assertEqual(coverage['status'],'prepared')
 def test_next_launch_prunes_only_existing_fully_verified_generic_targets(self):
  self.units=[self.unit('a'*64)];self.prepare();self.native_calls.clear()
  with patch.object(m,'verify_existing_module',side_effect=lambda uid,entry,*a,**kw:entry):report=self.prepare()
  c=report['typed_companions']['counts']
  self.assertEqual(c['required_total_target_keys'],1);self.assertEqual(c['required_target_keys'],0)
  self.assertEqual(c['initial_verified_generic_target_coverage'],1);self.assertEqual(c['verified_generic_target_coverage'],1)
  self.assertEqual(c['unresolved_required_target_keys'],0);self.assertEqual(len(self.native_calls),0)
 def test_exhausted_budget_does_not_make_unproduced_required_input_ready(self):
  self.units=[self.unit('a'*64)];self.seconds=1e-12;report=self.prepare()
  self.assertEqual(report['typed_companions']['counts']['verified_generic_target_coverage'],0)
  self.assertEqual(report['typed_companions']['counts']['unresolved_required_target_keys'],1)
  self.assertEqual(len(self.native_calls),0)

if __name__=='__main__':unittest.main()
