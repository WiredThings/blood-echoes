"""Authored tables exercise offline selection and remaps, never native dispatch."""
import struct
import unittest
from qa_fex_compaction import Index, merge, sha

KEY = '12' * 32


def table(rows, page=b'p', seed=1, key=KEY):
    count = 1 + max(i for _, i in rows)
    data = bytearray(struct.pack('<8sQ32sQQQ', b'BFXDIR03', 8192, bytes.fromhex(key), count, len(rows), 1))
    for i in range(count):
        data.extend(struct.pack('<QQ32s32s48x', 8192, 4096, b'a' * 32, bytes([seed+i])*32))
    for guest, slot in rows:
        data.extend(struct.pack('<QQ', guest, slot))
    data.extend(struct.pack('<QQ32s', 0, 4096, page * 32))
    data.extend(sha(data))
    return Index(data, key, sha(data).hex())


class Remap(unittest.TestCase):
    def setUp(self):
        self.old = table([(8, 0), (16, 1), (24, 2), (32, 2), (40, 3)])

    def test_no_new_or_missing_routes(self):
        self.assertEqual(self.old.selected(), {8, 16, 40})
        compiled = table([(8, 0), (16, 0), (24, 0), (48, 0)], seed=10)
        raw, kept, fresh, adopted = merge(self.old, compiled, KEY)
        self.assertEqual((kept, fresh, adopted), ([2, 3], [0], {8: 0, 16: 0}))
        self.assertEqual(list(Index(raw, KEY, sha(raw).hex()).routes()),
                         [(8, 2), (16, 2), (24, 0), (32, 0), (40, 1)])

    def test_reject_unproven_or_unproductive_groups(self):
        pair = [(8, 0), (16, 0)]
        for bad in (table(pair, page=b'x', seed=7), table(pair, seed=7, key='13'*32),
                    table(pair), table([(8, 0)], seed=7)):
            with self.assertRaises(ValueError):
                merge(self.old, bad, KEY)
        with self.assertRaises(ValueError):
            table([(8, 0), (8, 1)])
        with self.assertRaises(ValueError):
            Index(self.old.b, KEY, '0' * 64)

    def test_different_pages_do_not_merge(self):
        self.assertFalse(table([(8, 0), (4104, 1)]).selected())
