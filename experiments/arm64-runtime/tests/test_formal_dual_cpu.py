"""Formal dual-CPU code/data admission, using authored products and child controls."""
from pathlib import Path
import hashlib,json,plistlib,shutil,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_formal_runtime_profile import Formal
import bbcpu_launch, fex_component, launcher_runtime_profile as profile

class DualFormal(unittest.TestCase):
 tearDown=Formal.tearDown
 scope=Formal.scope
 write_manifests=Formal.write_manifests
 def setUp(self):
  Formal.setUp(self)
  sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
  native=json.loads((self.stage/'NATIVE-METAL.json').read_text())
  def role(name):
   p=self.stage/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('authored '+name)
   native['frozen_runtime'][name]=sha(p);return dict(path=name,sha256=sha(p))
  fex=dict(schema=1,development_only=False,backend='fex',automatic_default=True,
   cpu=dict(path=self.roles[0],sha256=sha(self.stage/self.roles[0])),
   cpu_aliases=[dict(path=self.roles[6],sha256=sha(self.stage/self.roles[6]))],
   scanner=role('bin/fex-disk-tools/bbcpu-scan'),runtime_dependencies={})
  for prefix in ('deps-metal-arm64/lib','fex-disk-deps/lib'):
   for i in range(22):
    row=role(prefix+'/libAuthor'+str(i)+'.dylib');fex['runtime_dependencies'][row['path']]=row['sha256']
  doc=dict(schema=2,development_only=False,backend='bbcpu',default_execution='static',runtime_image_export=1,
   producer_root='bbcpu-producer',producer_entry='produce.py',producer_files={},dependency_headers={},runtime_dependencies={},
   toolchain=dict(compiler='/explicit/clang',linker='/explicit/ld',sdk='/explicit/sdk',includes=['bbcpu-headers'],dependency_roots=[]))
  for key,name in dict(cpu='bin/Bloodborne bbcpu Game.app/Contents/MacOS/bb-probe-metal',preparer='bin/bbcpu-tools/bbcpu-code-preparer',scanner='bin/bbcpu-tools/bbcpu-scan',generator='bin/bbcpu-tools/bbrecomp',abi='bin/bbcpu-tools/bbcpu-abi-identity.json').items():doc[key]=role(name)
  for name in ['libbbgpu.dylib']+['libAuthor'+str(i)+'.dylib'for i in range(21)]:
   row=role('bbcpu-deps/lib/'+name);doc['runtime_dependencies'][row['path']]=row['sha256']
  producer=self.stage/'bbcpu-producer/produce.py';producer.parent.mkdir();producer.write_text('# authored producer');doc['producer_files']['produce.py']=sha(producer)
  header=self.stage/'bbcpu-headers/abi.h';header.parent.mkdir();header.write_text('// authored ABI');doc['dependency_headers']['bbcpu-headers/abi.h']=sha(header)
  for name,value in [('FEX-COMPONENT.json',fex),('BBCPU-COMPONENT.json',doc)]:
   p=self.stage/name;p.write_text(json.dumps(value));native['fex_component_sha256'if name.startswith('FEX')else'cpu_component_sha256']=sha(p)
  native.update(game_runtime='arm64',cpu_backends=['fex','bbcpu'],fex_preparation='auto')
  (self.stage/'NATIVE-METAL.json').write_text(json.dumps(native));self.doc=doc
 def test_complete_dual_component_and_all_current_roles_admitted(self):
  scope=self.scope();self.assertGreater(len(scope.bundle.native['frozen_runtime']),64)
  doc,paths=bbcpu_launch.component(self.stage,scope)
  self.assertFalse(doc['development_only']);self.assertEqual(paths['producer'],self.stage/'bbcpu-producer/produce.py')
  scope.cpu(paths['cpu']);scope.cpu(paths['preparer'])
 def test_descriptor_change_and_damaged_bundle_producer_refused(self):
  for relative in ('BBCPU-COMPONENT.json','bbcpu-producer/produce.py','bbcpu-headers/abi.h','bbcpu-deps/lib/libbbgpu.dylib'):
   p=self.stage/relative;old=p.read_bytes();p.write_bytes(b'damaged')
   with self.subTest(relative=relative),self.assertRaises(ValueError):self.scope()
   p.write_bytes(old)
 def test_dual_requires_real_fex_declaration_and_exact_cpu_names(self):
  p=self.stage/'NATIVE-METAL.json';old=p.read_text();native=json.loads(old);native['cpu_backends']=['bbcpu'];p.write_text(json.dumps(native))
  with self.assertRaises(ValueError):self.scope()
  p.write_text(old);(self.stage/'FEX-COMPONENT.json').unlink()
  with self.assertRaises(ValueError):self.scope()
 def test_metadata_under_isolated_python_accepts_both_cpu_roles(self):
  import prepare_module_metadata as metadata
  for key in ('cpu','preparer'):
   exe=self.stage/self.doc[key]['path']
   self.assertEqual(metadata.packaged_loader(self.stage,exe,script=self.stage/'native-runtime-tools/prepare_module_metadata.py'),self.stage/'vendor/blood_echoes/loader')
 def test_frozen_formal_producer_accepts_original_data_and_refuses_other_outputs(self):
  from types import SimpleNamespace
  import bbcpu_static_library as producer
  toolchain={}
  for name in ('compiler','linker','sdk'):
   p=self.root/name
   if name=='sdk':p.mkdir()
   else:p.write_text('author tool')
   toolchain[name]=str(p)
  self.doc['toolchain'].update(toolchain)
  descriptor=self.stage/'BBCPU-COMPONENT.json';descriptor.write_text(json.dumps(self.doc))
  native=self.stage/'NATIVE-METAL.json';n=json.loads(native.read_text());n['cpu_component_sha256']=hashlib.sha256(descriptor.read_bytes()).hexdigest();native.write_text(json.dumps(n))
  effective=self.data/'bbcpu-preparation/effective'/('a'*32);effective.mkdir(parents=True,mode=0o700)
  work=self.data/'bbcpu-preparation/products';work.mkdir(mode=0o700)
  args=SimpleNamespace(formal_code_root=self.stage,formal_data_root=self.data,work=work,effective=effective,tools=self.stage/'bin/bbcpu-tools',abi=self.stage/self.doc['abi']['path'],include=[self.stage/'bbcpu-headers'],dependency_root=[self.stage/'bbcpu-deps/lib'],**{k:Path(v)for k,v in toolchain.items()})
  with patch.object(producer,'__file__',str(self.stage/'bbcpu-producer/produce.py')):
   self.assertEqual(producer.formal_producer_scope(args),self.data)
   self.assertEqual(producer.work_root(work,self.data),work)
   args.work=self.user
   with self.assertRaises(ValueError):producer.formal_producer_scope(args)
  args.work=work
  with self.assertRaises(ValueError):producer.formal_producer_scope(args)
 def test_formal_preparation_hook_uses_formal_data_outside_private_project(self):
  scope=self.scope();(self.data/'out/eboot.elf').write_bytes(b'author ELF')
  # Existing child control produces bounded fake exports/library, never executes code.
  calls=[]
  def child(argv,**kw):
   import subprocess
   calls.append(argv)
   if Path(argv[0]).name=='bbcpu-code-preparer':
    out=Path(kw['env']['BB_CPU_EXPORT_ROOT']);out.mkdir(mode=0o700)
    for n in ('effective.elf','pointers.txt','effective-input.json'):(out/n).write_text('authored export')
    (out/'analysis').mkdir();(out/'analysis/effective.elf').write_text('authored analysis')
    return subprocess.CompletedProcess(argv,0,'','')
   products=Path(argv[argv.index('--work')+1]);artifact=products/'generations/author';artifact.mkdir(parents=True,mode=0o700,exist_ok=True);(artifact/'librecomp.dylib').write_text('authored library')
   return subprocess.CompletedProcess(argv,0,json.dumps(dict(event='done',artifact=str(artifact)))+'\n','')
  env={**self.env,'BB_CPU_BACKEND':'bbcpu'}
  exe,env,report=bbcpu_launch.prepare(str(self.stage/self.roles[0]),self.args,env,stage=self.stage,project=scope.work_root,runtime_profile=scope,runner=child)
  self.assertEqual(exe,str(self.stage/self.doc['cpu']['path']));self.assertTrue(report['effective_exported'])
  self.assertTrue(Path(env['BB_RECOMP_LIB']).is_relative_to(self.data/'bbcpu-preparation/products'))

if __name__=='__main__':unittest.main()
