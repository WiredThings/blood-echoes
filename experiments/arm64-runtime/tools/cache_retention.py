"""Idle-only eviction of rebuildable Metal and FEX binaries. Never follow receipt paths."""
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat

from launcher_game_catalog import write_json
from metal_library_protocol import canonical, digest, read_json
from quick_restart_preparation import HEX64, WARM_MAX_BYTES, _private_hint, _warm_path, _metal_host, native_namespaces

_COMPONENT = 'GAME-PSO-COMPONENT.json'
_ARTIFACT = re.compile(r'build\.json|[0-9a-f]{64}\.(?:metallib|json|adoption\.json)')
_PACK = re.compile(r'index\.bin|sources\.json|library-pack-[0-9a-f]{64}\.bin')


def _owned(path, folder=True):
    s = path.lstat()
    valid = stat.S_ISDIR(s.st_mode) if folder else stat.S_ISREG(s.st_mode) and s.st_nlink == 1
    if not valid or s.st_uid != os.getuid() or s.st_mode & 0o022:
        raise ValueError('unsafe Metal cache entry')
    return s


def _generations(gpu, check, builds=None):
    """Only previous complete publications can nominate a cohort for eviction."""
    auto = gpu/'automatic-game-inputs'
    _owned(auto)
    rows = []
    for path in auto.glob('warm-prepared-*.json'):
        check()
        if len(rows) >= 128:
            raise ValueError('too many preparation schedules')
        stamp = _owned(path, False).st_mtime_ns
        body = _private_hint(path, WARM_MAX_BYTES)['body']
        binding = body['binding']
        value = binding['value']
        family = value['component_files'][_COMPONENT]
        cohort = value['cohort']
        if (body['schema'] != 1 or body['kind'] != 'unchanged-preparation-schedule'
                or path != _warm_path(gpu, binding) or value['gpu_root'] != str(gpu)
                or not HEX64.fullmatch(family) or not HEX64.fullmatch(cohort)
                or body['local']['BB_MTL_LOCAL_AOT_COHORT'] != cohort):
            raise ValueError('unrecognized GPU schedule')
        if builds is not None:
            builds.setdefault(cohort, []).append(body['local'])
        rows.append((stamp, family, cohort))
    return sorted(rows, reverse=True)


@contextmanager
def _outputs(folder, pattern, check):
    """Flat, builder-owned files only. Keep the marker until the last unlink."""
    if not os.path.lexists(folder):
        yield None
        return
    _owned(folder)
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        if not os.path.samestat(os.fstat(fd), _owned(folder)):
            raise ValueError('changed Metal folder')
        entries = {}
        with os.scandir(fd) as scan:
            for entry in scan:
                check()
                if len(entries) >= 16384 or not pattern.fullmatch(entry.name):
                    raise ValueError('unrecognized Metal output')
                entries[entry.name] = _owned(folder/entry.name, False)
        marker = 'build.json' if pattern is _ARTIFACT else 'sources.json'
        if pattern is _NATIVE:
            marker = 'startup-entry.json' if 'startup-entry.json' in entries else 'progress.json'
        if entries and marker not in entries:
            raise ValueError('incomplete Metal generation')
        yield (folder, fd, entries, marker) if entries else None
    finally:
        os.close(fd)


def _discard(outputs, check):
    if outputs is None:
        return 0
    folder, fd, entries, marker = outputs
    for name in sorted(entries, key=lambda n: n == marker):
        check()
        now = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not os.path.samestat(now, entries[name]) or now.st_nlink != 1:
            raise ValueError('changed Metal output')
        os.unlink(name, dir_fd=fd)
    if os.path.samestat(os.fstat(fd), _owned(folder)):
        folder.rmdir()
    return len(entries)


def _evict(folder, check):
    _owned(folder)
    artifacts = folder/'artifacts'
    if not os.path.lexists(artifacts):
        return 0
    _owned(artifacts)
    lock = artifacts/'.builder.lock'
    _owned(lock, False)
    with open(lock, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(stream.fileno()), _owned(lock, False)):
            raise ValueError('changed builder lock')
        packs = folder/'library-containers-v1'
        if os.path.lexists(packs):
            _owned(packs)
        for build in artifacts.iterdir():
            check()
            if not HEX64.fullmatch(build.name):
                continue
            _owned(build)
            # Validate both directories before removing anything.
            with _outputs(build, _ARTIFACT, check) as loose, _outputs(packs/build.name, _PACK, check) as packed:
                if not loose:
                    continue
                if digest(canonical(read_json(build/'build.json'))) != build.name:
                    raise ValueError('invalid Metal build identity')
                return _discard(packed, check) + _discard(loose, check)
    return 0


