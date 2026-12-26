"""CPU-only hook after the original launcher's image/Metal preparation.

Development authority is explicit. This never creates/selects a save, starts
FEX, changes restart codes, or implements a second supervisor.
"""
from contextlib import ExitStack
from pathlib import Path
from bbcpu_compile_schedule import maximum_jobs
import hashlib,json,os,plistlib,re,selectors,shutil,signal,stat,struct,subprocess,sys,tempfile,time,uuid

PRIVATE=(Path('/private/tmp'),Path('/Users/Shared/BloodEchoesDevelopment'))
RUNTIME_EXPORT_HOST='bbcpu-deps/lib/libbbgpu.dylib'
SCAN_SCRATCH=frozenset({
    'all.txt','functions.tsv','calls.tsv','slots.tsv','strings.tsv','entries.tsv',
    'imports.tsv','compilation-functions.tsv','continuation-prefixes.tsv','continuation-frames.tsv',
})
def need(value,reason):
    if not value:raise ValueError(reason)
def owned(path,directory=False):
    p=Path(path).absolute();s=p.lstat()
    need(p==p.resolve(strict=True) and s.st_uid in(0,os.getuid()) and not s.st_mode&0o022 and
         (stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode)),'untrusted CPU component input: '+str(p))
    return p
def sha(path):
    with path.open('rb')as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def state(path):
    p=owned(path);s=p.stat()
    return [str(p),s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]
def read(path):
    p=owned(path);need(p.stat().st_size<=4*1024*1024,'CPU descriptor budget exceeded')
    return json.loads(p.read_bytes())
def publish(path,value):
    if path.exists():shutil.copyfile(owned(path),path.with_name(path.stem+'-previous-'+uuid.uuid4().hex+'.json'))
    fd,name=tempfile.mkstemp(prefix=path.name+'-',dir=path.parent)
    with os.fdopen(fd,'w')as stream:json.dump(value,stream,sort_keys=True);stream.write('\n')
    os.replace(name,path)
def stream_cpu_command(argv,*,environment,log,timeout):
    """Stream full diagnostics to disk; return bounded completion events only.

    Both CPU callers consume only `done`. Legitimate whole-game diagnostics
    must not abort preparation merely for exceeding a cumulative stdout cap.
    """
    process=subprocess.Popen(list(map(str,argv)),env=environment,stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,start_new_session=True)
    selector=selectors.DefaultSelector();selector.register(process.stdout,selectors.EVENT_READ)
    started=time.monotonic();output=bytearray();pending=bytearray()
    def consume(line):
        if line.startswith(b'{'):
            event=json.loads(line)
            if event.get('event')=='compile-progress':
                print('CPU preparation progress: '+json.dumps(event),flush=True)
            if event.get('event')=='done':
                output.extend(line+b'\n');need(len(output)<=1024*1024,'CPU completion output bound')
    try:
        with log.open('wb')as trace:
            while selector.get_map():
                if time.monotonic()-started>timeout:raise TimeoutError('CPU preparation deadline; completed objects retained')
                for key,_ in selector.select(.25):
                    raw=os.read(key.fd,65536)
                    if not raw:selector.unregister(key.fileobj);continue
                    trace.write(raw);trace.flush();pending.extend(raw)
                    need(len(pending)<=1024*1024,'CPU preparation line bound')
                    while b'\n'in pending:
                        line,_,rest=pending.partition(b'\n');pending=bytearray(rest)
                        consume(line)
            if pending:consume(pending)
            code=process.wait(timeout=5)
        return subprocess.CompletedProcess(argv,code,output.decode(errors='replace'),'')
    finally:
        selector.close();process.stdout.close()
        # Only this new preparation process group, never a game/supervisor.
        try:os.killpg(process.pid,signal.SIGTERM)
        except ProcessLookupError:pass
        try:process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait()
def private(path):
    p=owned(path,True);need(any(p.is_relative_to(root)and p!=root for root in PRIVATE),'bbcpu development authority must stay isolated')
    return p
def role(root,row):
    rel=Path(row['path']);need(not rel.is_absolute()and rel.parts and not set(rel.parts)&{'..','.'},'invalid CPU component role')
    p=owned(root/rel);need(p.is_relative_to(root)and sha(p)==row['sha256'],'CPU component bytes changed: '+str(rel));return p
