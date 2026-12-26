"""Mod dependency scope with an independent complete author event ledger.

The ledger scans author fixtures only; production never uses it as a watcher.
"""
from pathlib import Path
import copy,hashlib,json,os,shutil,stat,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_mod_view_preparation as fixture
import image_preparation_products as products


class SelectionEvents(unittest.TestCase):
 def setUp(self):
  self.f=fixture.ModViews();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.snapshots={};self.tick=1
 def key(self,token):
  return json.dumps([token['pins'],token['cursor'],token['events']],sort_keys=True,separators=(',',':'))
 def rows(self,roots):
  result={}
  def visit(path):
   s=path.lstat();value=[s.st_dev,s.st_ino,s.st_mode,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
   if stat.S_ISLNK(s.st_mode):value.append(os.readlink(path))
   elif stat.S_ISREG(s.st_mode):value.append(hashlib.sha256(path.read_bytes()).hexdigest())
   result[str(path)]=value
   if stat.S_ISDIR(s.st_mode):
    with os.scandir(path)as children:
     for p in children:visit(Path(p.path))
  for root in roots:visit(Path(root))
  return result
 def query(self,roots,previous=None):
  self.tick+=1;rows=self.rows(roots);pins={}
  for root in roots:
   p=Path(root);s=p.lstat();pins[str(p)]=[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'author-volume','/']
  old=self.snapshots.get(self.key(previous))if previous is not None else None
  changed=[]if old is None else sorted(p for p in rows.keys()|old.keys()if rows.get(p)!=old.get(p))
  events=copy.deepcopy(previous['events'])if previous is not None else[]
  for n,path in enumerate(changed):
   device=(rows.get(path)or old[path])[0];events.append([device,self.tick*1000+n+1,0x1000,path])
  token=dict(schema=1,complete=True,code_roots=False,pins=pins,cursor=previous['cursor']if previous is not None else self.tick,
   next_cursor=self.tick,events=events,unchanged=previous is not None and old is not None and not changed and pins==previous['pins'])
  self.snapshots[self.key(token)]=rows
  compact={**token,'cursor':token['next_cursor']};self.snapshots[self.key(compact)]=rows
  return token
 def prepare(self,**changes):return self.f.prepare(query=self.query,**changes)
 def disabled(self):self.f.config.write_text(json.dumps(dict(order=['A','B'],disabled=['A'])))
 def test_disabled_content_edit_addition_removal_and_same_name_update_do_not_rebuild_selected_view(self):
  self.disabled();first=self.prepare();view=first['game_root']
  self.f.put(self.f.mods/'A/dvdroot_ps4/msg/test.bin',b'changed disabled asset')
  changes=[lambda:None,lambda:self.f.put(self.f.mods/'A/dvdroot_ps4/msg/new.bin',b'new disabled asset'),
   lambda:(self.f.mods/'A/dvdroot_ps4/msg/new.bin').unlink()]
  for change in changes:
   change()
   with patch.object(products.importlib.util,'spec_from_file_location',side_effect=AssertionError('disabled content replayed original merger')):
    current=self.prepare()
   self.assertEqual(current['game_root'],view);self.assertEqual(self.f.bytes(current),b'B')
   self.assertGreater(current['report']['ignored_disabled_content_events'],0)
  shutil.rmtree(self.f.mods/'A');self.f.put(self.f.mods/'A/dvdroot_ps4/msg/test.bin',b'new imported disabled version')
  current=self.prepare();self.assertEqual(current['game_root'],view);self.assertEqual(current['report']['original_main_invoked'],0)
 def test_enabled_content_and_actual_load_order_still_rebuild_through_original_merger(self):
  self.disabled();first=self.prepare();self.f.put(self.f.mods/'B/dvdroot_ps4/msg/test.bin',b'changed active')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'changed active');self.assertEqual(current['report']['original_main_invoked'],1)
  self.f.config.write_text(json.dumps(dict(order=['B','A'],disabled=[])))
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'A');self.assertEqual(current['report']['original_main_invoked'],1)
 def test_parent_discovery_keeps_new_auto_enabled_mods_and_new_valid_layouts(self):
  self.disabled();self.prepare();self.f.put(self.f.mods/'C/dvdroot_ps4/msg/test.bin',b'new auto-enabled')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'new auto-enabled');self.assertEqual(current['report']['original_main_invoked'],1)
  shutil.rmtree(self.f.mods/'C');current=self.prepare()
  self.assertEqual(self.f.bytes(current),b'B');self.assertEqual(current['report']['original_main_invoked'],1)
  invalid=self.f.mods/'Z';invalid.mkdir();(invalid/'readme.txt').write_text('not a Mod yet');self.prepare()
  self.f.put(invalid/'dvdroot_ps4/msg/test.bin',b'newly recognized layout')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'newly recognized layout');self.assertEqual(current['report']['original_main_invoked'],1)
 def test_disabled_folder_rename_to_new_auto_enabled_name_cannot_be_ignored(self):
  self.disabled();self.prepare();(self.f.mods/'A').rename(self.f.mods/'Z')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'A');self.assertEqual(current['report']['original_main_invoked'],1)
 def test_active_alias_into_disabled_name_retains_content_dependency(self):
  self.disabled();(self.f.mods/'Z').symlink_to(self.f.mods/'A',target_is_directory=True);self.prepare()
  self.f.put(self.f.mods/'A/dvdroot_ps4/msg/test.bin',b'active alias changed')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'active alias changed');self.assertEqual(current['report']['original_main_invoked'],1)
  self.assertEqual(current['report']['ignored_disabled_content_events'],0)
 def test_active_symlink_route_through_disabled_folder_keeps_intermediate_link_dependency(self):
  self.disabled();outside=self.f.root/'outside-chain';other=self.f.root/'other-chain'
  self.f.put(outside/'dvdroot_ps4/msg/test.bin',b'first chain target')
  self.f.put(other/'dvdroot_ps4/msg/test.bin',b'replacement chain target')
  shutil.rmtree(self.f.mods/'A');(self.f.mods/'A').mkdir()
  alias=self.f.mods/'A/bridge';alias.symlink_to(outside,target_is_directory=True)
  (self.f.mods/'Z').symlink_to(alias,target_is_directory=True)
  self.assertEqual(self.f.bytes(self.prepare()),b'first chain target')
  alias.unlink();alias.symlink_to(other,target_is_directory=True)
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'replacement chain target')
  self.assertEqual(current['report']['original_main_invoked'],1)
  self.assertEqual(current['report']['ignored_disabled_content_events'],0)
 def test_final_layer_and_base_inside_disabled_folder_remain_actual_inputs(self):
  self.disabled();first=self.prepare(last=self.f.mods/'A');self.assertEqual(self.f.bytes(first),b'A')
  self.f.put(self.f.mods/'A/dvdroot_ps4/msg/test.bin',b'current final layer')
  current=self.prepare(last=self.f.mods/'A');self.assertEqual(self.f.bytes(current),b'current final layer');self.assertEqual(current['report']['original_main_invoked'],1)
  self.f.put(self.f.mods/'A/eboot.bin',b'authored base executable')
  first=self.prepare(game=self.f.mods/'A');self.f.put(self.f.mods/'A/eboot.bin',b'changed base executable')
  current=self.prepare(game=self.f.mods/'A');self.assertEqual(current['report']['original_main_invoked'],1)
  self.assertEqual((current['game_root']/'eboot.bin').read_bytes(),b'changed base executable')
 def test_external_custom_selected_mod_keeps_its_own_event_dependency(self):
  self.disabled();outside=self.f.root/'outside-custom';self.f.put(outside/'dvdroot_ps4/msg/test.bin',b'external')
  (self.f.mods/'Z').symlink_to(outside,target_is_directory=True);self.prepare()
  self.f.put(outside/'dvdroot_ps4/msg/test.bin',b'changed external custom Mod')
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'changed external custom Mod');self.assertEqual(current['report']['original_main_invoked'],1)
 def test_lost_or_incomplete_history_never_ignores_disabled_changes(self):
  self.disabled();self.prepare();self.f.put(self.f.mods/'A/dvdroot_ps4/msg/test.bin',b'changed')
  current=self.f.prepare(query=lambda *args:None);self.assertEqual(current['report']['original_main_invoked'],1)
  self.assertFalse(current['report']['view_reused'])
  self.assertEqual(current['game_root'].parent,self.f.out)
 def test_unrelated_configuration_format_and_disabled_set_order_keep_effective_selection(self):
  self.disabled();first=self.prepare()
  self.f.config.write_text('{ "order": ["A", "B", "B"], "disabled": ["A", "A"], "note": "unused" }')
  with patch.object(products.importlib.util,'spec_from_file_location',side_effect=AssertionError('non-selection config edit replayed merge')):
   current=self.prepare()
  self.assertEqual(current['game_root'],first['game_root']);self.assertEqual(current['report']['original_main_invoked'],0)
 def test_invalid_configuration_stays_raw_and_original_loader_owns_refusal(self):
  self.prepare();self.f.config.write_bytes(b'{invalid original config')
  self.assertEqual(products.mod_configuration(self.f.config),dict(invalid_sha256=hashlib.sha256(self.f.config.read_bytes()).hexdigest()))
  with self.assertRaises(ValueError):self.prepare()
 def test_non_original_json_encodings_cannot_reuse_a_valid_utf8_selection(self):
  self.f.config.write_text('{}');self.prepare()
  for raw in ('{}'.encode('utf-16'),b'\xef\xbb\xbf{}',b'{"order":[]\xff}'):
   with self.subTest(raw=raw):
    self.f.config.write_bytes(raw)
    self.assertEqual(products.mod_configuration(self.f.config),dict(invalid_sha256=hashlib.sha256(raw).hexdigest()))
    with self.assertRaises(ValueError):self.prepare()
 def test_exact_unicode_and_unknown_order_follow_original_string_membership(self):
  self.f.config.write_text(json.dumps(dict(order=['é','e\u0301','future','future'],disabled=['e\u0301'])))
  self.assertEqual(products.mod_configuration(self.f.config),dict(order=['é','future'],disabled=['e\u0301']))
  first=products.mod_configuration(self.f.config);self.f.config.write_text(json.dumps(dict(order=['é','e\u0301'],disabled=['é'])))
  self.assertNotEqual(first,products.mod_configuration(self.f.config))
 def test_optional_semantic_projection_does_not_add_a_configuration_size_limit(self):
  self.f.config.write_text(json.dumps(dict(order=['A','B'],note='x'*(1024*1024))))
  identity=products.mod_configuration(self.f.config)
  self.assertEqual(identity,dict(raw_sha256=hashlib.sha256(self.f.config.read_bytes()).hexdigest()))
  current=self.prepare();self.assertEqual(self.f.bytes(current),b'B')
  self.assertTrue(self.prepare()['report']['view_reused'])

if __name__=='__main__':unittest.main()
