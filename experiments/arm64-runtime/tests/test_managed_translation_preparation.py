"""Original translation inspector recovery and GUI-compatible confirmations."""
from pathlib import Path
import base64,hashlib,importlib.util,json,os,sys,tempfile,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'experiments/arm64-runtime/tools'))
import image_preparation_products as products
import prepare_local_aot_stage as writer
spec=importlib.util.spec_from_file_location('original_translation',ROOT/'scripts/chinese_translation.py')
original=importlib.util.module_from_spec(spec)
sys.path.insert(0,str(ROOT/'scripts'));spec.loader.exec_module(original)

class ManagedTranslation(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='bb-managed-translation-');self.addCleanup(self.temp.cleanup)
  self.root=Path(self.temp.name).resolve();self.stage=self.root/'stage';self.data=self.root/'data';self.folder=self.root/'汉化 / GOTY'
  self.data.mkdir(mode=0o700);(self.stage/'scripts').mkdir(parents=True);self.folder.mkdir(parents=True)
  (self.stage/'scripts/chinese_translation.py').write_bytes((ROOT/'scripts/chinese_translation.py').read_bytes())
  self.sha=hashlib.sha256((self.stage/'scripts/chinese_translation.py').read_bytes()).hexdigest()
  (self.stage/'SOURCE-PARITY.json').write_text(json.dumps(dict(effective_sources={'scripts/chinese_translation.py':self.sha})))
  files={}
  for name in original.FILES:
   path=self.folder/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(('authored '+name).encode())
   files[name]=dict(size=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
  (self.folder/original.MANIFEST).write_text(json.dumps(dict(format=1,language='11',files=files)))
  self.inspector=unittest.mock.Mock(side_effect=original.inspect)
 def query(self,roots,previous=None):
  rows={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for root in roots for p in Path(root).rglob('*')if p.is_file()}
  return dict(schema=1,complete=True,code_roots=False,rows=rows,unchanged=previous is not None and previous['rows']==rows)
 def run_check(self,**overrides):
  options=dict(stage=self.stage,data=self.data,folder=str(self.folder),language='11',inspect=self.inspector,query=self.query);options.update(overrides)
  return products.managed_translation(**options)
 def receipt(self):return next((self.data/'input-confirmations').glob('translation-*.json'))
 def test_unchanged_new_invocation_never_calls_original_scan_or_asset_hasher(self):
  self.assertTrue(self.run_check()['valid']);self.inspector.assert_called_once()
  with patch.object(original,'inspect',side_effect=AssertionError('full inspector')),patch.object(original,'digest',side_effect=AssertionError('asset hash')):
   self.assertTrue(self.run_check(inspect=original.inspect)['valid'])
  self.assertEqual(self.inspector.call_count,1)
 def test_restored_mtime_content_change_recovers_with_original_rejection(self):
  self.run_check();path=self.folder/original.FILES[0];old=path.stat();raw=path.read_bytes();path.write_bytes(b'X'*len(raw));os.utime(path,ns=(old.st_atime_ns,old.st_mtime_ns))
  with self.assertRaisesRegex(ValueError,'integrity'):self.run_check()
  self.assertEqual(self.inspector.call_count,2)
 def test_corrupt_and_missing_confirmation_only_revalidate_assets_once(self):
  self.run_check();path=self.receipt();path.write_bytes(b'{damaged');self.run_check();self.run_check();self.assertEqual(self.inspector.call_count,2)
  path.unlink();self.run_check();self.run_check();self.assertEqual(self.inspector.call_count,3)
 def test_uncertain_journal_never_publishes_or_reuses(self):
  self.run_check(query=lambda *args:None);self.run_check(query=lambda *args:None)
  self.assertEqual(self.inspector.call_count,2);self.assertFalse((self.data/'input-confirmations').exists())
 def test_changed_during_inspection_is_not_confirmed(self):
  calls=0
  def query(roots,previous):
   nonlocal calls;calls+=1
   return dict(schema=1,complete=True,code_roots=False,unchanged=False)
  self.run_check(query=query);self.assertEqual(calls,2);self.assertFalse((self.data/'input-confirmations').exists())
 def test_linked_receipt_does_not_overwrite_external_file_or_become_authority(self):
  self.run_check();path=self.receipt();path.unlink();external=self.root/'outside';external.write_text('preserve');path.symlink_to(external)
  self.run_check();self.assertEqual(external.read_text(),'preserve');self.assertTrue(path.is_symlink());self.assertEqual(self.inspector.call_count,2)
 def test_language_and_helper_identity_changes_cannot_reuse(self):
  self.run_check()
  with self.assertRaises(ValueError):self.run_check(language='10')
  (self.stage/'scripts/chinese_translation.py').write_text('changed')
  with self.assertRaises(ValueError):self.run_check()
 def test_python_receipt_roundtrips_swift_transport_with_unicode_and_slashes(self):
  self.run_check();path=self.receipt();document=json.loads(path.read_bytes());body=document['body']
  binding=body['binding'];expected=json.dumps(binding,sort_keys=True,ensure_ascii=False,separators=(',',':')).replace('/',r'\/').encode()
  self.assertEqual(path.name,'translation-'+hashlib.sha256(expected).hexdigest()+'.json')
  self.assertEqual(hashlib.sha256(products.managed_encoding(body)).hexdigest(),document['sha256'])
  self.assertTrue(json.loads(base64.b64decode(body['journal']))['complete'])
  self.assertTrue(self.run_check()['valid']);self.inspector.assert_called_once()

class Hook(unittest.TestCase):
 def test_real_entry_has_exact_reversible_hook_with_original_failure_and_legacy_path(self):
  run=(ROOT/'run.sh').read_text();log=(ROOT/'tools/macos/run_optimized.sh').read_text()
  old,new,*_=writer.projected_launcher_scripts(run,log)
  self.assertEqual(new.count(writer.TRANSLATION_HOOK),1)
  self.assertEqual(writer.original_image_preparation(new.replace(writer.HOOK,'',1)),old)
  self.assertEqual(writer.projected_launcher_scripts(new,log)[1],new)
  import subprocess
  result=subprocess.run(['/bin/bash','-n'],input=new,text=True,capture_output=True)
  self.assertEqual(result.returncode,0,result.stderr)
 def test_reviewed_source_alias_covers_only_this_actual_emitted_wrapper(self):
  import quick_restart_preparation as quick
  run=(ROOT/'run.sh').read_text();log=(ROOT/'tools/macos/run_optimized.sh').read_text()
  old,new,old_log,new_log,projection=writer.projected_launcher_scripts(run,log)
  sources={name:writer.sha(ROOT/name)for name in writer.SOURCE_SCRIPTS};sources['run.sh']=hashlib.sha256(old.encode()).hexdigest();sources['tools/macos/run_optimized.sh']=hashlib.sha256(old_log.encode()).hexdigest()
  effective={name:writer.sha(ROOT/name)for name in writer.SOURCE_SCRIPTS};effective['run.sh']=hashlib.sha256(new.encode()).hexdigest();effective['tools/macos/run_optimized.sh']=hashlib.sha256(new_log.encode()).hexdigest()
  parity=dict(original_sources=sources,effective_sources=effective,script_bodies_changed=[name for name in writer.SOURCE_SCRIPTS if sources[name]!=effective[name]],final_exec_hook_only=False,image_preparation_reuse=True,runtime_log_only_correction=True,source_projection=projection,source_repository_modified=False,previous_stage_read=False)
  sha=lambda value:hashlib.sha256((json.dumps(value,indent=2)+'\n').encode()).hexdigest()
  self.assertIn(sha(parity),quick.REVIEWED_SOURCE_SCHEDULE_ALIASES)
  previous=sha(parity);parity['effective_sources']['scripts/mods.py']='f'*64
  self.assertNotIn(sha(parity),quick.REVIEWED_SOURCE_SCHEDULE_ALIASES)

if __name__=='__main__':unittest.main()
