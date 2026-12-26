"""Original-launcher FEX preparation: actual installed image -> existing scanner
-> original FEX compiler -> bounded disk shards -> normal FEX JIT buffer.

This admitted component never selects saves, changes restart semantics,
loads bbcpu, invokes Clang, or installs a second execution engine.
"""
from pathlib import Path
import hashlib,json,os,plistlib,re,struct,subprocess,tempfile,time,uuid
import array,bisect,itertools,sys
import startup_change_journal as capture_journal
from bbcpu_launch import need,owned,private,role,read,sha,state,publish,registered_inputs,option,export_context,stream_cpu_command,cpu_preparation_environment
from bbcpu_resume_catalog import compilation_catalog
from cpu_code_map import parse as parse_code_map
from fex_container import MAX_SHARDS, opened as open_index, prepare as prepare_container

EXTEND_PROOF_ENV=('BB_FEX_EXTEND_BASE_PLAN','BB_FEX_EXTEND_BASE_INDEX')
REPAIR_PROOF_ENV=('BB_FEX_REPAIR_PLAN_SHA256','BB_FEX_REPAIR_DIRECTORY_SHA256','BB_FEX_REPAIR_REQUEST_SHA256')

def component(stage,runtime_profile=None):
    if runtime_profile is None:
        stage=private(stage);info=stage.parents[2]/'Contents/Info.plist'
        if info.exists():need(plistlib.loads(info.read_bytes()).get('CFBundleIdentifier')!='io.github.bbport.optimized','formal FEX component requires actual runtime profile')
        doc=read(stage/'FEX-COMPONENT.json');native=read(stage/'NATIVE-METAL.json')
        need(doc.get('schema')==1 and doc.get('development_only')is True and doc.get('backend')=='fex','unsupported FEX component')
        need(native.get('game_runtime')=='arm64'and native.get('production')is False,'FEX disk preparation requires admitted private original launcher')
        verify=lambda row:role(stage,row)
    else:
        from launcher_runtime_profile import code_bytes
        from fex_component import formal_roles
        stage=Path(stage);need(stage==runtime_profile.bundle.stage,'formal FEX component stage mismatch')
        native=runtime_profile.bundle.native
        doc,_=formal_roles(stage,native,lambda name,want,limit:code_bytes(runtime_profile.code(stage/name),limit=limit,expected=want)[0])
        need(doc is not None,'formal automatic FEX declaration missing')
        def verify(row):
            p=runtime_profile.code(stage/row['path']);code_bytes(p,limit=512*1024*1024,expected=row['sha256'],content=False);return p
    paths={name:verify(doc[name])for name in('cpu','scanner')}
    dependencies=doc.get('runtime_dependencies',{})
    need(isinstance(dependencies,dict)and len(dependencies)<=64,'FEX dependency closure budget')
    verified_dependencies={name:verify(dict(path=name,sha256=digest))for name,digest in dependencies.items()}
    frozen=native.get('frozen_runtime',{})
    need(all(frozen.get(doc[name]['path'])==doc[name]['sha256']for name in paths)and all(frozen.get(name)==digest for name,digest in dependencies.items()),'FEX component differs from original selected package roles')
    # Older isolated kits put the host under fex-disk-deps. Complete current
    # packages freeze it as the original separate bin/gpu-metal role instead.
    # Retain that actual code input in QA as well as the formal runtime path.
    hosts=[name for name in dependencies if Path(name).name=='libbbgpu.dylib']
    need(len(hosts)<=1,'ambiguous FEX host library roles')
    if not hosts and 'bin/gpu-metal/libbbgpu.dylib'in frozen:hosts=['bin/gpu-metal/libbbgpu.dylib']
    if hosts:
        name=hosts[0];paths['host']=verified_dependencies[name]if name in verified_dependencies else verify(dict(path=name,sha256=frozen[name]))
    need(paths['scanner'].name=='bbcpu-scan','use the existing standalone x86 scanner, never a second CPU runtime')
    aliases=doc.get('cpu_aliases',[]);need(isinstance(aliases,list)and len(aliases)<=4,'FEX executable alias budget')
    paths['aliases']=[paths['cpu']]
    for row in aliases:
        alias=verify(row);need(frozen.get(row['path'])==row['sha256'],'FEX alias differs from actual package role');paths['aliases'].append(alias)
    return doc,paths

def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def config_inputs(environment):
    # Match this embedded FEX's nonportable configuration locations. Checking
    # these few selected files does not enumerate home/config/resource trees.
    home=Path(environment.get('HOME',str(Path.home())));legacy=home/'.fex-emu'
    override=environment.get('FEX_APP_CONFIG_LOCATION')
    local=Path(override).absolute()if override else legacy if legacy.exists()else Path(environment.get('XDG_CONFIG_HOME',str(home/'.config')))/'fex-emu'
    paths=[Path('/usr/local/share/fex-emu/Config.json'),local/'Config.json']
    return [owned(path)for path in paths if path.exists()],[[str(path),path.exists()]for path in paths]

def catalog(scan,descriptor,manifest,captures):
    """Reuse the authored static/resume catalogue and strict real code-map reader.

    FEX still admits each requested entry against actual registered source code.
    Static analysis never supplies invented instruction bytes or descriptors.
    """
    _,offsets,_=compilation_catalog(scan,descriptor.get('resume_entries',[]),descriptor.get('excluded_code_slots',[]))
    spans=manifest['sections'];entries={int(value,16)for value in offsets}
    functions={int(line.split('\t')[0],16)for line in(scan/'compilation-functions.tsv').read_text().splitlines()[1:]if line}
    blocks=owned(scan/'entries.tsv');need(blocks.stat().st_size<=256*1024*1024,'FEX static control-flow inventory budget')
    with blocks.open()as rows:
        need(next(rows)=='address\tfunction\tkind\n','FEX scanner block inventory format')
        for line in rows:
            address,source,kind=line.rstrip('\n').split('\t');need(kind in('continuation','direct-target'),'unknown scanner entry kind')
            if int(source,16)in functions:entries.add(int(address,16))
    entries.update(capture_entries(manifest,captures))
    return sorted(value for value in entries if any(lo<=value<hi for lo,hi in spans))

GUEST_CAPTURE_IDENTITY=('identity_sha256','file_id','image_bytes','sections','eligible_bytes')

def capture_entries(manifest,captures):
    entries=set()
    for path in captures:
        try:
            captured=read(path.with_suffix('.json'))if path.with_suffix('.json').exists()else manifest
            need(isinstance(captured,dict)and all(captured.get(key)==manifest.get(key)for key in GUEST_CAPTURE_IDENTITY),'capture compiler input identity differs')
            entries.update(parse_code_map(owned(path).read_bytes(),captured)['blocks'])
        except(ValueError,OSError)as error:print('FEX capture not admitted: '+json.dumps(dict(file=str(path),reason=str(error))),flush=True)
    return entries

