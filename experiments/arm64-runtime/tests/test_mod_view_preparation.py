"""Original loose-Mod policy, persistent views and independent event controls.

Authored files only. The deterministic journal uses scandir, allowing tests to
forbid the original walk/iterdir/import on the actual unchanged fast path.
Real Darwin journal and packaged game acceptance are separate evidence.
"""
from pathlib import Path
import hashlib,json,os,shutil,stat,sys,tempfile,unittest
from unittest.mock import Mock,patch
ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'experiments/arm64-runtime/tools'))
import image_preparation_products as products
import prepare_local_aot_stage as writer

class ModViews(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='bb-mod-views-');self.root=Path(self.temp.name).resolve()
  self.stage=self.root/'stage';self.game=self.root/'game';self.mods=self.root/'mods';self.out=self.root/'out';self.work=self.root/'work';self.config=self.root/'mods.json'
  for p in(self.stage,self.game,self.mods,self.out,self.work):p.mkdir(mode=0o700)
  (self.stage/'scripts').mkdir();shutil.copy2(ROOT/'scripts/mods.py',self.stage/'scripts/mods.py')
  (self.stage/'SOURCE-PARITY.json').write_text(json.dumps(dict(effective_sources={'scripts/mods.py':hashlib.sha256((self.stage/'scripts/mods.py').read_bytes()).hexdigest()})))
  self.put(self.game/'eboot.bin',b'authored ELF placeholder, never executed');self.put(self.game/'dvdroot_ps4/msg/test.bin',b'base')
  self.put(self.mods/'A/dvdroot_ps4/msg/test.bin',b'A');self.put(self.mods/'B/dvdroot_ps4/msg/test.bin',b'B');self.config.write_text(json.dumps(dict(order=['A','B'],disabled=[])))
 def tearDown(self):
  for parent,dirs,files in os.walk(self.root,followlinks=False):Path(parent).chmod(0o700)
  self.temp.cleanup()
 def put(self,path,raw):path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
 def query(self,roots,previous=None):
  rows=[]
  def visit(path):
   st=path.lstat();row=[str(path),st.st_ino,st.st_mode,st.st_size,st.st_mtime_ns,st.st_ctime_ns]
   if stat.S_ISLNK(st.st_mode):row.append(os.readlink(path))
   elif stat.S_ISREG(st.st_mode):row.append(hashlib.sha256(path.read_bytes()).hexdigest())
   rows.append(row)
   if stat.S_ISDIR(st.st_mode):
    with os.scandir(path)as children:
     for child in sorted(children,key=lambda p:p.name):visit(Path(child.path))
  for root in roots:visit(Path(root))
  current=hashlib.sha256(json.dumps(rows,separators=(',',':')).encode()).hexdigest()
  return dict(schema=1,complete=True,code_roots=False,snapshot=current,unchanged=previous is not None and previous['snapshot']==current)
 def prepare(self,**overrides):
  options=dict(stage=self.stage,game=self.game,out=self.out,mods=self.mods,config=self.config,enabled='1',last=None,work=self.work,query=self.query);options.update(overrides)
  return products.prepare_mod_overlay(**options)
 def bytes(self,result):return(result['game_root']/'dvdroot_ps4/msg/test.bin').read_bytes()
 def test_clean_cursor_keeps_overlap_and_refuses_changed_or_superseded_receipt(self):
  path=self.work/'cursor.json';rows=[[1,7,256,'/old']]
  anchor=dict(schema=1,complete=True,cursor=9,pins={'root':[1]},events=rows)
  body=dict(journal=anchor,selection='a');products.write(path,body)
  current=dict(anchor,next_cursor=9000,unchanged=True)
  for delta in [dict(unchanged=False),dict(complete=False),dict(next_cursor=8),dict(next_cursor=10),
                dict(cursor=11),dict(pins={}),dict(code_roots=True),dict(events=[[]])]:
   self.assertFalse(products.advance_clean_history(path,body,dict(current,**delta),65536))
   self.assertEqual(products.read(path),body)
  self.assertTrue(products.advance_clean_history(path,body,current,65536))
  saved=products.read(path);self.assertEqual(saved['journal']['cursor'],9000)
  self.assertEqual(saved['journal']['events'],rows)
  self.assertFalse(products.advance_clean_history(path,body,dict(current,next_cursor=20000),65536))
  self.assertEqual(products.read(path),saved)
 def test_clean_mod_checkpoint_preserves_view_and_is_optional(self):
  def query(roots,previous=None):
   result=self.query(roots,previous)
   return dict(result,pins={},cursor=1,next_cursor=9000,events=[])
  old=self.prepare(query=query)
  with patch.object(products,'write',side_effect=OSError('read only')):
   reused=self.prepare(query=query)
  self.assertTrue(reused['report']['view_reused']);self.assertFalse(reused['report']['history_advanced'])
  again=self.prepare(query=query)
  self.assertTrue(again['report']['history_advanced']);self.assertEqual(again['game_root'],old['game_root'])
 def test_unchanged_path_does_not_import_original_walk_or_rebuild_links(self):
  first=self.prepare();view=first['game_root'];inode=view.stat().st_ino
  with patch.object(products.importlib.util,'spec_from_file_location',side_effect=AssertionError('original import')),patch.object(os,'walk',side_effect=AssertionError('tree walk')),patch.object(Path,'iterdir',side_effect=AssertionError('directory enumeration')):
   second=self.prepare()
  self.assertEqual(second['game_root'],view);self.assertEqual(view.stat().st_ino,inode)
  self.assertEqual(second['report']['original_main_invoked'],0);self.assertEqual(second['report']['mod_trees_enumerated'],0);self.assertTrue(second['report']['view_reused']);self.assertEqual(self.bytes(second),b'B')
  self.assertEqual(stat.S_IMODE(view.stat().st_mode),0o500);self.assertEqual((self.game/'dvdroot_ps4/msg/test.bin').read_bytes(),b'base')
 def test_order_conflicts_and_restored_combination_reuse_original_view(self):
  first=self.prepare();original=self.config.read_bytes();self.assertEqual(self.bytes(first),b'B')
  self.config.write_text(json.dumps(dict(order=['B','A'])));reverse=self.prepare();self.assertEqual(self.bytes(reverse),b'A');self.assertNotEqual(first['game_root'],reverse['game_root'])
  self.config.write_bytes(original);restored=self.prepare();self.assertEqual(restored['game_root'],first['game_root']);self.assertEqual(restored['report']['original_main_invoked'],0)
 def test_disable_and_reenable_restore_matching_view_without_traversal(self):
  enabled=self.prepare();disabled=self.prepare(enabled='0');self.assertEqual(disabled['game_root'],self.game)
  self.assertTrue(self.prepare(enabled='0')['report']['view_reused']);restored=self.prepare();self.assertEqual(restored['game_root'],enabled['game_root']);self.assertTrue(restored['report']['view_reused'])
 def test_individual_switches_follow_original_disabled_and_append_policy(self):
  self.config.write_text(json.dumps(dict(order=['B','A'],disabled=['A'])));self.assertEqual(self.bytes(self.prepare()),b'B')
  self.put(self.mods/'C/dvdroot_ps4/msg/test.bin',b'new-C');self.assertEqual(self.bytes(self.prepare()),b'new-C')
 def test_source_edit_even_with_restored_mtime_rejects_previous_view_confirmation(self):
  first=self.prepare();path=self.mods/'B/dvdroot_ps4/msg/test.bin';before=path.stat();path.write_bytes(b'X');os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
  changed=self.prepare();self.assertEqual(self.bytes(changed),b'X');self.assertNotEqual(first['game_root'],changed['game_root']);self.assertEqual(changed['report']['original_main_invoked'],1)
 def test_base_addition_in_expanded_directory_is_visible_after_event(self):
  self.prepare();self.put(self.game/'dvdroot_ps4/msg/new.bin',b'new base asset');changed=self.prepare();self.assertEqual((changed['game_root']/'dvdroot_ps4/msg/new.bin').read_bytes(),b'new base asset');self.assertEqual(changed['report']['original_main_invoked'],1)
 def test_dedicated_last_layer_wins_and_uses_combined_confirmation(self):
  last=self.root/'dedicated';self.put(last/'dvdroot_ps4/msg/test.bin',b'last')
  check=Mock(return_value=dict(folder=str(last),valid=True));options=dict(last=last,translation=dict(helper='a'*64,language='11'),translation_check=check)
  first=self.prepare(**options);self.assertEqual(self.bytes(first),b'last');self.assertEqual(check.call_count,1)
  check.side_effect=AssertionError('duplicate dedicated resource confirmation');second=self.prepare(**options);self.assertTrue(second['report']['view_reused']);self.assertEqual(self.bytes(second),b'last')
  disabled=self.prepare(**{**options,'enabled':'0','translation_check':lambda:dict(folder=str(last),valid=True)});self.assertEqual(self.bytes(disabled),b'last')
 def test_modified_translation_during_confirmation_does_not_publish_view(self):
  last=self.root/'dedicated';self.put(last/'dvdroot_ps4/msg/test.bin',b'last')
  def check():self.put(last/'dvdroot_ps4/msg/test.bin',b'changed during check');return dict(folder=str(last),valid=True)
  result=self.prepare(last=last,translation=dict(helper='a'*64,language='11'),translation_check=check)
  self.assertFalse(result['report']['view_published']);self.assertEqual(result['game_root'].parent,self.out)
 def test_changed_translation_protocol_cannot_adopt_old_proof(self):
  last=self.root/'dedicated';self.put(last/'dvdroot_ps4/msg/test.bin',b'last');check=Mock(return_value=dict(folder=str(last),valid=True))
  self.prepare(last=last,translation=dict(helper='a'*64),translation_check=check)
  second=self.prepare(last=last,translation=dict(helper='b'*64),translation_check=check)
  self.assertEqual(second['report']['original_main_invoked'],1);self.assertEqual(check.call_count,2)
 def test_legacy_neighbor_appearance_and_direct_loose_layout_keep_original_policy(self):
  self.prepare(enabled='0');legacy=Path(str(self.game)+'-mods');self.put(legacy/'dvdroot_ps4/adhoc/new.bin',b'legacy')
  loose=self.root/'loose';self.put(loose/'dvdroot_ps4/msg/test.bin',b'direct');result=self.prepare(mods=loose)
  self.assertEqual(self.bytes(result),b'direct');self.assertEqual((result['game_root']/'dvdroot_ps4/adhoc/new.bin').read_bytes(),b'legacy');self.assertTrue(self.prepare(mods=loose)['report']['view_reused'])
 def test_disabled_missing_root_and_invalid_config_are_ignored_as_original(self):
  absent=self.root/'not-there';self.config.write_text('{invalid');first=self.prepare(enabled='0',mods=absent);self.assertEqual(first['game_root'],self.game)
  self.put(absent/'A/dvdroot_ps4/msg/test.bin',b'ignored');self.assertTrue(self.prepare(enabled='0',mods=absent)['report']['view_reused'])
 def test_missing_optional_mod_root_creation_invalidates_base_only_confirmation(self):
  absent=self.root/'not-there';first=self.prepare(mods=absent);self.assertEqual(first['game_root'],self.game)
  self.put(absent/'A/dvdroot_ps4/msg/test.bin',b'new mod');second=self.prepare(mods=absent);self.assertEqual(self.bytes(second),b'new mod');self.assertEqual(second['report']['original_main_invoked'],1)
 def test_corrupt_receipt_and_damaged_view_recover_locally(self):
  first=self.prepare();receipt=next((self.work/'mod-views-v1').glob('selection-*.json'));receipt.write_text('{damaged')
  recovered=self.prepare();self.assertEqual(self.bytes(recovered),b'B');self.assertEqual(recovered['report']['original_main_invoked'],1)
  view=recovered['game_root'];(view/'dvdroot_ps4/msg').chmod(0o700);(view/'dvdroot_ps4/msg/test.bin').unlink();(view/'dvdroot_ps4/msg').chmod(0o500)
  repaired=self.prepare();self.assertEqual(self.bytes(repaired),b'B');self.assertEqual(repaired['report']['original_main_invoked'],1);self.assertTrue(first['game_root'].exists());self.assertTrue(self.prepare()['report']['view_reused'])
 def test_unavailable_history_returns_original_temporary_role(self):
  result=self.prepare(query=lambda *args:None);self.assertEqual(result['game_root'].parent,self.out);self.assertFalse(result['report']['view_published']);self.assertEqual(stat.S_IMODE(result['game_root'].stat().st_mode),0o700)
  self.assertFalse(list((self.work/'mod-views-v1/generations').iterdir()))
 def test_lost_publication_journal_returns_original_writable_temporary_tree(self):
  def query(roots,previous=None):
   if previous is None and any(Path(p).is_relative_to(self.work/'mod-views-v1/generations')for p in roots):return None
   return self.query(roots,previous)
  result=self.prepare(query=query);self.assertEqual(result['game_root'].parent,self.out);self.assertFalse(result['report']['view_published']);self.assertFalse(list((self.work/'mod-views-v1/generations').iterdir()))
  for parent,dirs,names in os.walk(result['game_root'],followlinks=False):self.assertTrue(Path(parent).stat().st_mode&0o200)
 def test_external_symlink_selected_folder_is_in_source_history(self):
  outside=self.root/'external';self.put(outside/'dvdroot_ps4/msg/test.bin',b'external');(self.mods/'Z').symlink_to(outside,target_is_directory=True)
  self.assertEqual(self.bytes(self.prepare()),b'external');self.assertTrue(self.prepare()['report']['view_reused'])
  self.put(outside/'dvdroot_ps4/msg/test.bin',b'edited external');result=self.prepare();self.assertEqual(self.bytes(result),b'edited external');self.assertEqual(result['report']['original_main_invoked'],1)
 def test_normal_many_mods_share_one_parent_history_instead_of_hitting_root_limit(self):
  for index in range(24):self.put(self.mods/('Extra%02d'%index)/'dvdroot_ps4/adhoc'/('%02d.bin'%index),b'extra')
  first=self.prepare();self.assertTrue(first['report']['view_published']);second=self.prepare();self.assertTrue(second['report']['view_reused']);self.assertEqual(second['report']['original_main_invoked'],0)
 def test_many_independent_external_roots_keep_original_loading_fallback(self):
  for index in range(18):
   target=self.root/('external%02d'%index);self.put(target/'dvdroot_ps4/adhoc'/('%02d.bin'%index),b'extra');(self.mods/('External%02d'%index)).symlink_to(target,target_is_directory=True)
  result=self.prepare();self.assertFalse(result['report']['view_published']);self.assertEqual(result['game_root'].parent,self.out);self.assertEqual((result['game_root']/'dvdroot_ps4/adhoc/17.bin').read_bytes(),b'extra')
 def test_legacy_neighbor_creation_invalidates_same_selection(self):
  self.prepare();legacy=Path(str(self.game)+'-mods');self.put(legacy/'dvdroot_ps4/adhoc/new.bin',b'legacy')
  result=self.prepare();self.assertEqual(result['report']['original_main_invoked'],1);self.assertEqual((result['game_root']/'dvdroot_ps4/adhoc/new.bin').read_bytes(),b'legacy')
 def test_view_changed_during_integrity_pass_is_rebuilt_not_returned_as_fallback(self):
  import launcher_source_view
  original=launcher_source_view.overlay_shape
  def changed(view,*args):
   result=original(view,*args);folder=view/'dvdroot_ps4/msg';folder.chmod(0o700);leaf=folder/'test.bin';leaf.unlink();leaf.symlink_to(self.game/'dvdroot_ps4/msg/test.bin');folder.chmod(0o500);return result
  with patch.object(launcher_source_view,'overlay_shape',side_effect=changed):result=self.prepare()
  self.assertFalse(result['report']['view_published']);self.assertEqual(result['report']['original_main_invoked'],2);self.assertEqual(result['game_root'].parent,self.out);self.assertEqual(self.bytes(result),b'B');self.assertFalse(list((self.work/'mod-views-v1/generations').iterdir()))
 def test_unsafe_cache_link_is_optional_and_does_not_write_outside(self):
  outside=self.root/'foreign';outside.mkdir();(self.work/'mod-views-v1').symlink_to(outside,target_is_directory=True)
  result=self.prepare();self.assertEqual(self.bytes(result),b'B');self.assertEqual(result['game_root'].parent,self.out);self.assertFalse(list(outside.iterdir()))
 def test_tampered_original_helper_never_becomes_a_cache_fallback(self):
  self.prepare();(self.stage/'scripts/mods.py').write_text('raise AssertionError("never import")')
  with self.assertRaisesRegex(ValueError,'identity'):self.prepare()
 def test_original_unsupported_system_replacement_is_still_fatal(self):
  self.prepare();self.put(self.mods/'B/eboot.bin',b'unsupported system override')
  with self.assertRaisesRegex(ValueError,'Executable/system'):self.prepare()
 def test_relocated_identical_launcher_does_not_rebuild_the_view(self):
  first=self.prepare();other=self.root/'relocated';shutil.copytree(self.stage,other)
  result=self.prepare(stage=other);self.assertEqual(result['game_root'],first['game_root']);self.assertTrue(result['report']['view_reused'])

