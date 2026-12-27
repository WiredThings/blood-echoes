"""Complete package metadata keeps exact donor and separate normal provenance."""
from pathlib import Path
import copy,hashlib,json,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import prepare_complete_local_install as stage

class SourceManifest(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
  self.original=dict(source_commit='1'*40,source='https://github.com/original/donor',components=['bbport','FEXCore','SDL3'],license_files=['licenses/FEX/LICENSE','licenses/SDL3/LICENSE'],game_or_compiled_game_assets_included=False,dependency_revision={'FEXCore':'original exact upstream revision'},unknown_origin_note='preserve this metadata')
  self.raw=json.dumps(self.original,indent=3).encode()+b'\n';self.path=self.root/'SOURCE-MANIFEST.json';self.path.write_bytes(self.raw)
  self.sources=dict(native_revision='2'*40,CPU_revision='3'*40,GUI_revision='4'*40)
  for relative in self.original['license_files']:
   path=self.root/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(relative.encode())
 def finish(self,revision='5'*40,sources=None):return stage.complete_source_manifest(self.root,revision,self.sources if sources is None else sources,source_url='https://github.com/WiredThings/blood-echoes')
 def test_current_package_revision_does_not_relabel_native_or_donor_sources(self):
  before={p:p.read_bytes()for p in self.root.glob('licenses/*/LICENSE')};result=self.finish()
  self.assertEqual(result['source_commit'],'5'*40);self.assertEqual(result['normal_build_sources'],dict(CPU='3'*40,GPU='2'*40,GUI='4'*40))
  self.assertEqual(result['origin']['source_commit'],'1'*40);self.assertEqual(result['origin']['source'],self.original['source'])
  self.assertEqual((self.root/result['origin']['path']).read_bytes(),self.raw)
  self.assertEqual(result['origin']['sha256'],hashlib.sha256(self.raw).hexdigest())
  self.assertEqual({p:p.read_bytes()for p in before},before)
  for key in ('components','license_files','dependency_revision','unknown_origin_note','game_or_compiled_game_assets_included'):self.assertEqual(result[key],self.original[key])
 def test_existing_single_native_revision_is_reported_as_actual_CPU_and_GPU(self):
  sources=dict(native_revision='2'*40,GUI_revision='4'*40);result=self.finish(sources=sources)
  self.assertEqual(result['normal_build_sources'],dict(CPU='2'*40,GPU='2'*40,GUI='4'*40))
 def test_second_complete_assembly_retains_whole_previous_document_and_base_origin(self):
  first=self.finish();first_raw=self.path.read_bytes();base_origin=self.root/first['origin']['path'];result=self.finish('6'*40)
  self.assertEqual((self.root/result['origin']['path']).read_bytes(),first_raw);self.assertEqual(base_origin.read_bytes(),self.raw)
  self.assertEqual(result['origin']['source_commit'],'5'*40);self.assertEqual(result['normal_build_sources'],first['normal_build_sources'])
 def test_existing_exact_origin_is_kept_without_rewrite(self):
  name='SOURCE-MANIFEST.origin-'+hashlib.sha256(self.raw).hexdigest()+'.json';origin=self.root/name;origin.write_bytes(self.raw);inode=origin.stat().st_ino
  self.finish();self.assertEqual(origin.stat().st_ino,inode);self.assertEqual(origin.read_bytes(),self.raw)
 def test_corrupt_or_linked_existing_origin_refuses_without_modifying_metadata(self):
  name='SOURCE-MANIFEST.origin-'+hashlib.sha256(self.raw).hexdigest()+'.json';origin=self.root/name;origin.write_bytes(b'different donor')
  with self.assertRaisesRegex(ValueError,'origin changed'):self.finish()
  self.assertEqual(self.path.read_bytes(),self.raw);origin.unlink();origin.symlink_to(self.path)
  with self.assertRaisesRegex(ValueError,'canonical owned'):self.finish()
  self.assertEqual(self.path.read_bytes(),self.raw)
 def test_malformed_revision_or_missing_license_document_cannot_claim_current_source(self):
  for revision in ('short',True,'g'*40):
   with self.subTest(revision=revision),self.assertRaises(ValueError):self.finish(revision)
  self.assertEqual(self.path.read_bytes(),self.raw)
  self.path.write_text('[]')
  with self.assertRaisesRegex(ValueError,'source/license metadata'):self.finish()
  self.assertFalse(list(self.root.glob('SOURCE-MANIFEST.origin-*')))
 def test_actual_remote_is_public_and_does_not_leak_credentials_or_private_paths(self):
  for remote,want in [('https://user:secret@github.com/WiredThings/blood-echoes.git?token=secret','https://github.com/WiredThings/blood-echoes'),('git@github.com:WiredThings/blood-echoes.git','https://github.com/WiredThings/blood-echoes'),('ssh://git@github.com/WiredThings/blood-echoes.git','https://github.com/WiredThings/blood-echoes')]:
   with self.subTest(remote=remote),patch.object(stage.subprocess,'check_output',return_value=remote+'\n'):
    self.assertEqual(stage.package_source_url(self.root),want)
  with patch.object(stage.subprocess,'check_output',return_value='/private/local-source\n'):
   with self.assertRaisesRegex(ValueError,'public source origin'):stage.package_source_url(self.root)

if __name__=='__main__':unittest.main()
