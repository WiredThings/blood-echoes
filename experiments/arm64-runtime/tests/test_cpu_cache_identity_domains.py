"""Identity-tool and offline-scheduling changes, with authored inputs only."""
from pathlib import Path
import hashlib,json,shutil,subprocess,sys,tempfile,unittest
D=Path(__file__).resolve().parents[1]

class Domains(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve(strict=True)
  self.source=self.root/'source';tools=self.source/'tools';tools.mkdir(parents=True)
  for name in ('make_cpu_cache_build.py','archive_identity.py'):shutil.copy2(D/'tools'/name,tools/name)
  self.build=self.root/'build';self.build.mkdir();self.renderer=self.root/'renderer';self.renderer.mkdir()
  self.compiler=self.build/'compiler.a';self.compiler.write_bytes(b'authored complete compiler input')
  self.abi=self.build/'abi.h';self.abi.write_bytes(b'authored actual ABI source')
  self.producer=self.build/'fex_disk_generate.h';self.producer.write_bytes(b'authored offline scheduling source')
 def run_identity(self,producer=True,legacy=False,extra=(),okay=True):
  tool=self.source/'tools/make_cpu_cache_build.py';header=self.build/'key.h';manifest=self.build/'key.json'
  command=[sys.executable,'-B',str(tool),'--source-root',str(self.source),'--build-root',str(self.build),'--renderer-root',str(self.renderer),
   '--runtime-part','compiler='+str(self.compiler),'--bridge-part','actual-ABI='+str(self.abi),'--header',str(header),'--manifest',str(manifest)]
  if producer:command.extend(['--bridge-part'if legacy else'--provenance-part',('frontend-header-'if legacy else'storage-header-')+'fex_disk_generate.h='+str(self.producer)])
  result=subprocess.run([*command,*extra],text=True,capture_output=True,timeout=5)
  if not okay:self.assertNotEqual(result.returncode,0);return result
  self.assertEqual(result.returncode,0,result.stderr)
  return json.loads(manifest.read_text()),header.read_bytes(),header.stat().st_mtime_ns
 def test_tool_text_is_provenance_not_a_compiler_input(self):
  a,body,mtime=self.run_identity()
  for name in ('make_cpu_cache_build.py','archive_identity.py'):
   with(self.source/'tools'/name).open('a')as stream:stream.write('\n# authored reporting/admission-only revision\n')
  b,new,stamp=self.run_identity()
  self.assertEqual((a['runtime_build'],a['bridge_build']),(b['runtime_build'],b['bridge_build']))
  self.assertEqual((body,mtime),(new,stamp));self.assertNotEqual(a['provenance_parts'],b['provenance_parts'])
  for label,name in [('identity-builder-source','make_cpu_cache_build.py'),('archive-normalizer-source','archive_identity.py')]:
   self.assertEqual(b['provenance_parts'][label],hashlib.sha256((self.source/'tools'/name).read_bytes()).hexdigest())
  self.assertNotEqual(b['bridge_parts']['builder-source'],b['provenance_parts']['identity-builder-source'])
  self.assertNotIn('builder-source',b['actual_input_parts']['bridge'])
 def test_producer_changes_retain_identity_and_header_stamp(self):
  a,body,mtime=self.run_identity();self.producer.write_bytes(b'authored different batching/recovery algorithm')
  b,new,stamp=self.run_identity();self.assertEqual((a['runtime_build'],a['bridge_build']),(b['runtime_build'],b['bridge_build']))
  self.assertEqual((body,mtime),(new,stamp));self.assertNotEqual(a['provenance_parts'],b['provenance_parts'])
  self.assertNotIn('frontend-header-fex_disk_generate.h',b['actual_input_parts']['bridge'])
 def test_old_cmake_argument_spelling_has_identical_contract(self):
  a,body,_=self.run_identity(legacy=True);b,new,_=self.run_identity()
  self.assertEqual((a['runtime_build'],a['bridge_build']),(b['runtime_build'],b['bridge_build']));self.assertEqual(body,new)
  self.assertEqual(a['provenance_parts'],b['provenance_parts'])
 def test_actual_compiler_and_abi_changes_still_invalidate(self):
  a,_,_=self.run_identity();self.compiler.write_bytes(b'authored changed compiler code/data')
  b,_,_=self.run_identity();self.assertNotEqual(a['runtime_build'],b['runtime_build']);self.assertEqual(a['bridge_build'],b['bridge_build'])
  self.abi.write_bytes(b'authored changed actual ABI source');c,_,_=self.run_identity()
  self.assertEqual(b['runtime_build'],c['runtime_build']);self.assertNotEqual(b['bridge_build'],c['bridge_build'])
 def test_unknown_header_is_not_classified_as_scheduling(self):
  other=self.build/'unknown.h';other.write_text('authored unknown contract A');args=['--bridge-part','frontend-header-unknown.h='+str(other)]
  a,_,_=self.run_identity(extra=args);other.write_text('authored unknown contract B');b,_,_=self.run_identity(extra=args)
  self.assertNotEqual(a['bridge_build'],b['bridge_build'])
 def test_exact_gpu_scope_path_edit_retains_cpu_bridge_identity(self):
  path=self.build/'preparation_runtime_paths.h';shutil.copy2(D/'src'/path.name,path)
  role='frontend-header-'+path.name;args=['--bridge-part',role+'='+str(path)]
  current,_,_=self.run_identity(extra=args)
  self.assertEqual(current['actual_input_parts']['bridge'][role],hashlib.sha256(path.read_bytes()).hexdigest())
  self.assertEqual(current['bridge_parts'][role],'853d1e9cfb3d5c52534ec719367fdac822a4c61fc4407991de38c8d1435c2e54')
  self.assertIn(role,current['reviewed_bridge_aliases'])
  with path.open('ab') as stream:stream.write(b'\n// Unaudited edit\n')
  changed,_,_=self.run_identity(extra=args)
  self.assertEqual(changed['runtime_build'],current['runtime_build'])
  self.assertNotEqual(changed['bridge_build'],current['bridge_build'])
  self.assertNotIn(role,changed['reviewed_bridge_aliases'])
 def test_producer_missing_symlink_or_escape_keeps_original_input_admission(self):
  self.producer.unlink();self.run_identity(okay=False)
  outside=self.root/'outside';outside.write_bytes(b'authored outside');self.producer.symlink_to(outside);self.run_identity(okay=False)
  self.producer.unlink();self.producer.write_bytes(b'authored inside')
  self.run_identity(producer=False,extra=['--provenance-part','storage-header-fex_disk_generate.h='+str(outside)],okay=False)
 def test_reserved_namespace_or_conflicting_producer_roles_rejected(self):
  self.run_identity(extra=['--runtime-part','builder-source='+str(self.compiler)],okay=False)
  self.run_identity(legacy=True,extra=['--provenance-part','storage-header-fex_disk_generate.h='+str(self.producer)],okay=False)

if __name__=='__main__':unittest.main()