def _capture_name(name):
    # Native directories also hold hundreds of thousands of unrelated shards.
    # Reject those strings before constructing a Path, even on a full fallback.
    return isinstance(name,str)and name.startswith('cpu-code-')and name.endswith('.map')and Path(name).name==name

def _capture_query(generation,work,previous=None):
    started=time.monotonic();work['journal_queries']+=1
    try:return capture_journal.query([generation],previous)
    finally:work['journal_seconds']+=time.monotonic()-started

def _capture_exists(path):
    # An unreadable name is uncertainty, not a proved deletion. Keep the same
    # one metadata lookup while allowing the caller's original scan fallback.
    try:os.lstat(path);return True
    except FileNotFoundError:return False

def _capture_delta(generation,saved,before,stamp,work):
    """Update direct-child names from complete history, not shard enumeration."""
    try:
        old=saved['journal']
        if not isinstance(old,dict)or old.get('complete')is not True or saved['directory'][:5]!=before[:5]:return None
        current=_capture_query(generation,work,old)
        if current is None or current.get('complete')is not True or current.get('pins')!=old.get('pins'):return None
        known={json.dumps(e,separators=(',',':'))for e in capture_journal.event_rows(old)}
        mounts={pin[0]:Path(pin[-1])for pin in old['pins'].values()};names=set();changed=set();new_events=0
        for name in saved['names']:
            work['registered_name_checks']+=1
            if _capture_exists(generation/name):names.add(name)
        for event in capture_journal.event_rows(current):
            if json.dumps(event,separators=(',',':'))in known:continue
            new_events+=1;relative=Path(event[3].lstrip('/'))
            if '..'in relative.parts or event[0]not in mounts:return None
            path=mounts[event[0]]/relative
            if path==generation:
                # A completed history with the SAME root inode/owner/mode can
                # include the root's own inode-metadata notification (e.g. a
                # producer restoring its unchanged directory mode). It conveys
                # no child-name operation. All direct capture events below and
                # the final history/directory fence still have to be checked.
                # Rename, dropped-history and every other root event fall back.
                if event[2]==0x20400: # ItemIsDir | ItemInodeMetaMod
                    work['root_metadata_events']=work.get('root_metadata_events',0)+1
                    continue
                return None
            if not path.is_relative_to(generation):return None
            # Only direct capture filenames affect this inventory. Native
            # payloads/receipts and nested files are not capture-name inputs.
            if path.parent!=generation or not _capture_name(path.name):continue
            # A rename delivered only at its missing old name cannot identify
            # the destination. Retain complete discovery in that case.
            if event[2]&0x800 and not _capture_exists(path):return None
            changed.add(path)
        if not new_events and current.get('unchanged')is not True:return None
        for path in changed:
            if _capture_exists(path):names.add(path.name)
            else:names.discard(path.name)
        if len(names)>4096:return None
        # Advance only the watermark of the replay whose changes we checked.
        # Its exact overlap is retained. A second replay closes the name reads
        # and directory interval without a separate fresh journal process.
        anchor=capture_journal.checkpoint(current)
        if anchor is None:return None
        closed=_capture_query(generation,work,anchor)
        if closed is None or closed.get('unchanged')is not True or closed.get('pins')!=anchor['pins'] or stamp()!=before:return None
        work['event_reuses']+=1;work['changed_capture_names']+=len(changed)
        return sorted(names),anchor
    except(OSError,ValueError,KeyError,TypeError,IndexError):return None

def capture_inventory(generation,memos,work=None,*,dedicated=False):
    """Remember names, not file contents, outside the large native directory.

    Directory changes use complete native history to refresh only the capture
    names. Unknown history/root events retain the original full scan. Every
    returned map and sidecar still gets its own current stamp in prepare().
    Dedicated roots contain only captures and their proofs. Read their small
    inventory directly on change, without replaying the volume journal.
    """
    def stamp():
        p=owned(generation,directory=True);s=p.stat()
        return [str(p),s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_mtime_ns,s.st_ctime_ns]
    if work is None:work=dict(metadata_reuses=0,event_reuses=0,full_scans=0,entries_scanned=0,changed_capture_names=0,registered_name_checks=0,root_metadata_events=0,journal_queries=0,journal_seconds=0.0)
    before=stamp();memo=memos/(generation.name+('-dedicated'if dedicated else'')+'.json')
    saved=None;names=None;token=None;history_closed=False
    try:
        saved=read(memo);names=saved['names']
        need(saved.get('schema')in(1,2)and isinstance(names,list)and len(names)<=4096 and len(set(names))==len(names)and all(_capture_name(n)for n in names),'capture inventory shape')
        if saved['schema']==2:need(set(saved)=={'schema','directory','names','journal','sha256'}and saved['sha256']==fingerprint({k:v for k,v in saved.items()if k!='sha256'}),'capture inventory checksum')
        if saved.get('directory')==before:
            work['metadata_reuses']+=1
            if saved['schema']==2:return [generation/n for n in names]
            # Promote an unchanged legacy inventory without rereading shards.
            if not dedicated:token=_capture_query(generation,work)
        else:
            delta=_capture_delta(generation,saved,before,stamp,work)if saved['schema']==2 and not dedicated else None
            if delta is not None:names,token=delta;history_closed=True
            else:names=None
    except(OSError,ValueError,KeyError,TypeError):saved=None;names=None
    if names is None:
        if not dedicated:
            # A closed per-directory memo is the resume point. Do not promote
            # an empty inventory for directories that have not been scanned.
            if work.get('legacy_scans_remaining')==0:
                work.setdefault('pending_legacy',[]).append(generation.name)
                return []
            if 'legacy_scans_remaining' in work:work['legacy_scans_remaining']-=1
            token=_capture_query(generation,work)
        work['full_scans']+=1;names=[]
        with os.scandir(generation)as entries:
            for row in entries:
                work['entries_scanned']+=1
                if _capture_name(row.name):names.append(row.name)
        names.sort()
    need(len(names)<=4096,'FEX capture inventory bound')
    if stamp()==before:
        if token is not None and not history_closed:
            closed=_capture_query(generation,work,token)
            if closed is None or closed.get('unchanged')is not True or stamp()!=before:token=None
        if stamp()!=before:return [generation/n for n in names]
        body=dict(schema=2,directory=before,names=names,journal=token);body['sha256']=fingerprint(body)
        fd,temporary=tempfile.mkstemp(prefix=memo.name+'-',dir=memos)
        try:
            with os.fdopen(fd,'w')as stream:json.dump(body,stream)
            os.replace(temporary,memo)
        finally:
            if os.path.exists(temporary):os.unlink(temporary)
    return [generation/n for n in names]

