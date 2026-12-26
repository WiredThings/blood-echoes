"""Immutable indexed Metal libraries. Storage never supplies native admission.

The builder calls publish with its cohort writer lock held. Original receipts and
loose libraries remain intact. A new/changed pair appends a pack; index replacement
is the only commit point. A crash before it leaves the preceding index usable.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import stat
import struct
import tempfile
import time

MAGIC = b'BBMLPK1\0'
HEADER = struct.Struct('<8sII32s32sII32s')
PACK = struct.Struct('<32sQ')
RECORD = struct.Struct('<32sI4xQIIQII32s')
MAX_RECORDS = 256 * 4096 + 4096
MAX_PACKS = 4096
MAX_INDEX = 128 * 1024 * 1024
MAX_PACK = 1024 * 1024 * 1024
TARGET_PACK = 64 * 1024 * 1024
MAX_LIBRARY = 32 * 1024 * 1024
MAX_RECEIPT = 16384
HEX = re.compile(r'^[0-9a-f]{64}$')


def sha(data):
    return hashlib.sha256(data).digest()


def pin(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns,
            st.st_uid, st.st_nlink, st.st_mode]


def regular(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        before = os.fstat(fd)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_nlink != 1 or not 0 < before.st_size <= limit):
            raise ValueError('invalid container input')
        data = bytearray()
        while len(data) < before.st_size:
            block = os.read(fd, min(1024 * 1024, before.st_size - len(data)))
            if not block:
                raise ValueError('short container input')
            data.extend(block)
        if pin(before) != pin(os.fstat(fd)) or pin(before) != pin(path.lstat()):
            raise ValueError('container input changed during read')
        return bytes(data), pin(before)
    finally:
        os.close(fd)


def directory(path, create=False):
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
            or path != path.resolve(strict=True)):
        raise ValueError('invalid container directory')
    return path


def encode(cohort, build, packs, records):
    table = b''.join(PACK.pack(bytes.fromhex(name), size) for name, size in packs)
    table += b''.join(RECORD.pack(bytes.fromhex(key), *row) for key, row in sorted(records.items()))
    prefix = HEADER.pack(MAGIC, 1, HEADER.size, bytes.fromhex(cohort), bytes.fromhex(build),
                         len(records), len(packs), bytes(32))[:-32]
    data = prefix + sha(prefix + table) + table
    if len(data) > MAX_INDEX or len(records) > MAX_RECORDS or len(packs) > MAX_PACKS:
        raise ValueError('container index capacity')
    return data


def decode(data, cohort, build):
    if not HEADER.size <= len(data) <= MAX_INDEX:
        raise ValueError('container index size')
    magic, version, size, c, b, count, n, checksum = HEADER.unpack_from(data)
    if ((magic, version, size, c.hex(), b.hex()) != (MAGIC, 1, HEADER.size, cohort, build)
            or count > MAX_RECORDS or n > MAX_PACKS
            or len(data) != HEADER.size + n * PACK.size + count * RECORD.size
            or sha(data[:HEADER.size - 32] + data[HEADER.size:]) != checksum):
        raise ValueError('container index identity/integrity')
    packs = []
    for i in range(n):
        name, length = PACK.unpack_from(data, HEADER.size + i * PACK.size)
        if not 0 < length <= MAX_PACK:
            raise ValueError('container pack size')
        packs.append((name.hex(), length))
    records = {}
    previous = ''
    for i in range(count):
        key, slot, ro, rn, rz, lo, ln, lz, receipt_sha = RECORD.unpack_from(
            data, HEADER.size + n * PACK.size + i * RECORD.size)
        key = key.hex()
        if (key <= previous or slot >= n or rz or lz or data[HEADER.size + n * PACK.size + i * RECORD.size + 36:HEADER.size + n * PACK.size + i * RECORD.size + 40] != bytes(4) or not 0 < rn <= MAX_RECEIPT
                or not 0 < ln <= MAX_LIBRARY or ro > packs[slot][1] - rn
                or lo > packs[slot][1] - ln or ro % 16 or lo % 16 or lo < ro + rn):
            raise ValueError('container record bounds/order')
        records[key] = (slot, ro, rn, 0, lo, ln, 0, receipt_sha)
        previous = key
    return packs, records


def replace(path, data):
    # Private, exact temporary lifetime; fsync data before the commit rename.
    fd, name = tempfile.mkstemp(prefix='.publish-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if os.path.lexists(path):
            st = path.lstat()
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
                raise ValueError('invalid container publication target')
        os.replace(name, path)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def publish(folder, cohort, build, *, guard, target_pack=TARGET_PACK, keys=None):
    """Called under artifacts/.builder.lock; no compiler, no payload rewrite.

    Identical source pins reuse the prior verified slice. Missing/corrupt packs
    are rebuilt from loose originals, without dropping other valid records.
    The native reader still checks original receipt semantics and library SHA.
    """
    started = time.monotonic()
    last_check = float('-inf')

    def check(force=False):
        # This storage phase starts no compiler. Sample the SAME protection
        # object at the existing 250 ms QA cadence and publication boundaries,
        # rather than enumerate processes/sample the host for every small file.
        nonlocal last_check
        now = time.monotonic()
        if force or now - last_check >= .25:
            guard.check(preflight=force)
            last_check = now

    check(True)
    if not HEX.fullmatch(cohort) or not HEX.fullmatch(build):
        raise ValueError('container identity')
    if not MAX_RECEIPT + MAX_LIBRARY <= target_pack <= MAX_PACK:
        raise ValueError('container pack target')
    subset = keys is not None
    if subset:
        if not keys or not all(isinstance(key, str) and HEX.fullmatch(key) for key in keys):
            raise ValueError('container append keys')
        keys = sorted(set(keys))
    folder = directory(Path(folder))
    artifacts = directory(folder / 'artifacts' / build)
    parent = directory(folder / 'library-containers-v1', True)
    root = directory(parent / build, True)
    index_path, state_path = root / 'index.bin', root / 'sources.json'
    packs, records, old_pins, old_pack_pins = [], {}, {}, {}
    index_sha = None
    try:
        raw, _ = regular(index_path, MAX_INDEX)
        packs, records = decode(raw, cohort, build)
        index_sha = sha(raw).hex()
        raw_state, _ = regular(state_path, 256 * 1024 * 1024)
        state = json.loads(raw_state)
        if (isinstance(state, dict) and state.get('index_sha256') == index_sha
                and isinstance(state.get('sources'), dict) and isinstance(state.get('packs'), dict)):
            old_pins = state['sources']
            old_pack_pins = state['packs']
    except (OSError, ValueError, KeyError, TypeError):
        if subset and index_sha is None and os.path.lexists(index_path):
            raise ValueError('existing container index requires original recovery')
    report = dict(schema=1, status='passed', source_reads=0, source_bytes=0,
                  appended_bytes=0, appended_packs=0, reused=0)
    # A replaced/damaged pack invalidates its own routes, never the whole cache.
    pack_pins = {}
    for slot, (name, length) in enumerate(packs):
        check()
        path = root / ('library-pack-' + name + '.bin')
        try:
            st = path.lstat()
            valid = (stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
                     and st.st_nlink == 1 and st.st_size == length)
            if valid and old_pack_pins.get(name) != pin(st):
                payload, verified_pin = regular(path, MAX_PACK)
                valid = sha(payload).hex() == name
            if valid:
                pack_pins[name] = pin(st)
            else:
                raise ValueError('container pack changed')
        except (OSError, ValueError):
            if subset:
                raise ValueError('existing container pack requires original recovery')
            records = {key: row for key, row in records.items() if row[0] != slot}
    source_pins = {key: value for key, value in old_pins.items() if key in records} if subset else {}
    checked_sources = {} if subset else source_pins
    pending = bytearray()
    changed = False

    def flush():
        nonlocal pending
        if not pending:
            return
        check(True)
        payload = bytes(pending)
        name = sha(payload).hex()
        path = root / ('library-pack-' + name + '.bin')
        # An orphan of an interrupted publication can be adopted after hashing.
        identical = False
        if os.path.lexists(path):
            try:
                existing, _ = regular(path, MAX_PACK)
                identical = existing == payload
            except (OSError, ValueError):
                pass
        if not identical:
            replace(path, payload)
            report['appended_bytes'] += len(payload)
            report['appended_packs'] += 1
        packs.append((name, len(payload)))
        pack_pins[name] = pin(path.lstat())
        pending = bytearray()

    if not subset:
        with os.scandir(artifacts) as entries:
            keys = sorted(entry.name[:-9] for entry in entries
                          if entry.name.endswith('.metallib') and HEX.fullmatch(entry.name[:-9]))
    if len(keys) > MAX_RECORDS:
        raise ValueError('container source capacity')
    for key in keys:
        check()
        rp, lp = artifacts / (key + '.json'), artifacts / (key + '.metallib')
        try:
            current = [pin(rp.lstat()), pin(lp.lstat())]
            if key in records and old_pins.get(key) == current:
                checked_sources[key] = source_pins[key] = current
                report['reused'] += 1
                continue
            receipt, rpin = regular(rp, MAX_RECEIPT)
            library, lpin = regular(lp, MAX_LIBRARY)
            report['source_reads'] += 2
            report['source_bytes'] += len(receipt) + len(library)
            obj = json.loads(receipt)
            if not isinstance(obj, dict):
                raise ValueError('container original receipt shape')
            if (obj.get('key') != key or obj.get('cohort') != cohort or obj.get('build_id') != build
                    or obj.get('library_bytes') != len(library)
                    or obj.get('library_sha256') != sha(library).hex()):
                raise ValueError('container original receipt/library mismatch')
            # Replacing an inode with identical bytes refreshes scheduling pins;
            # it does not append another copy or invalidate downstream products.
            previous = records.get(key)
            if previous is not None and previous[7] == sha(receipt) and previous[5] == len(library):
                checked_sources[key] = source_pins[key] = [rpin, lpin]
                report['reused'] += 1
                continue
            if len(pending) + len(receipt) + len(library) + 32 > target_pack:
                flush()
            ro = len(pending)
            pending.extend(receipt)
            pending.extend(bytes(-len(pending) % 16))
            lo = len(pending)
            pending.extend(library)
            pending.extend(bytes(-len(pending) % 16))
            records[key] = (len(packs), ro, len(receipt), 0, lo, len(library), 0, sha(receipt))
            checked_sources[key] = source_pins[key] = [rpin, lpin]
            changed = True
        except (OSError, ValueError, TypeError):
            # Preserve a still-valid packed pair if its loose duplicate was lost.
            # Invalid loose files never become a new successful packed route.
            report['deferred'] = report.get('deferred', 0) + 1
    flush()
    check(True)
    for key, expected in checked_sources.items():
        if [pin((artifacts / (key + '.json')).lstat()),
                pin((artifacts / (key + '.metallib')).lstat())] != expected:
            raise ValueError('container sources changed before publication: '+key)
    # Compact only the small index, never rewrite retained payloads. Drop orphan
    # descriptors and coalesce identical packs left by interruption/recovery.
    live, slots, positions = [], {}, {}
    for row in records.values():
        slot = row[0]
        if slot not in slots:
            descriptor = packs[slot]
            if descriptor not in positions:
                positions[descriptor] = len(live)
                live.append(descriptor)
            slots[slot] = positions[descriptor]
    records = {key: (slots[row[0]], *row[1:]) for key, row in records.items()}
    packs = live
    pack_pins = {name: pack_pins[name] for name, _ in packs}
    for name, expected in pack_pins.items():
        if pin((root / ('library-pack-' + name + '.bin')).lstat()) != expected:
            raise ValueError('container pack changed before publication')
    raw = encode(cohort, build, packs, records)
    decode(raw, cohort, build)
    # Persist data first, index second, optional scheduling pins last. A missing
    # pin file costs revalidation; it cannot authorize an unverified native load.
    if changed or sha(raw).hex() != index_sha:
        replace(index_path, raw)
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    state = dict(index_sha256=sha(raw).hex(), sources=source_pins, packs=pack_pins)
    encoded_state = json.dumps(state, sort_keys=True, separators=(',', ':')).encode()
    if changed or old_pins != source_pins or old_pack_pins != pack_pins or index_sha is None:
        replace(state_path, encoded_state)
    report.update(records=len(records), packs=len(packs), index_bytes=len(raw),
                  seconds=round(time.monotonic() - started, 6), root=str(root))
    return report
