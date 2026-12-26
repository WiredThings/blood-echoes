"""Build-time AST compatibility declarations; no runtime/game/QA producers."""
from pathlib import Path
import hashlib,json,sys,unittest
from unittest.mock import patch

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
import prepare_local_aot_stage as writer
import launcher_game_catalog as actual_catalog
import test_source_code_closure as authored


class CodeContracts(unittest.TestCase):
 def setUp(self):
  self.files={name:(TOOLS/name).read_bytes()for name in('launcher_game_catalog.py','launcher_source_view.py')}
 def contract(self,**changed):
  return writer.gpu_preparation_code_contracts({**self.files,**changed})
 def test_current_real_compiler_identity_matches_original_scanner(self):
  contract=self.contract();self.assertEqual(contract['schema'],1)
  self.assertEqual(set(contract['tools']),set(self.files))
  catalog=contract['tools']['launcher_game_catalog.py'];view=contract['tools']['launcher_source_view.py']
  self.assertEqual(catalog['kind'],'static-catalogue-compiler-ast-v1')
  self.assertEqual(catalog['compiler_identity'],actual_catalog.scanner_body_digest(self.files['launcher_game_catalog.py'].decode()))
  self.assertEqual(view['kind'],'original-merge-readonly-source-proof-v1')
  self.assertEqual(set(catalog),{'kind','source_sha256','compiler_identity'})
  self.assertEqual(set(view),{'kind','source_sha256'})
  for name,row in contract['tools'].items():self.assertEqual(row['source_sha256'],hashlib.sha256(self.files[name]).hexdigest())
 def test_prepare_transport_change_keeps_compiler_identity_but_changes_raw_code(self):
  raw=self.files['launcher_game_catalog.py'];old=b'def prepare(*,'
  self.assertEqual(raw.count(old),1)
  changed=raw.replace(old,b'def prepare_transport_renamed(*,',1)
  before=self.contract()['tools']['launcher_game_catalog.py']
  after=self.contract(**{'launcher_game_catalog.py':changed})['tools']['launcher_game_catalog.py']
  self.assertEqual(before['compiler_identity'],after['compiler_identity'])
  self.assertNotEqual(before['source_sha256'],after['source_sha256'])
 def test_reviewed_capture_only_compiler_keeps_exact_previous_identity(self):
  raw=self.files['launcher_game_catalog.py']
  reviewed=actual_catalog.scanner_body_digest(raw.decode(),actual_catalog.SCANNER_FUNCTIONS)
  self.assertEqual(reviewed,actual_catalog.CAPTURE_ONLY_COMPILER)
  identity=self.contract()['tools']['launcher_game_catalog.py']['compiler_identity']
  self.assertEqual(identity,actual_catalog.PREVIOUS_CAPTURE_COMPILER)
  changed=raw.replace(b"resource_summary = CAPTURE_ONLY_RESOURCES.copy()",
      b"resource_summary = dict(status='unknown-capture-mode')",1)
  self.assertNotEqual(changed,raw)
  row=self.contract(**{'launcher_game_catalog.py':changed})['tools']['launcher_game_catalog.py']
  self.assertNotEqual(row['compiler_identity'],identity)
 def test_build_static_semantics_and_declared_constant_change_compiler_identity(self):
  raw=self.files['launcher_game_catalog.py'];original=self.contract()['tools']['launcher_game_catalog.py']['compiler_identity']
  variants=[raw.replace(b'root = directory(game_root); output = directory(output)',b'root = directory(game_root); output = directory(output); compiler_semantics_changed = True',1),
            raw.replace(b'SCHEMA = 1',b'SCHEMA = 2',1)]
  for changed in variants:
   with self.subTest(change=hashlib.sha256(changed).hexdigest()):
    self.assertNotEqual(changed,raw)
    row=self.contract(**{'launcher_game_catalog.py':changed})['tools']['launcher_game_catalog.py']
    self.assertNotEqual(row['compiler_identity'],original)
    # Independent real reader confirms this build-time digest, too.
    self.assertEqual(row['compiler_identity'],actual_catalog.scanner_body_digest(changed.decode()))
 def test_literal_augmented_function_set_is_part_of_actual_compiler_scope(self):
  raw=self.files['launcher_game_catalog.py'];needle=b'def resource_parser_identity('
  self.assertEqual(raw.count(needle),1)
  changed=raw.replace(b'previous=replay_compatible_scanners(source_root,runtime_profile)',b'previous=[] # changed producer semantics',1)
  self.assertNotEqual(changed,raw)
  before=self.contract()['tools']['launcher_game_catalog.py']['compiler_identity']
  after=self.contract(**{'launcher_game_catalog.py':changed})['tools']['launcher_game_catalog.py']['compiler_identity']
  self.assertNotEqual(before,after)
  self.assertEqual(after,actual_catalog.scanner_body_digest(changed.decode()))
 def test_source_proof_transport_retains_kind_but_binds_actual_raw_bytes(self):
  name='launcher_source_view.py';old=self.contract()['tools'][name]
  changed=self.files[name]+b'\n# source-proof transport bookkeeping\n'
  new=self.contract(**{name:changed})['tools'][name]
  self.assertEqual(old['kind'],new['kind'])
  self.assertNotEqual(old['source_sha256'],new['source_sha256'])
  self.assertEqual(new['source_sha256'],hashlib.sha256(changed).hexdigest())
 def test_missing_dummy_unknown_and_nonliteral_selectors_make_no_claim(self):
  self.assertIsNone(writer.gpu_preparation_code_contracts({}))
  self.assertIsNone(self.contract(**{'launcher_source_view.py':b'# authored dummy\n'}))
  self.assertIsNone(self.contract(**{'launcher_game_catalog.py':b'# authored legacy\n'}))
  raw=self.files['launcher_game_catalog.py']
  variants=[raw.replace(b'SCANNER_FUNCTIONS={',b'SCANNER_FUNCTIONS=make_names({',1),
            raw+b'\nSCANNER_FUNCTIONS.add("future")\n',
            raw+b'\nif True:\n SCANNER_CONSTANTS={"changed"}\n',
            raw+b'\nSCANNER_FUNCTIONS |= dynamic_names\n',
            raw+b'\nSCANNER_FUNCTIONS = {"unknown"}\n']
  for changed in variants:
   with self.subTest(change=hashlib.sha256(changed).hexdigest()):self.assertIsNone(self.contract(**{'launcher_game_catalog.py':changed}))
 def test_held_source_bytes_are_never_imported_or_executed(self):
  changed={name:raw+b'\nraise AssertionError("never execute selected source")\n'for name,raw in self.files.items()}
  original_import=__import__
  def no_source_import(name,*args,**kwargs):
   if name in {Path(n).stem for n in writer.TOOLS}:raise AssertionError('source-side import forbidden')
   return original_import(name,*args,**kwargs)
  with patch('builtins.__import__',side_effect=no_source_import),patch('builtins.exec',side_effect=AssertionError('no source exec')):
   result=writer.gpu_preparation_code_contracts(changed)
  self.assertIsNotNone(result)


