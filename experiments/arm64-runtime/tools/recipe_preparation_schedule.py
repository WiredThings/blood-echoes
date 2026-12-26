"""Per-required-recipe scheduling after actual native verification.

Never fabricates a worker result or changes a native key. Reused recipes are
reported separately; final runtime source/function/descriptor admission remains.
The queue commits a candidate only after its real library-environment check.
"""
from pathlib import Path
import hashlib,json,os,re,sqlite3,stat,uuid
from game_pso_owned_audit import checked_bytes
from game_pso_progress_identity import input_identity
from recipe_proof_store import RecipeProducts as Products
from resource_parse_products import identity as metadata_identity,MAX_ROW
from metal_library_protocol import Refused as LocalRefused,Stopped as LocalStopped

HEX=re.compile(r'[0-9a-f]{64}')
MAX_FILE=128*1024*1024
MAX_TOTAL=256*1024*1024
MAX_FILES=128
# These readers are used by validate_packet/require_geometry/verify_receipt.
# Source discovery and the module producer are not replayed for this proof.
GEOMETRY_PROTOCOLS=('geometry_packet_admission.py','decode_shader_cache.py')
# Only this reviewed extraction may adopt the exact previous geometry reader.
# Unknown readers, changed decoders and changed actual predicates stay misses.
SEPARATED_GEOMETRY_SHA='94f1cc22eb57c4c32c6f66c5a83c0e50e8fde6be8778277aeae840584f9c91fb'
PREVIOUS_GEOMETRY_PROTOCOL=dict(schema=1,kind='owned-geometry-packet-readers',files={
    'game_pso_geometry_adapter.py':'9a6eef31982d737d8d43e5f8cbc80a7120b2c247cd81b201df84a321b4f87c90',
    'complete_geometry_psos.py':'83614719c22fac1ee798daa8581a61c0a3855c172bd12c2d6d2763e97f702716',
    'complete_pipeline_inputs.py':'5484977318f9285bc9cdc2ff3b4e6d4928820f6815fc4ea84da3723ef0faac07',
    'game_module_inputs.py':'a620375e0359f4bfc6cf5277b69c7cc7d405c6b542e1eea7233746fdf33a9df0',
    'game_pso_candidates.py':'1b25b10123361bb530fd12f84b472ba7bc980ecbabb85394ed65888fe0a7351f',
    'decode_shader_cache.py':'28fb8ed74afaeb1adffe466da9a7a92247bea7382f011645988242e0292117d5'})
# Reviewed predecessor readers with the SAME full recipe/native-file admission.
# Only metadata pin publication, exact-key access and the reviewed GS reader
# extraction change. All other protocols must still match individually.
COMPATIBLE_READERS=(
    dict(recipe_preparation_schedule='319f228c70d7364cfb369dbfecdebd5403874e1ed45626f69c390d390071a16f'),
    dict(recipe_preparation_schedule='09446b8845b37e2821a4cd8b4dc5db6bffe9e037683d0011a15c2c9f739cf215'),
    dict(recipe_preparation_schedule='77566c4e94b9f1cd7e3f43c5a0fcb296e20eeb5d67950c917801814e322199cc'))

# The native result predicates were moved BYTE-FOR-BYTE from these reviewed
# queues to game_pso_admission.py. Only these predecessor contracts can cross
# that boundary, after all original file/input/environment checks below. The
# entire queue remains a full-batch dependency. Future queue-only edits no
# longer invalidate independently committed native recipe proofs.
SEPARATED_ADMISSION_SHA='899ff696600127b6e5c6823f95bcea7026c11e9801e6b7e9f3e607dbb174c2a6'
SEPARATED_DOMAINS_SHA='f777c55f6cc58405d42743574bc4b6bfcf0a6de4f64cf5a5d0f6b4d05e8584e9'
PREVIOUS_DOMAINS_SHA='e578b51f84bd35af8f3f664f090c6855835fc4499103a59e9d669cd0568a9ac1'
PREVIOUS_RECIPE_READERS=('4d686a4f7fee2b5b26eec6dbc22d4efaa6b52f24b05f0fb246de7cf2ca93f51f',
    '77566c4e94b9f1cd7e3f43c5a0fcb296e20eeb5d67950c917801814e322199cc')
