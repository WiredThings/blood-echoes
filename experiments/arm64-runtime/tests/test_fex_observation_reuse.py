"""History supplies guest offsets, never a cross-build machine-code cache."""
from pathlib import Path
import json,os,struct,unittest
from unittest.mock import patch
import test_fex_launch as fixture
import test_fex_incremental_plan as incremental
import fex_launch as launch

class Observations(unittest.TestCase):
 setUp=fixture.Launch.setUp
 tearDown=fixture.Launch.tearDown
 child=fixture.Launch.child
 prepare=fixture.Launch.prepare
 capture=incremental.IncrementalPlan.capture
 def history(self,blocks=(0x200,),sidecar=True):
  _,_,value=self.prepare();root=Path(value['generation']);p=self.capture(root,blocks)
  manifest=json.loads(next((self.data/'fex-preparation/effective').glob('*/cpu-code-manifest.json')).read_text())
  if sidecar:p.with_suffix('.json').write_text(json.dumps(manifest))
  self.key='14'*32;self.env['FEX_AUTHORED_RUNTIME_REVISION']='new-producer'
  return root,p,manifest
 def entries(self,value):
  g=Path(value['generation']);ready=launch.read(g/'ready.json');raw=(g/('plan-'+ready['plan_sha256']+'.bin')).read_bytes()
  return struct.unpack('<'+'Q'*((len(raw)-16)//8),raw[16:])
 def test_matching_guest_observations_cross_native_key_and_repeat_without_workers(self):
  old,p,_=self.history();pins={q.name:q.read_bytes()for q in (p,p.with_suffix('.json'),old/'directory.bin',old/'ready.json')}
  _,_,new=self.prepare();self.assertIn(0x200,self.entries(new));self.assertNotEqual(Path(new['generation']),old)
  self.assertEqual(new['processes'],dict(export=1,scanner=1,compiler=1))
  _,_,warm=self.prepare();self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0))
  self.assertTrue(all((old/n).read_bytes()==raw for n,raw in pins.items()))
 def test_capture_source_path_is_provenance_when_guest_bytes_match(self):
  old,p,m=self.history();original=self.child
  def child(argv,**kw):
   result=original(argv,**kw)
   if 'BB_FEX_EXPORT_ROOT'in kw['env']:
    path=Path(kw['env']['BB_FEX_EXPORT_ROOT'])/'cpu-code-manifest.json';value=json.loads(path.read_text());value['source']='/different/current/boot-linked.bin';path.write_text(json.dumps(value))
   return result
  self.child=child;_,_,new=self.prepare();self.assertIn(0x200,self.entries(new))
 def test_every_guest_identity_field_must_match(self):
  _,p,m=self.history()
  changed={'identity_sha256':'77'*32,'file_id':'77','image_bytes':32768,'sections':[[0,4096]],'eligible_bytes':4096}
  for key,value in changed.items():
   with self.subTest(key=key):
    p.with_suffix('.json').write_text(json.dumps({**m,key:value}));_,_,new=self.prepare();self.assertNotIn(0x200,self.entries(new))
 def test_historical_map_without_sidecar_is_not_borrowed(self):
  self.history(sidecar=False);_,_,new=self.prepare();self.assertNotIn(0x200,self.entries(new))
 def test_bad_historical_sidecar_does_not_hide_another_valid_map(self):
  old,p,m=self.history();bad=old/'cpu-code-001.map';bad.write_bytes(p.read_bytes());bad.with_suffix('.json').write_text('[]')
  _,_,new=self.prepare();self.assertIn(0x200,self.entries(new))
 def test_warm_inventory_does_not_enumerate_unchanged_native_payload_directories(self):
  old,p,m=self.history();_,_,new=self.prepare();self.prepare() # compiler changed the current directory stamp once
  real=launch.os.scandir;seen=[]
  def scan(path):seen.append(Path(path));return real(path)
  with patch.object(launch.os,'scandir',side_effect=scan):
   _,_,warm=self.prepare();self.assertEqual(warm['processes'],dict(export=0,scanner=0,compiler=0))
  # Newer pathlib implements iterdir() with scandir(). Allow listing the
  # legacy generation names, while still refusing any payload directory walk.
  self.assertEqual([path for path in seen if path!=old.parent],[])
  self.assertEqual(warm['capture_inventory']['full_scans'],0)
  # Map contents can change without changing the parent directory stamp.
  old_stat=p.stat();ident=int(m['file_id'],16)
  with p.open('ab')as stream:stream.write(struct.pack('<QI',ident,0x208))
  os.utime(p,ns=(old_stat.st_atime_ns,old_stat.st_mtime_ns))
  _,_,extended=self.prepare();self.assertEqual(extended['processes']['compiler'],1);self.assertIn(0x208,self.entries(extended))
 def test_create_rename_remove_or_corrupt_memo_cannot_hide_names(self):
  old,p,m=self.history();_,_,new=self.prepare();self.prepare();memos=self.data/'fex-preparation/capture-inventories';memo=memos/(old.name+'.json')
  saved=old.stat();other=old/'cpu-code-new.map';other.write_bytes(p.read_bytes()+struct.pack('<QI',int(m['file_id'],16),0x218));other.with_suffix('.json').write_text(json.dumps(m));os.utime(old,ns=(saved.st_atime_ns,saved.st_mtime_ns))
  _,_,extended=self.prepare();self.assertIn(0x218,self.entries(extended));other.rename(old/'cpu-code-renamed.map');other.with_suffix('.json').rename(old/'cpu-code-renamed.json')
  memo.write_text('corrupt');_,_,again=self.prepare();self.assertEqual(again['processes']['compiler'],0)
  (old/'cpu-code-renamed.map').unlink();_,_,removed=self.prepare();self.assertIn(0x218,self.entries(removed));self.assertEqual(removed['processes']['compiler'],0)
 def test_historical_symlink_map_does_not_break_current_preparation(self):
  old,p,m=self.history();target=self.project/'outside.map';p.rename(target);p.symlink_to(target)
  _,_,new=self.prepare();self.assertNotIn(0x200,self.entries(new))

if __name__=='__main__':unittest.main()
