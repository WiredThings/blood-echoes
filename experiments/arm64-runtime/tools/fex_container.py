"""Optional indexed storage for original FEX shard/catalog bytes.

No game code generation, ABI/key substitution, loose-file deletion or executable
mapping. Native admission still verifies the original selected units/source pages.
Containers are immutable; the small index is the final atomic commit. Compatible
old content is retained when a new directory adds or replaces individual shards.
"""
from pathlib import Path
from contextlib import contextmanager
from dataclasses import dataclass
import argparse,fcntl,hashlib,json,os,re,stat,struct,tempfile,uuid

MAX_SHARDS=65536
MAX_PACKS=32
MAX_SEGMENT=1<<30
SEGMENT_BYTES=512<<20
PREFIX_BYTES=4096
INDEX_NAME='container-index.bin'
INDEX_HEADER=struct.Struct('<8s32s32sQQ')
PACK_HEADER=struct.Struct('<8s32s')
PACK_RECORD=struct.Struct('<32sQ')
ROUTE=struct.Struct('<QQ')
LEDGER_RECORD=struct.Struct('<32sQQ')
MAX_INDEX=INDEX_HEADER.size+MAX_PACKS*PACK_RECORD.size+MAX_SHARDS*ROUTE.size+32
MAX_LEDGER=MAX_SHARDS*2*LEDGER_RECORD.size
DIRECTORY_LIMIT=96<<20
OFFSET_MASK=(1<<56)-1
MEMO='container-ready.json'
HEX=re.compile(r'[0-9a-f]{64}')

def need(value,why):
    if not value:raise ValueError(why)

def sha(raw):return hashlib.sha256(raw).digest()

def stamp(path):
    path=Path(path).absolute();s=path.lstat()
    need(path==path.resolve(strict=True)and stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1 and not s.st_mode&0o022,'container input must be owned, regular and unlinked: '+str(path))
    return [str(path),s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]

def directory(path):
    path=Path(path).absolute();s=path.lstat()
    need(path==path.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid()and not s.st_mode&0o022,'owned canonical container directory required')
    return path

@contextmanager
def opened(path):
    before=stamp(path);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
    try:
        s=os.fstat(fd)
        need([str(Path(path).absolute()),s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]==before,'container input replaced before read')
        yield fd,before
        s=os.fstat(fd)
        need([str(Path(path).absolute()),s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]==before==stamp(path),'container input changed during read')
    finally:os.close(fd)

