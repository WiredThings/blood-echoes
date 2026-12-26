"""Automatic private static-input preparation at the original launch boundary.

Reuse the existing inventory, GNM and full-resource readers. This module owns
only scheduling, integrity and incremental publication, never shader decoding or
compilation. A static program identity is explicitly NOT a complete PSO recipe.
The child process releases its temporary decompression/index memory before play.
"""
from pathlib import Path
import argparse, ast, collections, hashlib, json, os, signal, stat, subprocess, sys, tempfile, time

SCHEMA = 1
MAX_FILES = 100000
MAX_METADATA = 512 * 1024 * 1024
MAX_LINE = 32 * 1024 * 1024
CAPTURE_FILES = ('accepted-headers.jsonl', 'catalog.json', 'gaps.jsonl',
                 'gnm/headers.jsonl', 'gnm/summary.json', 'static-program-index.jsonl')
RESOURCE_FILES = ('errors.jsonl', 'files.jsonl', 'gaps.jsonl', 'models.jsonl',
                  'partial-pipelines.jsonl', 'programs.jsonl', 'resources.jsonl', 'summary.json')
CAPTURE_ONLY_RESOURCES = dict(status='explicit-audit-only', files=0, bytes=0)
TOOLS = Path(__file__).resolve().parent
from incremental_file_hashes import Hashes,replaceable,stat_stamp
DEPENDENCIES = ('launcher_game_catalog.py', 'game_shader_catalog.py',
                'gnm_shader_metadata.py', 'full_game_catalog.py',
                'static_program_links.py', 'decode_shader_cache.py', 'resource_parse_products.py')


def need(value, message):
    if not value:
        raise ValueError(message)


def directory(path):
    path = Path(path).absolute()
    info = path.lstat()
    need(path == path.resolve(strict=True) and stat.S_ISDIR(info.st_mode)
         and info.st_uid == os.getuid(), 'owned canonical preparation directory')
    return path


