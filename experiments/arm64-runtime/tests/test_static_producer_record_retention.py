"""Exact retained producer lookup; author fixtures, no native compilation."""
from pathlib import Path
import copy,hashlib,json,sys,unittest
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_static_runtime_record_publication as fixture
import launcher_static_variants as tool

class ProducerRetention(unittest.TestCase):
 def setUp(self):
  self.f=fixture.RuntimePublication();self.f.setUp();self.addCleanup(self.f.doCleanups)
  self.source=self.f.source;self.original=self.f.original
  self.saved=self.f.saved;self.ref=self.saved['records'][0];self.contract=self.ref['compilation_contract']
  self.base=self.f.f.gpu/'automatic-game-inputs/static-native-variants'
  self.immutable=tool.producer_record_path(self.base,self.contract)
 def other_valid_payload(self):
  h=list(tool.WIRE.unpack_from(self.original));spirv=bytearray(self.original[224+h[9]:]);spirv[-1]^=1
  h[15]=hashlib.sha256(spirv).digest()
  return tool.WIRE.pack(*h)+self.original[224:224+h[9]]+spirv
 def legacy_replacement(self):
  self.immutable.unlink()
  retired=self.source.with_name(self.source.name+'.retired-'+'1'*16)
  self.source.rename(retired);self.source.write_bytes(self.other_valid_payload())
  tool.verify_record(self.source,dict(record_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest()),
   self.ref['wanted'],self.ref['profile'],self.contract['producer_library_sha256'])
  return retired
 def test_publication_keeps_separate_exact_immutable_producer_bytes(self):
  self.assertEqual(self.immutable.read_bytes(),self.original)
  self.assertNotEqual(self.immutable.stat().st_ino,self.source.stat().st_ino)
  # A mutable runtime-slot failure cannot damage its producer's immutable copy.
  self.source.write_bytes(b'damaged runtime slot')
  updated,report=self.f.resume()
  self.assertEqual(report['records'],1);self.assertEqual(self.f.current().read_bytes()[224:],self.original[224:])
  self.assertEqual(updated['records'][0]['compilation_contract'],self.contract)
 def test_legacy_lookup_uses_exact_retired_original_not_another_valid_canonical_payload(self):
  retired=self.legacy_replacement();canonical=self.source.read_bytes();before=copy.deepcopy(self.saved)
  with patch.object(tool.os,'scandir',wraps=tool.os.scandir)as scans:updated,report=self.f.resume()
  self.assertEqual(scans.call_count,1);self.assertEqual(report['records'],1)
  self.assertEqual(self.immutable.read_bytes(),self.original);self.assertEqual(retired.read_bytes(),self.original)
  self.assertEqual(self.source.read_bytes(),canonical);self.assertEqual(self.saved,before)
  self.assertEqual(self.f.current().read_bytes(),self.original[:192]+bytes.fromhex('e'*64)+self.original[224:])
  with patch.object(tool.os,'scandir',side_effect=AssertionError('repeat legacy scan')):
   again,report=self.f.resume(saved=updated,component=self.f.component('d'*64))
  self.assertEqual(report['records'],1);self.assertEqual(again['records'],self.saved['records'])
  self.assertEqual(self.f.f.calls,1)
 def test_exact_canonical_legacy_source_is_persisted_without_scanning(self):
  self.immutable.unlink()
  with patch.object(tool.os,'scandir',side_effect=AssertionError('unneeded retired lookup')):self.f.resume()
  self.assertEqual(self.immutable.read_bytes(),self.original)
 def test_corrupt_immutable_is_refused_even_with_good_canonical_and_retired_sources(self):
  self.immutable.write_bytes(b'bad immutable')
  self.source.with_name(self.source.name+'.retired-'+'2'*16).write_bytes(self.original)
  with patch.object(tool.os,'scandir',side_effect=AssertionError('corrupt immutable must refuse')):
   with self.assertRaises(ValueError):self.f.resume()
  self.assertFalse(self.f.current().exists());self.assertEqual(self.immutable.read_bytes(),b'bad immutable')
 def test_missing_exact_source_does_not_adopt_different_valid_record(self):
  self.immutable.unlink();self.source.write_bytes(self.other_valid_payload())
  with self.assertRaisesRegex(ValueError,'exact original native producer'):self.f.resume()
  self.assertFalse(self.immutable.exists());self.assertFalse(self.f.current().exists())
 def test_legacy_packet_and_spec_damage_cannot_seed_immutable_record(self):
  self.legacy_replacement();self.f.packet.write_bytes(b'bad native packet')
  with self.assertRaises(ValueError):self.f.resume()
  self.assertFalse(self.immutable.exists());self.assertFalse(self.f.current().exists())
  packet=json.loads(self.f.packet_before);packet['spec']['sha256']='0'*64
  self.f.packet.write_text(json.dumps(packet));saved=copy.deepcopy(self.saved)
  saved['records'][0]['packet_sha256']=hashlib.sha256(self.f.packet.read_bytes()).hexdigest()
  with self.assertRaisesRegex(ValueError,'specialization publication'):self.f.resume(saved=saved)
  self.assertFalse(self.immutable.exists());self.assertFalse(self.f.current().exists())
 def test_changed_abi_cannot_resolve_or_seed_old_producer(self):
  self.legacy_replacement();component=self.f.component('e'*64)
  component['native_compilation_domains']['serialization_abi']='0'*64
  with patch.object(tool,'original_producer_record',side_effect=AssertionError('ABI checked before lookup')):
   with self.assertRaises(ValueError):self.f.resume(component=component)
  self.assertFalse(self.immutable.exists());self.assertFalse(self.f.current().exists())
 def test_unchanged_warm_does_not_read_producers_packets_or_scan_retired_records(self):
  with patch.object(tool,'original_producer_record',side_effect=AssertionError('warm producer read')),patch.object(tool,'checked_bytes',side_effect=AssertionError('warm packet read')),patch.object(tool.os,'scandir',side_effect=AssertionError('warm retired scan')):
   updated,report=self.f.resume(component=self.f.component())
  self.assertIs(updated,self.saved);self.assertEqual(report,dict(status='unchanged',records=0))
 def test_linked_immutable_source_is_refused_without_falling_back(self):
  self.immutable.unlink();self.immutable.symlink_to(self.source)
  with self.assertRaisesRegex(ValueError,'canonical nonlinked'):self.f.resume()
  self.assertFalse(self.f.current().exists())
 def test_legacy_lookup_is_bounded_and_does_not_scan_other_record_groups(self):
  from contextlib import nullcontext
  from types import SimpleNamespace
  self.immutable.unlink();self.source.write_bytes(self.other_valid_payload())
  for names,message in ((['unrelated']*1025,'bounded legacy native record group'),
    ([self.source.name+'.retired-'+f'{i:016x}'for i in range(65)],'bounded legacy retained native records')):
   with self.subTest(message=message),patch.object(tool.os,'scandir',return_value=nullcontext([SimpleNamespace(name=n)for n in names]))as scan:
    with self.assertRaisesRegex(ValueError,message):self.f.resume()
    scan.assert_called_once_with(self.source.parent)
   self.assertFalse(self.immutable.exists());self.assertFalse(self.f.current().exists())
 def retain(self,data=None,source=None):
  return tool.retain_producer_record(self.base,self.original if data is None else data,
   self.contract if source is None else source,self.ref['wanted'],self.ref['profile'])
 def test_same_library_native_rebuild_repairs_both_corrupt_copies_and_retains_bad_bytes(self):
  self.source.write_bytes(b'bad canonical');self.immutable.write_bytes(b'bad immutable')
  report=self.f.f.prepare(component=self.f.component())
  self.assertEqual(report['counts']['prepared'],1);self.assertEqual(report['counts']['rejected'],0)
  self.assertEqual(self.f.f.calls,2);self.assertEqual(self.source.read_bytes(),self.original)
  self.assertEqual(self.immutable.read_bytes(),self.original)
  self.assertTrue(any(p.read_bytes()==b'bad canonical'for p in self.source.parent.glob(self.source.name+'.retired-*')))
  self.assertTrue(any(p.read_bytes()==b'bad immutable'for p in self.immutable.parent.glob(self.immutable.name+'.retired-*')))
 def test_healthy_immutable_publication_keeps_inode_and_bytes(self):
  before=(self.immutable.stat().st_ino,self.immutable.read_bytes())
  self.assertEqual(self.retain(),self.immutable);self.assertEqual((self.immutable.stat().st_ino,self.immutable.read_bytes()),before)
  self.assertFalse(list(self.immutable.parent.glob(self.immutable.name+'.retired-*')))
 def test_wrong_data_never_retires_existing_immutable(self):
  self.immutable.write_bytes(b'bad immutable');before=(self.immutable.stat().st_ino,self.immutable.read_bytes())
  with self.assertRaisesRegex(ValueError,'exact native record SHA'):self.retain(data=self.other_valid_payload())
  self.assertEqual((self.immutable.stat().st_ino,self.immutable.read_bytes()),before)
  self.assertFalse(list(self.immutable.parent.glob(self.immutable.name+'.retired-*')))
  # Even a digest matching supplied data cannot authorize a wrong header role.
  h=list(tool.WIRE.unpack_from(self.original));h[16]=bytes.fromhex('0'*64)
  data=tool.WIRE.pack(*h)+self.original[224:];source=dict(self.contract,record_sha256=hashlib.sha256(data).hexdigest())
  with self.assertRaisesRegex(ValueError,'native record identity'):self.retain(data=data,source=source)
  self.assertEqual((self.immutable.stat().st_ino,self.immutable.read_bytes()),before)
  self.assertFalse(tool.producer_record_path(self.base,source).exists())
 def test_concurrent_healthy_publication_is_verified_and_keeps_winner_inode(self):
  self.immutable.unlink();winner=[];link=tool.os.link
  def publish_first(source,destination,**kwargs):
   if Path(destination)==self.immutable:
    self.immutable.write_bytes(self.original);winner.append(self.immutable.stat().st_ino)
    raise FileExistsError('author concurrent publication')
   return link(source,destination,**kwargs)
  with patch.object(tool.os,'link',side_effect=publish_first)as calls:self.retain()
  self.assertEqual(calls.call_count,1);self.assertEqual(self.immutable.stat().st_ino,winner[0])
  self.assertEqual(self.immutable.read_bytes(),self.original)
  self.assertFalse(list(self.immutable.parent.glob(self.immutable.name+'.new-*')))
 def test_concurrent_bad_publication_is_retained_and_repaired_from_verified_data(self):
  self.immutable.unlink();link=tool.os.link;calls=[]
  def publish_bad_first(source,destination,**kwargs):
   calls.append(str(destination))
   if len(calls)==1:
    self.immutable.write_bytes(b'bad concurrent immutable');raise FileExistsError('author bad publication')
   return link(source,destination,**kwargs)
  with patch.object(tool.os,'link',side_effect=publish_bad_first):self.retain()
  self.assertEqual(len(calls),2);self.assertEqual(self.immutable.read_bytes(),self.original)
  self.assertTrue(any(p.read_bytes()==b'bad concurrent immutable'for p in self.immutable.parent.glob(self.immutable.name+'.retired-*')))
  self.assertFalse(list(self.immutable.parent.glob(self.immutable.name+'.new-*')))
 def test_repeated_concurrent_publication_conflicts_are_bounded_and_clean_temporary_files(self):
  self.immutable.unlink()
  with patch.object(tool.os,'link',side_effect=FileExistsError('author persistent publication conflict'))as calls:
   with self.assertRaisesRegex(ValueError,'publication changed concurrently'):self.retain()
  self.assertEqual(calls.call_count,4);self.assertFalse(self.immutable.exists())
  self.assertFalse(list(self.immutable.parent.glob(self.immutable.name+'.new-*')))
 def test_prepare_signature_adoption_uses_exact_immutable_after_canonical_replacement(self):
  retired=self.legacy_replacement()
  report=self.f.f.prepare(component=self.f.component('e'*64),identity={'library_sha256':'e'*64})
  self.assertEqual(report['counts']['compatible_records_published'],1);self.assertEqual(report['counts']['prepared'],0)
  self.assertEqual(self.f.f.calls,1);self.assertEqual(self.immutable.read_bytes(),retired.read_bytes())
  entry=next(iter(self.f.f.index['static_variants'].values()))
  self.assertEqual(entry['compilation_contract'],self.contract)
  proof=json.loads(Path(entry['compatibility_provenance']['path']).read_text())
  self.assertEqual(proof['source']['path'],str(self.immutable));self.assertEqual(proof['source']['sha256'],self.contract['record_sha256'])

if __name__=='__main__':unittest.main()