def observed_captures(generations,generation,manifest,memos,work=None,*,dedicated_root=None):
    """Observations follow guest bytes across producer versions and code paths.

    Older generations require their own matching guest manifest. Only offsets
    are reused; old machine code never crosses the native compatibility key.
    Product directories created in products-v2 never contain native captures.
    """
    captures=[]
    for parent,dedicated in ((generations,False),(dedicated_root,True)):
        if parent is None:continue
        for other in sorted(parent.iterdir()):
            if not re.fullmatch('[0-9a-f]{64}',other.name)or other.is_symlink()or not other.is_dir():continue
            current_legacy=not dedicated and other.name==generation.name
            try:names=capture_inventory(other,memos,work,dedicated=dedicated)
            except(OSError,ValueError)as error:
                if current_legacy:raise
                print('FEX historical capture inventory not admitted: '+json.dumps(dict(directory=str(other),reason=str(error))),flush=True);continue
            if current_legacy:
                # Retain the legacy same-key allowance for captures that
                # predate sidecars. New dedicated writes always need a proof.
                captures.extend(names)
                continue
            for path in names:
                try:
                    captured=read(path.with_suffix('.json'))
                    if isinstance(captured,dict)and all(captured.get(k)==manifest.get(k)for k in GUEST_CAPTURE_IDENTITY):captures.append(owned(path))
                except(OSError,ValueError):continue
    return sorted(captures)


def capture_paths(root,key,layout,directory):
    legacy=root/'products';legacy.mkdir(mode=0o700,exist_ok=True);directory(legacy)
    generation=legacy/key
    if layout:
        modern=root/'products-v2'
        # Prefer an existing legacy generation on migration. Once a fresh
        # v2 generation has been selected, a later rollback cannot replace it.
        if os.path.lexists(modern/key)or not os.path.lexists(generation):
            modern.mkdir(mode=0o700,exist_ok=True);directory(modern)
            generation=modern/key
    generation.mkdir(mode=0o700,exist_ok=True);directory(generation)
    dedicated=root/'captures';writer=None
    if layout:
        dedicated.mkdir(mode=0o700,exist_ok=True);directory(dedicated)
        writer=dedicated/key;writer.mkdir(mode=0o700,exist_ok=True);directory(writer)
    elif os.path.lexists(dedicated):directory(dedicated)
    else:dedicated=None
    return legacy,generation,dedicated,writer


def static_plan_input_identity(descriptor,scan,*,legacy=False):
    """Completed scanner outputs, not its executable packaging, select entries."""
    need(type(scan.get('schema'))is int and scan['schema']==1 and
         scan.get('effective')==descriptor['effective_identity'],'same completed static scan input')
    need(all(isinstance(scan.get(k),dict)and isinstance(scan[k].get('sha256'),str)and
         re.fullmatch('[0-9a-f]{64}',scan[k]['sha256'])for k in('functions.tsv','entries.tsv')),
         'complete static scan content identities')
    value=dict(schema=1 if legacy else 2,effective=descriptor['effective_identity'],
        resume=descriptor.get('resume_entries',[]),exclusions=descriptor.get('excluded_code_slots',[]),
        functions=scan['functions.tsv']['sha256'],blocks=scan['entries.tsv']['sha256'])
    if legacy:
        need(isinstance(scan.get('scanner_sha256'),str)and re.fullmatch('[0-9a-f]{64}',scan['scanner_sha256']),
             'original completed scanner identity')
        value['scanner']=scan['scanner_sha256']
    return fingerprint(value)


def incremental_plan(generation,record,static_identity,manifest,captures,*,counts=None,bounded=False):
    """Extend a previously proved static plan, without reparsing millions of rows.

    Completed scan outputs, effective image, continuations and exclusions must match.
    Capture removal is provenance: valid old entries remain useful coverage.
    Native production and per-unit runtime admission are unchanged.
    """
    try:
        sha256=record['plan_sha256']
        need(record.get('static_plan_identity')==static_identity and isinstance(sha256,str)and re.fullmatch('[0-9a-f]{64}',sha256),'different static plan')
        path=owned(generation/('plan-'+sha256+'.bin'));need(16<path.stat().st_size<=16+8*4000000,'FEX prior plan extent')
        raw=path.read_bytes();need(hashlib.sha256(raw).hexdigest()==sha256 and raw[:8]==b'BFXPLAN1','FEX prior plan checksum/format')
        count=struct.unpack_from('<Q',raw,8)[0];need(0<count<=4000000 and len(raw)==16+8*count,'FEX prior plan count')
        entries=array.array('Q');entries.frombytes(raw[16:])
        if sys.byteorder!='little':entries.byteswap()
        need(all(a<b for a,b in itertools.pairwise(entries)),'FEX prior plan order')
    except(OSError,ValueError,KeyError,TypeError):return None
    added=[]
    for value in capture_entries(manifest,captures):
        at=bisect.bisect_left(entries,value)
        if at==len(entries)or entries[at]!=value:added.append(value)
    if counts is not None:counts['added']=len(added)
    if bounded and len(added)>64:
        added=sorted(added)[:64]
        counts['pending']=counts['added']-len(added)
        counts['added']=len(added)
    if not added:return raw
    need(len(entries)+len(added)<=4000000,'FEX incremental plan entry budget')
    # The verified old byte spans are already canonical little endian. Copy
    # whole spans between insertions instead of iterating the static plan in
    # Python for a handful of new observed addresses.
    payload=memoryview(raw)[16:]
    merged=bytearray(b'BFXPLAN1'+struct.pack('<Q',len(entries)+len(added)))
    start=0
    for value in sorted(added):
        at=bisect.bisect_left(entries,value,lo=start)
        merged.extend(payload[start*8:at*8])
        merged.extend(struct.pack('<Q',value))
        start=at
    merged.extend(payload[start*8:])
    return bytes(merged)

def product(path):
    """A real content digest pinned to this bounded file identity, not a bool."""
    before=state(path);digest=sha(path);need(state(path)==before,'FEX product changed during registration')
    return dict(state=before,sha256=digest)

def current_product(path,saved,*,refresh=False):
    try:
        if state(path)==saved.get('state'):return True
        current=product(path)
        if current['sha256']!=saved.get('sha256'):return False
        if refresh:saved.update(current)
        return True
    except(OSError,ValueError,AttributeError):return False


def extension_capacity(index,record,added):
    """Read only an already admitted directory's pinned scheduling header.

    CheckExtension reserves one slot per new seed in the worst case and
    accepts at most 64. Avoid falling through to a whole-library rebatch
    on the Play path when an existing library is close to its limit.
    This is never a code or directory admission proof.
    """
    with open_index(index) as (fd,pin):
        need(pin==record['index']['state'],'FEX extension directory changed')
        header=os.read(fd,72)
    if len(header)!=72 or header[:8]!=b'BFXDIR03':return None
    shards,routes,pages=struct.unpack_from('<QQQ',header,48)
    need(header[16:48].hex()==record['key'] and 0<shards<=MAX_SHARDS
         and 0<routes<=4000000 and pages<=131072
         and pin[6]==104+128*shards+16*routes+48*pages,'FEX extension header')
    remaining=MAX_SHARDS-shards
    if added>remaining or (remaining<=128 and added>64):
        return dict(shards=shards,remaining=remaining,added=added,maximum_batch=64)
    return None

