"""Quiet publication requires full original source validation and receipt pins."""
from pathlib import Path
import copy,json,os,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import module_product_schedule as schedule
import test_module_product_schedule as fixture

class Publication(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Products();self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
    def admitted(self):
        product=self.f.registered();self.assertIsNotNone(product.packet(self.f.uid,self.f.entry));product.record(self.f.uid,self.f.entry);return product
    def snapshot(self,path):return schedule.stat_stamp(path.lstat()),path.read_bytes()
    def test_unchanged_verified_body_preserves_receipt_and_directory_pins(self):
        product=self.admitted();before=self.snapshot(product.path);parent=schedule.stat_stamp(product.path.parent.stat())
        with patch.object(schedule,'write_json',side_effect=AssertionError('unchanged module receipt rewritten')):self.assertTrue(product.publish())
        self.assertEqual(self.snapshot(product.path),before);self.assertEqual(schedule.stat_stamp(product.path.parent.stat()),parent)
    def test_source_history_loss_still_refuses_before_quiet_publication(self):
        product=self.admitted();before=self.snapshot(product.path);self.f.history=False
        with patch.object(schedule,'write_json',side_effect=AssertionError('failed source history published')):
            with self.assertRaisesRegex(ValueError,'source changed'):product.publish()
        self.assertEqual(self.snapshot(product.path),before)
    def test_changed_file_pin_requires_original_publication_even_with_same_bytes(self):
        product=self.admitted();raw=product.path.read_bytes();product.path.write_bytes(raw);original=schedule.write_json
        with patch.object(schedule,'write_json',wraps=original)as writer:self.assertTrue(product.publish())
        writer.assert_called_once();self.assertEqual(product.path.read_bytes(),raw)
    def test_replaced_or_damaged_receipt_is_not_a_quiet_hit(self):
        for raw in (b'bad interrupted receipt',None):
            with self.subTest(damage=raw):
                product=self.admitted();before=product.path.read_bytes();replacement=product.path.with_suffix('.new');replacement.write_bytes(before if raw is None else raw);replacement.chmod(0o600);os.replace(replacement,product.path)
                with patch.object(schedule,'write_json',wraps=schedule.write_json)as writer:self.assertTrue(product.publish())
                writer.assert_called_once();self.assertEqual(product.path.read_bytes(),before)
    def test_different_verified_body_keeps_normal_publication(self):
        product=self.admitted();before=product.path.read_bytes();product.producer={**product.producer,'reader_source_sha256':'0'*64}
        with patch.object(schedule,'write_json',wraps=schedule.write_json)as writer:self.assertTrue(product.publish())
        writer.assert_called_once();self.assertNotEqual(product.path.read_bytes(),before)
    def test_linked_receipt_cannot_be_preserved_as_unchanged(self):
        product=self.admitted();outside=self.f.base/'untouched';outside.write_bytes(product.path.read_bytes());before=outside.read_bytes();product.path.unlink();product.path.symlink_to(outside)
        self.assertFalse(product.publish());self.assertEqual(outside.read_bytes(),before);self.assertTrue(product.path.is_symlink())
    def test_receipt_replaced_during_initial_admission_is_not_pinned(self):
        self.f.registered();path=self.f.create().path;original=schedule.checked_bytes;changed=False
        def read(*args,**kw):
            nonlocal changed
            result=original(*args,**kw)
            if Path(args[0])==path and not changed:
                changed=True;replacement=path.with_suffix('.fresh');replacement.write_bytes(path.read_bytes());replacement.chmod(0o600);os.replace(replacement,path)
            return result
        with patch.object(schedule,'checked_bytes',side_effect=read):product=self.f.create()
        self.assertTrue(product.prior);self.assertIsNone(product.receipt_stamp)
        self.assertIsNotNone(product.packet(self.f.uid,self.f.entry));product.record(self.f.uid,self.f.entry)
        with patch.object(schedule,'write_json',wraps=schedule.write_json)as writer:self.assertTrue(product.publish())
        writer.assert_called_once()
    def test_native_readset_verification_still_precedes_publication(self):
        current,_=self.f.native_seed();product=self.f.create();self.assertTrue(product.reuse_native('author-successful-contract',self.f.entry,current));before=self.snapshot(product.path)
        with patch.object(schedule,'write_json',side_effect=AssertionError('unchanged native proof rewritten')):self.assertTrue(product.publish())
        self.assertEqual(self.snapshot(product.path),before)
    def test_older_reader_provenance_is_updated_once_then_quiet(self):
        product=self.f.registered();saved=json.loads(product.path.read_text());saved['body']['producer']['reader_source_sha256']='0'*64;saved['sha256']=schedule.digest(saved['body']);schedule.write_json(product.path,saved)
        current=self.f.create();self.assertIsNotNone(current.packet(self.f.uid,self.f.entry));current.record(self.f.uid,self.f.entry)
        with patch.object(schedule,'write_json',wraps=schedule.write_json)as writer:self.assertTrue(current.publish())
        writer.assert_called_once();next_product=self.admitted()
        with patch.object(schedule,'write_json',side_effect=AssertionError('current reader provenance republished')):self.assertTrue(next_product.publish())

if __name__=='__main__':unittest.main()
