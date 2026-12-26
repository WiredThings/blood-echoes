"""Only original complete-walk hints can skip unused SQLite for exact temps."""
from pathlib import Path
import copy,json,os,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import quick_restart_preparation as quick
import startup_change_journal as journal
import warm_product_inventory as inventory
import test_warm_preparation as fixture


class TemporaryAuthority(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Warm();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.library,self.candidate=self.f.runtime_writer_temporaries()
  self.keytmp=self.f.cache/'CUSA03173-metal-relaxed-pt2-img2d-v2-vsinv1-arm64-srt1/g_0x0123.key.tmp'
  self.keytmp.parent.mkdir()
  self.startup=self.candidate.parent/'startup-entry.json.tmp-123-4'
  for i in range(270):(self.f.cache/str(i)).write_bytes(b'authored immutable product')
 def published(self):
  self.assertTrue(self.f.publish());schedule=self.f.load();self.assertIsNotNone(schedule)
  self.assertEqual(schedule['products']['files']['storage'],'sqlite-v1')
  return schedule['products']
 def events(self,products,paths):
  old=dict(schema=1,pins={'root':[1,0,0,0,0,0,'/']},events=[])
  current=dict(schema=1,unchanged=False,events=[[1,i+1,0,str(p).lstrip('/')]for i,p in enumerate(paths)])
  return quick._product_journal(products,old),current
 def check_events(self,products,paths,*,open_forbidden=False,final=True):
  products,current=self.events(products,paths);diagnostic={}
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=final):
   if open_forbidden:
    with patch.object(inventory,'Reader',side_effect=AssertionError('transient-only event consumed full inventory')):
     result=quick._products_current(products,self.f.f.context,lambda:None,diagnostic)
   else:result=quick._products_current(products,self.f.f.context,lambda:None,diagnostic)
  return result,diagnostic
 def test_real_complete_publisher_and_private_hint_skip_only_absent_precise_names(self):
  products=self.published();self.assertIs(type(products),quick._ConfirmedProducts)
  result,work=self.check_events(products,[self.library,self.candidate,self.keytmp,self.startup],open_forbidden=True)
  self.assertTrue(result)
  self.assertEqual({k:v for k,v in work.items()if k.startswith('inventory_')},dict(inventory_full_checks=0,inventory_row_lookups=0,inventory_verified_bytes=0))
 def test_caller_authored_dict_with_same_claim_cannot_grant_authority(self):
  products=dict(self.published())
  with patch.object(inventory,'Reader',wraps=inventory.Reader)as reader:
   self.assertTrue(self.check_events(products,[self.library])[0]);reader.assert_called_once()
 def test_registered_uuid_delete_retains_old_read_and_failure(self):
  self.library.write_bytes(b'registered real input');products=self.published()
  self.assertNotIn('temporary_names',products);self.library.unlink()
  with self.assertRaises(FileNotFoundError):self.check_events(products,[self.library])
 def test_legacy_wrong_schema_or_changed_claim_keeps_original_inventory_lookup(self):
  self.published();path=quick._warm_path(self.f.f.gpu,quick.warm_binding(self.f.bound));raw=path.read_bytes()
  for change in ('missing','bool-schema','wrong-schema','inventory','scope','generation'):
   document=json.loads(raw);products=document['body']['products'];claim=products['temporary_names']
   if change=='missing':products.pop('temporary_names')
   elif change=='bool-schema':claim['schema']=True
   elif change=='wrong-schema':claim['schema']=2
   else:claim[change]='0'*64
   document['sha256']=quick.digest(document['body']);path.write_text(json.dumps(document));path.chmod(0o600)
   loaded=self.f.load();self.assertIsNotNone(loaded,change)
   # A verified hint can still carry runtime metadata. The narrower
   # temporary-name exemption must be denied and a real lookup performed.
   self.assertFalse(loaded['products'].temporary_names_unregistered(loaded['context']),change)
   with patch.object(inventory,'Reader',wraps=inventory.Reader)as reader:
    self.assertTrue(self.check_events(loaded['products'],[self.library])[0]);reader.assert_called_once()
  path.write_bytes(raw)
 def test_existing_node_dangling_link_and_unknown_temp_directory_are_not_ignored(self):
  products=self.published()
  self.library.write_bytes(b'unregistered current bytes');self.assertFalse(self.check_events(products,[self.library])[0]);self.library.unlink()
  self.library.symlink_to(self.f.f.root/'missing');self.assertFalse(self.check_events(products,[self.library])[0]);self.library.unlink()
  self.candidate.mkdir();self.assertFalse(self.check_events(products,[self.candidate])[0]);self.candidate.rmdir()
  unknown=self.library.parent/'unexpected.key';self.assertFalse(self.check_events(products,[unknown])[0])
 def test_real_request_shader_and_key_events_still_open_inventory_and_reject(self):
  products=self.published();requests=Path(self.f.local['BB_MTL_LOCAL_AOT_ROOT'])/self.f.f.cohort/'requests'
  for path in (requests/('a'*64+'.json'),requests/('a'*64+'.metal'),self.keytmp.with_suffix('')):
   with patch.object(inventory,'Reader',wraps=inventory.Reader)as reader:
    self.assertFalse(self.check_events(products,[path])[0]);reader.assert_called_once()
 def test_unsafe_missing_or_replaced_parent_does_not_gain_exemption(self):
  products=self.published();parent=self.keytmp.parent;parent.chmod(0o777)
  self.assertFalse(self.check_events(products,[self.keytmp])[0]);parent.chmod(0o755)
  parent.rmdir()
  with self.assertRaises(FileNotFoundError):self.check_events(products,[self.keytmp])
  elsewhere=self.f.f.root/'replacement';elsewhere.mkdir();parent.symlink_to(elsewhere,target_is_directory=True)
  with self.assertRaises(ValueError):self.check_events(products,[self.keytmp])
 def test_history_gap_and_post_read_change_remain_misses_without_inventory(self):
  products=self.published();products,current=self.events(products,[self.library])
  with patch.object(journal,'query',return_value=None):self.assertFalse(quick._products_current(products,self.f.f.context,lambda:None))
  self.assertFalse(self.check_events(products,[self.library],open_forbidden=True,final=False)[0])
 def test_mutated_inventory_context_cannot_reuse_old_opaque_claim(self):
  products=self.published();products['files']=dict(products['files'],sha256='0'*64,path=str(Path(products['files']['path']).with_name('0'*64+'.sqlite')))
  with self.assertRaises(FileNotFoundError):self.check_events(products,[self.library])
 def test_journal_update_cannot_certify_replaced_inventory_even_with_authored_marker(self):
  products=self.published();products['files']=dict(products['files'],sha256='0'*64,path=str(Path(products['files']['path']).with_name('0'*64+'.sqlite')))
  products['temporary_names']=quick._temporary_inventory_claim(products['files'],products['scope'],self.f.f.context)
  replacement=quick._product_journal(products,products['journal'])
  self.assertIs(type(replacement),dict)
  with self.assertRaises(FileNotFoundError):self.check_events(replacement,[self.library])


if __name__=='__main__':unittest.main()