PREVIOUS_RECIPE_QUEUES=('6d58963cd80a7924e6e45f08080a82b4332fcb022337881f5d738448a81651a3',
    '9bf8b5de81495e5da1059f7914e6e7c6787d959bed308d5fd36c7eee8fd2e5ad')

SEPARATED_BATCH_PREPARE_SHA='3bd2015900fe79c2b4375ae9e82dfea836cf604158e164a03b727890a4474932'
PREVIOUS_BATCH_PREPARE_SHA='fc8618a89574f1635274b952de7fbbced9606164215212a3c63f3e362ef5badd'
PREVIOUS_BATCH_RECIPE_SHA='319f228c70d7364cfb369dbfecdebd5403874e1ed45626f69c390d390071a16f'

def reviewed_recipe_predecessors(code):
    from quick_restart_preparation import recipe_reader_identity
    normalized=recipe_reader_identity(code)
    result=_reviewed_recipe_predecessors(normalized)
    # A reviewed old reader can coexist with the additive storage helper.
    # Probe only this exact admitted alternate, never unrelated tool hashes.
    if normalized!=code:result.extend(_reviewed_recipe_predecessors(code))
    return result

def _reviewed_recipe_predecessors(code):
    from compilation_domains import PSO_RECIPE_PROTOCOLS
    if not isinstance(code,dict)or set(code)!={'schema','kind','files'}or type(code.get('schema'))is not int or code['schema']!=2 or code.get('kind')!='per-recipe-input-protocols':return []
    files=code['files']
    if not isinstance(files,dict)or set(files)!=PSO_RECIPE_PROTOCOLS:return []
    result=[{**code,'files':{**files,**{name+'.py':sha for name,sha in reader.items()}}}for reader in COMPATIBLE_READERS]
    if files.get('prepare_game_psos.py')==SEPARATED_BATCH_PREPARE_SHA:
        result.append({**code,'files':{**files,'prepare_game_psos.py':PREVIOUS_BATCH_PREPARE_SHA,'recipe_preparation_schedule.py':PREVIOUS_BATCH_RECIPE_SHA}})
    if files.get('game_pso_admission.py')!=SEPARATED_ADMISSION_SHA or files.get('compilation_domains.py')!=SEPARATED_DOMAINS_SHA:return result
    for queue in PREVIOUS_RECIPE_QUEUES:
        for reader in PREVIOUS_RECIPE_READERS:
            old={name:sha for name,sha in files.items()if name!='game_pso_admission.py'}
            old.update({'game_pso_queue.py':queue,'compilation_domains.py':PREVIOUS_DOMAINS_SHA,'recipe_preparation_schedule.py':reader})
            result.append({**code,'files':old})
    return result

def need(v,m):
    if not v:raise ValueError(m)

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

def pin(path):
    p=Path(path).absolute();need(p==p.resolve(strict=True),'canonical recipe dependency')
    s=p.lstat();need(stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1
        and not(s.st_mode&0o022)and 0<s.st_size<=MAX_FILE,'owned bounded recipe dependency')
    return [s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]

def input_cache(gpu,raw):
    cache=directory(raw)
    if cache.is_relative_to(gpu/'cache'):return cache
    root=gpu/'automatic-game-inputs'
    need(cache.is_relative_to(root),'recipe cache outside selected GPU')
    parts=cache.relative_to(root).parts
    # The original static-variant producer writes complete native Profile,
    # key, metadata and SPIR-V here. Accept that precise input role, never
    # source snapshots, arbitrary work directories or another GPU root.
    need(len(parts)==3 and HEX.fullmatch(parts[0])and
        re.fullmatch(r'static-variant-[0-9a-f]{64}-[0-9a-f]{12}',parts[1])and
        parts[2]=='pipeline-cache','original static-variant cache role required')
    return cache