def _recent(profile, name, active, rows, check):
    # Pin both release families, including alternate settings / online keys.
    history = profile.work_root/(name+'-retention.json')
    previous = []
    if os.path.lexists(history):
        _owned(history, False)
        previous = read_json(history)['recent']
        if not isinstance(previous, list) or len(previous) > 2 or not all(HEX64.fullmatch(x) for x in previous):
            raise ValueError('invalid cache retention history')
    recent = list(dict.fromkeys([active, *previous, *(family for _, family, _ in rows)]))[:2]
    check()
    if recent != previous:
        write_json(history, dict(recent=recent))
    return recent


_NATIVE = re.compile(r'(?:startup-entry|progress|[0-9a-f]{64})\.json|'
                     r'[0-9a-f]{64}-[0-9a-f]{64}-[0-9]+-[0-9]+\.binaryarchive')


def _evict_native(gpu, local, environment, host, check):
    # Recompute names locally. No path or namespace from a saved scope can
    # nominate a directory for deletion. Retain the marker across cancellation.
    names = native_namespaces(local, environment, host)
    if not names:
        return 0
    metal = gpu/'cache/CUSA03173/metal'
    for parent in (metal, metal/'vertex-invariant-v1'):
        if not os.path.lexists(parent):
            continue
        for path in (gpu/'cache', metal.parent, metal, parent):
            _owned(path)
        for name in names:
            with _outputs(parent/name, _NATIVE, check) as outputs:
                if not outputs:
                    continue
                folder, _, entries, marker = outputs
                if entries[marker].st_size > 4096:
                    raise ValueError('oversized native marker')
                proof = read_json(folder/marker)
                if proof['schema'] != 1 or proof['preparation'] != name[-64:]:
                    raise ValueError('invalid native preparation identity')
                return _discard(outputs, check)
    return 0


def reclaim(profile, report, check, *, environment=None):
    """Called under the idle lock. One obsolete build per cancellable cycle."""
    if (report.get('status') != 'prepared'
            or report.get('game_pso', {}).get('status') != 'unchanged-preparation-schedule-reused'
            or report.get('local', {}).get('unchanged_schedule_reused') is not True):
        return dict(status='waiting-for-warm-reuse')
    gpu = profile.gpu(profile.gpu_root)
    if gpu != gpu.resolve(strict=True) or gpu.name != 'arm64-native-v1':
        raise ValueError('unexpected GPU namespace')
    _owned(gpu)
    local = gpu/'local-metal'
    _owned(local)
    current = report['cohort']
    builds = {}
    rows = _generations(gpu, check, builds)
    families = {family for _, family, cohort in rows if cohort == current}
    if len(families) != 1:
        return dict(status='ambiguous-generation')
    active = families.pop()
    recent = _recent(profile, 'metal', active, rows, check)
    protected = {cohort for _, family, cohort in rows if family in recent}
    if environment is not None and os.path.lexists(gpu/'cache'):
        host = _metal_host()
        for cohort in dict.fromkeys(row[2] for row in reversed(rows)):
            if cohort in protected:
                continue
            for selection in builds[cohort]:
                check()
                removed = _evict_native(gpu, selection, environment, host, check)
                if removed:
                    return dict(status='reclaimed', kind='native-pipeline', cohort=cohort, files=removed)
    for _, _, cohort in reversed(rows):
        check()
        if cohort in protected or not os.path.lexists(local/cohort):
            continue
        removed = _evict(local/cohort, check)
        if removed:
            return dict(status='reclaimed', cohort=cohort, files=removed)
    return dict(status='current')


_FEX_OUTPUT = re.compile(r'shard-[0-9a-f]{64}\.becc(?:\.seed)?|units-shard-[0-9a-f]{64}\.becc\.bin|'
                         r'(?:container(?:-records)?|plan)-[0-9a-f]{64}\.bin|container-index\.bin')


