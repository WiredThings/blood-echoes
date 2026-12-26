"""Private, bounded decoded GCN source products, never native import authority.

The caller proves its current source container and SFO through the original
read-only leaf verifier, or reads/hashes them before lookup. Compiler binaries,
native receipts, nonce/cohort and specialization do
not belong to this pure decoder stage. Only original successful extractions
publish; corrupt rows miss locally and a damaged database stays preserved.
"""
from pathlib import Path
import ast,collections,hashlib,json,os,re,sqlite3,stat,time

MAX_DATABASE=128*1024*1024
MAX_HEADER=65536
MAX_CODE=512*1024
MAX_ROWS=100000
MAX_LIVE_PAYLOAD=128*1024*1024
SCHEMA='CREATE TABLE sources (id INTEGER PRIMARY KEY, key TEXT NOT NULL, sha TEXT NOT NULL, header BLOB NOT NULL, code BLOB NOT NULL)'

def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(value):return hashlib.sha256(encoded(value)).hexdigest()

def _syntax(value):
    """Stable runtime syntax across bundled 3.11 and host 3.12 readers."""
    if isinstance(value,ast.AST):
        fields=[]
        for name,item in ast.iter_fields(value):
            if name=='type_params'and not item:continue
            if name=='body'and isinstance(value,(ast.FunctionDef,ast.ClassDef))and item and isinstance(item[0],ast.Expr)and isinstance(item[0].value,ast.Constant)and isinstance(item[0].value.value,str):item=item[1:]
            fields.append([name,_syntax(item)])
        return [type(value).__name__,fields]
    if isinstance(value,list):return [_syntax(item)for item in value]
    if isinstance(value,bytes):return dict(bytes=value.hex())
    return value

def _source_candidates(inputs,entry,records,proof):
    """The SAME unique BinaryInfo predicate for other code already scanned.

    This emits original owned GCN, never metadata guessed from a program hash.
    Duplicate/ambiguous records and oversized code remain ordinary misses.
    """
    if len(records)>MAX_ROWS:return
    keys=collections.Counter((r.get('program_hash'),r.get('code_sha256'),r.get('code_offset'))for r in records if r.get('code_prefix_verified')is True)
    for row in records:
        key=(row.get('program_hash'),row.get('code_sha256'),row.get('code_offset'))
        if row.get('code_prefix_verified')is not True or keys[key]!=1:continue
        at=row.get('code_offset');size=row.get('code_bytes')
        if type(at)is not int or type(size)is not int or not 0<size<=MAX_CODE or not 0<=at<=len(entry)or size>len(entry)-at:continue
        code=bytes(entry[at:at+size]);selected=dict(inputs,program_hash=key[0],code_sha256=key[1],code_offset=at)
        source=dict(proof,code_offset=at,code_bytes=size,code_sha256=key[1])
        from game_module_inputs import _validate_source_product
        try:_validate_source_product(code,source,selected)
        except(ValueError,TypeError,KeyError):continue
        yield selected,code,source

