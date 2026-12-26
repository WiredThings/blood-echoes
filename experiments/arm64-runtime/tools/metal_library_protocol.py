"""Metal request, receipt and actual compiler/SDK protocol.

The scheduler consumes this role and the completed artifact's own proof.
Request discovery, batching, retention and container publication live in the
producer. Package admission still binds both actual source files.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import tempfile
import time


RECIPE='bb-metal-local-aot-v1'
INVARIANT_RECIPE='bb-metal-local-aot-invariant-v1'
LIBRARY_RECIPE='bb-metal-local-library-v2'
HEX=re.compile(r'^[0-9a-f]{64}$')
SOURCE_MAX=1024*1024
LIBRARY_MAX=32*1024*1024
AIR_MAX=64*1024*1024
JSON_MAX=16*1024
LOG_MAX=1024*1024
STAGE_TIMEOUT=60.0
REQUEST_FIELDS={'schema','key','cohort','source_sha256','entry','language','math_mode','math_fp32','recipe'}
LIBRARY_REQUEST_FIELDS=REQUEST_FIELDS-{'entry'}
INVARIANT_REQUEST_FIELDS=REQUEST_FIELDS|{'preserve_invariance'}


class Refused(RuntimeError):pass

class Stopped(Refused):pass

class BudgetExpired(Stopped):pass

def macos_xcrun(*args):return ['/usr/bin/xcrun','--sdk','macosx',*args]

def digest(data):return hashlib.sha256(data).hexdigest()

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode('utf-8')

def derive_key(request):
    fields=[request[k]for k in (('recipe','cohort','source_sha256','language','math_mode','math_fp32') if request.get('schema')==2 else ('recipe','cohort','source_sha256','entry','language','math_mode','math_fp32'))]
    if request.get('schema')==3:fields.append('preserve-invariance=1')
    encoded=b''.join(str(len(value.encode('utf-8'))).encode()+b':'+value.encode('utf-8')for value in fields)
    return digest(encoded)

def _identity(st):return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns

def regular_bytes(path,maximum,*,owned=True,request_pin=None):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
    try:
        before=os.fstat(fd)
        links=1 if request_pin is None else request_pin[2]
        if not stat.S_ISREG(before.st_mode)or before.st_nlink!=links or(owned and before.st_uid!=os.getuid()):raise Refused('unowned, linked or nonregular file')
        if request_pin is not None and(before.st_dev,before.st_ino)!=request_pin[:2]:raise Refused('request inode changed after inventory')
        if not 0<=before.st_size<=maximum:raise Refused('file exceeds bounded size')
        chunks=[];remaining=maximum+1
        while remaining:
            part=os.read(fd,min(remaining,1024*1024))
            if not part:break
            chunks.append(part);remaining-=len(part)
        data=b''.join(chunks)
        end=os.fstat(fd)
        if len(data)>maximum or _identity(before)!=_identity(end)or before.st_nlink!=end.st_nlink:raise Refused('input changed or exceeds bounded size')
        return data
    finally:os.close(fd)

def _pairs(pairs):
    out={}
    for key,value in pairs:
        if key in out:raise Refused('duplicate JSON field')
        out[key]=value
    return out

def read_json(path,*,request_pin=None):
    try:return json.loads(regular_bytes(path,JSON_MAX,request_pin=request_pin).decode('utf-8'),object_pairs_hook=_pairs,parse_constant=lambda value:(_ for _ in ()).throw(Refused('nonfinite JSON')))
    except(UnicodeError,json.JSONDecodeError)as error:raise Refused('invalid UTF-8/JSON')from error

def load_request(folder,key,cohort,*,pins=None):
    pin=lambda suffix:None if pins is None else pins[key+suffix]
    request=read_json(folder/(key+'.json'),request_pin=pin('.json'))
    if type(request)is not dict or type(request.get('schema'))is not int or request['schema']not in(1,2,3):raise Refused('unsupported request schema')
    fields={1:REQUEST_FIELDS,2:LIBRARY_REQUEST_FIELDS,3:INVARIANT_REQUEST_FIELDS}[request['schema']]
    if set(request)!=fields:raise Refused('request fields do not match schema')
    if any(type(request[k])is not str for k in fields-{'schema','preserve_invariance'}):raise Refused('request field type mismatch')
    if request['schema']==3 and (type(request['preserve_invariance'])is not bool or not request['preserve_invariance']):raise Refused('invariant recipe requires explicit true')
    if request['key']!=key or request['cohort']!=cohort or not HEX.fullmatch(request['source_sha256']):raise Refused('request key/cohort/source identity mismatch')
    if request['schema']in(1,3):
        recipe=INVARIANT_RECIPE if request['schema']==3 else RECIPE
        if request['recipe']!=recipe or request['language']!='metal3.1' or request['math_mode']not in('safe','relaxed')or request['math_fp32']!='fast':raise Refused('unsupported fixed compile recipe')
        entry=request['entry']
        if not entry or len(entry.encode('utf-8'))>256 or '\0'in entry:raise Refused('invalid entry name')
    else:
        if request['recipe']!=LIBRARY_RECIPE or request['language']not in {'metal1.0','metal1.1','metal1.2','metal2.0','metal2.1','metal2.2','metal2.3','metal2.4','metal3.0','metal3.1','metal3.2','metal4.0','metal4.1'} or request['math_mode']not in('safe','relaxed','fast')or request['math_fp32']not in('fast','precise'):raise Refused('unsupported complete library recipe')
    if derive_key(request)!=key:raise Refused('recomputed request key mismatch')
    source=regular_bytes(folder/(key+'.metal'),SOURCE_MAX,request_pin=pin('.metal'))
    try:source.decode('utf-8')
    except UnicodeError as error:raise Refused('source is not UTF-8')from error
    if b'\0'in source or digest(source)!=request['source_sha256']:raise Refused('source digest/content mismatch')
    return request,source

def expected_receipt(request,build_id,library):
    return dict(request,build_id=build_id,library_sha256=digest(library),library_bytes=len(library))

_METAL_VERSION=re.compile(r'(Apple metal version [^\n]+\nTarget: [^\n]+\nThread model: [^\n]+\nInstalledDir: )((?:/private)?/var/run/com\.apple\.security\.cryptexd/mnt/com\.apple\.MobileAsset\.MetalToolchain-v([0-9]+(?:\.[0-9]+)+)\.[A-Za-z0-9]{6,64})(/Metal\.xctoolchain/usr/metal/current/bin)')

def stable_metal_version(version,*,selected=None):
    """Only the evidenced cryptex random mount suffix is location, not code.

    All other version/target/asset-version text stays in compatibility. Unknown
    formats stay byte-exact. Live selection is still pinned by the registration;
    historical manifests are compared only AFTER their original digest is checked.
    """
    match=_METAL_VERSION.fullmatch(version)
    if match is None:return version
    if selected is not None:
        mount=Path(match[2]).resolve(strict=True)
        if not Path(selected).resolve(strict=True).is_relative_to(mount/'Metal.xctoolchain'):
            raise Refused('Metal InstalledDir differs from actual selected toolchain')
        directory=Path(match[2]+match[4]).resolve(strict=True)
        if not directory.is_relative_to(mount/'Metal.xctoolchain')or not directory.is_dir():
            raise Refused('Metal InstalledDir is outside selected toolchain')
    return match[1]+'<MetalToolchain-v'+match[3]+'>/Metal.xctoolchain/usr/metal/current/bin'

def stable_build_manifest(manifest):
    # Round-trip, retaining EVERY unknown field. No compiler/SDK/options fields
    # are dropped; only the single recognized metal version location is changed.
    result=json.loads(canonical(manifest))
    if result.get('schema')==2 and isinstance(result.get('tools'),dict):
        metal=result['tools'].get('metal')
        if isinstance(metal,dict)and isinstance(metal.get('version'),str):
            metal['version']=stable_metal_version(metal['version'])
    return result

class FixedRunner:
    def __init__(self,private_tmp):self.tmp=private_tmp
    def run(self,argv,timeout,guard,*,cwd=None,outputs=()):
        guard.check(preflight=True)
        # Deliberately do not inherit DEVELOPER_DIR, TOOLCHAINS, DYLD_*, or shell options.
        env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','HOME':str(self.tmp),'TMPDIR':str(self.tmp)+'/'}
        log=tempfile.TemporaryFile(dir=self.tmp);proc=None;started=time.monotonic()
        try:
            proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                  cwd=cwd,env=env,shell=False,start_new_session=True)
            while proc.poll()is None:
                guard.check()
                if time.monotonic()-started>timeout:raise Stopped('bounded compiler/tool query timeout')
                if os.fstat(log.fileno()).st_size>LOG_MAX:raise Stopped('tool output limit exceeded')
                for path,limit in outputs:
                    if os.path.lexists(path):
                        row=Path(path).lstat()
                        if not stat.S_ISREG(row.st_mode)or row.st_uid!=os.getuid()or row.st_nlink!=1 or not 0<=row.st_size<=limit:raise Stopped('compiler output size/type limit exceeded')
                # Wait wakes immediately on exit; timeout preserves the existing
                # at-most-0.1s supervision cadence for a still-running child.
                try:proc.wait(timeout=.1)
                except subprocess.TimeoutExpired:pass
            guard.check()
            if proc.returncode:
                # Compiler diagnostics can quote private MSL. Retain only a bounded
                # private tail below artifacts; summary/stdout contain its path only.
                size=os.fstat(log.fileno()).st_size;log.seek(max(0,size-2048))
                tail=log.read(2048)or b'<empty tool output>\n'
                fd,name=tempfile.mkstemp(prefix='failed-tool-',suffix='.log',dir=self.tmp)
                try:
                    with os.fdopen(fd,'wb')as diagnostic:diagnostic.write(tail);diagnostic.flush();os.fsync(diagnostic.fileno())
                except BaseException:
                    try:os.unlink(name)
                    except OSError:pass
                    raise
                raise Refused('fixed tool command failed: '+str(proc.returncode)+'; private diagnostic tail: '+name)
            if os.fstat(log.fileno()).st_size>LOG_MAX:raise Refused('tool output limit exceeded')
            # A short-lived command can exit between periodic samples. Check its
            # final outputs too, before any successful return is observable.
            for path,limit in outputs:
                if os.path.lexists(path):
                    row=Path(path).lstat()
                    if not stat.S_ISREG(row.st_mode)or row.st_uid!=os.getuid()or row.st_nlink!=1 or not 0<=row.st_size<=limit:raise Stopped('compiler output size/type limit exceeded')
            log.seek(0);return log.read(LOG_MAX+1)
        finally:
            if proc is not None and proc.poll()is None:
                os.killpg(proc.pid,signal.SIGTERM)
                # The unchanged launcher escalates an unresponsive game after
                # three seconds. Reap compiler children within that interval.
                try:proc.wait(timeout=.75)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait(timeout=.75)
            log.close()

def _session_stat(st):
    # atime may change during legitimate reads; every mutation-sensitive field stays.
    return [st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns]

def tool_fingerprint(path):
    path=Path(path).resolve(strict=True)
    before=path.stat()
    if not stat.S_ISREG(before.st_mode)or before.st_mode&0o022:raise Refused('tool binary must be regular and not group/world writable')
    with path.open('rb')as stream:sha=hashlib.file_digest(stream,'sha256').hexdigest()
    if _session_stat(before)!=_session_stat(path.stat()):raise Refused('tool binary changed while hashing')
    return dict(path=str(path),sha256=sha,stat=list(_identity(before)),session_stat=_session_stat(before))

class NativeToolchain:
    def __init__(self,runner,*,fingerprint=tool_fingerprint):self.runner=runner;self.fingerprint=fingerprint;self.registration=None
    def configure_registration(self,root):
        if isinstance(self.runner,FixedRunner):
            from tool_environment_registration import Registration
            self.registration=Registration(root)
    def registration_work(self):
        return dict(self.registration.stats)if self.registration is not None else {}
    def sdk_identity(self,guard):
        guard.check(preflight=True)
        raw=self.runner.run(macos_xcrun('--show-sdk-path'),10,guard).decode().strip()
        if not raw.startswith('/')or '\n'in raw:raise Refused('invalid selected SDK path')
        selected=Path(raw);sdk=selected.resolve(strict=True)
        if not sdk.is_dir():raise Refused('selected SDK is not a directory')
        pins={str(selected):_session_stat(selected.lstat()),str(sdk):_session_stat(sdk.stat())};files={}
        for name in ('SDKSettings.json','SDKSettings.plist'):
            p=sdk/name
            if not p.exists():continue
            before=p.lstat()
            if before.st_uid not in(0,os.getuid())or before.st_mode&0o022:raise Refused('untrusted SDK identity file')
            blob=regular_bytes(p,1024*1024,owned=False)
            if not blob or _session_stat(before)!=_session_stat(p.lstat()):raise Refused('SDK identity changed during read')
            files[name]=dict(sha256=digest(blob),bytes=len(blob));pins[str(p)]=_session_stat(before)
        if not files:raise Refused('missing SDK identity files')
        return dict(schema=1,metadata=files),dict(selected=str(selected),canonical=str(sdk),pins=pins)
    def identify(self,guard):
        if self.registration is not None:
            reused=self.registration.load(self,guard)
            if reused is not None:return reused
        result=self._identify_full(guard)
        if self.registration is not None:self.registration.save(self,guard)
        return result
    def _identify_full(self,guard):
        tools={};versions={}
        for name in('metal','metallib'):
            found=self.runner.run(macos_xcrun('--find',name),10,guard).decode().strip()
            if not found.startswith('/')or '\n'in found:raise Refused('invalid resolved tool path')
            tools[name]=self.fingerprint(found)
            versions[name]=self.runner.run(macos_xcrun(name,'--version'),10,guard).decode('utf-8').strip()
            if not versions[name]or len(versions[name].encode())>4096:raise Refused('empty or oversized tool version')
        build=self.runner.run(['/usr/bin/sw_vers','-buildVersion'],10,guard).decode().strip()
        if not build or len(build.encode())>256:raise Refused('empty or oversized OS build identity')
        tools['xcrun']=self.fingerprint('/usr/bin/xcrun')
        versions['xcrun']=self.runner.run(macos_xcrun('--version'),10,guard).decode().strip()
        if not versions['xcrun']or len(versions['xcrun'].encode())>1024:raise Refused('empty or oversized xcrun version')
        sdk,self.sdk_selection=self.sdk_identity(guard)
        # Keep the full observed version with the actual invocation pins for
        # provenance. Only the random cryptex mount token leaves the product ID.
        tools['metal']['reported_version']=versions['metal']
        versions['metal']=stable_metal_version(versions['metal'],selected=tools['metal']['path'])
        # Paths/stamps only pin this invocation. Real compiler, SDK release
        # metadata and OS define product compatibility; a timestamp touch does
        # not create another product. Old schema1 directories remain intact.
        manifest=dict(schema=2,recipe=RECIPE,tools={name:{'sha256':row['sha256'],'version':versions[name]}for name,row in tools.items()},os_build=build,sdk=sdk)
        self.pins=tools;self.build_manifest=manifest;self.build_id=digest(canonical(manifest))
        return self.build_id,manifest
    def unchanged(self,guard):
        guard.check(preflight=True)
        if self.registration is not None and self.registration.current(self,guard):return
        return self._unchanged_full(guard)
    def _unchanged_full(self,guard):
        guard.check(preflight=True)
        for name in('metal','metallib'):
            found=self.runner.run(macos_xcrun('--find',name),10,guard).decode().strip()
            if str(Path(found).resolve(strict=True))!=self.pins[name]['path']:raise Refused('selected toolchain changed during build')
        for row in self.pins.values():
            if list(_identity(Path(row['path']).stat()))!=row['stat']:raise Refused('tool binary changed during build')
        sdk,selection=self.sdk_identity(guard)
        # sdk_identity rereads and hashes actual version metadata. xattr/time
        # changes do not alter that compile input; location/inode/security
        # changes still refuse this invocation. Full stamps remain provenance
        # in preparation_environment's independent scheduling checks.
        stable=lambda s:dict(selected=s['selected'],canonical=s['canonical'],pins={p:v[:6]for p,v in s['pins'].items()})
        if sdk!=self.build_manifest['sdk']or stable(selection)!=stable(self.sdk_selection):raise Refused('selected SDK changed during build')
    def preparation_environment(self,guard):
        if self.registration is not None and self.registration.current(self,guard):
            return self.registration.active['toolchain']['environment']
        return self._preparation_environment_full(guard)
    def _preparation_environment_full(self,guard):
        # Session invalidation only, never a replacement for artifact/toolchain ID.
        guard.check(preflight=True)
        raw=self.runner.run(macos_xcrun('--show-sdk-path'),10,guard).decode().strip()
        if not raw.startswith('/')or '\n'in raw:raise Refused('invalid selected SDK path')
        selected=Path(raw);sdk=selected.resolve(strict=True)
        if not sdk.is_dir():raise Refused('selected SDK is not a directory')
        pins={str(selected):_session_stat(selected.lstat()),str(sdk):_session_stat(sdk.stat())}
        found=0
        for name in ('SDKSettings.json','SDKSettings.plist'):
            p=sdk/name
            if p.is_file():
                row=p.lstat()
                if not stat.S_ISREG(row.st_mode)or not 0<row.st_size<=1024*1024:raise Refused('invalid SDK identity file')
                pins[str(p)]=_session_stat(row);found+=1
        if not found:raise Refused('missing SDK identity files')
        for rawpath in ('/System/Library/CoreServices/SystemVersion.plist','/usr/bin/sw_vers'):
            p=Path(rawpath);row=p.lstat()
            if not stat.S_ISREG(row.st_mode):raise Refused('invalid OS identity file')
            pins[str(p)]=_session_stat(row)
        os_build=self.runner.run(['/usr/bin/sw_vers','-buildVersion'],10,guard).decode().strip()
        if not os_build or len(os_build.encode())>256 or os_build!=self.build_manifest['os_build']:raise Refused('OS build changed within preparation')
        return dict(sdk_selected=str(selected),sdk=str(sdk),os_build=os_build,pins=pins)
    def compile(self,source,air,library,request,guard):
        self._unchanged_full(guard)
        command=macos_xcrun('metal','-std='+request['language'],
                 '-fmetal-math-mode='+request['math_mode'],'-fmetal-math-fp32-functions='+request['math_fp32'],
                 '-c',str(source),'-o',str(air))
        if request['schema']==3:command.insert(7,'-fpreserve-invariance')
        self.runner.run(command,STAGE_TIMEOUT,guard,cwd=source.parent,outputs=((air,AIR_MAX),))
        row=air.lstat()
        if not stat.S_ISREG(row.st_mode)or row.st_uid!=os.getuid()or row.st_nlink!=1 or not 0<row.st_size<=AIR_MAX:raise Refused('invalid/empty AIR output')
        self.runner.run(macos_xcrun('metallib',str(air),'-o',str(library)),STAGE_TIMEOUT,guard,
                        cwd=source.parent,outputs=((library,LIBRARY_MAX),))
        self._unchanged_full(guard)