@contextmanager
def opened_source(parent,name):
    """Generated child of a pinned directory, with no repeated path walks.

    Exact source hashes admit copied bytes. The freshly opened descriptor
    and post-read fstat retain ownership and read-after-change checks.
    """
    need(name not in('','.','..')and '/'not in name,'FEX source component')
    fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,dir_fd=parent)
    try:
        def observed():
            s=os.fstat(fd)
            need(stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1 and not s.st_mode&0o022,'owned regular FEX source required')
            return [name,s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
        before=observed();yield fd,before
        need(observed()==before,'original FEX input changed during copy')
    finally:os.close(fd)

def read(path,limit):
    with opened(path)as(fd,before):
        need(0<before[6]<=limit,'container input byte bound')
        out=bytearray()
        while block:=os.read(fd,min(1<<20,before[6]-len(out)+1)):
            out.extend(block);need(len(out)<=before[6],'container input grew')
        need(len(out)==before[6],'container input truncated')
    return bytes(out),before

@dataclass(frozen=True)
class Source:
    name:str
    digest:bytes
    size:int
    root_bytes:int=0

    @property
    def content_key(self):
        # A paged catalog is identified by its authenticated root and extent
        # size. Its directory digest is NOT the full file's SHA256.
        return sha(b'BFXPAGED1'+self.digest+struct.pack('<QQ',self.size,self.root_bytes))if self.root_bytes else self.digest

@dataclass
class Directory:
    key:bytes
    digest:bytes
    rows:list
    full_digest:str
    pin:list

def read_directory(path,expected_key,expected_sha=None):
    raw,pin=read(path,DIRECTORY_LIMIT)
    need(len(raw)>=104 and raw[:8]in(b'BFXDIR01',b'BFXDIR02',b'BFXDIR03'),'FEX directory format')
    digest=sha(raw[:-32]);need(digest==raw[-32:],'FEX directory checksum')
    image=struct.unpack_from('<Q',raw,8)[0];key=raw[16:48]
    need(key.hex()==expected_key and 0<image<=512<<20,'FEX directory identity')
    count,entries,pages=struct.unpack_from('<QQQ',raw,48)
    width={b'BFXDIR01':80,b'BFXDIR02':120,b'BFXDIR03':128}[raw[:8]]
    need(count<=MAX_SHARDS and entries<=4000000 and pages<=131072 and len(raw)==104+count*width+entries*16+pages*48,'FEX directory shape')
    full_digest=sha(raw).hex();need(expected_sha is None or full_digest==expected_sha,'registered FEX directory digest changed')
    rows=[]
    for n in range(count):
        at=72+n*width;file_bytes,code_bytes=struct.unpack_from('<QQ',raw,at);digest_native=raw[at+16:at+48];seeds=raw[at+48:at+80]
        native=None;catalog=None
        need((file_bytes==0 and code_bytes==0)or(PREFIX_BYTES<file_bytes<=PREFIX_BYTES+(16<<20)and 0<code_bytes<=16<<20 and code_bytes%4096==0),'native shard size')
        if file_bytes:native=Source('shard-'+seeds.hex()+'.becc',digest_native,file_bytes)
        if width>=120:
            catalog_bytes=struct.unpack_from('<Q',raw,at+80)[0];digest_catalog=raw[at+88:at+120]
            need(catalog_bytes<=16<<20 and(not catalog_bytes or native is not None),'catalog size')
            root_bytes=0
            if width==128:
                root_bytes=struct.unpack_from('<Q',raw,at+120)[0]
                need(not root_bytes or 148<=root_bytes<=catalog_bytes,'catalog root size')
            if catalog_bytes:catalog=Source('units-shard-'+digest_catalog.hex()+'.becc.bin',digest_catalog,catalog_bytes,root_bytes)
        rows.append((native,catalog))
    return Directory(key,raw[-32:],rows,full_digest,pin)

@dataclass
class Index:
    key:bytes
    directory_digest:bytes
    packs:list
    routes:list

def pack_name(digest):return 'container-'+digest.hex()+'.bin'

def decode_index(raw,key,directory_digest=None,rows=None):
    need(INDEX_HEADER.size+32<=len(raw)<=MAX_INDEX,'container index byte bound')
    magic,got_key,got_directory,count,packs=INDEX_HEADER.unpack_from(raw)
    need(magic==b'BFXPACK1'and got_key==key and count<=MAX_SHARDS and 0<packs<=MAX_PACKS,'container index identity/count')
    need(rows is None or len(rows)==count,'container shard count differs')
    need(directory_digest is None or got_directory==directory_digest,'container index belongs to a different directory')
    need(len(raw)==INDEX_HEADER.size+packs*PACK_RECORD.size+count*ROUTE.size+32 and sha(raw[:-32])==raw[-32:],'container index shape/checksum')
    out=Index(key,got_directory,[],[]);at=INDEX_HEADER.size
    for n in range(packs):
        digest,size=PACK_RECORD.unpack_from(raw,at);at+=PACK_RECORD.size
        need(PACK_HEADER.size<=size<=MAX_SEGMENT,'container size')
        need(digest not in [p[0]for p in out.packs],'duplicate container')
        out.packs.append((digest,size))
    for n in range(count):
        pair=ROUTE.unpack_from(raw,at);at+=ROUTE.size
        for kind,route in enumerate(pair):
            if route:
                slot,offset=route>>56,route&OFFSET_MASK
                need(slot<packs and offset>=PACK_HEADER.size and offset%16==0 and offset<out.packs[slot][1],'container route bounds')
                if rows is not None:
                    source=rows[n][kind];need(source is not None and source.size<=out.packs[slot][1]-offset,'container range exceeds selected file')
        out.routes.append(pair)
    return out

def encode_index(index):
    raw=bytearray(INDEX_HEADER.pack(b'BFXPACK1',index.key,index.directory_digest,len(index.routes),len(index.packs)))
    for digest,size in index.packs:raw.extend(PACK_RECORD.pack(digest,size))
    for pair in index.routes:raw.extend(ROUTE.pack(*pair))
    raw.extend(sha(raw));return bytes(raw)

def digest_file(path,limit,check):
    h=hashlib.sha256()
    with opened(path)as(fd,pin):
        need(0<pin[6]<=limit,'container file size bound')
        while block:=os.read(fd,1<<20):check();h.update(block)
    return h.digest(),pin

def copy_source(input_fd,out,pack_hash,source,key,check):
    def transfer(count,expected,collect=False):
        h=hashlib.sha256();data=bytearray()if collect else None
        while count:
            check();block=os.read(input_fd,min(1<<20,count));need(bool(block),'original FEX input truncated')
            out.write(block);pack_hash.update(block);h.update(block);count-=len(block)
            if collect:data.extend(block)
        need(h.digest()==expected,'original FEX input checksum mismatch')
        return bytes(data)if collect else None
    if not source.root_bytes:transfer(source.size,source.digest)
    else:
        prefix=transfer(source.root_bytes,source.digest,True)
        need(prefix[:8]==b'BFXPAGE1'and prefix[8:40]==key,'paged FEX catalog identity')
        routes,units,total=struct.unpack_from('<QQQ',prefix,124)
        need(0<routes<=65536 and 0<units<=65536 and total==source.size and len(prefix)==148+16*routes+72*units,'paged FEX catalog shape')
        next_offset=source.root_bytes
        for n in range(units):
            at=148+16*routes+72*n;offset,count=struct.unpack_from('<QQ',prefix,at+24);digest=prefix[at+40:at+72]
            need(offset==next_offset and count>=148 and offset<=total and count<=total-offset,'paged FEX catalog extent')
            transfer(count,digest);next_offset+=count
        need(next_offset==total,'paged FEX catalog trailing data')
    need(not os.read(input_fd,1),'original FEX input grew')

def product(path):
    raw,pin=read(path,MAX_INDEX);return dict(state=pin,sha256=sha(raw).hex())

def _load_memo(root):
    try:return json.loads(read(root/MEMO,128<<10)[0])
    except(OSError,ValueError,TypeError):return {}

def _receipt(row,path):
    return isinstance(row,dict)and isinstance(row.get('state'),list)and len(row['state'])==9 and row['state'][0]==str(path)and isinstance(row.get('sha256'),str)and HEX.fullmatch(row['sha256'])is not None

def _current(row,path):
    try:return _receipt(row,path)and stamp(path)==row['state']
    except(OSError,ValueError,KeyError,TypeError):return False

def _memo_shape(memo,key):
    if not isinstance(memo,dict)or memo.get('schema')!=1 or memo.get('key')!=key:return False
    index=memo.get('index')
    if not isinstance(index,dict)or not isinstance(index.get('state'),list)or not index['state']or not isinstance(index['state'][0],str):return False
    saved=Path(index['state'][0]);origin=saved.parent
    if not saved.is_absolute()or '..'in saved.parts or str(saved)!=index['state'][0]or not _receipt(index,origin/INDEX_NAME):return False
    # A copied/moved generation may retain the old common path prefix. Only
    # generated names are interpreted, always under the CURRENT root. Old
    # paths are never opened; changed pins require actual-byte verification.
    rows=memo.get('packs')
    if not isinstance(rows,list)or not 0<len(rows)<=MAX_PACKS:return False
    for row in rows:
        if not isinstance(row,dict)or not isinstance(row.get('sha256'),str)or not HEX.fullmatch(row['sha256']):return False
        if not _receipt(row,origin/pack_name(bytes.fromhex(row['sha256']))):return False
    ledger=memo.get('ledger')
    return isinstance(ledger,dict)and isinstance(ledger.get('sha256'),str)and HEX.fullmatch(ledger['sha256'])is not None and _receipt(ledger,origin/('container-records-'+ledger['sha256']+'.bin'))

def _sync_directory(root):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)

