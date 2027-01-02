"""Bounded Darwin change-journal hints. Uncertainty always requests a full check.

No daemon, background watcher, or disk cache authority. FullHistory overlap is
remembered explicitly; only identical already-seen events may be deduplicated.
The native query lives in a timeout-bounded child and releases its CF objects.
"""
from pathlib import Path
import base64,hashlib,json,os,stat,subprocess,sys,zlib
# Do not churn an atomic receipt for the handful of volume-wide event IDs
# consumed by two back-to-back validations. This only gates persistence.
CODE_REFRESH_DISTANCE=65536
# Existing checkpoints may need several seconds of FullHistory replay.
# Leave room for process startup, synchronous flush and cleanup.
REPLAY_SECONDS=6
MAX_ROOTS=16
MAX_EVENTS=100000
MAX_MESSAGE=1024*1024
# Two real clone passes report 57,702 distinct events for 28,851 existing
# readonly files: 16.9 MB JSON, but 0.4 MB losslessly compressed. Bound the
# decoded working set separately from the unchanged 1 MiB wire/hint budget.
MAX_PATH_BYTES=32*1024*1024
MAX_EVENT_JSON_BYTES=40*1024*1024


def event_rows(token):
    """Read old rows or the exact same rows in a bounded lossless envelope."""
    if not isinstance(token,dict)or type(token.get('schema'))is not int or token['schema']not in(1,2):raise ValueError('journal event schema')
    rows=token.get('events')
    if token['schema']==2:
        if not isinstance(rows,dict)or set(rows)!={'encoding','count','bytes','sha256','data'}or rows['encoding']!='zlib-json-rows-v1':raise ValueError('journal event envelope')
        count=rows['count'];size=rows['bytes'];sha=rows['sha256'];data=rows['data']
        if type(count)is not int or not 0<=count<=MAX_EVENTS or type(size)is not int or not 2<=size<=MAX_EVENT_JSON_BYTES:raise ValueError('journal decoded event budget')
        if not isinstance(sha,str)or len(sha)!=64 or any(c not in'0123456789abcdef'for c in sha)or not isinstance(data,str)or len(data)>MAX_MESSAGE:raise ValueError('journal encoded event budget')
        compressed=base64.b64decode(data,validate=True);decoder=zlib.decompressobj()
        try:raw=decoder.decompress(compressed,size+1)
        except zlib.error as error:raise ValueError('journal event compression')from error
        if len(raw)!=size or not decoder.eof or decoder.unconsumed_tail or decoder.unused_data or hashlib.sha256(raw).hexdigest()!=sha:raise ValueError('journal event integrity')
        rows=json.loads(raw)
        if not isinstance(rows,list)or len(rows)!=count:raise ValueError('journal decoded event count')
    if not isinstance(rows,list)or len(rows)>MAX_EVENTS:raise ValueError('journal event count budget')
    if any(not isinstance(row,list)or len(row)!=4 or any(type(v)is not int for v in row[:3])or row[1]<=0 or not isinstance(row[3],str)or len(os.fsencode(row[3]))>16384 for row in rows):raise ValueError('journal event row')
    if sum(len(os.fsencode(row[3]))for row in rows)>MAX_PATH_BYTES:raise ValueError('journal total path budget')
    return rows


def stored_events(events):
    """No filtering, ordering change, cursor advance, or event deduplication."""
    event_rows(dict(schema=1,events=events))
    raw=json.dumps(events,separators=(',',':')).encode()
    if len(raw)>MAX_EVENT_JSON_BYTES:raise ValueError('journal decoded event budget')
    if len(raw)<=16384:return 1,events
    value=dict(encoding='zlib-json-rows-v1',count=len(events),bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),data=base64.b64encode(zlib.compress(raw)).decode('ascii'))
    if len(json.dumps(value,separators=(',',':')).encode())>MAX_MESSAGE:raise ValueError('journal encoded event budget')
    return 2,value


def stream_roots(devices):
    """Watch the same union once; retain EVERY root's independent pin below.

    A device-relative FSEvents stream accepts one path. An already selected
    ancestor on the SAME device covers its descendants, so extra streams for
    those descendants only replay the same history. Siblings and nested mount
    points on another device still need separate streams.
    """
    paths=sorted(devices)
    return [name for name in paths if not any(name!=parent and devices[name]==devices[parent]and Path(name).is_relative_to(parent)for parent in paths)]