def geometry_scope(gpu,unit):
    if 'owned_geometry_pso'not in unit:return None
    adapter=unit['owned_geometry_pso']
    need(type(adapter['schema'])is int and adapter['schema']==1 and
        adapter['input_identity_sha256']==digest(input_identity(unit)),'same indexed geometry input identity')
    root=directory(adapter['cache_root']);auto=gpu/'automatic-game-inputs'
    need(root.parent==auto and HEX.fullmatch(root.name),'selected geometry generation required')
    ref=adapter['packet'];path=Path(ref['path']);base=directory(path.parent)
    need(base.parent==root and re.fullmatch(r'recipe-[0-9a-f]{64}',base.name)and
        path.name==ref['name']=='packet.json','original owned geometry packet role required')
    return base

def geometry_protocol(check):
    values={}
    for name in GEOMETRY_PROTOCOLS:
        check();raw,_=checked_bytes(Path(__file__).parent/name,limit=4*1024*1024,code_owners=(0,os.getuid()))
        values[name]=hashlib.sha256(raw).hexdigest()
    return dict(schema=2,kind='owned-geometry-packet-readers',files=values)

class Recipes:
    def __init__(self,*,context,environment,gpu,artifact,progress,code_identity,check,layout=None,proof_sink=None):
        self.gpu=directory(gpu);self.artifact=directory(artifact);self.check=check
        self.layout=layout;self.geometry_code=None;self.proof_sink=proof_sink
        self.local={k:v for k,v in environment.items()if k.startswith('BB_MTL_LOCAL_AOT_')}
        from quick_restart_preparation import local_selection
        cohort=self.local.get('BB_MTL_LOCAL_AOT_COHORT','')
        need(local_selection(self.local,self.gpu,cohort)is not None,'verified current local selection required')
        self.root=directory(self.local['BB_MTL_LOCAL_AOT_ROOT']);self.cohort=cohort;self.build=self.local['BB_MTL_LOCAL_AOT_BUILD_ID']
        self.requests=directory(self.root/cohort/'requests');self.libraries=directory(self.root/cohort/'artifacts'/self.build)
        need(self.artifact.is_relative_to(self.gpu/'cache'),'selected native artifact scope')
        from quick_restart_preparation import recipe_reader_identity
        self.admitted_code=code_identity
        code_identity=recipe_reader_identity(code_identity)
        self.scope=dict(schema=1,context=context,local=self.local,code=code_identity)
        self.store=Products(directory(progress)/'required-recipe-schedules',digest(code_identity))
        self.session=uuid.uuid4().hex;self.memo={};self.stats=dict(reused=0,published=0,misses=0,refused=0,refreshed=0,compatible_reused=0)
        self.refusal_reasons={}
        self.stats['proof_store']=self.store.stats

    def refused(self,error):
        self.stats['refused']+=1
        # Startup-only bounded explanation; never instrument a game draw or
        # silently turn a proof-publication error into a successful reuse.
        reason=str(error)[:160]
        if reason in self.refusal_reasons or len(self.refusal_reasons)<8:
            self.refusal_reasons[reason]=self.refusal_reasons.get(reason,0)+1

    def input_cache(self,raw):
        return input_cache(self.gpu,raw)

    def geometry_scope(self,unit):
        if 'owned_geometry_pso'in unit:need(self.layout is not None,'current canonical geometry layout required')
        return geometry_scope(self.gpu,unit)

    def geometry_protocol(self):
        if self.geometry_code is None:self.geometry_code=geometry_protocol(self.check)
        return self.geometry_code

    def file_scope(self,path,cache,geometry):
        return(path.is_relative_to(self.gpu/'cache')or path.is_relative_to(self.requests)or
               path.is_relative_to(self.libraries)or(cache is not None and path.is_relative_to(cache))or
               (geometry is not None and path.parent==geometry))

    def inputs(self,unit,*,candidate=False):
        need(unit.get('record_type')=='offline-pso-input','original recipe protocol')
        identity=input_identity(unit)
        self.input_cache(identity['cache'])
        policy=unit['execution_policy']
        need(policy['runtime_cache_import_allowed']is False and policy['actual_final_read_admission']['allowed']is False
            and policy['candidate_preparation']['policy_eligible']is True
            and unit['source_provenance']['enabled']is False and unit['profile']['compiler_compatibility_proof']is False,'original native candidate policy required')
        value=dict(kind='verified-required-recipe-schedule-v1',scope=self.scope,unit=unit)
        if self.geometry_scope(unit) is not None:
            value.update(kind='verified-owned-geometry-recipe-schedule-v1',geometry_protocol=self.geometry_protocol())
        if candidate:value['uncommitted_session']=self.session
        return value

    def proof_file(self,path,expected=None,size=None,*,cache=None,geometry=None):
        self.check();p=Path(path);before=pin(p)
        need(self.file_scope(p,cache,geometry),'recipe dependency scope')
        old=self.memo.get(str(p))
        if old is not None and old['pin']==before:row=old
        else:
            sha,n=file_sha(p,self.check);need(pin(p)==before and n==before[6],'recipe dependency changed during proof')
            row=dict(path=str(p),pin=before,sha256=sha,bytes=n)
            # Bounded invocation-only hash memo; no game-time residency/cache cap.
            if len(self.memo)<8192:self.memo[str(p)]=row
        need(expected is None or row['sha256']==expected,'recipe dependency digest mismatch')
        need(size is None or row['bytes']==size,'recipe dependency size mismatch')
        return row

    def current_files(self,files,*,cache=None,geometry=None,refresh=False):
        need(isinstance(files,list)and 0<len(files)<=MAX_FILES,'recipe proof file count')
        total=0;seen=set();renewed={}
        for row in files:
            need(set(row)=={'path','pin','sha256','bytes'}and isinstance(row['sha256'],str)and HEX.fullmatch(row['sha256']),'complete recipe file proof')
            p=Path(row['path']);need(self.file_scope(p,cache,geometry),'recipe proof scope')
            need(type(row['bytes'])is int and 0<row['bytes']<=MAX_FILE and isinstance(row['pin'],list)and len(row['pin'])==9
                and all(type(v)is int for v in row['pin'])and row['pin'][6]==row['bytes'],'recipe proof bounds')
            need(row['path']not in seen,'duplicate recipe dependency');seen.add(row['path'])
            total+=row['bytes'];need(total<=MAX_TOTAL,'recipe dependency byte budget')
            # Matching mutation-sensitive metadata reuses the prior real byte
            # proof; a changed leaf must match its exact original bytes again.
            if pin(row['path'])!=row['pin']:
                current=self.proof_file(row['path'],row['sha256'],row['bytes'],cache=cache,geometry=geometry)
                if refresh:renewed[row['path']]=current
        if refresh and renewed:
            # Close the changed-proof publication window BEFORE changing any
            # returned row. A second mutation cannot become a renewed hint.
            self.check()
            for row in files:
                expected=renewed.get(row['path'],row)
                need(pin(row['path'])==expected['pin'],'recipe dependency changed before pin refresh')
            for row in files:
                if row['path']in renewed:row.update(renewed[row['path']])
        return bool(renewed)if refresh else True

    def compatible_proof(self,inputs):
        from compilation_domains import PSO_RECIPE_PROTOCOLS
        code=self.scope['code']
        if not isinstance(code,dict)or set(code)!={'schema','kind','files'}or type(code.get('schema'))is not int or code['schema']!=2 or code.get('kind')!='per-recipe-input-protocols':return None
        if not isinstance(code['files'],dict)or set(code['files'])!=PSO_RECIPE_PROTOCOLS:return None
        predecessors=reviewed_recipe_predecessors(self.admitted_code)
        geometry=inputs.get('geometry_protocol')
        expected=dict(schema=2,kind='owned-geometry-packet-readers',files={
            'geometry_packet_admission.py':SEPARATED_GEOMETRY_SHA,
            'decode_shader_cache.py':PREVIOUS_GEOMETRY_PROTOCOL['files']['decode_shader_cache.py']})
        pairs=[(old,geometry)for old in predecessors]
        if geometry==expected:
            pairs.extend((old,PREVIOUS_GEOMETRY_PROTOCOL)for old in [code,*predecessors])
        for old_code,old_geometry in pairs:
            previous={**inputs,'scope':{**inputs['scope'],'code':old_code}}
            if old_code['files'].get('prepare_game_psos.py')!=code['files'].get('prepare_game_psos.py'):
                if self.scope['context'].get('runner_sha256')!=SEPARATED_BATCH_PREPARE_SHA:continue
                previous['scope']={**previous['scope'],'context':{**self.scope['context'],'runner_sha256':old_code['files']['prepare_game_psos.py']}}
            if old_geometry is not None:previous['geometry_protocol']=old_geometry
            parser=digest(old_code);key=metadata_identity(dict(schema=1,parser=parser,inputs=previous))
            # Keep the generic resource parser/store source and identity
            # unchanged. This exact old namespace read is recipe-only and
            # retains the original bounded record SHA/schema/input checks.
            try:
                self.check()
                cursor=self.store.candidates(key)
                for expected,raw in cursor:
                    if not isinstance(raw,bytes)or hashlib.sha256(raw).hexdigest()!=expected:continue
                    try:
                        record=json.loads(raw)
                        if set(record)!={'schema','parser','inputs','value'}or type(record['schema'])is not int or record['schema']!=1 or record['parser']!=parser or record['inputs']!=previous:continue
                        return record['value']
                    except(ValueError,KeyError,TypeError):continue
            except sqlite3.DatabaseError as error:self.refused(error)
        return None

    def reuse(self,unit):
        try:
            inputs=self.inputs(unit);value=self.store.get(inputs);compatible=False
            if value is None:value=self.compatible_proof(inputs);compatible=value is not None
            if value is None:self.stats['misses']+=1;return None
            need(set(value)=={'schema','files','native_verification','runtime_artifact_authority'},'recipe proof fields')
            need(type(value['schema'])is int and value['schema']==1 and value['native_verification']=='actual-worker-and-stable-environment'
                and value['runtime_artifact_authority']is False,'actual committed recipe verification required')
            refreshed=self.current_files(value['files'],cache=Path(unit['namespace']['cache']),geometry=self.geometry_scope(unit),refresh=True)
            if refreshed or compatible:
                # Historical native verification is retained only for the
                # SAME current inputs, compiler and exact native bytes. This
                # is not a new worker result or an executable import receipt.
                self.check()
                for row in value['files']:need(pin(row['path'])==row['pin'],'recipe dependency changed before proof publication')
                if self.store.put(inputs,value):
                    if refreshed:self.stats['refreshed']+=1
                if compatible:self.stats['compatible_reused']+=1
            self.stats['reused']+=1
            if self.proof_sink is not None:self.proof_sink(unit,value['files'])
            return dict(status='required-recipe-schedule-reused',previous_native_verification=True,
                native_worker_invoked=False,runtime_artifact_authority=False,proof_identity=digest(value))
        except(OSError,ValueError,KeyError,TypeError)as error:self.refused(error);return None

    def observe(self,unit,row,local_keys):
        """Record only actual worker events; not ready until queue commit."""
        try:
            from game_pso_queue import local_preparation_ready
            from prepare_game_psos import preparation_ready
            from metal_library_protocol import load_request,read_json,canonical
            need(row.get('exit')==0 and local_preparation_ready(row,preparation_ready),'real successful local native recipe required')
            inputs=self.inputs(unit,candidate=True);files={};cache=Path(unit['namespace']['cache']);geometry=self.geometry_scope(unit)
            def remember(p,sha=None,size=None):
                proof=self.proof_file(p,sha,size,cache=cache,geometry=geometry);files[proof['path']]=proof
            refs=[unit['profile']['reference'],unit['key']['reference']]
            for stage in unit['stages']:refs.extend((stage['metadata'],stage['spirv']))
            for ref in refs:remember(Path(ref['path']),ref['sha256'],ref['bytes'])
            if geometry is not None:
                from game_pso_geometry_adapter import validate_packet
                adapter=unit['owned_geometry_pso'];ref=adapter['packet']
                _,held=validate_packet(unit,self.layout,ref,adapter['cache_root'],self.check)
                remember(Path(ref['path']),ref['sha256'],ref['bytes'])
                # Include every byte the existing schema2 adapter admitted:
                # key/Profile, spec/SPIR-V, retranslation receipts and GS copy.
                for path,raw in held.items():remember(path,hashlib.sha256(raw).hexdigest(),len(raw))
            need(isinstance(local_keys,list)and 0<len(local_keys)<=16 and all(isinstance(k,str)and HEX.fullmatch(k)for k in local_keys),'actual bounded local request events required')
            for key in set(local_keys):
                original=None
                for folder in(self.requests,self.requests/key[:2]):
                    if not folder.exists():continue
                    directory(folder)
                    has=[os.path.lexists(folder/(key+suffix))for suffix in('.json','.metal')]
                    if not any(has):continue
                    need(all(has),'unpaired local request dependency')
                    request,source=load_request(folder,key,self.cohort)
                    need(original is None or original==request,'conflicting local request copies');original=request
                    remember(folder/(key+'.json'));remember(folder/(key+'.metal'),request['source_sha256'],len(source));del source
                need(original is not None,'native local request missing')
                remember(self.libraries/'build.json')
                blob=self.proof_file(self.libraries/(key+'.metallib'),cache=cache)
                receipt=read_json(self.libraries/(key+'.json'))
                need(canonical(receipt)==canonical(dict(original,build_id=self.build,library_sha256=blob['sha256'],library_bytes=blob['bytes'])),'current native library receipt mismatch')
                files[blob['path']]=blob;remember(self.libraries/(key+'.json'))
            roots=[]
            for p in self.artifact.iterdir():
                if p.name.startswith('native-pipeline-artifacts-v1-')and HEX.fullmatch(p.name.removeprefix('native-pipeline-artifacts-v1-')):
                    roots.append(directory(p));need(len(roots)<=64,'native artifact location lookup budget')
            for event in row['artifact_events']:
                key=event['key'];matches=[]
                for root in roots:
                    receipt_path=root/(key+'.json')
                    if not os.path.lexists(receipt_path):continue
                    receipt=json.loads(checked_bytes(receipt_path,limit=4096)[0]);prep=root.name.removeprefix('native-pipeline-artifacts-v1-')
                    need(type(receipt.get('schema'))is int and receipt['schema']==1 and receipt['recipe_key']==key and receipt['preparation']==prep,'native artifact receipt identity')
                    name=receipt['archive'];need(isinstance(name,str)and len(name)<=240 and name.startswith(key+'-')and name.endswith('.binaryarchive')and '/'not in name and '\\'not in name and '..'not in name,'native archive path')
                    if receipt['archive_sha256']!=event['archive_sha256']:continue
                    remember(receipt_path);remember(root/name,event['archive_sha256'],receipt['archive_bytes']);matches.append(root)
                need(len(matches)==1,'unambiguous actual native artifact required')
            proof=dict(schema=1,files=list(files.values()),native_verification='pending-real-environment-check',runtime_artifact_authority=False)
            self.current_files(proof['files'],cache=cache,geometry=geometry);self.store.put(inputs,proof)
        except(OSError,ValueError,KeyError,TypeError,LocalRefused)as error:
            if isinstance(error,LocalStopped):raise
            self.refused(error)

    def commit(self,unit):
        """Only called after the existing full phase environment check passed."""
        try:
            proof=self.store.get(self.inputs(unit,candidate=True))
            if proof is None:return False
            need(proof.get('native_verification')=='pending-real-environment-check','pending current-session native candidate required')
            refreshed=self.current_files(proof['files'],cache=Path(unit['namespace']['cache']),geometry=self.geometry_scope(unit),refresh=True);proof['native_verification']='actual-worker-and-stable-environment'
            if refreshed:
                self.check()
                for row in proof['files']:need(pin(row['path'])==row['pin'],'recipe dependency changed before native proof publication')
            if self.store.put(self.inputs(unit),proof):
                self.stats['published']+=1
                if refreshed:self.stats['refreshed']+=1
                if self.proof_sink is not None:self.proof_sink(unit,proof['files'])
                return True
        except(OSError,ValueError,KeyError,TypeError)as error:self.refused(error)
        return False

    def close(self):self.store.close();self.memo.clear()