def _publish_bytes(root,path,raw,check):
    work=root/'.fex-container-work';work.mkdir(mode=0o700,exist_ok=True);directory(work)
    fd,name=tempfile.mkstemp(prefix='publish-',suffix='.part',dir=work)
    try:
        with os.fdopen(fd,'wb')as f:f.write(raw);f.flush();os.fsync(f.fileno())
        check()
        if os.path.lexists(path):stamp(path)
        os.replace(name,path);_sync_directory(root)
    finally:
        if os.path.lexists(name):os.unlink(name)

@contextmanager
def writer(root):
    work=root/'.fex-container-work';work.mkdir(mode=0o700,exist_ok=True);directory(work)
    lock=work/'writer.lock';fd=os.open(lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    source_fd=None
    try:
        stamp(lock);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        source_fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        opened_root=os.fstat(source_fd);named_root=root.stat()
        need(opened_root.st_uid==os.getuid()and not opened_root.st_mode&0o022,'owned FEX source directory required')
        need((opened_root.st_dev,opened_root.st_ino)==(named_root.st_dev,named_root.st_ino),'FEX source directory replaced')
        yield work,source_fd
    finally:
        if source_fd is not None:os.close(source_fd)
        os.close(fd)

def _clean_pending(work,check):
    # The exclusive writer lock covers this private staging directory. Do not
    # enumerate the shard directory or collect published/unknown artifacts.
    cleaned=0
    for path in work.iterdir():
        if not re.fullmatch(r'(?:payload|publish)-[a-z0-9_]{8}\.part',path.name):continue
        check()
        try:stamp(path)
        except(OSError,ValueError):continue
        path.unlink();cleaned+=1
    return cleaned

def container_groups(sources,target,slots):
    """Fit immutable additions before considering a full repack.

    The normal target is a preferred I/O size, not the native format's limit.
    A real full generation can exceed 32 preferred-size segments while still
    fitting the unchanged 32 x 1GiB consumer bounds. Plan before copying bytes.
    """
    if not sources:return [],target
    if not slots:return None,target
    while True:
        groups=[];group=[];size=PACK_HEADER.size
        for source in sources:
            padded=(size+15)&~15
            if group and padded+source.size>target:
                groups.append(group);group=[];size=PACK_HEADER.size;padded=(size+15)&~15
            need(padded+source.size<=MAX_SEGMENT,'single FEX file exceeds container bound')
            group.append(source);size=padded+source.size
        if group:groups.append(group)
        if len(groups)<=slots:return groups,target
        if target==MAX_SEGMENT:return None,target
        target=min(MAX_SEGMENT,target*2)

def refresh_pack_receipts(root,key,receipt,memo,check,checked_packs):
    """Renew changed same-byte pack pins without decoding/rebuilding routes.

    Called under the existing writer lock. The original directory and index
    receipts must remain current; native unit admission is still independent.
    """
    index_file=root/INDEX_NAME
    if not(_memo_shape(memo,key)and isinstance(receipt,dict)and
           memo.get('directory_sha256')==receipt.get('sha256')and
           _current(receipt,root/'directory.bin')and _current(memo['index'],index_file)):return None
    refreshed=verified=0
    try:
        for row in memo['packs']:
            path=root/pack_name(bytes.fromhex(row['sha256']))
            if _current(row,path):continue
            digest,pin=digest_file(path,MAX_SEGMENT,check)
            matches=digest.hex()==row['sha256']and pin[6]==row['state'][6]
            checked_packs[row['sha256']]=(matches,pin)
            need(matches,'changed container bytes')
            row['state']=pin;refreshed+=1;verified+=pin[6]
        check()
        need(_current(receipt,root/'directory.bin')and _current(memo['index'],index_file)and
             all(_current(row,root/pack_name(bytes.fromhex(row['sha256'])))for row in memo['packs']),
             'container changed during receipt refresh')
    except(OSError,ValueError,KeyError,TypeError):return None
    if refreshed:
        _publish_bytes(root,root/MEMO,json.dumps(memo,sort_keys=True).encode()+b'\n',check)
    return dict(status='reused',packs=len(memo['packs']),copied_bytes=0,source_reads=0,index_rewritten=False,
                refreshed_packs=refreshed,verified_pack_bytes=verified)

def prepare(generation,*,key,directory_receipt=None,check=lambda:None,segment_bytes=SEGMENT_BYTES,allow_write=True):
    """Pack exact existing bytes; leave originals and prior immutable packs intact."""
    need(isinstance(key,str)and HEX.fullmatch(key),'native FEX key required')
    need(PACK_HEADER.size+PREFIX_BYTES<segment_bytes<=MAX_SEGMENT,'container segment bound')
    root=directory(generation);check();memo=_load_memo(root);key_bytes=bytes.fromhex(key)
    if not _memo_shape(memo,key):memo={}
    index_file=root/INDEX_NAME
    # Ready is scheduling evidence only. The native reader independently checks
    # index structure, directory identity, selected unit/catalog hashes and races.
    receipt=directory_receipt
    if memo and isinstance(receipt,dict)and memo.get('directory_sha256')==receipt.get('sha256') and _current(receipt,root/'directory.bin')and _current(memo.get('index'),index_file)and all(_current(p,root/pack_name(bytes.fromhex(p['sha256'])))for p in memo['packs']):
        return dict(status='reused',packs=len(memo['packs']),copied_bytes=0,source_reads=0,index_rewritten=False)
    if not allow_write:return dict(status='deferred',packs=0,copied_bytes=0,source_reads=0,index_rewritten=False)
    with writer(root)as(work,source_fd):
        cleaned=_clean_pending(work,check)
        # A touched/replaced pack whose bytes still match is not a routing
        # change. Refresh only its original proof, retaining the index inode.
        # Reload inside the lock so a completed concurrent writer wins.
        memo=_load_memo(root)
        checked_packs={}
        refreshed=refresh_pack_receipts(root,key,receipt,memo,check,checked_packs)
        if refreshed is not None:return {**refreshed,'cleaned_pending':cleaned}
        if not _memo_shape(memo,key):memo={}
        current=read_directory(root/'directory.bin',key,receipt.get('sha256')if isinstance(receipt,dict)else None)
        sources={}
        for pair in current.rows:
            for source in pair:
                if source is not None:sources.setdefault((source.content_key,source.size),source)
        if not sources:return dict(status='empty',packs=0,copied_bytes=0,source_reads=0,index_rewritten=False,cleaned_pending=cleaned)
        old=None;available={};old_packs=[];copied=reads=0;created=[];recovered_routes=False
        try:
            old_raw,_=read(index_file,MAX_INDEX);old=decode_index(old_raw,key_bytes);candidates={}
            if old.directory_digest==current.digest:
                # The exact original directory authenticates this routing
                # snapshot. Recover its content ledger after an index->memo
                # crash without recopying already published native bytes.
                need(len(old.routes)==len(current.rows),'container shard count differs')
                for row,pair in zip(current.rows,old.routes):
                    for source,route in zip(row,pair):
                        if source is not None and route:
                            slot,offset=route>>56,route&OFFSET_MASK
                            need(source.size<=old.packs[slot][1]-offset,'container selected file exceeds extent')
                            candidates[(source.content_key,source.size)]=route
                recovered_routes=True
            else:
                # Different directory orders require the matching old ledger.
                # Never reinterpret its slots against a newly published table.
                need(sha(old_raw).hex()==memo['index']['sha256'],'container ledger belongs to another index')
                ledger_path=root/('container-records-'+memo['ledger']['sha256']+'.bin')
                ledger,_=read(ledger_path,MAX_LEDGER)
                need(sha(ledger).hex()==memo['ledger']['sha256']and len(ledger)%LEDGER_RECORD.size==0,'container ledger checksum/shape')
                for at in range(0,len(ledger),LEDGER_RECORD.size):
                    digest,size,route=LEDGER_RECORD.unpack_from(ledger,at);slot=route>>56;offset=route&OFFSET_MASK
                    if slot<len(old.packs)and offset>=PACK_HEADER.size and offset%16==0 and offset<=old.packs[slot][1]and 0<size<=old.packs[slot][1]-offset:candidates[(digest,size)]=route
            candidates={k:route for k,route in candidates.items()if k in sources}
            needed={route>>56 for route in candidates.values()};valid=set()
            for slot,(digest,size)in enumerate(old.packs):
                if slot not in needed:continue
                path=root/pack_name(digest);saved=next((p for p in memo.get('packs',[])if p['sha256']==digest.hex()),None)
                try:
                    checked=checked_packs.get(digest.hex())
                    if checked is not None and stamp(path)==checked[1]:
                        need(checked[0],'changed container digest');pin=checked[1]
                    elif _current(saved,path):pin=saved['state']
                    else:
                        actual,pin=digest_file(path,MAX_SEGMENT,check);need(actual==digest,'changed container digest')
                    need(pin[6]==size,'container size changed');valid.add(slot)
                except(OSError,ValueError):pass
            available={k:route for k,route in candidates.items()if route>>56 in valid};old_packs=old.packs
        except(OSError,ValueError,KeyError,TypeError):old=None;available={};old_packs=[];recovered_routes=False
        # Drop obsolete routing slots before deciding whether compaction is
        # necessary. Replacing inputs must not force a full copy merely because
        # the old index happened to have a full, now partly unused pack table.
        available={k:route for k,route in available.items()if k in sources}
        used=sorted({route>>56 for route in available.values()})
        remap={old:new for new,old in enumerate(used)}
        old_packs=[old_packs[n]for n in used]
        available={k:(remap[route>>56]<<56)|(route&OFFSET_MASK)for k,route in available.items()}
        missing=[s for k,s in sources.items()if k not in available]
        groups,target=container_groups(missing,segment_bytes,MAX_PACKS-len(old_packs))
        compacted=False
        if groups is None and old_packs:
            available={};old_packs=[];compacted=True
            groups,target=container_groups(list(sources.values()),segment_bytes,MAX_PACKS)
        need(groups is not None,'FEX products exceed container table byte capacity')
        packs=list(old_packs)
        for group in groups:
            check();fd,name=tempfile.mkstemp(prefix='payload-',suffix='.part',dir=work);h=hashlib.sha256();locations=[];slot=len(packs)
            try:
                with os.fdopen(fd,'wb')as out:
                    header=PACK_HEADER.pack(b'BFXBLOB1',key_bytes);out.write(header);h.update(header);offset=len(header)
                    for source in group:
                        pad=(-offset)%16
                        if pad:out.write(bytes(pad));h.update(bytes(pad));offset+=pad
                        locations.append((source,(slot<<56)|offset))
                        with opened_source(source_fd,source.name)as(input_fd,pin):
                            need(pin[6]==source.size,'original FEX file size changed')
                            copy_source(input_fd,out,h,source,key_bytes,check)
                        offset+=source.size;reads+=1;copied+=source.size
                    out.flush();os.fsync(out.fileno())
                digest=h.digest();path=root/pack_name(digest)
                if os.path.lexists(path):
                    observed=stamp(path);checked=checked_packs.get(digest.hex())
                    if checked is not None and observed==checked[1]:actual=digest if checked[0]else None
                    else:
                        try:actual,observed=digest_file(path,MAX_SEGMENT,check)
                        except(OSError,ValueError):actual=None
                    if actual!=digest:
                        need(stamp(path)==observed,'container changed before retained replacement')
                        os.rename(path,path.with_name(path.name+'.previous-'+uuid.uuid4().hex));os.replace(name,path)
                    else:os.unlink(name)
                else:os.replace(name,path)
                _sync_directory(root)
                created.append(str(path));packs.append((digest,offset))
                for source,route in locations:available[(source.content_key,source.size)]=route
            finally:
                if os.path.lexists(name):os.unlink(name)
        # Remap only live segments, so removed/replaced inputs do not pin an
        # ever-growing segment table. Old physical files are not deleted.
        used=sorted({available[k]>>56 for k in sources});remap={old:new for new,old in enumerate(used)}
        packs=[packs[n]for n in used]
        routes=lambda source:0 if source is None else(remap[available[(source.content_key,source.size)]>>56]<<56)|(available[(source.content_key,source.size)]&OFFSET_MASK)
        index=Index(key_bytes,current.digest,packs,[(routes(a),routes(b))for a,b in current.rows])
        need(bool(packs),'no FEX products to pack')
        encoded=encode_index(index);decode_index(encoded,key_bytes,current.digest,current.rows)
        ledger=b''.join(LEDGER_RECORD.pack(digest,size,(remap[route>>56]<<56)|(route&OFFSET_MASK))for(digest,size),route in available.items()if(digest,size)in sources)
        ledger_sha=sha(ledger).hex();ledger_path=root/('container-records-'+ledger_sha+'.bin')
        if not ledger_path.exists():_publish_bytes(root,ledger_path,ledger,check)
        else:need(read(ledger_path,MAX_LEDGER)[0]==ledger,'existing container ledger differs')
        need(stamp(root/'directory.bin')==current.pin,'FEX directory changed before container publication')
        pack_pins=[dict(state=stamp(root/pack_name(digest)),sha256=digest.hex())for digest,size in packs]
        check();_publish_bytes(root,index_file,encoded,check)
        saved=dict(schema=1,key=key,directory_sha256=current.full_digest,index=product(index_file),packs=pack_pins,ledger=dict(state=stamp(ledger_path),sha256=ledger_sha))
        _publish_bytes(root,root/MEMO,json.dumps(saved,sort_keys=True).encode()+b'\n',check)
        return dict(status='packed',packs=len(packs),copied_bytes=copied,source_reads=reads,index_rewritten=True,compacted=compacted,segment_target_bytes=target,created=created,index_bytes=len(encoded),cleaned_pending=cleaned,recovered_routes=recovered_routes)

def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--generation',type=Path,required=True);ap.add_argument('--key',required=True);a=ap.parse_args()
    print(json.dumps(prepare(a.generation,key=a.key),sort_keys=True))
if __name__=='__main__':main()