def query(roots,previous=None,*,code_roots=False):
    try:
        if type(code_roots)is not bool:return None
        request=json.dumps(dict(roots=[str(Path(p).absolute())for p in roots],previous=previous,code_roots=code_roots),separators=(',',':')).encode()
        if len(request)>MAX_MESSAGE:return None
        env={k:v for k,v in os.environ.items()if not k.startswith(('BB_','DYLD_'))}
        result=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--native-query'],
            input=request,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=(REPLAY_SECONDS+3 if previous is not None else 5),env=env)
        if result.returncode or len(result.stdout)>MAX_MESSAGE:return None
        value=json.loads(result.stdout)
        if type(value.get('schema'))is not int or value['schema']not in(1,2)or value.get('complete')is not True or value.get('code_roots',False)is not code_roots:return None
        if value['schema']==2:event_rows(value)
        return value
    except(OSError,ValueError,TypeError,zlib.error,subprocess.TimeoutExpired):return None


def unchanged(token,roots,*,code_roots=False,renewal=None):
    if not isinstance(token,dict):return False
    value=query(roots,token,code_roots=code_roots)
    if value is None or value.get('unchanged')is not True:return False
    if renewal is not None and code_roots:
        # Only a clean replay from this exact code registration can supply
        # a replacement. Keep the original token intact until all checks close.
        anchor=checkpoint(value)
        if (anchor is not None and anchor['code_roots'] is True
            and token.get('code_roots') is True and anchor['pins']==token.get('pins')
            and type(token.get('cursor'))is int and value['cursor']==token['cursor']
            and anchor['cursor']-token['cursor']>=CODE_REFRESH_DISTANCE):
            renewal.update(anchor)
    return True


def checkpoint(token):
    """Compact a SUCCESSFULLY VALIDATED query, never skip pending events.

    The native watermark is sampled before ANY stream starts. FullHistory and
    FlushSync must complete for EVERY root. Keep ALL exact overlap: FullHistory
    may replay an older block even after its IDs precede the new cursor. Only
    identical already-seen events may be deduplicated, never unknown old IDs.
    Callers may use this token only after validating all reported changes.
    """
    if not isinstance(token,dict)or type(token.get('schema'))is not int or token['schema']not in(1,2)or token.get('complete')is not True:return None
    if not isinstance(token.get('pins'),dict)or type(token.get('code_roots',False))is not bool:return None
    cursor=token.get('cursor');next_cursor=token.get('next_cursor')
    if type(cursor)is not int or type(next_cursor)is not int or not 0<cursor<=next_cursor<2**64-1:return None
    try:event_rows(token)
    except(OSError,ValueError,TypeError,zlib.error):return None
    return dict(schema=token['schema'],complete=True,pins=token['pins'],cursor=next_cursor,
        events=token['events'],code_roots=token.get('code_roots',False),
        **({'root_mtimes':token['root_mtimes']} if 'root_mtimes'in token else {}))