def repair_request_state(path):
    try:return state(path)
    except(OSError,ValueError):return None

def repair_request_proof(path,pin):
    if pin is None or pin[3]!=os.getuid()or pin[5]!=1 or not 0<pin[6]<=4096 or pin[6]%8:return None
    try:
        current=product(path)
        return current if current['state']==pin else None
    except(OSError,ValueError):return None

EXPORT_PRODUCTS=frozenset(('effective.elf','pointers.txt','effective-input.json','cpu-cache-environment.json','cpu-code-manifest.json'))

def _canonical_export_rows(rows):
    """Unique path roles, independent of manifest/dictionary presentation order."""
    need(isinstance(rows,list),'export input rows required')
    seen=set();result=[]
    for row in rows:
        need(isinstance(row,list)and len(row)==3 and row[0]in('component','host-export','input')
             and isinstance(row[1],str)and isinstance(row[2],str)and re.fullmatch('[0-9a-f]{64}',row[2]),'export input role shape')
        kind,name,value=row;path=Path(name)
        need('..'not in path.parts and str(path)==name and bool(path.parts)
             and(path.is_absolute()if kind=='input'else not path.is_absolute()),'canonical export input role')
        key=('input'if kind=='input'else'component',name)
        need(key not in seen,'duplicate export input role');seen.add(key);result.append(list(row))
    return sorted(result,key=lambda row:(row[0],row[1]))

def export_inputs(inputs,stage,code,*,host=None,contract=None,scanner=None):
    """Current admitted roles, not their dictionary order, identify an export.

    Noncomponent paths and all actual exporter/dependency digests remain exact.
    The separately admitted downstream scanner remains in actual_inputs as raw
    provenance but cannot affect the earlier runtime export.
    """
    need(isinstance(inputs,list),'actual export input rows required');rows=[];scanner_rows=0
    if scanner is not None:
        need(Path(scanner).name=='bbcpu-scan'and str(scanner)in code and Path(scanner).is_relative_to(stage),'exact admitted downstream scanner component role')
    for row in inputs:
        need(isinstance(row,(list,tuple))and len(row)==2,'actual export input shape')
        path,sha256=row
        need(isinstance(path,str)and isinstance(sha256,str)and re.fullmatch('[0-9a-f]{64}',sha256),'actual export input digest')
        # The runtime exporter never executes/reads the downstream scanner.
        # Keep its actual raw digest in provenance and in completed scan keys.
        if scanner is not None and path==str(scanner):scanner_rows+=1;continue
        rows.append(['host-export',str(Path(path).relative_to(stage)),contract['compilation_domain']]
            if contract is not None and path==str(host)else
            ['component',str(Path(path).relative_to(stage)),sha256]if path in code else['input',path,sha256])
    need(scanner is None or scanner_rows==1,'one actual downstream scanner role')
    return _canonical_export_rows(rows)

def _actual_export_roles(previous,inputs,stage,code,*,host=None,scanner=None):
    """Match the whole original closure by a unique role/digest bijection.

    Old apps need not exist. Every old component must share ONE original stage
    and exact relative role; every other path stays absolute and exact. Only a
    separately checked schema3 host contract may relax that one raw host hash.
    An explicitly selected downstream scanner keeps its unique original stage
    role/provenance but does not select runtime-export bytes.
    """
    if not isinstance(previous,list)or len(previous)!=len(inputs):return None
    try:
        current=export_inputs(inputs,stage,code,scanner=scanner);expected={}
        for row in current:
            kind,name,value=row;expected[(kind,name)]=value
        component={name for kind,name in expected if kind=='component'}
        need(component,'original component closure required')
        old=[];origins=set()
        for row in previous:
            need(isinstance(row,list)and len(row)==2 and isinstance(row[0],str)
                 and isinstance(row[1],str)and re.fullmatch('[0-9a-f]{64}',row[1]),'original actual export input shape')
            path=Path(row[0]);need(path.is_absolute()and '..'not in path.parts and str(path)==row[0],'original actual export path')
            old.append((path,row[1]))
            for name in component:
                rel=Path(name)
                if len(path.parts)>len(rel.parts)and path.parts[-len(rel.parts):]==rel.parts:origins.add(path.parents[len(rel.parts)-1])
        host_role=('component',str(Path(host).relative_to(stage)))if host is not None else None
        scanner_role=Path(scanner).relative_to(stage)if scanner is not None else None
        matches=[]
        for origin in origins:
            mapped={};valid=True;ignored_scanner=False
            for path,value in old:
                if scanner_role is not None and path==origin/scanner_role:
                    if ignored_scanner:valid=False;break
                    ignored_scanner=True
                    continue
                absolute=('input',str(path))
                relative=str(path.relative_to(origin))if path.is_relative_to(origin)else None
                key=absolute if absolute in expected else('component',relative)
                if key not in expected or key in mapped or(key!=host_role and expected[key]!=value):valid=False;break
                mapped[key]=(str(path),value)
            if valid and set(mapped)==set(expected)and(scanner_role is None or ignored_scanner):matches.append((origin,mapped))
        return matches[0]if len(matches)==1 else None
    except(ValueError,TypeError,KeyError):return None

def _original_normalized(record,inputs,stage,code,*,host=None,contract=None,scanner=None):
    """Validate saved normalized rows against their ORIGINAL actual producer."""
    actual=record.get('actual_inputs');matched=_actual_export_roles(actual,inputs,stage,code,host=host if contract is not None else None,scanner=scanner)
    if matched is None:return False
    origin,mapped=matched
    old_code={str(origin/name)for kind,name in mapped if kind=='component'}
    old_host=origin/Path(host).relative_to(stage)if host is not None else None
    if contract is not None:
        from fex_component import host_export_contract
        current_host=next(value for path,value in inputs if path==str(host))
        host_export_contract({'host_export_contract':contract},current_host)
        previous=host_export_contract(record,mapped[('component',str(Path(host).relative_to(stage)))][1])
        if previous is None or previous['compilation_domain']!=contract['compilation_domain']:return False
    else:previous=None
    saved=_canonical_export_rows(record.get('inputs'))
    old_scanner=origin/Path(scanner).relative_to(stage)if scanner is not None else None
    if old_scanner is not None:
        role=str(Path(scanner).relative_to(stage))
        original=[value for path,value in actual if path==str(old_scanner)]
        need(len(original)==1,'one original downstream scanner role')
        row=[entry for entry in saved if entry[:2]==['component',role]]
        need(not row or row==[['component',role,original[0]]],'saved scanner differs from actual original producer')
        saved=[entry for entry in saved if entry[:2]!=['component',role]]
        old_code.add(str(old_scanner))
    # One historical schema2 QA host was classified as a path-bound input.
    # Only this exact admitted host role may be upgraded; other roles cannot.
    if record.get('schema')==2 and old_host is not None and str(Path(host).relative_to(stage))=='bin/gpu-metal/libbbgpu.dylib':
        role=str(Path(host).relative_to(stage));raw=mapped[('component',role)][1]
        saved=[['component',role,raw]if row==['input',str(old_host),raw]else row for row in saved]
        saved=_canonical_export_rows(saved)
    want=export_inputs(actual,origin,old_code,host=old_host,contract=previous,scanner=old_scanner)
    return saved==want==export_inputs(inputs,stage,code,host=host,contract=contract,scanner=scanner)