def decoder_identity():
    """Actual decoder functions, not launcher/queue/reporting implementation.

    The original SELF reader has its own frozen support closure. All other
    functions below operate on the already-hashed bytes without code loading.
    """
    base=Path(__file__).resolve().parent
    selected={
        'game_module_inputs.py':('need','_decode_source','_validate_source_product','_source_product_inputs'),
        'module_source_products.py':('_source_candidates',),
        'game_shader_catalog.py':('CatalogError','require','span','unpack','bounded_zlib','dcx','reverse','bnd4','entry_data','orb_metadata','game_identity'),
        'gnm_shader_metadata.py':('HeaderError','require','checked_elf')}
    sources={}
    for name,wanted in selected.items():
        tree=ast.parse((base/name).read_text());nodes={n.name:n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        sources[name]={key:_syntax(nodes[key])for key in wanted}
    loader=base.parent/'vendor/blood_echoes/loader'
    from game_shader_catalog import LIMIT
    from game_module_inputs import MAX_CODE as bound
    support={name:hashlib.sha256((loader/name).read_bytes()).hexdigest()for name in('prepare.py','game_check.py')}
    return digest(dict(schema=2,functions=sources,SELF_loader=support,container_limit=LIMIT,code_limit=bound))

class SourceProducts:
    def __init__(self,root,check=lambda:None,*,parser=None,source_root=None,source_current=None):
        self.check=check;self.parser=decoder_identity()if parser is None else parser;self.db=None;self.path=None;self.pin=None;self.count=0;self.pending=0
        self.source_root=Path(source_root).absolute()if source_root is not None else None;self.source_current=source_current
        self.containers=collections.OrderedDict();self.container_bytes=0;self.container_peak=0;self.container_decodes=0;self.container_hits=0
        self.hits=0;self.misses=0;self.published=0;self.rejected=0;self.decoded=0;self.decode_seconds=0.;self.read_seconds=0.;self.source_reads=0;self.source_read_attempts=0;self.source_bytes=0;self.unavailable=None;self.bounded_skips=0;self.existing_products=0
        try:
            if not isinstance(self.parser,str)or not re.fullmatch('[0-9a-f]{64}',self.parser):raise ValueError('actual decoder identity')
            check();root=Path(root).absolute();root.mkdir(mode=0o700,exist_ok=True)
            s=root.lstat()
            if root!=root.resolve(strict=True)or not stat.S_ISDIR(s.st_mode)or s.st_uid!=os.getuid()or s.st_mode&0o077:raise ValueError('private source product root')
            self.path=root/'source-v1.sqlite'
            for suffix in ('','-journal','-wal','-shm'):
                p=Path(str(self.path)+suffix)
                if os.path.lexists(p):self._plain(p)
            fd=os.open(self.path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
            try:
                opened=os.fstat(fd);self.pin=(opened.st_dev,opened.st_ino)
                self._current()
                self.db=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=2)
                self._current()
                self.db.execute('PRAGMA trusted_schema=OFF');self.db.execute('PRAGMA mmap_size=0');self.db.execute('PRAGMA temp_store=FILE');self.db.execute('PRAGMA cache_size=-512')
                self.db.execute('PRAGMA journal_mode=DELETE')
                page=self.db.execute('PRAGMA page_size').fetchone()[0];self.db.execute('PRAGMA max_page_count='+str(MAX_DATABASE//page))
                self.db.execute(SCHEMA.replace('CREATE TABLE','CREATE TABLE IF NOT EXISTS',1))
                self.db.execute('CREATE INDEX IF NOT EXISTS sources_key ON sources(key,id)');self.db.commit()
                if self.db.execute("SELECT sql FROM sqlite_master WHERE type='table'").fetchall()!=[(SCHEMA,)]:raise ValueError('source product format')
                self.count=self.db.execute('SELECT COUNT(*) FROM sources').fetchone()[0]
                if self.count>MAX_ROWS:raise ValueError('source product row budget')
            finally:os.close(fd)
        except(OSError,ValueError,sqlite3.DatabaseError)as error:self._disable(error)

    def _plain(self,path):
        s=path.lstat()
        if path!=path.resolve(strict=True)or not stat.S_ISREG(s.st_mode)or s.st_uid!=os.getuid()or s.st_nlink!=1 or s.st_mode&0o077 or not 0<=s.st_size<=MAX_DATABASE:raise ValueError('plain bounded source product file')
        return s

    def _current(self):
        s=self._plain(self.path)
        if (s.st_dev,s.st_ino)!=self.pin:raise ValueError('source product database replaced')
        return s

    def _disable(self,error):
        self.unavailable=type(error).__name__;self.rejected+=1;self.close()

    def source_read(self,size):self.source_reads+=1;self.source_bytes+=size

    def container(self,raw,reference,decode,parse):
        """Bounded preparation-process-only reuse of already hashed input bytes."""
        key=(reference['sha256'],len(raw))
        if key in self.containers:
            value=self.containers.pop(key);self.containers[key]=value;self.container_hits+=1;return value
        # Capacity planning only: the original DCX reader still validates the
        # entire header, stream and actual output size. Evict before decoding
        # so two large retained containers need not overlap in this cache.
        hint=int.from_bytes(raw[28:32],'big')if len(raw)>=36 and raw[:4]==b'DCX\0'else MAX_LIVE_PAYLOAD
        while self.containers and(self.container_bytes+hint>MAX_LIVE_PAYLOAD or len(self.containers)>=4):
            _,old=self.containers.popitem(last=False);self.container_bytes-=len(old[0])
        self.check();payload=decode(raw);binder=parse(payload);self.container_decodes+=1
        if len(payload)<=MAX_LIVE_PAYLOAD:
            while self.containers and(self.container_bytes+len(payload)>MAX_LIVE_PAYLOAD or len(self.containers)>=4):
                _,old=self.containers.popitem(last=False);self.container_bytes-=len(old[0])
            self.containers[key]=(payload,binder);self.container_bytes+=len(payload);self.container_peak=max(self.container_peak,self.container_bytes)
        return payload,binder

    def get(self,inputs,*,verify=None):
        self.check();started=time.monotonic()
        try:
            if self.db is not None:
                self._current();key=digest(dict(parser=self.parser,inputs=inputs))
                for expected,raw,code in self.db.execute('SELECT sha,header,code FROM sources WHERE key=? AND length(header)<=? AND length(code)<=? ORDER BY id DESC LIMIT 4',(key,MAX_HEADER,MAX_CODE)):
                    if not isinstance(raw,bytes)or not isinstance(code,bytes)or hashlib.sha256(raw+code).hexdigest()!=expected:self.rejected+=1;continue
                    try:
                        header=json.loads(raw)
                        if set(header)!={'schema','parser','inputs','proof'}or type(header['schema'])is not int or header['schema']!=1 or header['parser']!=self.parser or header['inputs']!=inputs:raise ValueError('source product binding')
                        from game_module_inputs import _validate_source_product
                        value=_validate_source_product(code,header['proof'],inputs)
                        if verify is not None and not verify(header['proof']):continue
                        self._current();self.hits+=1;return value
                    except(ValueError,TypeError,KeyError):self.rejected+=1
        except(OSError,ValueError,sqlite3.DatabaseError)as error:self._disable(error)
        finally:self.read_seconds+=time.monotonic()-started
        self.misses+=1;return None

    def put(self,inputs,code,proof,*,commit=True):
        self.check()
        if self.db is None:return False
        from game_module_inputs import _validate_source_product
        _validate_source_product(code,proof,inputs)
        raw=encoded(dict(schema=1,parser=self.parser,inputs=inputs,proof=proof))
        try:
            self._current();key=digest(dict(parser=self.parser,inputs=inputs));expected=hashlib.sha256(raw+code).hexdigest()
            # A single damaged row must not republish all its healthy siblings
            # when the original decoder necessarily scans their shared entry.
            for old_sha,old_header,old_code in self.db.execute('SELECT sha,header,code FROM sources WHERE key=? AND length(header)<=? AND length(code)<=? ORDER BY id DESC LIMIT 4',(key,MAX_HEADER,MAX_CODE)):
                if old_sha==expected and old_header==raw and old_code==code:
                    self.existing_products+=1;return True
            if len(raw)>MAX_HEADER or self.count>=MAX_ROWS or self._current().st_size+len(raw)+len(code)+65536>MAX_DATABASE:
                self.bounded_skips+=1;return False
            self.db.execute('INSERT INTO sources(key,sha,header,code) VALUES(?,?,?,?)',(key,expected,raw,code))
            self.count+=1;self.pending+=1
            if commit:self._commit()
            self._current();return True
        except(OSError,ValueError,sqlite3.DatabaseError)as error:self._disable(error);return False

    def _commit(self):
        self.db.commit();self._current();self.published+=self.pending;self.pending=0

    def publish_entry(self,inputs,entry,records,proof):
        """One bounded transaction per original entry; interrupted work rolls back."""
        if self.db is None:return False
        selected=False
        try:
            for candidate,code,source in _source_candidates(inputs,entry,records,proof):
                if self.put(candidate,code,source,commit=False)and candidate==inputs:selected=True
                if self.db is None:return False
            self.check();self._commit();return selected
        except(OSError,ValueError,sqlite3.DatabaseError)as error:self._disable(error);return False

    def report(self):
        return dict(hits=self.hits,misses=self.misses,published=self.published,rejected=self.rejected,decoded=self.decoded,decode_seconds=self.decode_seconds,
            lookup_seconds=self.read_seconds,source_read_attempts=self.source_read_attempts,source_files_verified=self.source_reads,source_bytes_verified=self.source_bytes,unavailable=self.unavailable,
            bounded_skips=self.bounded_skips,existing_products=self.existing_products,container_decodes=self.container_decodes,
            container_reuses=self.container_hits,peak_retained_payload_bytes=self.container_peak,compiler_independent=True,native_artifact_authority=False)

    def close(self):
        if self.db is not None:self.db.close();self.db=None
        self.count-=self.pending;self.pending=0
        self.containers.clear();self.container_bytes=0
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
