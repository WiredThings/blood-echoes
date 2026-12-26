"""Offline QA helper for one gated, complete scene-entry CPU audit.

Supply the independently recorded container-index SHA256 from the same
generation. Return only a set of packed page numbers and a load threshold.
No process controls, guest addresses, code or game data are written here.
Run with PYTHONPATH=tools:tests after validating the run and its CPU PID.
"""
import collections
import hashlib
import struct

import analyze_stutter
import fex_container as fc

PAGE = 16384
LIMIT = 4096


def build(product, directory_sha, index_sha, cpu_audit, pid, *, compact=False, early=False, narrow=False):
    directory = fc.read_directory(product / "directory.bin", product.name, directory_sha)
    raw, _ = fc.read(product / fc.INDEX_NAME, fc.MAX_INDEX)
    fc.need(hashlib.sha256(raw).hexdigest() == index_sha, "wrong QA index")
    index = fc.decode_index(raw, directory.key, directory.digest, directory.rows)
    fc.need(cpu_audit.stat().st_size == 64 + 16384 * 64, "bad audit size")
    trace = analyze_stutter.read(cpu_audit)
    fc.need(trace["pid"] == pid and not trace["overwritten"] and not trace["dropped"]
            and trace["valid_rows"] == trace["issued"], "incomplete or unrelated audit")
    rows = trace["rows"]
    threads = collections.Counter(r["tid"] for r in rows if r["kind"] == 58)
    progress = [r["arg"] for r in rows if r["kind"] == 98]
    fc.need(threads and progress and 256 < min(progress) <= 4000000, "missing producer or progress")
    producer = threads.most_common(1)[0][0]
    fc.need(not narrow or compact, "narrow reads need a block audit")
    fc.need(not early or compact, "early ranking needs a block audit")
    trigger = min(progress) - 256
    milestones = sorted((r["start"], r["arg"]) for r in rows if r["kind"] == 98)
    priority = {}
    masks = collections.defaultdict(int)

    def add(route, size, first, last, rank):
        slot, offset = route >> 56, route & fc.OFFSET_MASK
        base = offset // PAGE
        fc.need(route and 0 <= first <= last <= (offset + size - 1) // PAGE - base,
                "audit outside selected part")
        for page in range(base + first, base + last + 1):
            key = (slot << 16) | page
            priority[key] = min(priority.get(key, rank), rank)

    def blocks(route, size, start, count, rank):
        # Relative to the physical page containing this logical part's start.
        first = route % PAGE // 512
        last = (route % PAGE + size - 1) // 512
        fc.need(count and first <= start <= start + count - 1 <= last, "bad QA block interval")
        add(route, size, start // 32, (start + count - 1) // 32, rank)
        base = (route >> 56) * 65536 + (route & fc.OFFSET_MASK) // PAGE
        for block in range(start, start + count):
            masks[base + block // 32] |= 1 << (block % 32)

    for r in rows:
        if r["kind"] != (100 if compact else 97):
            continue
        word = r["arg"]
        shard = word & 65535
        fc.need(shard < len(directory.rows) and (compact or not word >> 60), "bad shard or page encoding")
        native, catalog = directory.rows[shard]
        code, info = index.routes[shard]
        fc.need(catalog and catalog.root_bytes and info and code, "not packed paged metadata")
        rank = 0 if r["tid"] == producer else 3
        if early:
            # Aggregate by coarse load progress. Prioritize the first burst
            # across threads, including workers that the producer waits on.
            # No event order, timestamps or thread IDs go into the file.
            next_count = next((hits for at, hits in milestones if at > r["start"]), 4000001)
            rank += 6 * ((next_count > trigger + 2304) + (next_count > trigger + 2816))
        if compact:
            start = info % PAGE // 512
            length = (info % PAGE + catalog.root_bytes - 1) // 512 + 1 - start
            blocks(info, catalog.size, start, length, rank)
            blocks(info, catalog.size, word >> 16 & 65535, word >> 32 & 255, rank + 1)
            blocks(code, native.size, word >> 40 & 65535, word >> 56, rank + 2)
            continue
        add(info, catalog.size, 0, (info % PAGE + catalog.root_bytes - 1) // PAGE, rank)
        add(info, catalog.size, word >> 16 & 2047, word >> 27 & 2047, rank + 1)
        add(code, native.size, word >> 38 & 2047, word >> 49 & 2047, rank + 2)
    fc.need(priority, "no packed page observations")
    ranked = sorted(priority, key=lambda k: (priority[k], k))
    selected = []
    available = 65536 if narrow else 32768
    requested = 0
    limit = 8192 if narrow else LIMIT
    for page in ranked:
        count = masks[page].bit_count() if compact else 0
        mask = masks[page] if compact else 0
        span = (mask.bit_length() - (mask & -mask).bit_length() + 1) * 512 if narrow else PAGE
        if count <= available and requested + span <= 64 << 20:
            requested += span
            selected.append(page)
            available -= count
            if len(selected) == limit:
                break
    selected.sort()
    fmt = b"BFXHINT3" if narrow else (b"BFXHINT2" if compact else b"BFXHINT1")
    body = fmt + raw[-32:] + struct.pack("<I", trigger)
    if compact:
        fc.need(sum(masks[p].bit_count() for p in selected) <= (65536 if narrow else 32768), "QA window exceeds retention limit")
        body += b"".join(struct.pack("<II", p, masks[p]) for p in selected)
    else:
        body += b"".join(struct.pack("<I", page) for page in selected)
    return body + hashlib.sha256(body).digest(), dict(
        trigger=trigger, eligible=len(priority), pages=len(selected), requested_bound=requested,
        ranks=dict(collections.Counter(priority.values())),
        selected_by_rank=dict(collections.Counter(priority[k] for k in selected)))
