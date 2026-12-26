"""Final-code capability closure; authored files, no staging/install/signing."""
from pathlib import Path
import json,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import fex_component as component
import prepare_complete_local_install as installer

class Declaration(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='complete-fex-capability-',dir='/private/tmp');self.addCleanup(self.temp.cleanup);self.stage=Path(self.temp.name)
        for name in (*component.CPU,component.SCANNER):
            path=self.stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(b'authored actual role: '+name.encode())
    def observed(self,policy=3,storage=1):
        return patch.object(component,'capabilities',return_value=dict(preparation_policy=policy,storage_schema=storage))
    def test_donor_old_capabilities_are_replaced_by_final_actual_code(self):
        prior=dict(storage_schema=0,preparation_policy=1,cpu=dict(path='old-app/old-host',sha256='0'*64));(self.stage/'FEX-COMPONENT.json').write_text(json.dumps(prior))
        with self.observed()as query:doc=installer.complete_fex_declaration(self.stage,{})
        query.assert_called_once_with(self.stage/component.CPU[0]);self.assertEqual(doc['storage_schema'],1);self.assertEqual(doc['preparation_policy'],3);self.assertEqual(doc['cpu']['path'],component.CPU[0]);self.assertEqual(doc['cpu']['sha256'],installer.sha(self.stage/component.CPU[0]))
        self.assertFalse(doc['development_only']);self.assertTrue(doc['automatic_default']);self.assertEqual(json.loads((self.stage/'FEX-COMPONENT.json').read_text()),prior)
    def test_donor_claim_cannot_supply_missing_real_consumer(self):
        (self.stage/'FEX-COMPONENT.json').write_text(json.dumps(dict(storage_schema=1,preparation_policy=3)))
        with self.observed(storage=0),self.assertRaisesRegex(ValueError,'indexed-storage consumer missing'):installer.complete_fex_declaration(self.stage,{})
    def test_incomplete_producer_and_unknown_consumer_cannot_be_formal_complete(self):
        for policy,storage,reason in ((1,1,'producer policy'),(2,1,'producer policy'),(3,2,'indexed-storage consumer'),(3,True,'indexed-storage consumer')):
            with self.subTest(policy=policy,storage=storage),self.observed(policy,storage),self.assertRaisesRegex(ValueError,reason):installer.complete_fex_declaration(self.stage,{})
    def test_final_role_content_and_dependencies_are_declared_not_old_receipt(self):
        dependency={'deps-metal-arm64/lib/current.dylib':'a'*64}
        with self.observed():first=installer.complete_fex_declaration(self.stage,dependency)
        (self.stage/component.CPU[0]).write_bytes(b'current different final role')
        with self.observed():second=installer.complete_fex_declaration(self.stage,dependency)
        self.assertNotEqual(first['cpu']['sha256'],second['cpu']['sha256']);self.assertEqual(second['runtime_dependencies'],dependency)
        self.assertEqual(first['cpu_aliases'],second['cpu_aliases'])

if __name__=='__main__':unittest.main()