def compatible_host_export(record,inputs,stage,code,host,contract,*,scanner=None):
    """Preserve original raw producer hashes and prove only the host domain."""
    if contract is None or record.get('schema')!=3:return False
    try:return _original_normalized(record,inputs,stage,code,host=host,contract=contract,scanner=scanner)
    except(ValueError,KeyError,TypeError):return False

def legacy_export_matches(previous,inputs,stage,code,*,scanner=None):
    return _actual_export_roles(previous,inputs,stage,code,scanner=scanner)is not None

def compatible_export_record(record,inputs,stage,code,*,host=None,contract=None,scanner=None):
    """Adopt original schema1/2/3 without treating row order as code identity."""
    if not isinstance(record,dict):return False
    if record.get('schema')==3:return compatible_host_export(record,inputs,stage,code,host,contract,scanner=scanner)
    if record.get('schema')==1:return legacy_export_matches(record.get('inputs'),inputs,stage,code,scanner=scanner)
    if record.get('schema')!=2:return False
    # Schema2 always requires identical actual host bytes; it has no prior
    # normal compatibility declaration. Its normalized host is raw component.
    try:return _original_normalized(record,inputs,stage,code,host=host,scanner=scanner)
    except(ValueError,KeyError,TypeError):return False

def completed_export(record,effective):
    """Validate the original completed products and renew real file pins."""
    candidate=Path(record['directory'])
    if candidate.parent!=effective or not re.fullmatch('[0-9a-f]{32}',candidate.name)or owned(candidate,True)!=candidate:return None
    products=record.get('products',{})
    if set(products)!=EXPORT_PRODUCTS:return None
    if not all(current_product(candidate/name,row,refresh=True)for name,row in products.items()):return None
    if not all(state(candidate/name)==row['state']for name,row in products.items()):return None
    return candidate