def component(stage,runtime_profile=None,*,export_host_pins=None):
    stage=private(stage)if runtime_profile is None else runtime_profile.bundle.stage
    if runtime_profile is not None:
        from launcher_runtime_profile import code_bytes
        from fex_component import formal_bbcpu_roles
        formal_bbcpu_roles(stage,runtime_profile.bundle.native,lambda name,want,limit:code_bytes(runtime_profile.code(stage/name),limit=limit,expected=want)[0])
    info=stage.parents[2]/'Contents/Info.plist'
    if runtime_profile is None and info.is_file():need(plistlib.loads(info.read_bytes()).get('CFBundleIdentifier')!='io.github.bbport.optimized','bbcpu component is development-only')
    doc=read(stage/'BBCPU-COMPONENT.json')
    need(doc.get('schema')in(1,2) and doc.get('development_only')is (runtime_profile is None) and doc.get('backend')=='bbcpu','unsupported CPU component')
    native=read(stage/'NATIVE-METAL.json')
    need(native.get('game_runtime')=='arm64'and native.get('production')is (runtime_profile is not None) and native.get('cpu_backends')==['fex','bbcpu'],'explicit independent CPU capabilities required')
    paths={name:role(stage,doc[name])for name in('cpu','preparer','scanner','generator','abi')}
    dependencies=doc.get('runtime_dependencies',{})
    need(isinstance(dependencies,dict)and len(dependencies)<=64,'bounded CPU dependency closure required')
    runtime_export=doc.get('runtime_image_export')==1
    if runtime_export:
        need(RUNTIME_EXPORT_HOST in dependencies,'runtime CPU export host missing')
    for name,digest in dependencies.items():
        pin_host=runtime_export and name==RUNTIME_EXPORT_HOST and export_host_pins is not None
        before=state(stage/name)if pin_host else None
        path=role(stage,dict(path=name,sha256=digest))
        if before is not None:
            need(state(path)==before,'runtime CPU export host changed during admission')
            export_host_pins.append((before,digest))
    frozen=native.get('frozen_runtime',{})
    need(isinstance(frozen,dict)and all(frozen.get(doc[name]['path'])==doc[name]['sha256']for name in('cpu','preparer','scanner','generator','abi'))and
         all(frozen.get(name)==digest for name,digest in dependencies.items()),'CPU component differs from selected native package roles')
    headers=doc.get('dependency_headers',{})
    need(isinstance(headers,dict)and len(headers)<=128,'bounded CPU header closure required')
    for name,digest in headers.items():role(stage,dict(path=name,sha256=digest))
    need(paths['scanner'].name=='bbcpu-scan'and paths['generator'].name=='bbrecomp'and paths['scanner'].parent==paths['generator'].parent,'selected CPU tools must match producer roles')
    # New kits describe bundle-local paths. Older kits also froze this same
    # closure, but recorded their original QA application location; prefer the
    # verified local copy after a package move rather than reopening that app.
    schema=doc['schema'];local_kit=stage/'bbcpu-producer'
    if schema==2:
        relative=Path(doc['producer_root'])
        need(relative==Path('bbcpu-producer'),'invalid bundle CPU producer root')
        kit=private(stage/relative)if runtime_profile is None else owned(stage/relative,True)
    else:kit=private(local_kit if local_kit.is_dir()else doc['producer_root'])
    files=doc['producer_files']
    need(isinstance(files,dict)and 0<len(files)<=256,'bounded producer source closure required')
    for name,digest in files.items():role(kit,dict(path=name,sha256=digest))
    entry=doc['producer_entry'];need(entry in files,'producer entry is not frozen')
    paths['producer']=kit/entry
    toolchain=dict(doc['toolchain']);includes=[]
    if schema==2:need(toolchain.get('includes')==['bbcpu-headers']and bool(headers),'invalid bundle CPU include root')
    for name in toolchain.get('includes',[]):
        relative=Path(name)
        if schema==2:
            need(relative==Path('bbcpu-headers')and bool(headers),'invalid bundle CPU include root')
            include=owned(stage/relative,True)
        elif relative.name=='bbcpu-headers'and headers:
            include=owned(stage/'bbcpu-headers',True)
        else:include=owned(relative,True)
        if schema==2 or(relative.name=='bbcpu-headers'and headers):
            need(all(Path(name).is_relative_to('bbcpu-headers')for name in headers),'CPU headers outside bundle include root')
        includes.append(str(include))
    toolchain['includes']=includes
    return dict(doc,toolchain=toolchain),paths
