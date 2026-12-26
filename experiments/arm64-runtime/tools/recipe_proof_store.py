"""Recipe proof metadata: indexed completed rows and session-only candidates.

No compiler output or artifact admission. The generic resource parser/store is
unchanged; legacy rows retain their exact schema, parser identity and input SHA.
"""
from pathlib import Path
import fcntl,hashlib,json,os,sqlite3,stat,tempfile,uuid
from resource_parse_products import Products,MAX_ROW,MAX_DATABASE,identity

class _RecipeRows(Products):
    """Indexed exact-key metadata; file size is not a compiler dependency.

    Each selected row retains the original MAX_ROW/hash/schema/input checks.
    SQLite bounds individual returned rows; no whole-file read or full scan.
    Only recipe proofs use this store; original resource products keep their cap.
    """
    def __init__(self,root,parser):
        if not isinstance(parser,str)or len(parser)!=64 or any(c not in '0123456789abcdef'for c in parser):raise ValueError('actual recipe parser identity required')
        root=Path(root).absolute();root.mkdir(mode=0o700,exist_ok=True)
        s=root.lstat()
        if root!=root.resolve(strict=True)or not stat.S_ISDIR(s.st_mode)or s.st_uid!=os.getuid()or s.st_mode&0o022:raise ValueError('owned recipe row root')
        self.path=root/'metadata-v1.sqlite';self.parser=parser;self.db=None
        self.hits=0;self.misses=0;self.published=0;self.rejected=0;self.oversized=0
        for name in('metadata-v1.sqlite','metadata-v1.sqlite-journal','metadata-v1.sqlite-wal','metadata-v1.sqlite-shm'):
            p=root/name
            if os.path.lexists(p):
                s=p.lstat()
                if not stat.S_ISREG(s.st_mode)or s.st_uid!=os.getuid()or s.st_nlink!=1 or s.st_mode&0o022:raise ValueError('private indexed recipe database')
        fd=os.open(self.path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
        try:
            pin=os.fstat(fd)
            if not stat.S_ISREG(pin.st_mode)or pin.st_uid!=os.getuid()or pin.st_nlink!=1 or pin.st_mode&0o022:raise ValueError('recipe database changed before open')
            self.db=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=2)
            self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,MAX_ROW+65536)
            after=self.path.lstat()
            if(pin.st_dev,pin.st_ino)!=(after.st_dev,after.st_ino):raise ValueError('recipe database replaced during open')
            self.db.execute('PRAGMA journal_mode=DELETE');self.db.execute('PRAGMA mmap_size=0')
            self.db.execute('PRAGMA cache_size=-512');self.db.execute('PRAGMA temp_store=FILE')
            self.db.execute('CREATE TABLE IF NOT EXISTS products (id INTEGER PRIMARY KEY, key TEXT NOT NULL, sha TEXT NOT NULL, payload BLOB NOT NULL)')
            self.db.execute('CREATE INDEX IF NOT EXISTS products_key ON products(key,id)');self.db.commit()
        except BaseException:self.close();raise
        finally:os.close(fd)
    def put(self,inputs,value):
        # Repeated identical bytes need no additional permanent SQL row.
        if self.get(inputs)==value:return True
        raw=bytearray()
        for piece in json.JSONEncoder(separators=(',',':'),ensure_ascii=False,allow_nan=False).iterencode(dict(schema=1,parser=self.parser,inputs=inputs,value=value)):
            part=piece.encode()
            if len(raw)+len(part)>MAX_ROW:self.oversized+=1;return False
            raw.extend(part)
        raw=bytes(raw)
        try:
            self.db.execute('INSERT INTO products(key,sha,payload) VALUES(?,?,?)',(self.key(inputs),hashlib.sha256(raw).hexdigest(),raw));self.db.commit()
            self.published+=1;return True
        except sqlite3.DatabaseError:self.rejected+=1;return False


class _LegacyRecipeRows(Products):
    """Bounded original rows, opened without changing the retained old DB."""
    def __init__(self,root,parser):
        self.path=Path(root)/'metadata-v1.sqlite';self.parser=parser;self.db=None
        self.hits=0;self.misses=0;self.published=0;self.rejected=0;self.oversized=0
        if not os.path.lexists(self.path):return
        for suffix in('', '-journal','-wal','-shm'):
            p=self.path.with_name(self.path.name+suffix)
            if not os.path.lexists(p):continue
            s=p.lstat()
            if p!=p.resolve(strict=True)or not stat.S_ISREG(s.st_mode)or s.st_uid!=os.getuid()or s.st_nlink!=1 or s.st_mode&0o022 or s.st_size>MAX_DATABASE:raise ValueError('unsafe retained recipe database')
            if suffix and s.st_size:raise ValueError('retained recipe database has unfinished sidecar')
        before=self.path.stat()
        self.db=sqlite3.connect(self.path.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)
        try:
            self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,MAX_ROW+65536)
            self.db.execute('PRAGMA mmap_size=0');self.db.execute('PRAGMA cache_size=-512')
            after=self.path.stat()
            if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):raise ValueError('retained recipe database changed during open')
        except BaseException:self.close();raise
    def get(self,inputs):return None if self.db is None else super().get(inputs)


