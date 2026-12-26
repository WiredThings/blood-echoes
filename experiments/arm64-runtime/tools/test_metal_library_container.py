"""Storage publication controls; native receipt admission is tested separately."""
from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
import metal_library_container as m


class Guard:
    def check(self, **kwargs):
        pass


class Containers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.cohort, self.build = 'a' * 64, 'b' * 64
        self.folder = self.root / self.cohort
        self.artifacts = self.folder / 'artifacts' / self.build
        self.artifacts.mkdir(parents=True)
        self.container = self.folder / 'library-containers-v1' / self.build

    def pair(self, name, payload=b'authored metallib payload'):
        key = hashlib.sha256(name.encode()).hexdigest()
        receipt = dict(key=key, cohort=self.cohort, build_id=self.build,
                       library_bytes=len(payload), library_sha256=m.sha(payload).hex())
        (self.artifacts / (key + '.json')).write_text(json.dumps(receipt))
        (self.artifacts / (key + '.metallib')).write_bytes(payload)
        return key

    def publish(self, **kwargs):
        return m.publish(self.folder, self.cohort, self.build, guard=Guard(), **kwargs)

    def index(self):
        raw = (self.container / 'index.bin').read_bytes()
        return m.decode(raw, self.cohort, self.build)

    def test_incremental_warm_and_original_receipts(self):
        key = self.pair('first')
        first = self.publish()
        self.assertEqual((first['records'], first['source_reads'], first['appended_packs']), (1, 2, 1))
        pack = next(self.container.glob('library-pack-*.bin'))
        previous = pack.read_bytes(), pack.stat().st_ino
        warm = self.publish()
        self.assertEqual((warm['source_reads'], warm['appended_bytes'], warm['reused']), (0, 0, 1))
        self.pair('second', b'new bytes')
        delta = self.publish()
        self.assertEqual((delta['source_reads'], delta['appended_packs'], delta['packs']), (2, 1, 2))
        self.assertEqual(previous, (pack.read_bytes(), pack.stat().st_ino))
        packs, rows = self.index()
        row = rows[key]
        payload = (self.container / ('library-pack-' + packs[row[0]][0] + '.bin')).read_bytes()
        self.assertEqual(payload[row[1]:row[1] + row[2]], (self.artifacts / (key + '.json')).read_bytes())

    def test_named_append_leaves_unselected_loose_files_untouched(self):
        old = self.pair('original')
        self.publish()
        new = self.pair('new', b'new bytes')
        ignored = self.pair('another pending request')
        with patch.object(m.os, 'scandir', side_effect=AssertionError('whole artifact scan')):
            result = self.publish(keys=[new])
        self.assertEqual((result['records'], result['source_reads'], result['appended_packs']), (2, 2, 1))
        _, rows = self.index()
        self.assertEqual(set(rows), {old, new})
        self.assertNotIn(ignored, rows)
        self.assertEqual(self.publish()['records'], 3)

    def test_same_byte_inode_replacement_refreshes_without_payload_append(self):
        key = self.pair('first')
        self.publish()
        path = self.artifacts / (key + '.metallib')
        replacement = path.with_suffix('.replacement')
        replacement.write_bytes(path.read_bytes());replacement.replace(path)
        refreshed = self.publish()
        self.assertEqual((refreshed['source_reads'], refreshed['appended_bytes'], refreshed['packs']), (2, 0, 1))
        self.assertEqual(self.publish()['source_reads'], 0)

    def test_malformed_scheduling_hint_and_receipt_recover_locally(self):
        key = self.pair('first')
        self.publish()
        state = self.container / 'sources.json'
        for malformed in ([], None, {'index_sha256': m.sha((self.container / 'index.bin').read_bytes()).hex(), 'sources': [], 'packs': {}}):
            with self.subTest(malformed=malformed):
                state.write_text(json.dumps(malformed))
                repaired = self.publish()
                self.assertEqual((repaired['source_reads'], repaired['appended_bytes']), (2, 0))
                self.assertEqual(self.publish()['source_reads'], 0)
        (self.artifacts / (key + '.json')).write_text('[]')
        refused = self.publish()
        self.assertEqual((refused['deferred'], refused['records'], refused['appended_bytes']), (1, 1, 0))

    def test_interrupted_index_publication_keeps_previous(self):
        self.pair('first')
        self.publish()
        previous = (self.container / 'index.bin').read_bytes()
        self.pair('second')
        original = m.replace

        def fail(path, data):
            if path.name == 'index.bin':
                raise InterruptedError('authored interruption')
            return original(path, data)

        with patch.object(m, 'replace', fail), self.assertRaises(InterruptedError):
            self.publish()
        self.assertEqual(previous, (self.container / 'index.bin').read_bytes())
        recovered = self.publish()
        self.assertEqual(recovered['records'], 2)
        self.assertEqual(recovered['appended_bytes'], 0)
        self.assertFalse(list(self.container.glob('.publish-*')))

    def test_corrupt_one_pack_local_recovery(self):
        self.pair('first')
        self.publish()
        self.pair('second', b'second')
        self.publish()
        packs, rows = self.index()
        bad = self.container / ('library-pack-' + packs[0][0] + '.bin')
        good = self.container / ('library-pack-' + packs[1][0] + '.bin')
        preserved = good.read_bytes(), good.stat().st_ino
        bad.write_bytes(b'X' * bad.stat().st_size)
        repaired = self.publish()
        self.assertEqual(repaired['source_reads'], 2)
        self.assertEqual(repaired['reused'], 1)
        self.assertEqual(preserved, (good.read_bytes(), good.stat().st_ino))
        self.assertEqual(repaired['records'], 2)
        self.assertEqual(len(self.index()[0]), 2)

    def test_missing_loose_and_wrong_receipt_do_not_replace_valid_route(self):
        key = self.pair('first')
        self.publish()
        packs, rows = self.index()
        (self.artifacts / (key + '.metallib')).unlink()
        self.assertEqual(self.publish()['records'], 1)
        self.pair('first', b'changed')
        p = self.artifacts / (key + '.json')
        obj = json.loads(p.read_text());obj['build_id'] = 'c' * 64;p.write_text(json.dumps(obj))
        report = self.publish()
        self.assertEqual(report['deferred'], 1)
        self.assertEqual(self.index(), (packs, rows))

    def test_corrupt_index_recovers_without_rewriting_identical_pack(self):
        self.pair('first')
        self.publish()
        pack = next(self.container.glob('library-pack-*.bin'))
        before = pack.stat().st_ino
        p = self.container / 'index.bin'
        raw = bytearray(p.read_bytes());raw[-1] ^= 1;p.write_bytes(raw)
        report = self.publish()
        self.assertEqual((report['source_reads'], report['appended_bytes']), (2, 0))
        self.assertEqual(before, pack.stat().st_ino)
        self.index()

    def test_changed_source_between_read_and_commit_refused(self):
        key = self.pair('first')
        original = m.replace

        def change(path, data):
            if path.name.startswith('library-pack-'):
                (self.artifacts / (key + '.metallib')).write_bytes(b'changed after verified read')
            return original(path, data)

        with patch.object(m, 'replace', change), self.assertRaisesRegex(ValueError, 'sources changed'):
            self.publish()
        self.assertFalse((self.container / 'index.bin').exists())


if __name__ == '__main__':
    unittest.main()