def option(arguments,name,required=True):
    positions=[i for i,value in enumerate(arguments)if value==name]
    need(len(positions)<=1 and(not positions or positions[0]+1<len(arguments)),'ambiguous original CPU option: '+name)
    need(bool(positions)or not required,'missing original CPU option: '+name)
    return owned(arguments[positions[0]+1])if positions else None
def _input_registration(register,paths):
    """Register these few selected sources, not the entire resource tree.

    File identity/ctime changes trigger a real digest. Rewriting a small patch
    file with identical bytes must not launch another native exporter.
    Runtime admission still verifies the actual final mapped code.
    """
    try:old=read(register)
    except(OSError,ValueError):old={}
    if not isinstance(old,dict):old={}
    rows={};pins=[]
    for path in paths:
        before=state(path);saved=old.get(str(path))
        value=saved.get('sha256')if isinstance(saved,dict)and saved.get('state')==before else None
        if not isinstance(value,str)or len(value)!=64:value=sha(path)
        need(state(path)==before,'CPU source changed during registration')
        rows[str(path)]=dict(state=before,sha256=value);pins.append(before)
    return pins,[[str(path),rows[str(path)]['sha256']]for path in paths],old,rows

def registered_inputs(root,paths):
    """Retain the original FEX caller's published two-value registration."""
    register=root/'input-register.json'
    pins,inputs,old,rows=_input_registration(register,paths)
    if rows!=old:publish(register,rows)
    return pins,inputs

def export_index(root,inputs,context):
    payload=json.dumps(dict(inputs=inputs,context=context),sort_keys=True,separators=(',',':'))
    return root/(hashlib.sha256(payload.encode()).hexdigest()+'.json')

def ready_export(root,inputs,context,names):
    try:
        record=read(export_index(root,inputs,context))
        if not isinstance(record,dict) or record.get('schema')!=1:
            return None
        if record.get('semantic_inputs')!=inputs or record.get('context')!=context:
            return None
        directory=Path(record['directory'])
        if (directory.parent==root and len(directory.name)==32
            and all(c in '0123456789abcdef'for c in directory.name)
            and [state(directory/name)for name in names]==record.get('products')):
            return record
    except(OSError,ValueError,KeyError,TypeError):
        pass
    return None

def prior_exporter(old,relative,current_path,digest):
    # The legacy register contains at most one previous bundle's preparer.
    # Its path is only a lookup hint, never opened or used to execute code.
    suffix=('Contents','Resources','bbport',*Path(relative).parts)
    paths=[]
    for name,row in old.items():
        path=Path(name)
        if (path.is_absolute() and '..' not in path.parts and str(path)==name
            and path!=current_path and path.parts[-len(suffix):]==suffix
            and len(path.parts)>len(suffix) and path.parts[-len(suffix)-1].endswith('.app')
            and isinstance(row,dict) and row.get('sha256')==digest):
            paths.append(name)
    return paths[0] if len(paths)==1 else None

def export_context(arguments,environment,mode):
    keys=('BB_ARM_RESOURCE_HOOKS','BB_ARM_EXTRA_HEAPS','BB_ARM_EXTRA_HEAPS_FRESH',
          'BB_ARM_PACKED_VENEERS',
          'BB_GAME_MENU','BB_ARM_PAYLOAD_GATE','BB_ARM_RESOURCE_FAST','BB_ARM_RESOURCE_LEAF',
          'BB_STUTTER_AUDIT','BB_FREE_CHECK','BB_LABEL_TRAP','BB_GUEST_HOOK_TRAPS',
          'BB_DEV_WORLD_WARPER_DIR','BB_ARM_ALLOCATION_AUDIT','BB_NET_BACKEND')
    # The original launcher recreates app0/mod views and carries user/timeout
    # argv. Those are provenance, not compiler input identity. Real boot/ELF/
    # patch/startup bytes and the actual installer executable are registered
    # above; runtime still verifies the final image after all installers.
    return dict(schema=2,mode=mode,flags={key:environment[key]for key in keys if key in environment})