def prepare(executable,arguments,environment,*,stage,project,runner=subprocess.run,runtime_profile=None,reuse_session=False,idle_key=None):
    started=time.monotonic();env=dict(environment)
    need(env.get('BB_CPU_BACKEND','fex')=='fex','FEX preparation requires selected FEX backend')
    doc,paths=component(stage,runtime_profile);actual=owned(executable);need(actual in paths['aliases'],'FEX component must be the actual original execution role');paths['cpu']=actual
    policy=doc.get('preparation_policy',1);need(type(policy)is int and policy in(1,2,3),'unsupported FEX preparation policy')
    storage=doc.get('storage_schema',0);need(type(storage)is int and storage in(0,1),'unsupported FEX storage schema')
    boot=owned(arguments[0]);elf=owned(boot.parent/'eboot.elf');patch=option(arguments,'--patches');startup=option(arguments,'--startup',False)
    if runtime_profile is None:
        data=private(env['BB_DATA_DIR']);project=private(project)
        need(data.is_relative_to(project/'state')and boot.is_relative_to(data/'out'),'FEX preparation escaped original isolated launch data')
        root=data/'fex-preparation';root.mkdir(mode=0o700,exist_ok=True);private(root)
        directory=private
    else:
        from launcher_runtime_profile import owned_dir
        data=runtime_profile.data_root
        need(Path(env['BB_DATA_DIR'])==data and Path(project)==runtime_profile.work_root,'formal FEX selected data/work mismatch')
        need(boot==data/'out/boot-linked.bin'and elf==data/'out/eboot.elf'and patch==data/'out/patches.bin'
             and(startup is None or startup.parent==data/'out'),'formal FEX original input roles mismatch')
        runtime_profile.cpu(actual);root=runtime_profile.cpu_preparation_root();need(not(root.stat().st_mode&0o022),'FEX preparation root writable by others')
        def directory(path):
            p=owned_dir(path);need(p.is_relative_to(root)and not(p.stat().st_mode&0o022),'formal FEX output escaped preparation root or writable by others');return p
    effective=root/'effective';effective.mkdir(mode=0o700,exist_ok=True);directory(effective)
    configs,configuration_selection=config_inputs(env)
    dependencies=[owned(Path(stage)/name)for name in doc.get('runtime_dependencies',{})]
    if paths.get('host')is not None and paths['host']not in dependencies:dependencies.append(paths['host'])
    if runtime_profile is not None:
        host=runtime_profile.code(Path(stage)/'bin/gpu-metal/libbbgpu.dylib')
        if host not in dependencies:dependencies.append(host)
    context=export_context(arguments,env,1)
    # One source registration for the actual selected closure. Do not overwrite
    # its memo with a second network-only registration (which rehashes the CPU
    # and linked image on every online launch).
    # Match ConfigureNetworkAdmission: online defaults the absent ARM gate ON.
    context['network_enabled']=env.get('BB_ONLINE')=='1' and env.get('BB_ARM_ALLOW_NETWORK','1')=='1'
    if context['network_enabled']:
        module=owned(env['BB_NET_MODULE'])
        if runtime_profile is not None:need(module==stage/'bin/gpu-net/libbbnet.dylib','formal FEX selected network role mismatch')
        dependencies.append(module)
    _,inputs=registered_inputs(effective,(boot,elf,patch,*([startup]if startup else[]),paths['cpu'],paths['scanner'],*dependencies,*configs))
    context['translator_environment']={key:value for key,value in env.items()if key.startswith('FEX_')or key in('BB_ARM_HW_TSO',)}
    context['host']=[os.uname().sysname,os.uname().release,os.uname().version,os.uname().machine]
    context['configuration_selection']=configuration_selection
    code={str(paths['cpu']),str(paths['scanner']),*(str(Path(stage)/name)for name in doc.get('runtime_dependencies',{}))}
    if paths.get('host')is not None:code.add(str(paths['host']))
    if runtime_profile is not None:
        code.add(str(Path(stage)/'bin/gpu-metal/libbbgpu.dylib'))
        if context['network_enabled']:code.add(str(module)) # Exact admitted formal role above.
    from fex_component import host_export_contract
    host=paths.get('host');host_sha=next((digest for path,digest in inputs if path==str(host)),None)
    contract=host_export_contract(doc,host_sha)
    schema=3 if contract is not None else 2
    normalized=export_inputs(inputs,Path(stage),code,host=host,contract=contract,scanner=paths['scanner'])
    schedule=fingerprint(dict(schema=schema,inputs=normalized,context=context));registration=effective/(schedule+'.json')
    def export_record(selected,products,producer=None):
        original=inputs if producer is None else producer.get('actual_inputs',producer['inputs'])
        value=dict(schema=schema,directory=str(selected),inputs=normalized,actual_inputs=original,context=context,products=products)
        if contract is not None:value['host_export_contract']=producer['host_export_contract']if producer is not None and producer.get('schema')==3 else contract
        return value
    selected=None;registration_mode='export-required';migration_candidates=0
    try:
        old=read(registration);previous=fingerprint(old)
        if isinstance(old,dict)and old.get('schema')==schema and old.get('inputs')==normalized and old.get('context')==context and compatible_export_record(old,inputs,Path(stage),code,host=host,contract=contract,scanner=paths['scanner']):
            selected=completed_export(old,effective)
            if selected is not None:registration_mode='direct'
            if selected is not None and fingerprint(old)!=previous:publish(registration,old)
    except(OSError,ValueError,KeyError,TypeError):pass
    if selected is None:
        # One-time recovery of real legacy registrations. Normal repeats use
        # the direct keyed lookup above; backups and unrelated JSON are not
        # candidates. Old executable/dependency paths are never reopened.
        for path in sorted(effective.glob('*.json')):
            if not re.fullmatch(r'[0-9a-f]{64}\.json',path.name):continue
            migration_candidates+=1
            try:
                old=read(path)
                if not isinstance(old,dict)or old.get('context')!=context or not compatible_export_record(old,inputs,Path(stage),code,host=host,contract=contract,scanner=paths['scanner']):continue
                identity=dict(inputs=old['inputs'],context=old['context'])
                if old['schema']in(2,3):identity['schema']=old['schema']
                if path.stem!=fingerprint(identity):continue
                selected=completed_export(old,effective)
                if selected is None:continue
                publish(registration,export_record(selected,old['products'],producer=old))
                registration_mode='adopted-schema-'+str(old['schema'])
                break
            except(OSError,ValueError,KeyError,TypeError):continue
    preparation_env=cpu_preparation_environment(env)
    for name in('BB_FEX_CACHE_DIRECTORY','BB_FEX_PREPARE_PLAN','BB_FEX_PREPARE_KEY','BB_ARM_CPU_CACHE','BB_ARM_CPU_CODEMAP','BB_RECOMP_LIB',*REPAIR_PROOF_ENV,*EXTEND_PROOF_ENV):preparation_env.pop(name,None)
    preparation_env.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
    process_counts=dict(export=0,scanner=0,compiler=0)
    def run(argv,tag,override=None):
        log=root/(tag+'-'+uuid.uuid4().hex+'.log');actual={**preparation_env,**(override or{})}
        if tag=='compile'and runner is subprocess.run:
            result=stream_cpu_command(argv,environment=actual,log=log,timeout=7200)
        else:
            result=runner(list(map(str,argv)),env=actual,capture_output=True,text=True,timeout=7200 if tag=='compile'else 1800);log.write_text(result.stdout+result.stderr)
        need(result.returncode==0,'FEX '+tag+' failed; completed disk shards retained; diagnostic: '+str(log));return result.stdout
    # Background work can only extend an existing, exact, verified generation.
    # Never start an export, cold scanner, full producer or repair from idle.
    if idle_key is not None:need(selected is not None and runtime_profile is not None,'idle export unavailable')
    exported=selected is None
    if exported:
        registration_mode='exported'
        selected=effective/uuid.uuid4().hex
        run([paths['cpu'],*arguments],'export',dict(BB_FEX_EXPORT_ROOT=str(selected),BB_CPU_EXPORT_ELF=str(elf)))
        process_counts['export']+=1
        names=('effective.elf','pointers.txt','effective-input.json','cpu-cache-environment.json','cpu-code-manifest.json')
        products={name:product(selected/name)for name in names}
        publish(registration,export_record(selected,products))
    directory(selected)
    descriptor=read(selected/'effective-input.json');manifest=read(selected/'cpu-code-manifest.json');identity=read(selected/'cpu-cache-environment.json')
    key=identity.get('key_sha256');need(isinstance(key,str)and re.fullmatch('[0-9a-f]{64}',key),'native FEX compatibility identity unavailable')
    if idle_key is not None:need(key==idle_key and doc.get('bounded_compaction')==1,'idle generation changed')
    layout=identity.get('capture_storage',0)
    need(type(layout)is int and layout in(0,1),'unsupported FEX capture storage')
    generations,generation,capture_root,capture_writer=capture_paths(root,key,layout,directory)
    capture_work=dict(metadata_reuses=0,event_reuses=0,full_scans=0,entries_scanned=0,changed_capture_names=0,registered_name_checks=0,root_metadata_events=0,journal_queries=0,journal_seconds=0.0)
    quickload=env.get('BB_QUICKLOAD_PENDING')=='1'
    def finish(cached, deferred, *, index_current=True):
        # All launch paths may adopt existing containers. Only separate,
        # explicit maintenance may pack shards, even on an ordinary cold Play.
        container=dict(schema=storage,status='legacy')
        if storage and not index_current:
            container.update(status='deferred',packs=0,copied_bytes=0,source_reads=0,index_rewritten=False)
        elif storage:
            container_started=time.monotonic()
            try:container.update(prepare_container(generation,key=key,directory_receipt=cached['index'],allow_write=False))
            except(OSError,ValueError)as error:container.update(status='unavailable',reason=str(error))
            container['seconds']=time.monotonic()-container_started
        # Runtime repeats ACTUAL image/ABI/host admission, validates one shard and
        # its source pages on demand, then uses the normal invalidatable JIT buffer.
        env.update(BB_FEX_CACHE_DIRECTORY=str(generation),BB_FEX_CAPTURE_ROOT=str(generation),BB_ARM_CPU_CODEMAP='1')
        for name in('BB_FEX_EXPORT_ROOT','BB_CPU_EXPORT_ELF','BB_FEX_PREPARE_PLAN','BB_FEX_PREPARE_KEY','BB_RECOMP_LIB','BB_ARM_CPU_CACHE','BB_FEX_CAPTURE_DIRECTORY_V2',*REPAIR_PROOF_ENV,*EXTEND_PROOF_ENV):env.pop(name,None)
        if capture_writer is not None:env['BB_FEX_CAPTURE_DIRECTORY_V2']=str(capture_writer)
        return str(paths['cpu']),env,dict(backend='fex',default_execution='precompiled-disk-with-own-jit-fallback',effective_exported=exported,export_registration=dict(mode=registration_mode,migration_candidates=migration_candidates),seconds=time.monotonic()-started,processes=process_counts,generation=str(generation),producer=cached['producer'],containers=container,quickload=quickload,preparation_state="runtime-admission-only" if quickload else ("capacity-pending" if "capacity" in capture_work else "capture-discovery-pending" if capture_work.get("pending_legacy") else "prepared"),same_supervisor_reused=bool(index_current and reuse_session and not exported and not any(process_counts.values())),capture_deferred=deferred,capture_inventory=capture_work,
            capture_storage=dict(products=generation.parent.name,writer=str(capture_writer or generation)))

    if quickload:
        # The actual export above includes the offline patches and network
        # inputs. No planner, legacy scan, repair acknowledgement or producer.
        # An absent directory.bin selects the native InstallPreparedDirectory
        # miss path. Keep the real generation for subsequent capture writes.
        try:
            prior=read(generation/'ready.json')
            index=prior['index']
            valid=(prior.get('key')==key and isinstance(prior.get('producer'),dict) and isinstance(index,dict)
                   and current_product(generation/'directory.bin',index))
        except (OSError,KeyError,ValueError,TypeError):
            valid=False
        return finish(prior if valid else dict(producer={}), True, index_current=valid)

    scan=generation/'scan'
    scan_valid=False;previous_scan=None
    try:
        checked=read(scan/'completed.json');need(isinstance(checked,dict),'completed static scan record');previous_scan=checked
        names=('functions.tsv','entries.tsv');previous={name:dict(checked.get(name,{}))for name in names}
        scan_valid=type(checked.get('schema'))is int and checked['schema']==1 and checked.get('effective')==descriptor['effective_identity']and checked.get('scanner_sha256')==doc['scanner']['sha256']and all(current_product(scan/name,checked.get(name,{}),refresh=True)for name in names)
        if scan_valid and any(checked[name]!=previous[name]for name in names):
            # A copied/touched scan has passed its original full digests. Pin
            # those actual current files once instead of rereading the large
            # tables on every launch. Never renew a pin that already changed.
            scan_valid=False
            scan_valid=all(state(scan/name)==checked[name]['state']for name in names)
            if scan_valid:publish(scan/'completed.json',checked)
    except(OSError,ValueError,KeyError,TypeError):pass
    if idle_key is not None:need(scan_valid,'idle scanner unavailable')
    if not scan_valid:
        attempt=generation/('scan-attempt-'+uuid.uuid4().hex);attempt.mkdir(mode=0o700)
        run([paths['scanner'],selected/'effective.elf',attempt,selected/'pointers.txt'],'scanner');process_counts['scanner']+=1
        # Publish a content registration only after the scanner completed.
        if scan.exists():scan.rename(generation/('scan-previous-'+uuid.uuid4().hex))
        attempt.rename(scan)
        checked={'schema':1,'effective':descriptor['effective_identity'],'scanner_sha256':doc['scanner']['sha256'],**{name:product(scan/name)for name in('functions.tsv','entries.tsv')}}
        publish(scan/'completed.json',checked)
    static_plan_identity=static_plan_input_identity(descriptor,checked)
    ready=generation/'ready.json';index=generation/'directory.bin';repair=generation/'repair-requests.bin';cached=None;record={};deferred=False
    try:record=read(ready)
    except(OSError,ValueError):pass
    static_plan_migrated=False
    if record.get('key')==key and record.get('static_plan_identity')!=static_plan_identity and previous_scan is not None:
        try:
            # Only this generation's original completed scanner can explain
            # its legacy key. Fresh completed output bytes must match BOTH
            # original table digests; no old table/directory search is needed.
            legacy=static_plan_input_identity(descriptor,previous_scan,legacy=True)
            if record.get('static_plan_identity')==legacy and all(
                    previous_scan[name]['sha256']==checked[name]['sha256']for name in('functions.tsv','entries.tsv')):
                record={**record,'static_plan_identity':static_plan_identity};static_plan_migrated=True
        except(OSError,ValueError,KeyError,TypeError):pass
    prior=record.get('producer',{})
    policy_matches=isinstance(prior,dict)and type(prior.get('preparation_policy',1))is int and prior.get('preparation_policy',1)in(1,2,3)and prior.get('preparation_policy',1)>=policy
    original_index=dict(record['index'])if isinstance(record.get('index'),dict)else None
    repair_pin=repair_request_state(repair)
    repair_ack=record.get('repair_ack')
    acknowledged=(repair_pin is not None and policy_matches and record.get('key')==key
                  and record.get('static_plan_identity')==static_plan_identity and isinstance(repair_ack,dict)
                  and repair_ack.get('state')==repair_pin
                  and re.fullmatch('[0-9a-f]{64}',str(repair_ack.get('sha256','')))is not None)
    repair_pending=os.path.lexists(repair)and not acknowledged
    if idle_key is not None:
        need(not repair_pending and policy==3 and policy_matches and record.get('key')==key
             and record.get('static_plan_identity')==static_plan_identity
             and current_product(index,record.get('index',{}),refresh=True),'idle generation not ready')
    captures=[];capture_states=[]
    # A managed Play with an existing scheduler selection may run the last
    # admitted generation immediately. Do not acknowledge the new captures.
    handoff=False
    if (idle_key is None and not reuse_session and runtime_profile is not None and not exported
            and layout and policy==3 and doc.get('bounded_compaction')==1
            and environment.get('BB_ARM_IDLE_MAINTENANCE')=='1'):
        from quick_restart_preparation import _private_hint,allow_idle_handoff
        try:
            hint=_private_hint(runtime_profile.work_root/'idle-fex.json',8192)['body']
            handoff=hint.get('schema')==1 and hint.get('key')==key and allow_idle_handoff(runtime_profile,'fex')
        except (OSError,KeyError,TypeError,ValueError):pass
    if policy_matches and (reuse_session or handoff) and record.get('key')==key and record.get('static_plan_identity')==static_plan_identity and current_product(index,record.get('index',{}),refresh=True)and not repair_pending:
        # F3 still requires its own supervisor proof. The separate managed
        # Play shortcut neither grants nor reports same-session reuse.
        if handoff:capture_work['idle_handoff']=True
        cached=record;deferred=True
    else:
        memos=root/'capture-inventories';memos.mkdir(mode=0o700,exist_ok=True);directory(memos)
        # Only a usable, independently admitted base can defer discovery.
        # Initial planning and native repairs still see the complete input set.
        if (layout and policy_matches and record.get('key')==key and not repair_pending
            and record.get('static_plan_identity')==static_plan_identity
            and current_product(index,record.get('index',{}))):
            capture_work['legacy_scans_remaining']=1
        discovery_started=time.monotonic()
        captures=observed_captures(generations,generation,manifest,memos,capture_work,dedicated_root=capture_root)
        capture_work['seconds']=time.monotonic()-discovery_started
        if capture_work.get('pending_legacy'):
            # Keep the old plan AND capture_states. Processing the partial set
            # could either drop old entries or acknowledge unseen input.
            return finish(record,True)
        capture_states=dict(schema=2,count=len(captures),sha256=fingerprint([[state(path),state(path.with_suffix('.json'))if path.with_suffix('.json').exists()else None]for path in captures]))
        if policy_matches and record.get('key')==key and record.get('static_plan_identity')==static_plan_identity and record.get('capture_states')==capture_states and current_product(index,record.get('index',{}),refresh=True)and not repair_pending:cached=record
    if cached is None:
        counts={}
        raw=incremental_plan(generation,record,static_plan_identity,manifest,captures,counts=counts,
                             bounded=policy==3 and policy_matches and not repair_pending and doc.get('bounded_compaction')==1
                             and current_product(index,record.get('index',{}),refresh=True))if record.get('key')==key else None
        extension=(raw is not None and policy==3 and policy_matches and not repair_pending
                   and record.get('plan_sha256')!=hashlib.sha256(raw).hexdigest()
                   and current_product(index,record.get('index',{}),refresh=True))
        if extension and not os.path.lexists(repair):
            capacity=extension_capacity(index,record,counts['added'])
            if capacity is not None and doc.get('bounded_compaction')!=1:
                # Do not publish a new plan or acknowledge a capture. The
                # current directory remains usable with normal JIT misses.
                capture_work['capacity']=capacity
                return finish(record,True)
        if idle_key is not None:need(raw is not None,"no idle incremental plan")
        if raw is None:
            entries=catalog(scan,descriptor,manifest,captures);need(0<len(entries)<=4000000,'no/bounded statically eligible FEX entries')
            raw=b'BFXPLAN1'+struct.pack('<Q',len(entries))+struct.pack('<'+'Q'*len(entries),*entries)
        plan_hash=hashlib.sha256(raw).hexdigest();plan=generation/('plan-'+plan_hash+'.bin')
        if not plan.exists():plan.write_bytes(raw);plan.chmod(0o600)
        else:need(owned(plan).read_bytes()==raw,'FEX entry plan content differs')
        same_plan=(policy_matches and record.get('key')==key and record.get('plan_sha256')==plan_hash
                   and current_product(index,record.get('index',{}),refresh=True))
        if same_plan and not repair_pending:
            # A new capture file containing only known blocks is provenance,
            # not permission to rerun the native compiler/whole-shard validator.
            cached={**record,'capture_states':capture_states,'static_plan_identity':static_plan_identity}
        else:
            options=dict(BB_FEX_PREPARE_PLAN=str(plan),BB_FEX_PREPARE_KEY=key,BB_FEX_CACHE_DIRECTORY=str(generation))
            request=repair_request_proof(repair,repair_pin)if policy==3 and same_plan and repair_pending else None
            if request is not None:
                options.update(zip(REPAIR_PROOF_ENV,(plan_hash,record['index']['sha256'],request['sha256'])))
            elif extension:
                # Native code independently verifies both plans, the prior
                # directory and the actual image. Older producers ignore hints.
                options.update(zip(EXTEND_PROOF_ENV,(record['plan_sha256'],record['index']['sha256'])))
            if idle_key is not None:
                need(extension and request is None and 0<counts['added']<=64 and not os.path.lexists(repair),
                     'idle work requires a bounded extension')
                # This process supervises only the plan-bound CPU producer.
                # Never import or return a game's session or restart identity.
                options.update(BB_RESTART_SUPERVISED='1', BB_ARM_SESSION_NONCE=uuid.uuid4().hex,
                               BB_ARM_RESTART_NONCE=uuid.uuid4().hex)
            output=run([paths['cpu'],*arguments],'compile',options)
            process_counts['compiler']+=1
            events=[json.loads(line)for line in output.splitlines()if line.startswith('{')]
            if extension and doc.get('bounded_compaction')==1 and any(
                    e.get('event')=='capacity-pending' and e.get('backend')=='fex'
                    and e.get('guest_executed') is False for e in events):
                need(current_product(index,record['index']),'changed FEX capacity base')
                capture_work['capacity']=capacity or dict(added=counts['added'])
                return finish(record,True)
            done=[event for event in events if event.get('event')=='done'and event.get('backend')=='fex']
            need(len(done)==1 and done[0].get('guest_executed')is False,'missing real FEX preparation completion')
            need(type(done[0].get('preparation_policy',1))is int and done[0].get('preparation_policy',1)==policy,'FEX producer policy differs from actual component')
            repaired=done[0]
            if repaired.get('extension_only')is True:
                need(extension and repaired.get('base_plan_sha256')==record['plan_sha256']
                     and repaired.get('base_index_sha256')==record['index']['sha256']
                     and repaired.get('requested')==(len(raw)-16)//8
                     and type(repaired.get('added_entries'))is int and 0<repaired['added_entries']<=64
                     and repaired.get('cached_entries',0)>=prior.get('cached_entries',0),
                     'FEX incremental completion proof mismatch')
            repaired_only=repaired.get('repair_only')is True
            if repaired_only:
                need(request is not None and repaired.get('repair_request_sha256')==request['sha256']
                     and type(repaired.get('repaired_shards'))is int
                     and 0<repaired['repaired_shards']<=request['state'][6]//8
                     and repaired.get('compiled_shards')==0 and repaired.get('compiled')==0
                     and state(index)==record['index']['state'],'FEX repair-only completion proof mismatch')
                index_receipt=record['index']
            else:
                if repair_pin is not None and repair_request_state(repair)==repair_pin:
                    repair.rename(generation/('repair-processed-'+uuid.uuid4().hex+'.bin'))
                index_receipt=product(index)
            if counts.get('pending'):
                # Never acknowledge a partial batch. Re-read the remaining
                # captures on ordinary Play, never during quick restart.
                capture_work['pending_entries']=counts['pending']
                capture_states=None
                deferred=True
            cached=dict(schema=1,key=key,capture_states=capture_states,plan_sha256=plan_hash,static_plan_identity=static_plan_identity,index=index_receipt,producer=repaired)
            # A late native append changes the live stamp. Do not unlink or
            # acknowledge the changed file; the next Play will see the request.
            if repaired_only and repair_request_state(repair)==request['state']:
                cached['repair_ack']=request
        publish(ready,cached)
    elif cached is record and(record.get('index')!=original_index or static_plan_migrated):
        # A relocated/touched index has just passed the ORIGINAL complete hash
        # with a fresh before/after stamp. Keep that actual current pin so the
        # next launch need not hash the same large metadata again. Do not
        # publish the renewed hint if it changed since that successful read;
        # runtime still performs its independent full native admission.
        if state(index)==record['index']['state']:publish(ready,record)
    return finish(cached,deferred)
