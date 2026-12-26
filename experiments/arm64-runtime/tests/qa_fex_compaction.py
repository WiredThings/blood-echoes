"""Offline only. Consume two pinned native v3 directories, emit a NEW
directory value. Never change a directory, file or ready record in place.
Adopt only net-positive groups covering proved singleton routes. A second
pass checks every remap, all retained metadata and the complete page list.
"""
import collections
import hashlib
import struct
from fex_container import need, MAX_SHARDS, DIRECTORY_LIMIT


def sha(x):
    return hashlib.sha256(x).digest()


class Index:
    """Validate a native v3 table and iterate routes without a second full vector."""

    def __init__(self, b, key, digest):
        b = bytes(b)
        need(104 <= len(b) <= DIRECTORY_LIMIT and b[:8] == b'BFXDIR03' and (sha(b).hex() == digest) and (sha(memoryview(b)[:-32]) == b[-32:]) and (b[16:48].hex() == key), 'index proof')
        self.b = b
        self.image = struct.unpack_from('<Q', b, 8)[0]
        s, m, p = struct.unpack_from('<QQQ', b, 48)
        need(0 < self.image <= 512 << 20 and 0 < s <= MAX_SHARDS and (0 < m <= 4000000) and (0 < p <= 131072) and (len(b) == 104 + s * 128 + m * 16 + p * 48), 'shape')
        self.meta = [b[i:i + 128] for i in range(72, 72 + s * 128, 128)]
        self.start = 72 + s * 128
        self.end = self.start + 16 * m
        self.hist = [0] * s
        prev = -1
        for guest, i in self.routes():
            need(i < s and prev < guest < self.image, 'route')
            self.hist[i] += 1
            prev = guest
        self.pages = {}
        prev = -1
        for addr, size, h in struct.iter_unpack('<QQ32s', memoryview(b)[self.end:-32]):
            need(prev < addr < self.image and (not addr % 4096) and (0 < size <= min(4096, self.image - addr)), 'page')
            self.pages[addr] = (size, h)
            prev = addr
        need(all(self.hist) and all((struct.unpack_from('<Q', v)[0] for v in self.meta)), 'unused or empty')

    def routes(self):
        return struct.iter_unpack('<QQ', memoryview(self.b)[self.start:self.end])

    def selected(self):
        """Select only pages with between two and 64 singleton routes."""
        pages = collections.defaultdict(list)
        for guest, i in self.routes():
            if self.hist[i] == 1:
                pages[guest >> 12].append(guest)
        return {g for vs in pages.values() if 2 <= len(vs) <= 64 for g in vs}


def merge(old, new, key):
    """Keep the old set of entry points, even when compilation produced more."""
    need(old.b[:48] == new.b[:48] and new.pages.items() <= old.pages.items(), 'different source pages')
    selected = old.selected()
    options = collections.defaultdict(list)
    for guest, i in new.routes():
        if guest in selected:
            options[i].append(guest)
    seeds = {m[48:80] for m in old.meta}
    groups = {i: v for i, v in options.items() if len(v) >= 2 and len({g >> 12 for g in v}) == 1 and (new.meta[i][48:80] not in seeds)}
    need(groups and len({new.meta[i][48:80] for i in groups}) == len(groups), 'no unambiguous compaction')
    guests = {g: i for i, vs in groups.items() for g in vs}
    # Require one unique old slot per replaced route.
    dropped = {i for g, i in old.routes() if g in guests}
    need(len(guests) == len(dropped) and all((old.hist[i] == 1 for i in dropped)), 'non-singleton')
    kept = [i for i in range(len(old.meta)) if i not in dropped]
    meta = [old.meta[i] for i in kept] + [new.meta[i] for i in groups]
    need(len(meta) < len(old.meta), 'no decrease')
    lookup = {i: j for j, i in enumerate(kept)}
    added = {i: len(kept) + j for j, i in enumerate(groups)}
    out = bytearray(old.b[:48] + struct.pack('<Q', len(meta)) + old.b[56:72] + b''.join(meta))
    for g, i in old.routes():
        out.extend(struct.pack('<QQ', g, added[guests[g]] if g in guests else lookup[i]))
    out.extend(old.b[old.end:-32])
    out.extend(sha(out))
    # Re-decode the serialized result before comparing all guest routes.
    result = Index(out, key, sha(out).hex())
    need(old.pages == result.pages, 'page change')
    for (g, i), (h, j) in zip(old.routes(), result.routes(), strict=True):
        need(g == h and result.meta[j] == (new.meta[guests[g]] if g in guests else old.meta[i]), 'remap')
    return (out, kept, list(groups), guests)
