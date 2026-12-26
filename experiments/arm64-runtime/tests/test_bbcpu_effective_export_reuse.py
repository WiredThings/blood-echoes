from argparse import Namespace
from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import bbcpu_static_library as bbcpu


class EffectiveExportReuse(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory(dir='/private/tmp');self.addCleanup(temp.cleanup)
  self.root=Path(temp.name);self.work=self.root/'products';self.work.mkdir()
  self.old=self.root/'effective'/('a'*32);(self.old/'analysis').mkdir(parents=True)
  self.new=self.old.with_name('b'*32)
  self.roles=('effective-input.json','effective.elf','pointers.txt','analysis/effective.elf')
  (self.old/'effective-input.json').write_text(json.dumps(dict(schema=1,effective_identity='1'*64,analysis_elf_sha256='2'*64)))
  for name in self.roles[1:]: (self.old/name).write_bytes(name.encode())
  shutil.copytree(self.old,self.new)
  self.tool=self.root/'generator';self.tool.touch()
  self.extra=self.root/'dependency';self.extra.touch()
  old=self.rows(self.old);self.saved=dict(selected_inputs=old,pins=[*old,bbcpu.snapshot(self.extra)])

 def rows(self,root):
  return [*(bbcpu.snapshot(root/name) for name in self.roles),bbcpu.snapshot(self.tool)]

 def rebind(self):
  return bbcpu.rebind_identical_effective_export(self.saved,self.rows(self.new),self.new,self.roles)

 def test_eligible_old_record_rebinds_only_the_exact_output_roles(self):
  result=self.rebind()
  self.assertEqual(result['selected_inputs'],self.rows(self.new))
  self.assertEqual(result['pins'],[*self.rows(self.new),bbcpu.snapshot(self.extra)])
  self.assertEqual(self.saved['selected_inputs'],self.rows(self.old))

 def test_equal_descriptor_identity_is_insufficient_if_any_other_output_differs(self):
  for name in self.roles:
   with self.subTest(role=name):
    path=self.new/name;original=path.read_bytes()
    path.write_bytes(original+b' different')
    self.assertIsNone(self.rebind())
    path.write_bytes(original)

 def test_changed_dependency_and_same_size_mid_read_mutation_are_refused(self):
  self.extra.write_bytes(b'dependency changed')
  self.assertIsNone(self.rebind())
  self.saved['pins'][-1]=bbcpu.snapshot(self.extra)
  digest=bbcpu.digest
  def change_during_digest(path):
   value=digest(path)
   if Path(path)==self.new/'pointers.txt':
    Path(path).write_bytes(b'x'*Path(path).stat().st_size)
   return value
  with patch.object(bbcpu,'digest',side_effect=change_during_digest):
   self.assertIsNone(self.rebind())

 def test_ready_adoption_uses_producer_entry_without_tools_or_compilation(self):
  tools=self.root/'tools';tools.mkdir()
  sdk=self.root/'sdk';(sdk/'usr/lib').mkdir(parents=True)
  abi=self.root/'abi.json';abi.write_text(json.dumps(dict(abi=5,architecture='arm64',native_tsc=True,header_contract_sha256='3'*64)))
  basic=[abi,tools/'bbcpu-scan',tools/'bbrecomp',self.root/'compiler',self.root/'linker',sdk/'usr/lib/libSystem.tbd',
         Path(bbcpu.__file__).resolve(),Path(bbcpu.__file__).with_name('bbcpu_resume_catalog.py'),
         bbcpu.VENDOR/'annotations/functions.tsv',Path(bbcpu.original.__file__).resolve()]
  for path in basic[1:6]: path.touch()
  args=Namespace(effective=self.new,work=self.work,tools=tools,sdk=sdk,abi=abi,compiler=basic[3],linker=basic[4],
                 include=[],dependency_root=[],jobs='auto')
  request=dict(schema=1,effective_identity='1'*64,resume_entries=[],import_input=None,cpu_contract='3'*64,
               compiler=str(args.compiler),linker=str(args.linker),sdk=str(sdk),tools=str(tools),include=[],
               dependency_roots=[],options=bbcpu.original.CFLAGS,allowed_undefined=bbcpu.original.ALLOWED_UNDEFINED,clock='native-tsc-abi5')
  inputs=[bbcpu.snapshot(self.old/name)for name in self.roles[:3]]+[bbcpu.snapshot(path)for path in basic]
  inputs.append(bbcpu.snapshot(self.old/self.roles[-1]))
  artifact=self.work/'generations'/'existing'/'artifact';artifact.mkdir(parents=True)
  products=[artifact/name for name in ('effective.elf','librecomp.dylib','bbcpu.aot-receipt')]
  for path in products: path.write_bytes(path.name.encode())
  result=dict(artifact=str(artifact),artifact_key='authored-existing')
  ready=self.work/('ready-'+bbcpu.key(request)+'.json')
  bbcpu.write_json(ready,dict(schema=1,request=request,selected_inputs=inputs,pins=inputs,
                             result=result,products=[bbcpu.snapshot(path)for path in products]))
  with patch.object(bbcpu.Producer,'run',side_effect=AssertionError('producer or linker invoked')) as run:
   first=bbcpu.Producer(args)
   self.assertEqual(first.prepare(),result)
   self.assertEqual(first.count,dict(generator_processes=0,preprocessor_processes=0,object_compiles=0,
                                    object_reuses=0,link_processes=0))
   self.assertEqual(bbcpu.Producer(args).prepare(),result)
   run.assert_not_called()
  current=bbcpu.read_json(ready)
  self.assertEqual(current['selected_inputs'][0],bbcpu.snapshot(self.new/'effective-input.json'))
  self.assertEqual(len(list(self.work.glob('ready-*-previous-*.json'))),1)


if __name__=='__main__':unittest.main()
