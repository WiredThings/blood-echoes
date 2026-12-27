"""Disk-backed scheduling metadata never weakens native artifact admission."""
from pathlib import Path
import copy,hashlib,os,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import warm_product_inventory as inventory
import quick_restart_preparation as quick
import startup_change_journal as journal
import test_warm_preparation as fixture

class LargeInventory(unittest.TestCase):
 def setUp(self):
  self.f=fixture.Warm();self.f.setUp();self.addCleanup(self.f.doCleanups)
 def disk(self):
  f=self.f;scope=quick._warm_products(f.f.gpu,quick.warm_binding(f.bound),f.f.context,f.local)
  writer=inventory.Writer(f.f.context,lambda:None)
  self.addCleanup(writer.close)
  for path,row in quick._inventory(scope,f.f.context,lambda:None).items():writer.add(path,row)
  return writer.finish(),scope
 def test_runtime_outputs_do_not_consume_the_input_hash_budget(self):
  f=self.f
  scope=quick._warm_products(f.f.gpu,quick.warm_binding(f.bound),f.f.context,f.local)
  parent=f.runtime_archive().parent
  for n in range(5):
   with (parent/f'pipelines-v3-{n:064x}.binaryarchive').open('wb') as stream:stream.truncate(256*1024*1024)
  rows=quick._inventory(scope,f.f.context,lambda:None)
  self.assertEqual(rows[str(parent/f'pipelines-v3-{0:064x}.binaryarchive')][0],'runtime-archive-output')
  # Real per-recipe bytes are still bounded, even under the same cache root.
  native=parent/('native-pipeline-artifacts-v1-'+'a'*64);native.mkdir()
  for n in range(5):
   (parent/f'pipelines-v3-{n:064x}.binaryarchive').rename(native/f'{n:064x}-{n:064x}-0-0.binaryarchive')
  with patch.object(quick,'file_sha',return_value=('b'*64,256*1024*1024)):
   with self.assertRaisesRegex(ValueError,'warm product byte budget'):quick._inventory(scope,f.f.context,lambda:None)
 def test_more_than_old_twenty_thousand_limit_streams_and_queries(self):
  f=self.f
  for i in range(20001):(f.cache/str(i)).write_bytes(b'authored')
  scope=quick._warm_products(f.f.gpu,quick.warm_binding(f.bound),f.f.context,f.local)
  result=quick._inventory(scope,f.f.context,lambda:None)
  self.assertEqual(result['storage'],'sqlite-v1');self.assertGreater(result['rows'],20000)
  self.assertLess(result['bytes'],8*1024*1024)
  with inventory.rows(result,f.f.context,lambda:None)as rows:
   self.assertEqual(rows.get(str(f.cache/'20000'))[1],hashlib.sha256(b'authored').hexdigest())
   self.assertIsNone(rows.get(str(f.cache/'absent')))
  self.assertFalse(list(Path(result['path']).parent.glob('.inventory-*')))
 def test_changed_real_product_keeps_original_delta_validation(self):
  f=self.f;descriptor,scope=self.disk();p=f.cache/'pso.bin'
  current=dict(schema=1,unchanged=False,events=[[1,1,0,str(p).lstrip('/')]])
  products=dict(scope=scope,files=descriptor,journal=dict(schema=1,pins={'root':[1,0,0,0,0,0,'/']},events=[]))
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',return_value=True):
   self.assertTrue(quick._products_current(products,f.f.context,lambda:None))
   p.write_bytes(b'broken');self.assertFalse(quick._products_current(products,f.f.context,lambda:None))
 def test_unchanged_products_do_not_consume_corrupt_unused_inventory_but_events_require_full_integrity(self):
  f=self.f;descriptor,scope=self.disk();p=Path(descriptor['path']);p.write_bytes(b'bad database')
  with patch.object(journal,'query',return_value=dict(unchanged=True)):
   with patch.object(inventory,'Reader',side_effect=AssertionError('unchanged products opened row inventory')):
    diagnostic={}
    self.assertTrue(quick._products_current(dict(files=descriptor,scope=scope,journal={}),f.f.context,lambda:None,diagnostic))
    self.assertEqual({k:v for k,v in diagnostic.items()if k.startswith('inventory_')},dict(inventory_full_checks=0,inventory_row_lookups=0,inventory_verified_bytes=0))
  product=f.cache/'pso.bin'
  current=dict(schema=1,unchanged=False,events=[[1,1,0,str(product).lstrip('/')]])
  with patch.object(journal,'query',return_value=current):
   with self.assertRaises(ValueError):quick._products_current(dict(files=descriptor,scope=scope,journal=dict(schema=1,pins={'root':[1,0,0,0,0,0,'/']},events=[])),f.f.context,lambda:None)
  self.assertEqual(p.read_bytes(),b'bad database')
 def test_lazy_validates_format_early_and_opens_full_reader_once_for_multiple_rows(self):
  f=self.f;descriptor,_=self.disk()
  with patch.object(inventory,'Reader',wraps=inventory.Reader)as reader:
   with inventory.rows(descriptor,f.f.context,lambda:None,lazy=True)as rows:
    reader.assert_not_called();self.assertIsNotNone(rows.get(str(f.cache/'pso.bin')));self.assertIsNone(rows.get('/absent'));reader.assert_called_once()
  for changes in(dict(storage='unknown'),dict(schema=True),dict(rows=0),dict(bytes=0),dict(path='/outside')):
   with self.assertRaises(ValueError):
    with inventory.rows(dict(descriptor,**changes),f.f.context,lambda:None,lazy=True):pass
 def test_lazy_missing_or_linked_inventory_cannot_supply_a_row(self):
  f=self.f;descriptor,_=self.disk();p=Path(descriptor['path']);p.unlink()
  with inventory.rows(descriptor,f.f.context,lambda:None,lazy=True)as rows:
   with self.assertRaises(OSError):rows.get('/authored')
  other=p.parent/'other';other.write_bytes(b'preserved');p.symlink_to(other)
  with inventory.rows(descriptor,f.f.context,lambda:None,lazy=True)as rows:
   with self.assertRaises(ValueError):rows.get('/authored')
  self.assertEqual(other.read_bytes(),b'preserved')
 def test_shared_reader_fences_base_even_when_replay_needs_no_rows(self):
  f=self.f;descriptor,scope=self.disk();index=Path(descriptor['path'])
  products=dict(scope=scope,files=descriptor,journal={})
  with inventory.rows(descriptor,f.f.context,lambda:None,lazy=True)as reader:
   self.assertIsNotNone(reader.get(str(f.cache/'pso.bin')))
   stamp=index.stat();os.utime(index,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+1))
   diagnostic={}
   with patch.object(journal,'query',return_value=dict(unchanged=True)):
    with self.assertRaisesRegex(ValueError,'warm index changed during delta replay'):
     quick._products_current(products,f.f.context,lambda:None,diagnostic,shared_inventory=reader)
   self.assertEqual(diagnostic['inventory_full_checks'],0)
   self.assertEqual(diagnostic['inventory_row_lookups'],0)
 def test_new_reader_fences_index_after_last_product_event_lookup(self):
  f=self.f;descriptor,scope=self.disk();index=Path(descriptor['path']);product=f.cache/'pso.bin'
  current=dict(schema=1,unchanged=False,events=[[1,1,0,str(product).lstrip('/')]])
  products=dict(scope=scope,files=descriptor,journal=dict(schema=1,pins={'root':[1,0,0,0,0,0,'/']},events=[]))
  def closing_journal(*args):
   stamp=index.stat();os.utime(index,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+1000000))
   return True
  diagnostic={}
  with patch.object(journal,'query',return_value=current),patch.object(journal,'unchanged',side_effect=closing_journal):
   with self.assertRaisesRegex(ValueError,'warm index changed during delta replay'):
    quick._products_current(products,f.f.context,lambda:None,diagnostic)
  self.assertEqual(diagnostic['inventory_full_checks'],1)
  self.assertEqual(diagnostic['inventory_row_lookups'],1)
 def test_exact_reviewed_inventory_dispatch_preserves_compile_contract_only(self):
  current=hashlib.sha256(Path(inventory.__file__).read_bytes()).hexdigest();self.assertIn(current,quick.REVIEWED_INVENTORY_SCHEDULE_ALIASES)
  self.assertEqual(quick._gpu_tool_identity('warm_product_inventory.py',current),quick.REVIEWED_INVENTORY_SCHEDULE_ALIASES[current])
  self.assertEqual(quick._gpu_tool_identity('warm_product_inventory.py','e'*64),'e'*64)
 def test_wrong_root_digest_count_and_alias_refuse(self):
  f=self.f;d,_=self.disk()
  for changes in(dict(storage='sqlite-v2'),dict(sha256='0'*64),dict(rows=d['rows']+1),dict(bytes=d['bytes']+1),dict(path=str(f.cache/Path(d['path']).name))):
   with self.subTest(changes=changes),self.assertRaises((ValueError,OSError)):
    with inventory.rows(dict(d,**changes),f.f.context,lambda:None):pass
  p=Path(d['path']);alias=p.with_suffix('.alias');os.link(p,alias)
  with self.assertRaises(ValueError):
   with inventory.rows(d,f.f.context,lambda:None):pass
 def test_mid_read_mutation_and_cancel_refuse_without_deleting_old_index(self):
  f=self.f;d,_=self.disk();p=Path(d['path'])
  with inventory.rows(d,f.f.context,lambda:None)as rows:
   stamp=p.stat();os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+1))
   with self.assertRaises(ValueError):rows.get(str(f.cache/'pso.bin'))
  self.assertTrue(p.exists())
  writer=inventory.Writer(f.f.context,lambda:None);scratch=writer.path
  writer.add('/authored',['file','a',1]);writer.close()
  self.assertFalse(scratch.exists());self.assertTrue(p.exists())
 def test_small_legacy_inventory_keeps_original_contract(self):
  f=self.f;scope=quick._warm_products(f.f.gpu,quick.warm_binding(f.bound),f.f.context,f.local)
  rows=quick._inventory(scope,f.f.context,lambda:None)
  self.assertIn(str(f.cache/'pso.bin'),rows);self.assertNotIn('storage',rows)

if __name__=='__main__':unittest.main()