def cpu_preparation_environment(environment):
    """Keep actual GPU/HLE setup, without warming pipelines before guest entry.

    CPU export/translation never submits guest draws. Its short-lived GPU peer
    still supplies real capabilities, symbols and mapping exclusions, but must
    not load/rebuild/serialize the game pipeline inventory a second time. The
    caller's runtime environment and persistent preparation artifacts stay intact.
    """
    child={key:value for key,value in environment.items()if not any(word in key.upper()for word in('TOKEN','CREDENTIAL','SECRET','KEYCHAIN'))and key not in('BB_AUTH_FILE','BB_NET_AUTH_FILE')}
    child.update(BB_PIPELINE_CACHE='0',BB_MTL_PERSIST_WARM_ARCHIVE='0',BB_MTL_RELEASE_WARM_ARCHIVE='1')
    return child
def discard_generation_scratch(products,artifact,effective,report,started):
    """After a producer exit, remove only its fresh, published generation scratch."""
    if report.get('reused_ready') is not False:
        return
    generation=artifact.parent
    if (artifact.name!='artifact' or generation.parent!=products/'generations'
        or re.fullmatch(r'[0-9a-f]{64}-[0-9a-f]{32}',generation.name) is None):
        return
    try:
        counters=report['counters'];units=report['generated_units']
        need(type(units) is int and 0<units<=8192 and counters['generator_processes']==2
             and counters['preprocessor_processes']==units,'complete scratch producer required')
        # Anchor every unlink to the opened directory. Unknown paths and links
        # are refused before removing anything, and later additions are left.
        with ExitStack() as stack:
            def open_directory(path,parent=None):
                fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
                stack.callback(os.close,fd)
                info=os.fstat(fd)
                need(info.st_uid==os.getuid() and not info.st_mode&0o022,'unowned scratch folder')
                return fd,info

            products_fd,_=open_directory(owned(products,True))
            generations_fd,_=open_directory('generations',products_fd)
            stage_fd,stage=open_directory(generation.name,generations_fd)
            need(stat.S_IMODE(stage.st_mode)==0o700 and getattr(stage,'st_birthtime',0)>=started,
                 'scratch generation predates this invocation')
            folders=('gen','preprocessed','scan')
            need(set(os.listdir(stage_fd))=={'artifact','link.dependencies',*folders}
                 and stat.S_ISREG(os.stat('link.dependencies',dir_fd=stage_fd,follow_symlinks=False).st_mode),
                 'unknown generation outputs')
            artifact_fd,_=open_directory('artifact',stage_fd)
            library=os.stat('librecomp.dylib',dir_fd=artifact_fd,follow_symlinks=False)
            elf=os.stat('effective.elf',dir_fd=artifact_fd,follow_symlinks=False)
            need(stat.S_ISREG(library.st_mode) and library.st_size==report['library_bytes']
                 and stat.S_ISREG(elf.st_mode) and elf.st_size==owned(effective/'effective.elf').stat().st_size,
                 'published library or effective ELF changed before scratch cleanup')
            descriptor=read(effective/'effective-input.json')
            hex_fields=(report['header_contract_sha256'],report['effective_identity'],
                        descriptor['effective_elf_sha256'],report['library_sha256'])
            need(descriptor['effective_identity']==report['effective_identity']
                 and all(re.fullmatch(r'[0-9a-f]{64}',v) for v in hex_fields),'scratch receipt identity')
            expected=struct.pack('<8sQQ32s32s32s32s',b'BBAOT005',5,0x0100000c,*map(bytes.fromhex,hex_fields))
            receipt=os.open('bbcpu.aot-receipt',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=artifact_fd)
            with os.fdopen(receipt,'rb') as stream:
                need(stat.S_ISREG(os.fstat(stream.fileno()).st_mode)
                     and stream.read(len(expected)+1)==expected,'scratch receipt absent or changed')
            scratch={}
            for name in folders:
                fd,_=open_directory(name,stage_fd)
                maximum={'gen':units,'preprocessed':units*2,'scan':len(SCAN_SCRATCH)}[name]
                files={}
                with os.scandir(fd) as entries:
                    for entry in entries:
                        leaf=entry.stat(follow_symlinks=False)
                        need(len(files)<maximum and stat.S_ISREG(leaf.st_mode)
                             and leaf.st_uid==os.getuid() and leaf.st_nlink==1,'unknown scratch file')
                        files[entry.name]=leaf
                scratch[name]=(fd,files)
            generated=scratch['gen'][1]
            need(len(generated)==units and all(re.fullmatch(r'recomp(?:_[0-9a-f]{5,16})?\.c',name) for name in generated),
                 'unknown generated C output')
            preprocessed={name[:-2]+suffix for name in generated for suffix in ('.i','.d')}
            need(scratch['preprocessed'][1].keys()==preprocessed and scratch['scan'][1].keys()<=SCAN_SCRATCH,
                 'unknown preprocessed or scanner output')
            for name,(fd,files) in scratch.items():
                for leaf,original in files.items():
                    current=os.stat(leaf,dir_fd=fd,follow_symlinks=False)
                    if current==original and current.st_ctime_ns==original.st_ctime_ns:
                        os.unlink(leaf,dir_fd=fd)
                opened=os.fstat(fd)
                current=os.stat(name,dir_fd=stage_fd,follow_symlinks=False)
                if (current.st_dev,current.st_ino)==(opened.st_dev,opened.st_ino):
                    os.rmdir(name,dir_fd=stage_fd)
    except (OSError,KeyError,TypeError,ValueError):
        # The producer has already published its verified result. A failed
        # cleanup leaves scratch evidence and must not turn that into a miss.
        pass

