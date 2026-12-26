"""Explicit authored save/config/code seeds; no GUI, native tools or old QA state."""
from pathlib import Path
import json,plistlib,subprocess,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import qa_launch_namespace as q

class Namespace(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  self.project=self.root/'prototype'
  for name in ('evidence','apps'):(self.project/name).mkdir(parents=True)
  for name in ('CUSA03173-1.09','chinese-retranslation-11'):(self.root/'assets'/name).mkdir(parents=True)
  self.app=self.project/'evidence/source.app';self.seed=self.root/'explicit-user';self.settings=self.root/'explicit-settings'
  for name,raw in {'Contents/MacOS/bbport':b'authored current GUI','Contents/Resources/AppIcon.icns':b'author icon',
   'Contents/Resources/BBLauncher_BBLauncher.bundle/en.lproj/Localizable.strings':b'author locale',
   'Contents/Resources/bbport/bin/bb-probe-metal':b'author current CPU'}.items():
   p=self.app/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
  (self.app/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier='io.github.bbport.optimized',CFBundleExecutable='bbport',BBSourceCommit='a'*40)))
  save=self.seed/'savedata/1/CUSA00207/SPRJ0005/userdata0000';save.parent.mkdir(parents=True);save.write_bytes(b'authored save')
  self.settings.mkdir()
  for name in ('bbport.ini','mods.json','patches.json'):(self.settings/name).write_text('authored '+name)
  self.addCleanup(patch.stopall);patch.object(q,'PRIVATE_PROJECT',self.project).start()
  for name in ('Popen','run','check_output'):patch.object(subprocess,name,side_effect=AssertionError('namespace cannot invoke old helpers or native tools')).start()
 def create(self):return q.create(source_app=self.app,seed_user=self.seed,settings_root=self.settings,project=self.project)
 def test_no_old_state_helper_application_or_gui_build_required(self):
  before=q.snapshot(self.seed/'savedata');configs={p.name:p.read_bytes()for p in self.settings.iterdir()}
  case=self.create();self.assertEqual(q.snapshot(self.seed/'savedata'),before)
  for name,raw in configs.items():self.assertEqual((Path(case['data'])/name).read_bytes(),raw);self.assertEqual((self.settings/name).read_bytes(),raw)
  self.assertEqual((Path(case['user'])/'savedata/1/CUSA00207/SPRJ0005/userdata0000').read_bytes(),b'authored save')
  self.assertFalse((self.project/'tools').exists());self.assertFalse((self.project/'build').exists());self.assertFalse((self.project/'launcher-component-stage').exists())
  prefs=plistlib.loads(Path(case['preferences']).read_bytes());self.assertFalse(prefs['online']);self.assertFalse(prefs['cloudSaves'])
  self.assertFalse(prefs['cpuProfile']);self.assertFalse(prefs['gpuProfile']);self.assertNotIn('BB_PAD_FILE',prefs['extraEnv'])
  info=plistlib.loads((Path(case['app'])/'Contents/Info.plist').read_bytes());self.assertEqual(info['BBSourceCommit'],'a'*40)
  self.assertEqual(info['BBPreviewDataPath'],case['root']);self.assertNotEqual(info['CFBundleIdentifier'],'io.github.bbport.optimized')
 def test_repeated_setup_is_disjoint_and_preserves_first_qa(self):
  first=self.create();original=Path(first['preferences']).read_bytes();second=self.create()
  self.assertNotEqual(first['root'],second['root']);self.assertNotEqual(first['app'],second['app']);self.assertEqual(Path(first['preferences']).read_bytes(),original)
 def test_linked_and_hardlinked_save_refused_before_state_creation(self):
  p=self.seed/'savedata/link';p.symlink_to(self.settings/'bbport.ini')
  with self.assertRaises(ValueError):self.create()
  p.unlink();source=self.seed/'savedata/1/CUSA00207/SPRJ0005/userdata0000';p.hardlink_to(source)
  with self.assertRaises(ValueError):self.create()
  self.assertFalse((self.project/'state').exists())
 def test_config_size_bound_precedes_namespace_creation(self):
  with(self.settings/'bbport.ini').open('wb')as f:f.truncate((4<<20)+1)
  with self.assertRaisesRegex(ValueError,'bounded'):self.create()
  self.assertFalse((self.project/'state').exists())
 def test_title_id_mapping_changes_only_explicit_new_copy(self):
  one=self.seed/'savedata/1';(one/'CUSA00207').rename(one/'CUSA03173');case=self.create()
  self.assertTrue((one/'CUSA03173').is_dir());self.assertFalse((one/'CUSA00207').exists())
  self.assertTrue((Path(case['user'])/'savedata/1/CUSA00207').is_dir())

if __name__=='__main__':unittest.main()
