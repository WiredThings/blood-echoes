"""Real authored container changes must preserve every selected compiler input."""
from pathlib import Path
import copy,hashlib,json,struct,sys,unittest
sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[1]/'tools')]
import test_game_module_inputs as fixtures
from test_game_shader_catalog import shader,wrap,reverse
from game_module_admission import canonical_packet,same_selected_source

def container(selected,other):
 names=[(n+'\0').encode('utf-16-le')for n in ('Authored.vpo','Other.vpo')]
 end=136+sum(map(len,names));offset=(end+15)&~15
 b=bytearray(offset+len(selected)+len(other));b[:4]=b'BND4';b[10]=1
 struct.pack_into('<iQ',b,12,2,64);b[24:32]=b'26J25R1\0'
 struct.pack_into('<QQ',b,32,36,end);b[48]=1;b[49]=reverse(0x2a)
 name_at=136
 for i,(payload,name)in enumerate(zip((selected,other),names)):
  at=64+36*i;b[at]=reverse(2)
  struct.pack_into('<iQQIII',b,at+4,-1,len(payload),len(payload),offset,i,name_at)
  b[name_at:name_at+len(name)]=name;b[offset:offset+len(payload)]=payload
  name_at+=len(name);offset+=len(payload)
 return wrap(bytes(b))

class SelectedSource(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.ModuleInputs();self.f.setUp();self.addCleanup(self.f.tearDown)
  self.install(self.f.raw,shader(0x9999,1));self.packet=self.f.freeze()
  self.path=self.f.p/'output/packet.json';self.before={p:p.read_bytes()for p in self.path.parent.iterdir()}
 def install(self,selected,other):
  raw=container(selected,other);(self.f.game/self.f.rel).write_bytes(raw)
  self.f.catalog['packages'][0]['sha256']=hashlib.sha256(raw).hexdigest()
 def read(self):return canonical_packet(self.path,self.f.catalog)
 def test_unrelated_entry_change_reuses_original_packet_and_inputs(self):
  self.assertEqual(self.read(),self.packet)
  self.install(self.f.raw,shader(0x9999,2));self.assertNotEqual(self.packet['source_provenance']['container_sha256'],self.f.catalog['packages'][0]['sha256'])
  self.assertEqual(self.read(),self.packet)
  self.assertEqual({p:p.read_bytes()for p in self.before},self.before)
 def test_selected_entry_change_is_rejected_even_with_current_catalogue(self):
  self.install(shader(fill=3),shader(0x9999,2))
  with self.assertRaisesRegex(ValueError,'static entry changed'):self.read()
 def test_current_container_still_requires_its_catalogue_digest(self):
  (self.f.game/self.f.rel).write_bytes(container(self.f.raw,shader(0x9999,2)))
  with self.assertRaises(ValueError):self.read()
 def test_frozen_inputs_are_all_checked_after_compatible_container_change(self):
  self.install(self.f.raw,shader(0x9999,2))
  for key in ('code','profile','spec','flat','expected_spirv'):
   with self.subTest(key=key):
    path=Path(self.packet[key]['path']);raw=path.read_bytes();path.write_bytes(raw+b'changed')
    try:
     with self.assertRaises(ValueError):self.read()
    finally:path.write_bytes(raw)
 def test_game_identity_and_selected_proof_fields_cannot_be_relaxed(self):
  proof=self.packet['source_provenance'];current=dict(proof,container_sha256='f'*64)
  for field in proof:
   if field=='container_sha256':continue
   with self.subTest(field=field):self.assertFalse(same_selected_source(proof,{**current,field:'changed'}))
  for current in ({**current,'unknown':'field'},{k:v for k,v in current.items()if k!='code_bytes'},dict(current,container_sha256='invalid')):
   self.assertFalse(same_selected_source(proof,current))
 def test_changed_code_bytes_cannot_hide_behind_matching_frozen_hash(self):
  self.install(self.f.raw,shader(0x9999,2));p=copy.deepcopy(self.packet)
  path=Path(p['code']['path']);raw=b'X'*p['code']['bytes'];path.write_bytes(raw);p['code']['sha256']=hashlib.sha256(raw).hexdigest();self.path.write_text(json.dumps(p))
  with self.assertRaisesRegex(ValueError,'raw GCN equals'):self.read()

class ScheduleIdentity(unittest.TestCase):
 def test_current_source_reader_stays_actual_and_only_fixed_historical_pair_is_aliased(self):
  import game_module_admission as admission
  import module_product_schedule as products
  import quick_restart_preparation as quick
  actual=hashlib.sha256(Path(admission.__file__).read_bytes()).hexdigest()
  historical='149b153912c35f6c865a821000b1e6e947c03076a1c5792f34dba8f56a822f3b'
  previous='dd0a4ff11d5f1613b9243bf45b5bb4a19b0d30b925e92e0c45f22a1b2c28174e'
  self.assertEqual(products.SEPARATED_VALIDATORS['game_module_admission.py'],previous)
  self.assertEqual(quick.REVIEWED_SELECTED_SOURCE_SCHEDULE_ALIASES,{historical:previous})
  self.assertEqual(quick._gpu_tool_identity('game_module_admission.py',historical),previous)
  # Today's source reader has additional semantics. Do not relabel its actual
  # bytes as either side of the older selected-container-only compatibility.
  self.assertNotIn(actual,(historical,previous))
  self.assertEqual(quick._gpu_tool_identity('game_module_admission.py',actual),actual)
  self.assertEqual(products.file_sha(Path(admission.__file__))[0],actual)
  for name in ('game_module_admission.py','geometry_packet_admission.py','game_module_inputs.py','game_shader_catalog.py','decode_shader_cache.py','game_companion_modules.py'):
   with self.subTest(reader_or_producer=name):
    self.assertEqual(quick._gpu_tool_identity(name,actual),actual)
    self.assertEqual(quick._gpu_tool_identity(name,'0'*64),'0'*64)
    self.assertNotEqual(quick._gpu_tool_identity(name,actual),quick._gpu_tool_identity(name,'0'*64))

if __name__=='__main__':unittest.main()