def prepare(executable,arguments,environment,*,stage,project,runner=subprocess.run,runtime_profile=None):
    started=time.monotonic();env=dict(environment)
    jobs=env.pop('BB_CPU_COMPILE_JOBS','auto')
    maximum_jobs(jobs)
    need(env.get('BB_CPU_BACKEND','fex')=='bbcpu','bbcpu hook requires the selected CPU')
    export_host_pins=[]
    doc,paths=component(stage,runtime_profile,export_host_pins=export_host_pins);stage=Path(stage)
    # Original script arguments already select the effective linked image and
    # patches. Reuse its eboot.elf output; never parse/copy the game again.
    boot=owned(arguments[0]);elf=owned(boot.parent/'eboot.elf');patch=option(arguments,'--patches');startup=option(arguments,'--startup',False)
    data=private(env['BB_DATA_DIR'])if runtime_profile is None else runtime_profile.data_root
    project=private(project)if runtime_profile is None else runtime_profile.work_root
    if runtime_profile is None:
        need(data.is_relative_to(project/'state')and boot.is_relative_to(data/'out'),'CPU preparation escaped original isolated launch data')
    else:
        need(Path(env['BB_DATA_DIR'])==data and elf==data/'out/eboot.elf'and boot.is_relative_to(data/'out'),'formal BBCPU original input roles mismatch')
        runtime_profile.cpu(paths['cpu']);runtime_profile.cpu(paths['preparer'])
    root=data/'bbcpu-preparation';root.mkdir(mode=0o700,exist_ok=True);owned(root,True)
    effective=root/'effective';effective.mkdir(mode=0o700,exist_ok=True);owned(effective,True)
    register=effective/'input-register.json'
    pins,legacy_inputs,previous,current=_input_registration(register,(boot,elf,patch,*([startup]if startup else[]),paths['preparer']))
    preparer=doc['preparer']
    need(legacy_inputs[-1][1]==preparer['sha256'],'registered CPU preparer differs from admitted component')
    portable=doc['schema']==2
    semantic_inputs=[*legacy_inputs[:-1],['bundle:'+preparer['path'],preparer['sha256']]]if portable else legacy_inputs
    context=export_context(arguments,env,doc.get('runtime_image_export',0))
    if export_host_pins:
        # Formal native admission binds the preparer's actual Mach-O load edge
        # to this frozen role. Its admitted bytes govern export scheduling only.
        # The producer still keys objects on actual preprocessed content.
        (host_pin,host_digest),=export_host_pins
        pins.append(host_pin)
        context['runtime_host_sha256']=host_digest
    product_names=('effective.elf','pointers.txt','effective-input.json',*(('analysis/effective.elf',)if doc.get('runtime_image_export')==1 else()))
    index=export_index(effective,semantic_inputs,context)
    record=ready_export(effective,semantic_inputs,context,product_names)
    if record is None and portable:
        record=ready_export(effective,legacy_inputs,context,product_names)
        if record is None:
            old_path=prior_exporter(previous,preparer['path'],paths['preparer'],preparer['sha256'])
            if old_path is not None:
                old_inputs=[*legacy_inputs[:-1],[old_path,preparer['sha256']]]
                record=ready_export(effective,old_inputs,context,product_names)
        if record is not None:
            # Migrate before replacing the previous path hint. Both the real
            # output pins and the original compiler context must still match.
            need([state(Path(row[0]))for row in pins]==pins,'effective CPU sources changed before selection')
            publish(index,dict(record,semantic_inputs=semantic_inputs))
    if current!=previous:publish(register,current)
    selected=Path(record['directory'])if record is not None else None
    if export_host_pins:
        need(state(Path(host_pin[0]))==host_pin,'runtime CPU export host changed before selection')
    safe={k:v for k,v in env.items()if not k.startswith(('BB_','BBCPU_','DYLD_'))};safe.update(PYTHONDONTWRITEBYTECODE='1',PYTHONNOUSERSITE='1')
    def run(argv,tag,environment=None):
        # A serial full-game first build can exceed an hour. This is a bounded
        # preparation deadline, independent from the short live-game QA budget.
        log=root/(tag+'-'+uuid.uuid4().hex+'.log')
        if tag=='static-library'and runner is subprocess.run:
            result=stream_cpu_command(argv,environment=safe,log=log,timeout=7200)
        else:
            result=runner(list(map(str,argv)),env=environment or safe,capture_output=True,text=True,timeout=7200 if tag=='static-library'else 3600)
            log.write_text(result.stdout+result.stderr)
        need(result.returncode==0,'bbcpu '+tag+' failed; isolated diagnostic: '+str(log))
        return result.stdout
    exported=selected is None
    if selected is None:
        selected=effective/uuid.uuid4().hex
        if doc.get('runtime_image_export')==1:
            # The same host installs its actual native resource/heap/menu hooks
            # and exits before guest entry. Keep original arguments/semantics;
            # no second frontend, guest run, or authenticated network request.
            export_env=cpu_preparation_environment(env);export_env.pop('BB_RECOMP_LIB',None)
            export_env.update(BB_CPU_EXPORT_ROOT=str(selected),BB_CPU_EXPORT_ELF=str(elf),BB_CPU_STATIC_PATCH_AUDIT='0',BB_CPU_STATIC_PATCH_AUDIT_ONLY='0')
            run([paths['preparer'],*arguments],'effective-code',export_env)
        else:
            argv=[paths['preparer'],'--boot',boot,'--elf',elf,'--patches',patch,'--out',selected]
            if startup:argv+=['--startup',startup]
            run(argv,'effective-code')
        need([state(Path(row[0]))for row in pins]==pins,'effective CPU sources changed during preparation')
        publish(index,dict(schema=1,inputs=pins,semantic_inputs=semantic_inputs,context=context,
            provenance_arguments=list(map(str,arguments)),directory=str(selected),products=[state(selected/name)for name in product_names]))
    toolchain=doc['toolchain']
    products=root/'products';products.mkdir(mode=0o700,exist_ok=True);owned(products,True)
    argv=[sys.executable,paths['producer'],'--effective',selected,'--work',products,'--tools',paths['scanner'].parent,'--abi',paths['abi'],'--jobs',jobs]
    if runtime_profile is not None:argv+=['--formal-code-root',stage,'--formal-data-root',data]
    for name in('compiler','linker','sdk'):argv+=['--'+name,toolchain[name]]
    roots={str(Path(path).resolve(strict=True))for path in toolchain['dependency_roots']}
    # Admit the final relocated tool closure as well as the explicit original
    # compiler roots. These directories come only from verified component roles.
    roots.update(str((stage/name).parent)for name in doc.get('runtime_dependencies',{}))
    for path in sorted(roots):argv+=['--dependency-root',path]
    for path in toolchain.get('includes',[]):argv+=['--include',path]
    producer_started=time.time()
    events=[json.loads(line)for line in run(argv,'static-library').splitlines()if line.startswith('{')]
    done=[row for row in events if row.get('event')=='done'];need(len(done)==1,'missing CPU producer completion')
    report=done[0];artifact=private(report['artifact'])if runtime_profile is None else owned(report['artifact'],True);need(artifact.is_relative_to(root/'products'),'CPU artifact escaped isolated work')
    env['BB_RECOMP_LIB']=str(owned(artifact/'librecomp.dylib'))
    discard_generation_scratch(products,artifact,selected,report,producer_started)
    # CPU C++ admission still checks actual effective image, ABI, bytes and a
    # pinned fd. This scheduling result is not permission to bypass it.
    return str(paths['cpu']),env,dict(backend='bbcpu',default_execution='static',effective_exported=exported,seconds=time.monotonic()-started,producer=report)