class GeneratedEntry(unittest.TestCase):
 def test_deferred_validation_cannot_be_emitted_without_its_combined_mod_entry(self):
  run=(ROOT/'run.sh').read_text();log=(ROOT/'tools/macos/run_optimized.sh').read_text()
  with self.assertRaisesRegex(ValueError,'exact original Mod anchor'):writer.projected_launcher_scripts(run.replace(writer.ORIGINAL_MODS,''),log)
 def test_combined_entry_and_original_cleanup_are_exactly_reversible(self):
  run=(ROOT/'run.sh').read_text();log=(ROOT/'tools/macos/run_optimized.sh').read_text()
  old,new,*_=writer.projected_launcher_scripts(run,log)
  self.assertEqual(new.count(writer.MODS_HOOK),1);self.assertEqual(new.count(writer.TRANSLATION_HOOK),1)
  self.assertNotIn('--prepare-translation',new);self.assertIn('--prepare-mods',new)
  self.assertEqual(writer.original_image_preparation(new.replace(writer.HOOK,'',1)),old)
  self.assertEqual(writer.projected_launcher_scripts(new,log)[1],new)
  previous=run.replace(writer.ORIGINAL_TRANSLATION,writer.LEGACY_TRANSLATION_HOOK)
  self.assertEqual(writer.projected_launcher_scripts(previous,log)[1],new)

if __name__=='__main__':unittest.main()