def file_sha(path, check=lambda: None):
    path = Path(path).absolute()
    need(path == path.resolve(strict=True), 'linked source or metadata refused')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        before = os.fstat(stream.fileno())
        need(stat.S_ISREG(before.st_mode) and before.st_uid == os.getuid(), 'owned regular source required')
        value = hashlib.sha256()
        for piece in iter(lambda: stream.read(1024 * 1024), b''):
            check()
            value.update(piece)
        after = os.fstat(stream.fileno())
    stamp = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    need(stamp(before) == stamp(after), 'source changed during preparation hash')
    return value.hexdigest(), before.st_size


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def write_json(path, value):
    """Publish only a fully written successful metadata record; retain old files."""
    path = Path(path)
    need(not path.is_symlink(), 'linked metadata publication target')
    fd, temporary = tempfile.mkstemp(prefix='.catalog-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(value, stream, sort_keys=True, separators=(',', ':'))
            stream.write('\n'); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def source_inventory(game_root, check=lambda: None):
    """Complete content identities; readonly prior byte proofs may be reused."""
    root = directory(game_root)
    # A fresh large CoW tree can temporarily lack continuous FSEvents history.
    # Retain its actual complete byte proof after CURRENT readonly membership
    # and mutation-sensitive stamps pass. Changed bytes still read/hash.
    if root.name=='view'and root.parent.parent.name=='source-views':
        hint=registered_snapshot_hashes(root,root.parent.parent.parent,check)
        if hint is not None:
            result=sorted((dict(path=str(Path(name).relative_to(root)),sha256=row['sha256'],bytes=row['bytes'])
                           for name,row in hint.seen.items()),key=lambda row:row['path'])
            hint.verify()
            return result
    sources = []
    for base, dirs, names in os.walk(root, followlinks=False):
        check()
        for name in dirs:
            directory(Path(base) / name)
        for name in sorted(names):
            path = Path(base) / name
            value, size = file_sha(path, check)
            sources.append(dict(path=str(path.relative_to(root)), sha256=value, bytes=size))
            need(len(sources) <= MAX_FILES, 'static input file-count budget')
    need(sources, 'empty game source inventory')
    return sorted(sources, key=lambda row: row['path'])


def scanner_identity(source_root,runtime_profile=None):
    """Bind scanner/parser code, original SELF loader and native stage enum."""
    def code_hash(path):
        from launcher_runtime_profile import code_bytes
        if runtime_profile is not None:runtime_profile.code(path)
        return code_bytes(path,limit=4*1024*1024,content=False)[1]['sha256']
    files = {name: code_hash(TOOLS / name) for name in DEPENDENCIES}
    controller=(TOOLS/'launcher_game_catalog.py').read_bytes()
    need(hashlib.sha256(controller).hexdigest()==files['launcher_game_catalog.py'],'scanner controller changed')
    files['launcher_game_catalog.py']=scanner_body_digest(controller.decode())
    original_loader = TOOLS.parent / 'vendor/blood_echoes/loader/prepare.py'
    files['original-self-loader'] = code_hash(original_loader)
    files['native-runtime-info'] = code_hash(Path(source_root) / 'shader_recompiler/runtime_info.h')
    return digest(files)


# The previous scheduler hashed this whole module into scanner identity. Its
# parsing/publication function bodies and bounds are unchanged: permit only that one
# known identity to reuse validated old indices. Other parsers/enum bytes must
# still match, and a later parsing change disables this migration automatically.
LEGACY_CONTROLLER_SHA='0299bbac7743ff75a5702a8e953ebc612ba55a6c3c90a92657a8d3a18ad69021'
LEGACY_SCANNER_BODY='a21fb83f31fd5d369b98fee99fa66d7736c164ce5377e213d0830bfb0f8795bc'
SCANNER_FUNCTIONS={'need','directory','file_sha','digest','write_json','source_inventory','output_receipt','read_ready','build_static','_build_static'}
ORIGINAL_SCANNER_FUNCTIONS=frozenset(SCANNER_FUNCTIONS)
SCANNER_FUNCTIONS|={'resource_parser_identity','replay_compatible_scanners'}

SCANNER_CONSTANTS={'SCHEMA','MAX_FILES','MAX_METADATA','MAX_LINE','CAPTURE_FILES','RESOURCE_FILES','CAPTURE_ONLY_RESOURCES'}
# The exact audited change removes independent resource reports from Play.
# Canonical catalogue/index generation and source validation stay equivalent.
# Keep the independent package declaration in prepare_local_aot_stage in sync.
PREVIOUS_CAPTURE_COMPILER='ea48f86bc1a65f739440a52eb5322055778e9afb490d9d4b1295e64e3c3f7d7f'
CAPTURE_ONLY_COMPILER='e09c8250c06ebd70c9afea583ee8701d8c74e248840f2c4125b3041c0be82c0d'

def scanner_body_digest(text,functions=None):
    # ast.dump's empty-field rendering differs between Python 3.11 and 3.14.
    # Ignore only the added *empty* type_params field, never actual syntax.
    def canonical(value):
        if isinstance(value,ast.AST):
            return [type(value).__name__,[(k,canonical(v))for k,v in ast.iter_fields(value)if not(k=='type_params'and not v)]]
        if isinstance(value,list):return [canonical(v)for v in value]
        if isinstance(value,bytes):return dict(bytes_hex=value.hex())
        return value
    tree=ast.parse(text);current=functions is None
    functions=SCANNER_FUNCTIONS if current else functions
    def selected(n):
        return (isinstance(n,ast.FunctionDef)and n.name in functions)or(isinstance(n,ast.Assign)and any(isinstance(t,ast.Name)and t.id in SCANNER_CONSTANTS for t in n.targets))
    value=digest([canonical(n)for n in tree.body if selected(n)])
    return PREVIOUS_CAPTURE_COMPILER if current and value==CAPTURE_ONLY_COMPILER else value

def replay_compatible_scanners(source_root,runtime_profile=None):
    """Only the audited bounded JSON replay change shares previous metadata.

    Restore those exact output-only edits and require the entire old reader
    hash plus its original controller bodies. Any other reader/constant change
    disables compatibility. The actual current scanner still binds new code.
    """
    def code_hash(path):
        from launcher_runtime_profile import code_bytes
        if runtime_profile is not None:runtime_profile.code(path)
        return code_bytes(path,limit=4*1024*1024,content=False)[1]['sha256']
    files={name:code_hash(TOOLS/name)for name in DEPENDENCIES}
    raw=(TOOLS/'full_game_catalog.py').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=files['full_game_catalog.py']:return []
    edits=[(b' def emit(self,kind,row,*,cached=False):',b' def emit(self,kind,row):'),
        (b'  # A verified Products row is bounded by MAX_ROW, including all nested rows.\n  # Use the C encoder for that bounded replay; fresh model records stay streamed.',b'  # Iterencode avoids constructing an extra expanded model-sized JSON string.'),
        (b'encoder.iterencode(row,_one_shot=cached)',b'encoder.iterencode(row)'),
        (b'self.emit(kind,row,cached=True)',b'self.emit(kind,row)')]
    for current,previous in edits:
        if raw.count(current)!=1:return []
        raw=raw.replace(current,previous,1)
    previous_reader=hashlib.sha256(raw).hexdigest()
    if previous_reader!='5f0afdc894453a92e2fee630201aea0b5a7f3ad55ea5c0ad8f09119ee9cdd831':return []
    controller=(TOOLS/'launcher_game_catalog.py').read_bytes()
    if hashlib.sha256(controller).hexdigest()!=files['launcher_game_catalog.py']:return []
    current="Products(output.parent/'resource-products',"+"resource_parser_identity(source_root))"
    previous="Products(output.parent/'resource-products',scanner_identity(source_root))"
    text=controller.decode()
    previous_body='91de1249cde4c60e87097b657b4492e2b8005a4a8f40c4d5afcf46b864346375'
    if scanner_body_digest(text)!=PREVIOUS_CAPTURE_COMPILER:
        if text.count(current)!=1:return []
        if scanner_body_digest(text.replace(current,previous,1),ORIGINAL_SCANNER_FUNCTIONS)!=previous_body:return []
    files['full_game_catalog.py']=previous_reader;files['launcher_game_catalog.py']=previous_body
    try:
        files['original-self-loader']=code_hash(TOOLS.parent/'vendor/blood_echoes/loader/prepare.py')
        files['native-runtime-info']=code_hash(Path(source_root)/'shader_recompiler/runtime_info.h')
    except(OSError,ValueError):return []
    return [digest(files)]


def resource_parser_identity(source_root,runtime_profile=None):
    # Output encoding does not change decoded per-file values. No old row is
    # relabelled: Products still verifies its real parser, exact inputs and SHA.
    previous=replay_compatible_scanners(source_root,runtime_profile)
    return previous[0]if previous else scanner_identity(source_root,runtime_profile)


def legacy_scanners(source_root,runtime_profile=None):
    compatible=replay_compatible_scanners(source_root,runtime_profile)
    if compatible:return compatible
    if scanner_body_digest(Path(__file__).read_text())!=LEGACY_SCANNER_BODY:return []
    def code_hash(path):
        from launcher_runtime_profile import code_bytes
        if runtime_profile is not None:runtime_profile.code(path)
        return code_bytes(path,limit=4*1024*1024,content=False)[1]['sha256']
    files={name:LEGACY_CONTROLLER_SHA if name=='launcher_game_catalog.py'else code_hash(TOOLS/name)for name in DEPENDENCIES}
    files['original-self-loader']=code_hash(TOOLS.parent/'vendor/blood_echoes/loader/prepare.py')
    files['native-runtime-info']=code_hash(Path(source_root)/'shader_recompiler/runtime_info.h')
    return [digest(files)]


def plain_files(root,check=lambda:None):
    root=directory(root);files={}
    for base,dirs,names in os.walk(root,followlinks=False):
        check()
        for name in dirs:directory(Path(base)/name)
        for name in sorted(names):
            p=Path(base)/name
            need(p==p.resolve(strict=True),'linked static source refused')
            files[str(p.relative_to(root))]=p
            need(len(files)<=MAX_FILES,'static input file-count budget')
    need(files,'empty game source inventory')
    return files


def _receipt_bytes(path,limit,check):
    """One bounded held receipt read, including its full current inode pin.

    The caller decodes these exact bytes. There is no separate hash/read/hash
    sequence and no later reopen supplying different JSON to the validator.
    """
    path=Path(path).absolute();observed=path.lstat()
    need(path==path.resolve(strict=True),'linked receipt refused')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        before=os.fstat(fd)
        need(stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid()and 0<before.st_size<=limit,
             'owned bounded receipt required')
        need(stat_stamp(observed)==stat_stamp(before),'receipt changed before read')
        data=bytearray()
        while len(data)<before.st_size:
            check();part=os.read(fd,min(1024*1024,before.st_size-len(data)))
            need(bool(part),'short receipt read');data.extend(part)
        need(stat_stamp(before)==stat_stamp(os.fstat(fd))==stat_stamp(path.lstat()),'receipt changed during read')
        return bytes(data)
    finally:os.close(fd)


def registered_snapshot_hashes(game,cache,check):
    """Reuse the original snapshot's complete byte proof across catalogues.

    Without continuous history, revalidate the complete readonly membership
    and current mutation-sensitive file stamps. Only changed files reread
    bytes. A receipt/content mismatch still returns to original inventory.
    This never grants compiler/product admission.
    """
    try:
        if game.name!='view' or game.parent.parent!=cache/'source-views':return None
        raw=_receipt_bytes(game.parent/'READY.json',32*1024*1024,check);saved=json.loads(raw)
        identity=saved['identity'];proof=saved['proof']
        need(type(saved['schema'])is int and saved['schema']==1 and identity==digest(proof),'snapshot proof identity')
        need(game.parent.name==identity or game.parent.name.startswith(identity+'-retry-'),'snapshot generation identity')
        rows=proof['files'];need(isinstance(rows,list)and 0<len(rows)<=MAX_FILES,'snapshot member count')
        names=set()
        for row in rows:
            p=Path(row['path']);need(not p.is_absolute()and '..'not in p.parts and str(p)==row['path'] and str(p)not in names,'snapshot member path')
            names.add(str(p))
        hint=Hashes(cache/'source-views'/('snapshot-metadata-'+game.parent.name+'.json'),
            digest(dict(schema=1,role='readonly-mod-view',identity=identity,view=str(game))),
            hasher=file_sha,check=check,watch_roots=[game])
        from launcher_source_view import verify_snapshot
        verify_snapshot(game,rows,check,hint)
        check();hint.verify()
        hint._snapshot_receipt=dict(sha256=hashlib.sha256(raw).hexdigest(),identity=identity,records=rows)
        return hint
    except(OSError,ValueError,KeyError,TypeError):return None


def output_receipt(root):
    files = []
    total = 0
    for path in sorted(Path(root).rglob('*')):
        if path.is_dir():
            directory(path); continue
        if path.name == 'READY.json':
            continue
        value, size = file_sha(path)
        total += size
        need(total <= MAX_METADATA, 'static metadata disk budget')
        files.append(dict(path=str(path.relative_to(root)), sha256=value, bytes=size))
    return files


def read_ready(root, identity):
    path = Path(root) / 'READY.json'
    if not path.exists():
        return None
    file_sha(path)
    need(path.stat().st_size <= 8 * 1024 * 1024, 'catalogue receipt bound')
    row = json.loads(path.read_text())
    need(type(row['schema']) is int and row['schema'] == SCHEMA
         and row['identity'] == identity and row.get('status') == 'indexed', 'catalogue identity or state mismatch')
    need(row['files'] == output_receipt(root), 'static metadata changed after publication')
    names = {item['path'] for item in row['files']}
    need({'catalog.json', 'static-program-index.jsonl'} <= names, 'incomplete capture metadata')
    if 'resource_audit' in row:
        need(row['resource_audit']=='explicit-only' and row['resources']==CAPTURE_ONLY_RESOURCES
             and names==set(CAPTURE_FILES), 'incomplete capture-only generation')
    else:
        need(set(CAPTURE_FILES)|{'resources/'+name for name in RESOURCE_FILES} <= names,
             'incomplete audited generation')
    return row


def build_static(*, game_root, source_root, output, identity, source_files, source_journal=None, resource_audit=True):
    """Verify the actual read set once, then reuse exact per-resource parsing."""
    from startup_change_journal import query,unchanged
    from resource_parse_products import Products
    import sqlite3
    need(type(resource_audit)is bool, 'explicit static resource audit mode')
    root=directory(game_root);output=directory(output)
    continuous=(not(root.stat().st_mode&0o222)and unchanged(source_journal,[root]))
    if not continuous:
        source_journal=query([root])
        need(source_inventory(root)==source_files,'game inputs changed before static preparation')
    products=None
    try:
        try:products=Products(output.parent/'resource-products',resource_parser_identity(source_root))
        except(OSError,ValueError,sqlite3.DatabaseError):pass # Preserve bad DB; original readers remain available.
        return _build_static(game_root=root,source_root=source_root,output=output,identity=identity,
            source_files=source_files,source_journal=source_journal,products=products,resource_audit=resource_audit)
    finally:
        if products is not None:products.close()


def _build_static(*, game_root, source_root, output, identity, source_files,source_journal,products,resource_audit):
    """One worker, existing decoders. Unknown fields remain explicit gaps."""
    import game_shader_catalog as catalog_reader
    import gnm_shader_metadata as gnm
    import static_program_links as links
    root = directory(game_root); output = directory(output)
    need(not any(output.iterdir()), 'fresh catalogue generation required')
    catalog = catalog_reader.inventory(root,products=products,source_files=source_files)
    # The original inventory's SELF offsets and reconstructed ELF offsets are
    # different domains. Reuse the original bounded loader for embedded code.
    for package in catalog['packages']:
        if package['kind'] != 'embedded':
            continue
        proof=dict(kind='embedded-reconstruction-v1',package_sha256=digest(package))
        cached=products.get(proof)if products is not None else None
        if cached is not None:
            package.update(cached);continue
        path = root / package['path']; raw = path.read_bytes()
        need(hashlib.sha256(raw).hexdigest() == package['sha256'], 'embedded source changed')
        elf, _header, _ph, _segments, missing = gnm.checked_elf(raw, package['path'])
        scanned = catalog_reader.orb_metadata(elf)
        decoded=dict(binary_info=scanned['records'], rejected_signature_candidates=scanned['rejected'],
                       elf_sha256=hashlib.sha256(elf).hexdigest(), offset_domain='reconstructed-elf-bytes',
                       compressed_segments_not_decoded=False, missing_optional_program_headers=missing)
        package.update(decoded)
        if products is not None:products.put(proof,decoded)
        del raw, elf
    catalog['programs'] = [dict(package=p['path'], entry=e.get('name'), debug=p['debug'], **r)
                          for p in catalog['packages'] for e in
                          (p.get('entries', []) if p['kind'] == 'shader' else [p] if p['kind'] == 'embedded' else [])
                          for r in e.get('binary_info', [])]
    catalog['summary'] = dict(packages=len(catalog['packages']), program_records=len(catalog['programs']),
                            embedded_offset_domain='reconstructed-elf-bytes', complete_psos=0)
    catalog_path = output / 'catalog.json'; write_json(catalog_path, catalog)
    gnm.census(root, catalog_path, output / 'gnm',products=products,source_files=source_files)
    gap_path = output / 'gaps.jsonl'
    accepted = output / 'accepted-headers.jsonl'
    with accepted.open('x') as good, gap_path.open('x') as gaps:
        for row in links.rows(output / 'gnm/headers.jsonl'):
            if row.get('rejected') or row.get('unassociated_programs'):
                gnm.write_row(gaps, dict(kind='unresolved-static-header', source=row))
            else:
                gnm.write_row(good, row)
        good.flush(); os.fsync(good.fileno())
        records, _entries, summary = links.collect(accepted, catalog, Path(source_root) / 'shader_recompiler/runtime_info.h')
        with (output / 'static-program-index.jsonl').open('x') as stream:
            for row in records:
                gnm.write_row(stream, row)
                gnm.write_row(gaps, links.compile_dependencies(row))
        summary['compile_dependency_stage_counts'] = dict(collections.Counter(
            row['identity']['hardware_stage'] for row in records))
        summary['dynamic_requirement_proven'] = False
    if resource_audit:
        from full_game_catalog import Scanner
        full = output / 'resources'; full.mkdir(mode=0o700)
        scanner = Scanner(root, catalog_path, full, TOOLS.parent,products=products,source_files=source_files)
        try:
            resource_summary = scanner.run()
        finally:
            for stream in scanner.streams.values():
                if not stream.closed:
                    stream.close()
    else:
        resource_summary = CAPTURE_ONLY_RESOURCES.copy()
    # Do not commit a generation if any input was changed while decoding.
    from startup_change_journal import unchanged
    if not unchanged(source_journal,[root]):
        need(source_inventory(root) == source_files, 'game inputs changed during static preparation')
    receipt = dict(schema=SCHEMA, identity=identity, status='indexed',
                   static=summary, resources=resource_summary, files=output_receipt(output),
                   resource_products=products.report()if products is not None else dict(status='unavailable',artifact_authority=False),
                   complete_pso_claim=False, game_started=False, formal_data_modified=False)
    if not resource_audit:receipt['resource_audit']='explicit-only'
    write_json(output / 'READY.json', receipt)
    return receipt


_RETAINED_SOURCE_AUTHORITY=object()


class _RetainedSource:
    """Same-call complete catalogue equality proof; never loaded from JSON.

    The source owner can transfer its current selection certificate to this
    unchanged physical compiler input. Catalogue/producer provenance stays put.
    """
    def __init__(self,authority,selected,retained,hashes,journal):
        need(authority is _RETAINED_SOURCE_AUTHORITY,'same-call catalogue equality authority required')
        self.selected=selected;self.retained=retained;self.hashes=hashes
        self.receipt=hashes._snapshot_receipt;self.journal=journal

    def verify(self,check):
        from startup_change_journal import unchanged
        need(unchanged(self.journal,[self.retained]),'retained catalogue source history unavailable')
        self.hashes.verify();check()
        need(file_sha(self.retained.parent/'READY.json',check)[0]==self.receipt['sha256'],
             'retained catalogue source receipt changed')
        need(unchanged(self.journal,[self.retained]),'retained catalogue source history changed')


_CATALOGUE_CONTEXT_AUTHORITY=object()


class _CatalogueContextProof:
    """Same-call complete generation/source admission; never serialized."""
    __slots__=('gpu','context','histories')
    def __init__(self,authority,gpu,context,histories):
        need(authority is _CATALOGUE_CONTEXT_AUTHORITY,'private catalogue context authority')
        self.gpu=str(gpu);self.context=dict(context)
        self.histories=json.loads(json.dumps(histories))

    def verify(self,check):
        from startup_change_journal import unchanged
        for interval in self.histories:
            check();need(unchanged(interval['journal'],interval['roots']),
                         'complete catalogue/source history changed')


def _catalogue_context_proof(gpu,generation,identity,game,generation_history,source_history,check,source_fields=None):
    """Issue only after prepare's ORIGINAL complete read-set validation."""
    try:
        if generation_history is None or source_history is None:return None
        if source_fields is None:
            need(game.name=='view'and game.parent.parent==gpu/'automatic-game-inputs/source-views',
                 'full catalogue snapshot proof')
        else:
            from launcher_source_view import catalogue_projection_path
            catalogue_projection_path(gpu,game,expected_identity=source_fields['source_identity'])
        need(stat.S_IMODE(game.stat().st_mode)==0o500,'readonly catalogue snapshot proof')
        context=dict(generation=str(generation),identity=identity,game_root=str(game),
            ready_sha256=file_sha(generation/'READY.json',check)[0],
            snapshot_ready_sha256=file_sha(game.parent/'READY.json',check)[0])
        if source_fields is not None:context.update(source_fields)
        proof=_CatalogueContextProof(_CATALOGUE_CONTEXT_AUTHORITY,gpu,context,
            [dict(roots=[str(generation)],journal=generation_history),
             dict(roots=[str(game.parent)],journal=source_history)])
        proof.verify(check);return proof
    except(OSError,ValueError,KeyError,TypeError):return None


def _admitted_projection(gpu,game,selection,check):
    from launcher_source_view import (CATALOGUE_SOURCE_KIND,CatalogueProjectionProof,
                                      catalogue_projection_path,load_catalogue_projection)
    need(selection.get('source_kind')==CATALOGUE_SOURCE_KIND,'catalogue source kind')
    identity=selection['source_identity'];ready_sha=selection['ready_sha256']
    catalogue_projection_path(gpu,game,expected_identity=identity)
    proof=selection.get('_projection_proof')
    reused=type(proof)is CatalogueProjectionProof
    if not reused:
        proof=load_catalogue_projection(gpu_root=gpu,game_root=game,expected_identity=identity,
                                        expected_ready_sha256=ready_sha,check=check)['_projection_proof']
    need(proof.game_root==game and proof.source_identity==identity and proof.ready_sha256==ready_sha,
         'catalogue projection handoff differs')
    proof.verify(check=check)
    return proof,dict(source_kind=CATALOGUE_SOURCE_KIND,source_identity=identity),reused


def prepare(*, project, gpu_root, game_root, source_root, cohort, check=lambda: None, runner=None,runtime_profile=None,source_projection=None):
    """Default startup entry. Run expensive decoding in one reclaimable child."""
    started = time.monotonic(); project = directory(project); gpu = directory(gpu_root)
    from launcher_runtime_profile import work
    state=work(project,runtime_profile)
    if runtime_profile is not None:runtime_profile.gpu(gpu)
    else:need(gpu.is_relative_to(project / 'state') and gpu != project / 'state', 'isolated selected GPU root required')
    game = directory(game_root)
    if runtime_profile is not None:runtime_profile.source(game)
    else:need(game.is_relative_to(project.parent) and not gpu.is_relative_to(game), 'isolated actual app0 required')
    cache = gpu / 'automatic-game-inputs'; cache.mkdir(mode=0o700, exist_ok=True); directory(cache)
    from startup_change_journal import query
    source_history=query([game.parent])if game.name=='view'else None
    projection=None;source_fields=None
    if source_projection is not None:
        # This interval covers the complete admitted, scoped view, not just
        # its logical rows. The worker keeps its original before/after fence.
        worker_history=query([game])
        projection,source_fields,projection_reused=_admitted_projection(gpu,game,source_projection,check)
    generation_history=None
    def admitted_ready(path,expected):
        nonlocal generation_history
        before=query([path])
        result=read_ready(path,expected)
        if result is not None:generation_history=before
        return result
    if projection is None:
        hashes=Hashes(cache/('catalogue-source-metadata-'+digest(str(game))+'.json'),
            digest(dict(schema=1,role='static-source-inventory',root=str(game))),hasher=file_sha,check=check,watch_roots=[game])
        if not hashes.journal_valid:
            registered=registered_snapshot_hashes(game,cache,check)
            if registered is not None:hashes=registered
        if hashes.journal_valid:
            selected_files={str(Path(name).relative_to(game)):Path(name)for name in hashes.previous}
            need(selected_files,'empty game source inventory')
        else:selected_files=plain_files(game,check)
        sources=[]
        for name,path in sorted(selected_files.items()):
            value,size=hashes.get(path,check);sources.append(dict(path=name,sha256=value,bytes=size))
        worker_history=hashes.journal_token
    else:sources=projection.inputs
    scan_identity = scanner_identity(source_root,runtime_profile)
    scheduler_identity=scan_identity
    def catalogue_identity(scanner):
        value=dict(schema=SCHEMA,source_files=sources,scanner=scanner)
        if source_fields is not None:value.update(source_fields)
        return digest(value)
    identity=catalogue_identity(scan_identity)
    generation = cache / identity
    current=cache/('current.json' if projection is None else 'current-catalogue-scoped-v1.json')
    cache_problem=None;compiler_game=game;compatible_scanners=None;retained=None;retained_history=None
    try:
        if current.exists()or current.is_symlink():
            file_sha(current)
            need(current.stat().st_size <= 4096, 'static generation pointer budget')
            selected = json.loads(current.read_text())
            name = selected.get('generation')
            need(isinstance(name, str) and Path(name).name == name, 'static generation pointer path')
            selected_identity=selected.get('identity')
            if selected_identity!=identity:
                compatible_scanners=legacy_scanners(source_root,runtime_profile)
                for legacy in compatible_scanners:
                    legacy_identity=catalogue_identity(legacy)
                    if legacy_identity==selected_identity:
                        identity=legacy_identity;scan_identity=legacy;generation=cache/identity;break
            if selected_identity == identity:
                need(name == identity or name.startswith(identity + '-retry-'), 'static generation pointer identity')
                generation = cache / name
        ready = admitted_ready(generation, identity) if generation.exists() else None
        if ready is None:
            # The current pointer can describe another Mod selection. Admit
            # only the exact compatible identity, never scan arbitrary stores.
            if compatible_scanners is None:compatible_scanners=legacy_scanners(source_root,runtime_profile)
            for legacy in compatible_scanners:
                previous_identity=catalogue_identity(legacy)
                previous_generation=cache/previous_identity
                if not previous_generation.exists():continue
                try:previous_ready=admitted_ready(previous_generation,previous_identity)
                except(OSError,ValueError,KeyError,TypeError):
                    cache_problem='legacy-static-metadata-invalid';continue
                if previous_ready is not None:
                    identity=previous_identity;scan_identity=legacy;generation=previous_generation;ready=previous_ready;break
        if ready is not None:
            # Catalogue products deliberately exclude the source-view location.
            # Preserve their original physical provenance, but only reuse that
            # view if its COMPLETE readonly byte set equals today's selection.
            # Never relabel a catalog's game_root or fabricate a source alias.
            catalog_root=directory(json.loads((generation/'catalog.json').read_text())['game_root'])
            if catalog_root!=game:
                need(projection is None,'catalogue projection location changed; retain original generation')
                from startup_change_journal import query
                retained_history=query([catalog_root])
                source_history=query([catalog_root.parent])
                retained=registered_snapshot_hashes(catalog_root,cache,check)
                need(retained is not None,'retained catalogue source proof unavailable')
                previous=[dict(path=str(Path(name).relative_to(catalog_root)),sha256=row['sha256'],bytes=row['bytes'])for name,row in sorted(retained.seen.items())]
                need(previous==sources,'retained catalogue source bytes differ from selected input')
                retained.verify();compiler_game=catalog_root
    except(OSError,ValueError,KeyError,TypeError):
        ready=None;cache_problem='static-metadata-invalid'
    reused = ready is not None
    if ready is None:
        # An interrupted generation is retained for inspection, never trusted or
        # overwritten as a completed generation. No previous cache is deleted.
        if generation.exists():
            generation = cache / (identity + '-retry-' + str(time.time_ns()))
        generation.mkdir(mode=0o700)
        request = state / ('catalogue-request-' + str(time.time_ns()) + '.json')
        write_json(request, dict(game_root=str(game), source_root=str(source_root), output=str(generation),
                                 identity=identity, source_files=sources,source_journal=worker_history,
                                 resource_audit=False))
        if runner is not None:
            runner(request, check)
        else:
            log_path = state / ('catalogue-worker-' + str(time.time_ns()) + '.log')
            with log_path.open('x') as log:
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--request', str(request)],
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                    env={k: v for k, v in os.environ.items() if not k.startswith(('DYLD_', 'BB_'))})
                try:
                    while proc.poll() is None:
                        check()
                        need(time.monotonic() - started <= 1800, 'static preparation time budget')
                        need(log_path.stat().st_size <= 8 * 1024 * 1024, 'static preparation log budget')
                        try: proc.wait(timeout=.1)
                        except subprocess.TimeoutExpired: pass
                    need(proc.returncode == 0, 'static preparation worker failed; private log: ' + str(log_path))
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid, signal.SIGTERM)
                        try: proc.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL); proc.wait()
        ready = admitted_ready(generation, identity)
        need(ready is not None, 'worker did not publish complete static metadata')
        if projection is None and replaceable(current):write_json(current,dict(identity=identity,generation=generation.name))
    check()
    if projection is None:
        hashes.verify()
        if not hashes.journal_valid:need(plain_files(game,check)==selected_files,'static source file set changed during preparation')
        hashes.publish();source_hashes=hashes.report()
    else:
        projection.verify(check=check)
        if not reused and replaceable(current):write_json(current,dict(identity=identity,generation=generation.name))
        source_hashes=dict(scope=source_fields['source_kind'],verified_files=len(sources),
                           same_call_projection_reused=projection_reused)
    return dict(_catalogue_context_proof=_catalogue_context_proof(gpu,generation,identity,compiler_game,generation_history,source_history,check,source_fields),
                _retained_source=(_RetainedSource(_RETAINED_SOURCE_AUTHORITY,game,compiler_game,retained,retained_history)if compiler_game!=game and retained_history is not None else None),
                catalog=generation / 'catalog.json', index=generation / 'static-program-index.jsonl',
                game_root=compiler_game, gpu_root=gpu, source_root=Path(source_root), cache_root=cache,
                identity=identity, cohort=cohort, generation=generation,
                report=dict(status='reused' if reused else 'indexed', identity=identity,
                            source_files=len(sources), scanner_identity=scan_identity,scheduler_identity=scheduler_identity,
                            source_hashes=source_hashes,cache_recovery=cache_problem,
                            selected_game_root=str(game),compiler_game_root=str(compiler_game),
                            source_view_reused_by_complete_byte_identity=compiler_game!=game,
                            seconds=time.monotonic() - started, ready=ready,
                            full_pso_claim=False, default_enabled=True, formal_data_modified=False),**(source_fields or {}))


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--request', required=True, type=Path)
    args = parser.parse_args(); file_sha(args.request)
    need(args.request.stat().st_size <= 32 * 1024 * 1024, 'static worker request budget')
    request = json.loads(args.request.read_text())
    build_static(**request)


if __name__ == '__main__':
    main()