class ClosureContracts(unittest.TestCase):
 def fixture(self):
  fixture=authored.SourceClosure();fixture.setUp();self.addCleanup(fixture.doCleanups);return fixture
 def test_manifest_declares_real_held_bytes_without_import_subprocess_or_old_qa(self):
  fixture=self.fixture()
  files={name:(TOOLS/name).read_bytes()+b'\nraise AssertionError("source must not run")\n'
         for name in('launcher_game_catalog.py','launcher_source_view.py')}
  for name,raw in files.items():fixture.put(fixture.tools/name,raw)
  original_open=Path.open
  def no_old_qa(path,*args,**kwargs):
   if Path(path).is_relative_to(fixture.project):raise AssertionError('old QA must not be read')
   return original_open(path,*args,**kwargs)
  with patch.object(Path,'open',no_old_qa),patch('subprocess.run',side_effect=AssertionError('no subprocess')):
   result=fixture.build()
  declaration=result['manifest']['gpu_preparation_code_contracts']
  self.assertEqual(declaration,writer.gpu_preparation_code_contracts(files))
  disk=json.loads((fixture.output/'ARM64-LOCAL-PREPARATION.json').read_text())
  self.assertEqual(disk['gpu_preparation_code_contracts'],declaration)
  for name,row in declaration['tools'].items():
   self.assertEqual(row['source_sha256'],result['manifest']['runtime_tools'][name])
   self.assertEqual((fixture.output/'native-runtime-tools'/name).read_bytes(),files[name])
  self.assertFalse(result['native_components_included']);self.assertFalse(result['parity']['previous_stage_read'])
 def test_authored_dummy_code_only_stage_does_not_fabricate_semantic_declaration(self):
  result=self.fixture().build()
  self.assertNotIn('gpu_preparation_code_contracts',result['manifest'])


if __name__=='__main__':unittest.main()
