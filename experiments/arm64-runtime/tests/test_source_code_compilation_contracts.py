"""Ordinary preparation follows producer semantics; actual code/F3 stays bound."""
from pathlib import Path
import copy,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import quick_restart_preparation as quick

def manifest():
    tools={name:str(i)*64 for i,name in enumerate((
        'launcher_game_catalog.py','launcher_source_view.py','game_shader_catalog.py',
        'gnm_shader_metadata.py','unknown-future-reader.py','quick_restart_preparation.py'),1)}
    return dict(schema=1,runtime_tools=tools,startup_bootstrap_sha256='7'*64,
        gpu_preparation_code_contracts=dict(schema=1,tools={
            'launcher_game_catalog.py':dict(kind='static-catalogue-compiler-ast-v1',source_sha256=tools['launcher_game_catalog.py'],compiler_identity='8'*64),
            'launcher_source_view.py':dict(kind='original-merge-readonly-source-proof-v1',source_sha256=tools['launcher_source_view.py'])}))

class SourceCodeContracts(unittest.TestCase):
    def test_transport_source_changes_preserve_ordinary_preparation_without_new_reads(self):
        before=manifest();after=copy.deepcopy(before)
        for number,name in enumerate(('launcher_game_catalog.py','launcher_source_view.py'),9):
            value=hex(number)[2:]*64
            after['runtime_tools'][name]=value
            after['gpu_preparation_code_contracts']['tools'][name]['source_sha256']=value
        self.assertEqual(quick.gpu_preparation_contract(before),quick.gpu_preparation_contract(after))
        self.assertEqual(quick.gpu_preparation_predecessors(before),quick.gpu_preparation_predecessors(after))
        self.assertNotEqual(before,after) # Actual admitted code is never relabeled.

    def test_producer_semantics_decoders_unknown_tools_and_metadata_remain_dependencies(self):
        before=manifest();old=quick.gpu_preparation_contract(before)
        variants=[]
        changed=copy.deepcopy(before);changed['gpu_preparation_code_contracts']['tools']['launcher_game_catalog.py']['compiler_identity']='9'*64;variants.append(changed)
        for name in ('game_shader_catalog.py','gnm_shader_metadata.py','unknown-future-reader.py'):
            changed=copy.deepcopy(before);changed['runtime_tools'][name]='9'*64;variants.append(changed)
        changed=copy.deepcopy(before);changed['unknown_required_capability']=True;variants.append(changed)
        for changed in variants:self.assertNotEqual(quick.gpu_preparation_contract(changed),old)

    def test_known_source_routing_capability_preserves_compilation_identity(self):
        before=manifest();enabled=dict(before,catalogue_scoped_source_schema=1)
        self.assertEqual(quick.gpu_preparation_contract(before),quick.gpu_preparation_contract(enabled))
        self.assertEqual(quick.gpu_preparation_predecessors(before),quick.gpu_preparation_predecessors(enabled))
        unknown=dict(before,catalogue_scoped_source_schema=2)
        self.assertNotEqual(quick.gpu_preparation_contract(before),quick.gpu_preparation_contract(unknown))

    def test_actual_source_hash_binding_and_unknown_protocols_cannot_enable_warm_reuse(self):
        before=manifest();variants=[]
        for name in ('launcher_game_catalog.py','launcher_source_view.py'):
            changed=copy.deepcopy(before);changed['runtime_tools'][name]='9'*64;variants.append(changed)
        for value in (None,{},dict(schema=True,tools=before['gpu_preparation_code_contracts']['tools'])):
            changed=copy.deepcopy(before);changed['gpu_preparation_code_contracts']=value;variants.append(changed)
        changed=copy.deepcopy(before);changed['gpu_preparation_code_contracts']['tools']['launcher_source_view.py']['kind']='different-source-interpretation-v2';variants.append(changed)
        changed=copy.deepcopy(before);changed['gpu_preparation_code_contracts']['tools']['launcher_game_catalog.py']['compiler_identity']='not-a-digest';variants.append(changed)
        changed=copy.deepcopy(before);changed['gpu_preparation_code_contracts']['tools']['extra.py']={};variants.append(changed)
        for changed in variants:
            self.assertIsNone(quick.gpu_preparation_contract(changed))
            self.assertEqual(quick.gpu_preparation_predecessors(changed),[])

    def test_undeclared_legacy_tools_remain_byte_bound(self):
        before=manifest();before.pop('gpu_preparation_code_contracts')
        self.assertIsNotNone(quick.gpu_preparation_contract(before))
        for name in ('launcher_game_catalog.py','launcher_source_view.py'):
            changed=copy.deepcopy(before);changed['runtime_tools'][name]='9'*64
            self.assertNotEqual(quick.gpu_preparation_contract(before),quick.gpu_preparation_contract(changed))

    def test_projection_does_not_mutate_actual_admission_manifest(self):
        original=manifest();copy_before=copy.deepcopy(original)
        projected=quick._gpu_compilation_manifest(original)
        self.assertNotIn('gpu_preparation_code_contracts',projected)
        self.assertEqual(original,copy_before)
        self.assertNotEqual(projected['runtime_tools']['launcher_game_catalog.py'],original['runtime_tools']['launcher_game_catalog.py'])

if __name__=='__main__':unittest.main()