class RecipeProducts:
    """One incremental completed index + one disposable session index.

    The old shared metadata database remains read-only, at its original path.
    Completed proofs retain the same row format/key/parse and exact input
    binding. Pending proofs have a private session identity and cannot be read
    by a later process or consume the permanent completed index.
    """
    def __init__(self,root,parser):
        self.durable=None;self.pending=None;self.legacy=None;self.temporary=None;self.lock=None
        self.stats=dict(pending_writes=0,completed_writes=0,write_refusals=0,legacy_hits=0,legacy_unavailable=0,index_recoveries=0,session_closed=False)
        root=Path(root).absolute();root.mkdir(mode=0o700,exist_ok=True)
        s=root.lstat()
        if root!=root.resolve(strict=True)or not stat.S_ISDIR(s.st_mode)or s.st_uid!=os.getuid()or s.st_mode&0o022:raise ValueError('owned canonical recipe product root')
        try:
            self.lock=os.open(root/'.recipe-index.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
            pin=os.fstat(self.lock)
            if not stat.S_ISREG(pin.st_mode)or pin.st_uid!=os.getuid()or pin.st_nlink!=1 or pin.st_mode&0o022:raise ValueError('private recipe index lock')
            fcntl.flock(self.lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
            target=root/'completed-recipe-proofs-v1'
            try:self.durable=_RecipeRows(target,parser)
            except sqlite3.DatabaseError as error:
                # Busy/full/I/O failures are not evidence that valid data is
                # corrupt. Never rename a healthy index after a transient error.
                if getattr(error,'sqlite_errorcode',0)&255 not in(sqlite3.SQLITE_CORRUPT,sqlite3.SQLITE_NOTADB):raise
                # No other modern reader/writer may still use the renamed DB.
                # Preserve corrupt bytes; native preparation remains the fallback.
                fcntl.flock(self.lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                try:
                    paths=[]
                    for name in('metadata-v1.sqlite','metadata-v1.sqlite-journal','metadata-v1.sqlite-wal','metadata-v1.sqlite-shm'):
                        path=target/name
                        if not os.path.lexists(path):continue
                        info=path.lstat()
                        if path!=path.resolve(strict=True)or not stat.S_ISREG(info.st_mode)or info.st_uid!=os.getuid()or info.st_nlink!=1 or info.st_mode&0o022:raise ValueError('private corrupted recipe index')
                        paths.append((path,info.st_dev,info.st_ino,info.st_size))
                    retained=target/('retained-corrupt-'+uuid.uuid4().hex);retained.mkdir(mode=0o700)
                    for path,device,inode,size in paths:
                        info=path.lstat()
                        if(device,inode,size)!=(info.st_dev,info.st_ino,info.st_size):raise ValueError('recipe index changed during retention')
                        os.rename(path,retained/path.name)
                    self.durable=_RecipeRows(target,parser);self.stats['index_recoveries']+=1
                finally:fcntl.flock(self.lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
            self.temporary=tempfile.TemporaryDirectory(prefix='bb-recipe-proofs-')
            self.pending=_RecipeRows(Path(self.temporary.name).resolve(),parser)
            try:self.legacy=_LegacyRecipeRows(root,parser)
            except (OSError,ValueError,sqlite3.DatabaseError):self.stats['legacy_unavailable']+=1
        except BaseException:self.close();raise
    @property
    def db(self):return self.durable.db
    @property
    def path(self):return self.durable.path
    @property
    def parser(self):return self.durable.parser
    def key(self,inputs):return self.durable.key(inputs)
    def candidates(self,key):
        # Exact legacy migration only. Never enumerate parser namespaces or DBs.
        left=4
        for store in(self.durable,self.legacy):
            if store is None or store.db is None:continue
            try:
                for row in store.db.execute('SELECT sha,payload FROM products WHERE key=? AND length(payload)<=? ORDER BY id DESC LIMIT ?',(key,MAX_ROW,left)):
                    yield row;left-=1
                    if not left:return
            except sqlite3.DatabaseError:store.rejected+=1
    def get(self,inputs):
        if 'uncommitted_session'in inputs:return self.pending.get(inputs)
        value=self.durable.get(inputs)
        if value is None and self.legacy is not None:
            value=self.legacy.get(inputs)
            if value is not None:self.stats['legacy_hits']+=1
        return value
    def put(self,inputs,value):
        pending='uncommitted_session'in inputs;store=self.pending if pending else self.durable
        # A current-session candidate is not allowed in the completed index.
        required='pending-real-environment-check'if pending else'actual-worker-and-stable-environment'
        if not isinstance(value,dict)or value.get('native_verification')!=required or value.get('runtime_artifact_authority')is not False:
            self.stats['write_refusals']+=1;return False
        before=store.published;ok=store.put(inputs,value)
        self.stats['pending_writes'if pending else'completed_writes']+=store.published-before
        if not ok:self.stats['write_refusals']+=1
        return ok
    def close(self):
        for store in(self.pending,self.durable,self.legacy):
            if store is not None:store.close()
        if self.temporary is not None:self.temporary.cleanup();self.temporary=None
        if self.lock is not None:os.close(self.lock);self.lock=None
        self.stats['session_closed']=True