def _native(roots,previous,*,code_roots=False):
    import ctypes as C,time
    if sys.platform!='darwin' or type(code_roots)is not bool or not isinstance(roots,list)or not 0<len(roots)<=MAX_ROOTS:raise ValueError('journal roots')
    cf=C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    fs=C.CDLL('/System/Library/Frameworks/CoreServices.framework/Frameworks/FSEvents.framework/FSEvents')
    callback_type=C.CFUNCTYPE(None,C.c_void_p,C.c_void_p,C.c_size_t,C.c_void_p,C.POINTER(C.c_uint32),C.POINTER(C.c_uint64))
    definitions=[(cf,'CFStringCreateWithCString',[C.c_void_p,C.c_char_p,C.c_uint32],C.c_void_p),
      (cf,'CFStringGetCString',[C.c_void_p,C.c_char_p,C.c_long,C.c_uint32],C.c_bool),
      (cf,'CFUUIDCreateString',[C.c_void_p,C.c_void_p],C.c_void_p),
      (cf,'CFArrayCreate',[C.c_void_p,C.POINTER(C.c_void_p),C.c_long,C.c_void_p],C.c_void_p),
      (cf,'CFRelease',[C.c_void_p],None),(cf,'CFRunLoopGetCurrent',[],C.c_void_p),
      (cf,'CFRunLoopRunInMode',[C.c_void_p,C.c_double,C.c_bool],C.c_int),
      (fs,'FSEventsGetCurrentEventId',[],C.c_uint64),
      (fs,'FSEventsCopyUUIDForDevice',[C.c_int],C.c_void_p),
      (fs,'FSEventStreamCreateRelativeToDevice',[C.c_void_p,callback_type,C.c_void_p,C.c_int,C.c_void_p,C.c_uint64,C.c_double,C.c_uint32],C.c_void_p),
      (fs,'FSEventStreamScheduleWithRunLoop',[C.c_void_p,C.c_void_p,C.c_void_p],None),
      (fs,'FSEventStreamStart',[C.c_void_p],C.c_bool),
      (fs,'FSEventStreamFlushSync',[C.c_void_p],None),
      (fs,'FSEventStreamStop',[C.c_void_p],None),
      (fs,'FSEventStreamInvalidate',[C.c_void_p],None),
      (fs,'FSEventStreamRelease',[C.c_void_p],None)]
    for lib,name,args,result in definitions:
        func=getattr(lib,name);func.argtypes=args;func.restype=result
    groups={};pins={};root_mtimes={}
    for name in sorted(set(roots)):
        p=Path(name).absolute();s=p.lstat()
        owners=(0,os.getuid())if code_roots else(os.getuid(),)
        if p!=p.resolve(strict=True)or not stat.S_ISDIR(s.st_mode)or s.st_uid not in owners or(code_roots and s.st_mode&0o022):raise ValueError('journal canonical owned root')
        root_mtimes[name]=s.st_mtime_ns
        mount=p
        while not os.path.ismount(mount):mount=mount.parent
        uuid=fs.FSEventsCopyUUIDForDevice(s.st_dev)
        if not uuid:raise ValueError('journal volume UUID unavailable')
        text=None
        try:
            text=cf.CFUUIDCreateString(None,uuid);buf=C.create_string_buffer(128)
            if not text or not cf.CFStringGetCString(text,buf,len(buf),0x08000100):raise ValueError('journal UUID')
            volume=buf.value.decode('ascii')
        finally:
            if text:cf.CFRelease(text)
            cf.CFRelease(uuid)
        pins[name]=[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,volume,str(mount)]
        groups.setdefault((s.st_dev,name),[]).append('/'+str(p.relative_to(mount)))
    if previous is not None:
        if previous.get('code_roots',False)is not code_roots:raise ValueError('journal root policy changed')
        if type(previous.get('schema'))is not int or previous['schema']not in(1,2)or previous.get('pins')!=pins:raise ValueError('journal roots/volume changed')
        cursor=previous['cursor'];known=event_rows(previous)
        if type(cursor)is not int or not 0<cursor<2**64-1:raise ValueError('journal checkpoint')
    else:cursor=int(fs.FSEventsGetCurrentEventId());known=[]
    watermark=int(fs.FSEventsGetCurrentEventId())
    if cursor<=0 or watermark<cursor:raise ValueError('journal cursor reset')
    events=[];unsafe=False;event_bytes=0
    mode=cf.CFStringCreateWithCString(None,b'kCFRunLoopDefaultMode',0x08000100)
    if not mode:raise ValueError('journal runloop mode')
    streams=[]
    def callback_for(device,state):
        def callback(_stream,_context,count,paths,flags,ids):
            nonlocal unsafe,event_bytes
            try:
                if count>MAX_EVENTS:raise ValueError('journal event batch budget')
                names_=C.cast(paths,C.POINTER(C.c_char_p))
                for i in range(count):
                    flag=int(flags[i])
                    if flag&0x10:state['history']=True;continue
                    # Includes coalesced/dropped/wrapped/root/mount/unmount.
                    if flag&0xef:unsafe=True
                    raw=names_[i]
                    if raw is None or len(raw)>16384:raise ValueError('journal path budget')
                    event_bytes+=len(raw)
                    if event_bytes>MAX_PATH_BYTES:raise ValueError('journal total path budget')
                    if len(events)>=MAX_EVENTS:raise ValueError('journal event count budget')
                    events.append([int(device),int(ids[i]),flag,os.fsdecode(raw)])
            except BaseException:unsafe=True
        return callback_type(callback)
    try:
        watched=set(stream_roots({name:pin[0]for name,pin in pins.items()}))
        for (device,_root),names in groups.items():
            # Keep the original one-path device streams and every root pin.
            # Start ALL streams before waiting so independent history replay
            # does not serialize one daemon round trip per sibling directory.
            if _root not in watched:continue
            state=dict(history=False,strings=[],array=None,stream=None,started=False)
            streams.append(state)
            state['callback']=callback_for(device,state)
            for name in names:
                value=cf.CFStringCreateWithCString(None,os.fsencode(name),0x08000100)
                if not value:raise ValueError('journal path CFString')
                state['strings'].append(value)
            values=(C.c_void_p*len(state['strings']))(*state['strings'])
            state['array']=cf.CFArrayCreate(None,values,len(state['strings']),None)
            if not state['array']:raise ValueError('journal path array')
            # FileEvents | WatchRoot | NoDefer | FullHistory. Never IgnoreSelf.
            stream=fs.FSEventStreamCreateRelativeToDevice(None,state['callback'],None,device,state['array'],cursor,.01,0x96)
            state['stream']=stream
            if not stream:raise ValueError('journal stream unavailable')
            fs.FSEventStreamScheduleWithRunLoop(stream,cf.CFRunLoopGetCurrent(),mode)
            state['started']=bool(fs.FSEventStreamStart(stream))
            if not state['started']:raise ValueError('journal stream refused')
        deadline=time.monotonic()+(REPLAY_SECONDS if previous is not None else 2)
        while not all(state['history']for state in streams)and time.monotonic()<deadline:
            if unsafe:raise ValueError('journal continuity unavailable')
            cf.CFRunLoopRunInMode(mode,.02,True)
        if not all(state['history']for state in streams):raise ValueError('journal history incomplete')
        # Each stream must still flush synchronously, after its own FullHistory.
        # Keep every callback alive until ALL streams have stopped; flushing one
        # stream may dispatch another stream's pending events on this run loop.
        for state in streams:
            fs.FSEventStreamFlushSync(state['stream'])
            if unsafe:raise ValueError('journal continuity unavailable')
    finally:
        for state in reversed(streams):
            stream=state['stream']
            if stream:
                if state['started']:fs.FSEventStreamStop(stream)
                fs.FSEventStreamInvalidate(stream);fs.FSEventStreamRelease(stream)
            if state['array']:cf.CFRelease(state['array'])
            for value in state['strings']:cf.CFRelease(value)
        cf.CFRelease(mode)
    # Exact overlap events only. New/changed events at older IDs are NOT ignored.
    old={json.dumps(row,separators=(',',':'))for row in known}
    clean=previous is not None and all(json.dumps(row,separators=(',',':'))in old for row in events)
    # A burst of writes can delay a directory event past FlushSync. Veto
    # a clean result contradicted by a root change. Equal mtimes prove nothing.
    if clean and any(previous.get('root_mtimes',root_mtimes).get(root)!=stamp
                     for root,stamp in root_mtimes.items()):
        raise ValueError('directory changed without a matching journal event')
    schema,events=stored_events(events)
    return dict(schema=schema,complete=True,pins=pins,cursor=cursor,events=events,root_mtimes=root_mtimes,
        unchanged=clean,code_roots=code_roots,next_cursor=watermark)


if __name__=='__main__':
    try:
        if sys.argv[1:]!=['--native-query']:raise ValueError('native-only query')
        raw=sys.stdin.buffer.read(MAX_MESSAGE+1)
        if len(raw)>MAX_MESSAGE:raise ValueError('query budget')
        request=json.loads(raw);result=_native(request['roots'],request['previous'],code_roots=request.get('code_roots',False))
        raw=json.dumps(result,separators=(',',':')).encode()
        if len(raw)>MAX_MESSAGE:raise ValueError('response budget')
        sys.stdout.buffer.write(raw)
    except Exception:raise SystemExit(65)