def _fex_index(folder, *, retiring=False):
    """Only a completed v2 producer's own, still-pinned directory can retire."""
    from bbcpu_launch import state
    _owned(folder)
    receipt = folder/'ready.json'
    _owned(receipt, False)
    ready = read_json(receipt)
    producer = ready['producer']
    index = folder/'directory.bin'
    retired = folder/'.retired-index.bin'
    pending = os.path.lexists(retired)
    if pending and os.path.lexists(index):
        raise ValueError('FEX generation was rebuilt during retirement')
    selected = retired if pending else index
    _owned(selected, False)
    pin = state(selected)
    original = ready['index']['state']
    # A device number may change after remount. Only an already obsolete
    # family, under its writer lock, may substitute a full index digest.
    if not isinstance(original, list) or len(original) != len(pin):
        raise ValueError('invalid FEX index state')
    renumbered = retiring and original[1] != pin[1]
    if renumbered:
        if type(original[1]) is not int or original[1] <= 0 or pin[1] != folder.parent.stat().st_dev:
            raise ValueError('unexpected FEX device')
        original = [original[0], pin[1], *original[2:]]
    # A rename changes the filename and ctime, never the inode, size or mtime.
    if (ready['schema'] != 1 or ready['key'] != folder.name or producer['backend'] != 'fex'
            or producer['event'] != 'done' or producer['guest_executed'] is not False
            or original[0] != str(index) or original[1:-1] != pin[1:-1]
            or (not pending and original != pin)):
        raise ValueError('unrecognized FEX preparation')
    with open(selected, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
        header = stream.read(48)
        if renumbered:
            stream.seek(0)
            if (hashlib.file_digest(stream, 'sha256').hexdigest() != ready['index'].get('sha256')
                    or state(selected) != pin):
                raise ValueError('obsolete FEX index changed')
    if header[:8] not in (b'BFXDIR01', b'BFXDIR02', b'BFXDIR03') or header[16:48].hex() != folder.name:
        raise ValueError('wrong FEX index key')
    return selected


def _discard_fex(folder, check):
    from fex_container import writer
    with writer(folder) as (_, fd):
        index = _fex_index(folder, retiring=True)
        retired = '.retired-index.bin'
        check()
        if index.name != retired:
            # No quick load or ordinary launch can see a partially removed index.
            os.rename(index.name, retired, src_dir_fd=fd, dst_dir_fd=fd)
        removed = 0
        # Hundreds of thousands of files. Stream only this obsolete directory.
        # A later idle cycle can continue after Play interrupts us.
        with os.scandir(fd) as entries:
            for entry in entries:
                check()
                if not _FEX_OUTPUT.fullmatch(entry.name):
                    continue
                info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or info.st_mode & 0o022):
                    continue
                # fex_disk_generate.h publishes a 32-byte key and 32-byte seed.
                if entry.name.endswith(".seed") and info.st_size != 64:
                    continue
                os.unlink(entry.name, dir_fd=fd)
                removed += 1
        check()
        os.unlink(retired, dir_fd=fd)
        return removed + 1


def reclaim_fex(profile, report, check):
    """Never enter legacy generations, runtime captures, exports or user data."""
    if report.get('local', {}).get('unchanged_schedule_reused') is not True:
        return dict(status='waiting-for-warm-reuse')
    current = _private_hint(profile.work_root/'idle-fex.json', 8192)['body']['key']
    root = profile.cpu_preparation_root()
    if root != profile.data_root/'fex-preparation' or root != root.resolve(strict=True) or not HEX64.fullmatch(current):
        raise ValueError('unexpected FEX namespace')
    products, effective = root/'products-v2', root/'effective'
    for path in (root, products, effective):
        _owned(path)
    if _fex_index(products/current).name != 'directory.bin':
        raise ValueError('current FEX generation incomplete')
    families = {}
    for i, export in enumerate(effective.iterdir()):
        check()
        if i >= 1024:
            raise ValueError('too many FEX exports')
        if not re.fullmatch('[0-9a-f]{32}', export.name):
            continue
        _owned(export)
        path = export/'cpu-cache-environment.json'
        if not os.path.lexists(path):
            continue
        _owned(path, False)
        env = read_json(path)
        key = env['key_sha256']
        identity = [env['runtime_build'], env['bridge_build']]
        if not all(HEX64.fullmatch(x) for x in [key, *identity]):
            raise ValueError('invalid FEX export')
        family = digest(canonical(identity))
        if families.setdefault(key, family) != family:
            raise ValueError('ambiguous FEX family')
    rows = []
    for key, family in families.items():
        folder = products/key
        if not os.path.lexists(folder):
            continue
        _owned(folder)
        if os.path.lexists(folder/'directory.bin') or os.path.lexists(folder/'.retired-index.bin'):
            rows.append((_owned(folder/'ready.json', False).st_mtime_ns, family, key))
    rows.sort(reverse=True)
    recent = _recent(profile, 'fex', families[current], rows, check)
    for _, family, key in reversed(rows):
        check()
        if family not in recent:
            return dict(status='reclaimed', key=key, files=_discard_fex(products/key, check))
    return dict(status='current')
