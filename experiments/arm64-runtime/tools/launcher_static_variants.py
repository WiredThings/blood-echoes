"""Static exact-code input construction, using the existing native/PSO queues.

Only FS/CS and witnessed complete contexts per target/profile. Native records
are read lazily on first use; this phase does not enlarge a live object cache.
"""
from pathlib import Path
import static_variant_store as _record_store
import copy,hashlib, json, os,re,secrets, struct, time
from game_module_inputs import need
from game_pso_owned_audit import checked_bytes, metadata_sections
from game_pso_candidates import cache_records
from inventory_shader_cache import combine
from prepare_game_psos import new_bytes
from static_variant_inputs import candidates, freeze, validate_derivation,header_contract

WIRE=struct.Struct('<8sIIIIQQQIIII32s32s32s32s32s')
assert WIRE.size==224
MAX_RECORD=224+1536*1024


def record_bytes(packet,result,output,layout,compiler):
    output=Path(output); publication=result['static_variant_publication']
    metadata,_=checked_bytes(output/'module.meta',limit=1024*1024,expected=publication['metadata_sha256'])
    spirv,_=checked_bytes(output/'module.spv',limit=512*1024,expected=result['spirv_sha256'])
    meta,sections=metadata_sections(metadata,layout)
    need(meta['program_hash']==packet['program_hash'] and meta['stage']==packet['hardware_stage'] and
         meta['logical_stage']==packet['logical_stage'] and meta['permutation']==0 and
         meta['permutation_hash']==publication['permutation_hash']==f"{combine(int(packet['program_hash'],16),0):016x}",
         'regenerated native metadata identity')
    raw_spec,_=checked_bytes(Path(packet['spec']['path']),expected=packet['spec']['sha256'])
    region=sections['specialization']
    need(metadata[region['offset']:region['offset']+region['bytes']]==raw_spec,
         'regenerated complete serialized specialization')
    hw={'fragment':0,'compute':6}[packet['hardware_stage']]
    sw={'fragment':0,'compute':5}[packet['logical_stage']]
    header=WIRE.pack(b'BBSVAR01',1,hw,sw,0,int(packet['program_hash'],16),
        int(packet['static_derivation']['template_program_hash'],16),int(publication['permutation_hash'],16),
        packet['code']['bytes'],len(metadata),len(spirv),0,
        bytes.fromhex(packet['code']['sha256']),bytes.fromhex(packet['profile']['sha256']),
        bytes.fromhex(publication['metadata_sha256']),bytes.fromhex(result['spirv_sha256']),bytes.fromhex(compiler))
    return header+metadata+spirv


def verify_record(path,entry,target,profile,compiler):
    data,_=checked_bytes(path,limit=MAX_RECORD,expected=entry['record_sha256'])
    return _verify_record_bytes(data,entry,target,profile,compiler)


def _verify_record_bytes(data,entry,target,profile,compiler):
    need(len(data)>=WIRE.size,'complete native record header')
    h=WIRE.unpack_from(data)
    need(h[0]==b'BBSVAR01' and h[1]==1 and h[2]==target['hardware_stage_value'] and
         h[3]=={'fragment':0,'compute':5}[target['hardware_stage']] and h[4]==0 and
         h[5]==int(target['program_hash'],16) and h[6]!=h[5] and h[7]==combine(h[5],0) and h[11]==0 and
         0<h[8]<=512*1024 and h[12].hex()==target['code_sha256'] and h[13].hex()==profile and h[16].hex()==compiler,
         'current exact native record identity')
    need(0<h[9]<=1024*1024 and 20<=h[10]<=512*1024 and h[10]%4==0 and
         len(data)==WIRE.size+h[9]+h[10] and hashlib.sha256(data[WIRE.size:WIRE.size+h[9]]).digest()==h[14] and
         hashlib.sha256(data[WIRE.size+h[9]:]).digest()==h[15],'complete native record payload')
    return data


def pipeline_input(candidate,packet,result,output,layout,destination,check):
    """Replace exactly one stage in an ACTUAL full context; use original readers.

    Slot zero belongs to this new prepared program. Runtime uses it only after
    a full match and successful adoption, never by assuming the game's order.
    """
    output=Path(output)
    metadata,_=checked_bytes(output/'module.meta',expected=result['static_variant_publication']['metadata_sha256'])
    spirv,_=checked_bytes(output/'module.spv',expected=result['spirv_sha256'])
    return pipeline_artifacts(candidate,metadata,spirv,packet['program_hash'],result['static_variant_publication']['permutation_hash'],layout,destination,check)

def pipeline_artifacts(candidate,metadata,spirv,program_hash,permutation_hash,layout,destination,check):
    """Publish one witnessed full key with an already verified module's bytes."""
    destination=Path(destination);destination.mkdir(mode=0o700)
    unit=candidate['unit'];stage=candidate['stage']
    def put(name,reference):
        check();data,_=checked_bytes(Path(reference['path']),expected=reference['sha256'])
        new_bytes(destination,name,data)
    put('profile.bin',unit['profile']['reference'])
    for old in unit['stages']:
        if old['logical_stage']==stage['logical_stage']:
            new_bytes(destination,f'0x{permutation_hash}.meta',metadata)
            new_bytes(destination,f'0x{program_hash}_0.spv',spirv)
        else:
            put(old['metadata']['name'],old['metadata']);put(old['spirv']['name'],old['spirv'])
    key=bytearray(checked_bytes(Path(unit['key']['reference']['path']),expected=unit['key']['reference']['sha256'])[0])
    if unit['key']['decoded']['kind']=='compute':
        need(stage['logical_stage']=='compute','compute stage replacement');at=8
    else:
        from decode_shader_cache import SW
        at=8+layout['GraphicsPipelineKey.stage_hashes']+8*SW.index(stage['logical_stage'])
    need(struct.unpack_from('<Q',key,at)[0]==int(stage['permutation_hash'],16),'original full key stage identity')
    struct.pack_into('<Q',key,at,int(permutation_hash,16))
    new_bytes(destination,'derived-'+hashlib.sha256(key).hexdigest()+'.key',key)
    units=[r for r in cache_records(destination,layout,check)if r['record_type']=='offline-pso-input']
    need(len(units)==1 and units[0]['execution_policy']['candidate_preparation']['policy_eligible'] is True,
         'one complete native derived pipeline input')
    return units[0]

def record_context(data,entry,choice,root,uid,layout,*,packet=None):
    """Bind the real native publication to the CURRENT complete module input.

    Read only the indexed packet under the current root, including after CoW
    relocation. Its old absolute reference paths are provenance, never reopened.
    """
    old=Path(entry['packet']);name=old.parent.parent.name
    need(old.name=='packet.json'and old.parent.name=='input'and re.fullmatch('static-variant-'+re.escape(uid)+'-[0-9a-f]{12}',name),'current indexed native input case')
    if packet is None:
        packet=json.loads(checked_bytes(Path(root)/name/'input/packet.json',limit=256*1024,expected=entry['packet_sha256'])[0])
    need(entry['input_identity']==uid and packet['source_metadata']['sha256']==choice['stage']['metadata']['sha256']
         and packet['expected_spirv']['sha256']==choice['stage']['spirv']['sha256']
         and packet['profile']['sha256']==choice['unit']['profile']['reference']['sha256']
         and packet['program_hash']==choice['target']['identity']['program_hash']
         and packet['static_derivation']['template_program_hash']==choice['source']['identity']['program_hash']
         and packet['static_derivation']['complete_header_contract_sha256']==header_contract(choice['target']),
         'native publication current complete template binding')
    h=WIRE.unpack_from(data);metadata=data[WIRE.size:WIRE.size+h[9]];spirv=data[WIRE.size+h[9]:]
    _,sections=metadata_sections(metadata,layout);region=sections['specialization']
    need(hashlib.sha256(metadata[region['offset']:region['offset']+region['bytes']]).hexdigest()==packet['spec']['sha256'],
         'native publication current specialization')
    return metadata,spirv,f'{h[5]:016x}',f'{h[7]:016x}'

def context_identity(unit):
    from static_program_links import canonical
    return hashlib.sha256(canonical(unit).encode()).hexdigest()

def context_matches(fresh,original,stage,program_hash,permutation_hash,metadata,spirv,layout):
    """Compare the complete actual key and all original unaffected stage bytes."""
    key=bytearray(checked_bytes(Path(original['key']['reference']['path']),expected=original['key']['reference']['sha256'])[0])
    if original['key']['decoded']['kind']=='compute':at=8
    else:
        from decode_shader_cache import SW
        at=8+layout['GraphicsPipelineKey.stage_hashes']+8*SW.index(stage['logical_stage'])
    need(struct.unpack_from('<Q',key,at)[0]==int(stage['permutation_hash'],16),'witnessed full-key source stage')
    struct.pack_into('<Q',key,at,int(permutation_hash,16))
    if fresh['key']['reference']['sha256']!=hashlib.sha256(key).hexdigest()or fresh['profile']['reference']['sha256']!=original['profile']['reference']['sha256']or len(fresh['stages'])!=len(original['stages']):return False
    by_stage={s['logical_stage']:s for s in fresh['stages']}
    for old in original['stages']:
        current=by_stage.get(old['logical_stage'])
        if current is None:return False
        if old['logical_stage']==stage['logical_stage']:
            if current['program_hash']!=program_hash or current['permutation_hash']!=permutation_hash or current['metadata']['sha256']!=hashlib.sha256(metadata).hexdigest()or current['spirv']['sha256']!=hashlib.sha256(spirv).hexdigest():return False
        elif any(current[k]['sha256']!=old[k]['sha256']for k in('metadata','spirv')):return False
    return True

def pipeline_contexts(choice,entry,data,*,root,uid,layout,check,counts,deadline,atomic_json,index_path,index,artifacts=None,origin=None):
    artifacts=artifacts or record_context(data,entry,choice,root,uid,layout);metadata,spirv,program,permutation=artifacts
    registered=entry.setdefault('pipeline_contexts',{});need(isinstance(registered,dict)and len(registered)<=100000,'bounded indexed pipeline contexts')
    def read_root(reference):
        # A selected foreign record can only refer to its already verified
        # original namespace or this exact current namespace.
        if origin is not None and Path(reference['pipeline_input']).parent.parent==origin:return origin
        return root
    primary=None;primary_checked=False
    recipes=[]
    for unit in choice.get('pipeline_contexts',[choice['unit']]):
        check();key=context_identity(unit);saved=registered.get(key);fresh=None
        if saved is not None:
            try:
                need(saved.get('source_context')==key,'actual source context binding')
                fresh=cached_pipeline_input(saved,root=read_root(saved),uid=uid,layout=layout,check=check)
                need(context_matches(fresh,unit,choice['stage'],program,permutation,metadata,spirv,layout),'current complete pipeline context')
            except(ValueError,OSError,KeyError,TypeError):fresh=None
        if fresh is None and not primary_checked:
            primary_checked=True
            try:primary=cached_pipeline_input(entry,root=read_root(entry),uid=uid,layout=layout,check=check)
            except(ValueError,OSError,KeyError,TypeError):pass
        if fresh is None and primary is not None and context_matches(primary,unit,choice['stage'],program,permutation,metadata,spirv,layout):
            fresh=primary;registered[key]=dict(pipeline_input=entry['pipeline_input'],pipeline_input_sha256=entry['pipeline_input_sha256'],source_context=key)
            # This is a real new lookup association, even though its original
            # complete pipeline product already exists. Keep its checkpoint.
            try:atomic_json(index_path,index)
            except (OSError,ValueError,TypeError)as error:
                # The old post-validation checkpoint failed outside the
                # context-refusal handler; retain that fatal write behavior.
                raise RuntimeError('static context association checkpoint failed')from error
        if fresh is not None:
            counts['pipeline_contexts_reused']+=1;recipes.append(fresh);continue
        if time.monotonic()>=deadline:
            counts['deferred']+=1;continue
        case=Path(root)/('static-variant-'+uid+'-'+secrets.token_hex(6));case.mkdir(mode=0o700)
        candidate={**choice,'unit':unit};fresh=pipeline_artifacts(candidate,*artifacts,layout,case/'pipeline-cache',check)
        path=case/'pipeline-input.json';atomic_json(path,fresh)
        registered[key]=dict(pipeline_input=str(path),pipeline_input_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source_context=key)
        counts['pipeline_contexts_prepared']+=1
        if saved is not None:counts['pipeline_contexts_repaired']+=1
        recipes.append(fresh);atomic_json(index_path,index)
    return recipes


def cached_pipeline_input(entry,*,root,uid,layout,check):
    """Reconstruct locations through the ORIGINAL full cache reader.

    Copied caches contain source-location provenance, not permission to read
    the previous root. Never follow those absolute paths or edit descriptors.
    The current local files must reconstruct the exact same complete input
    after removing only independently validated location-derived hashes.
    """
    root=Path(root);need(root==root.resolve(strict=True),'canonical current variant root')
    oldpath=Path(entry['pipeline_input']);name=oldpath.parent.name
    need(oldpath.name=='pipeline-input.json'and re.fullmatch('static-variant-'+re.escape(uid)+'-[0-9a-f]{12}',name),
         'exact indexed variant case')
    path=root/name/'pipeline-input.json'
    data,_=checked_bytes(path,limit=256*1024,expected=entry['pipeline_input_sha256'])
    old=json.loads(data);oldcache=oldpath.parent/'pipeline-cache'
    need(old['namespace']['cache']==str(oldcache),'indexed variant cache-local recipe')
    cache=path.parent/'pipeline-cache';need(cache==cache.resolve(strict=True),'canonical current variant cache')
    fresh=[r for r in cache_records(cache,layout,check)if r.get('record_type')=='offline-pso-input']
    need(len(fresh)==1,'one complete reconstructed variant recipe')
    from game_pso_progress_identity import input_identity
    from game_pso_candidates import digest
    def content(unit):
        input_identity(unit) # Validate BOTH original full scope/read-set hashes.
        need(unit['recipe_blob_identity']==digest(dict(profile=unit['profile']['semantic_sha256'],
             key=unit['key']['reference']['sha256'],stages=unit['stages'])),'original recipe content identity')
        result=copy.deepcopy(unit)
        result['namespace'].pop('cache');result['namespace'].pop('cache_id')
        refs=[result['profile']['reference'],result['key']['reference']]
        for stage in result['stages']:refs.extend((stage['metadata'],stage['spirv']))
        for ref in refs:ref.pop('path') # Name, size, digest and ALL decoded state remain.
        result.pop('recipe_blob_identity')
        result['execution_policy']['candidate_preparation'].pop('frozen_input_set_identity')
        return result
    need(content(old)==content(fresh[0]),'reconstructed variant input content changed')
    return fresh[0]


def compilation_contract(component,identity,layout):
    """Normal-build module compatibility, separate from actual wire producer."""
    domains=component.get('native_compilation_domains')
    if domains is None:return None
    from compilation_domains import native_domains
    from game_pso_progress_identity import layout_abi_identity
    native_domains(domains,library=identity.get('renderer_provenance',identity)['library_sha256'],worker=component['worker_sha256'],
        module=component['module_consumer_sha256'],abi=layout_abi_identity(layout))
    return dict(schema=1,kind='static-native-variant-compilation-v1',
        module=domains['module'],serialization_abi=domains['serialization_abi'])


def input_uid(choice,profile,compiler):
    return hashlib.sha256(json.dumps(dict(target=choice['target']['identity'],profile=profile,
        metadata=choice['stage']['metadata']['sha256'],spirv=choice['stage']['spirv']['sha256'],
        compiler=compiler),sort_keys=True,separators=(',',':')).encode()).hexdigest()


def source_contract(entry,contract):
    saved=entry.get('compilation_contract')
    need(contract is not None and isinstance(saved,dict)and type(saved.get('schema'))is int and
         set(saved)==set(contract)|{'producer_library_sha256','record_sha256'}and
         all(saved[k]==v for k,v in contract.items())and
         all(isinstance(saved[k],str)and re.fullmatch('[0-9a-f]{64}',saved[k])
             for k in('producer_library_sha256','record_sha256')),
         'same witnessed native variant compiler and serialization ABI required')
    return saved


def producer_record_path(base,source):
    """Immutable physical provenance; semantic readers remain in this module."""
    return _record_store.producer_record_path(base,source)


def retain_producer_record(base,data,source,wanted,profile):
    """Retain only independently packet/spec-verified exact native bytes."""
    origin=source['producer_library_sha256'];entry=dict(record_sha256=source['record_sha256'])
    def verify_data(value):
        need(hashlib.sha256(value).hexdigest()==entry['record_sha256'],'exact native record SHA')
        return _verify_record_bytes(value,entry,wanted,profile,origin)
    return _record_store.retain_producer_record(base,data,source,verify_data=verify_data,
        verify_record=lambda path:verify_record(path,entry,wanted,profile,origin),write=new_bytes,need=need)


def original_producer_record(base,filename,source,wanted,profile):
    """Resolve physical provenance using the unchanged exact native reader."""
    entry=dict(record_sha256=source['record_sha256']);origin=source['producer_library_sha256']
    return _record_store.original_producer_record(base,filename,source,
        verify_record=lambda path:verify_record(path,entry,wanted,profile,origin),need=need)


def publish_record(path,data,entry,wanted,profile,compiler,counts,*,producer_base):
    """Keep the original native producer before publishing a runtime slot."""
    retain_producer_record(producer_base,data,dict(producer_library_sha256=compiler,
        record_sha256=entry['record_sha256']),wanted,profile)
    return _record_store.publish_record(path,data,
        verify_record=lambda path:verify_record(path,entry,wanted,profile,compiler),write=new_bytes,counts=counts)


LOCATOR_FIELDS=('input_identity','record_sha256','packet','packet_sha256','pipeline_input',
                'pipeline_input_sha256','target_code_sha256','compiler_library_sha256','compilation_contract')


def _source_root(gpu,component,layout,scope):
    from game_module_admission import compiler_identity
    from launcher_game_catalog import directory
    need(isinstance(scope,dict)and set(scope)=={'cohort','nonce'}and
         all(isinstance(value,str)and re.fullmatch('[0-9a-f]{64}',value)for value in scope.values()),
         'exact original static variant cohort/nonce')
    uid=compiler_identity(component,component['library_sha256'],layout,scope['cohort'])
    root=directory(gpu/'automatic-game-inputs'/uid)
    need(checked_bytes(root/'nonce',limit=64)[0]==scope['nonce'].encode(),
         'original static variant namespace nonce')
    return root


def _source_packet(entry,root,scope):
    path=Path(entry['packet']);case=path.parent.parent.name
    need(path.name=='packet.json'and path.parent.name=='input'and
         re.fullmatch('static-variant-'+re.escape(entry['input_identity'])+'-[0-9a-f]{12}',case),
         'exact static variant packet role')
    actual=root/case/'input/packet.json'
    packet=json.loads(checked_bytes(actual,limit=256*1024,expected=entry['packet_sha256'])[0])
    need(packet['automatic_preparation']==dict(schema=1,**scope),'original static variant packet scope')
    return actual,packet


def _variant_locator(base,compiler,uid):
    return base/'input-locators-v1'/compiler/(uid+'.json')


def _register_variant_locator(*,base,compiler,component,layout,root,cohort,nonce,entry,receipt):
    """Store only a bounded hint to the ORIGINAL completed native output."""
    try:
        scope=dict(cohort=cohort,nonce=nonce)
        if _source_root(base.parent.parent,component,layout,scope)!=root:return
        from launcher_game_catalog import directory
        path=_variant_locator(base,compiler,entry['input_identity'])
        directory(base)
        for parent in (path.parent.parent,path.parent):
            parent.mkdir(mode=0o700,exist_ok=True)
            directory(parent)
            need(parent.stat().st_mode&0o077==0,'private static variant locator scope')
        pinned={key:entry[key]for key in LOCATOR_FIELDS}
        ref=checked_bytes(receipt,limit=256*1024)[1]
        raw=json.dumps(dict(schema=1,entry=pinned,scope=scope,receipt_sha256=ref['sha256']),
                       sort_keys=True,separators=(',',':')).encode()+b'\n'
        need(len(raw)<=16384,'bounded static variant locator')
        if os.path.lexists(path):
            try:
                # Preserve an already valid original producer for this exact
                # current native publication. Replacing a stale locator is
                # allowed only after another verified native publication.
                if checked_bytes(path,limit=16384)[0]==raw:return
            except(OSError,ValueError):pass
            # Publish in a temporary sibling, then atomically switch the hint.
            temporary=path.with_name(path.name+'.new-'+secrets.token_hex(8))
            new_bytes(path.parent,temporary.name,raw)
            os.replace(temporary,path)
        else:new_bytes(path.parent,path.name,raw)
    except(OSError,ValueError,KeyError,TypeError):
        pass # A locator is optional; original record/queue publication is unchanged.


def _find_variant_locator(*,base,gpu,compiler,component,layout,contract,uid,filename,profile,choice,check):
    """Follow only this exact input hint, then verify original native outputs."""
    from incremental_file_hashes import stat_stamp
    path=_variant_locator(base,compiler,uid)
    try:
        pins={path:stat_stamp(path.lstat())}
        saved=json.loads(checked_bytes(path,limit=16384)[0])
        need(set(saved)=={'schema','entry','scope','receipt_sha256'}and type(saved['schema'])is int
             and saved['schema']==1,'exact static variant locator contract')
        entry=saved['entry']
        need(set(entry)==set(LOCATOR_FIELDS)and entry['input_identity']==uid and
             entry['compiler_library_sha256']==compiler and
             entry['target_code_sha256']==choice['target']['identity']['code_sha256'],
             'exact located native variant inputs')
        origin=_source_root(gpu,component,layout,saved['scope'])
        packet_path=origin/Path(entry['packet']).parent.parent.name/'input/packet.json'
        output=packet_path.parent.parent/'output'
        source=source_contract(entry,contract)
        need(source['producer_library_sha256']==compiler and source['record_sha256']==entry['record_sha256'],
             'actual original native record authority')
        original=producer_record_path(base,source)
        refs=[origin/'nonce',packet_path,output/'result.json',output/'module.meta',output/'module.spv',original]
        pins.update({file:stat_stamp(file.lstat())for file in refs})
        _,packet=_source_packet(entry,origin,saved['scope'])
        spec=Path(packet['spec']['path'])
        need(spec==packet_path.parent/spec.name,'original native variant specialization role')
        pins[spec]=stat_stamp(spec.lstat())
        wanted=choice['target']['identity']
        data=verify_record(original,entry,wanted,profile,compiler)
        artifacts=record_context(data,entry,choice,origin,uid,layout,packet=packet)
        result=json.loads(checked_bytes(output/'result.json',limit=256*1024,expected=saved['receipt_sha256'])[0])
        need(result['input_packet_sha256']==entry['packet_sha256']and
             result['input_code_sha256']==packet['code']['sha256']and
             result['input_spec_sha256']==packet['spec']['sha256']and
             result['input_profile_sha256']==packet['profile']['sha256']and
             result['source_provenance']==packet['source_provenance'],'original native variant output receipt')
        need(record_bytes(packet,result,output,layout,compiler)==data,'original complete native variant bytes')
        check()
        need(all(stat_stamp(file.lstat())==stamp for file,stamp in pins.items()),
             'original native variant source changed during admission')
        return dict(entry,origin=saved['scope']),data,artifacts,origin,pins
    except(OSError,ValueError,KeyError,TypeError):
        return None


def resume_runtime_records(saved,*,gpu,component,cohort,check):
    """Publish only actual-code bindings when a compatible warm app changes.

    The full preparation supplied exact source records and native packet hashes.
    Their payloads are rechecked at this change event, never regenerated. A
    normal unchanged warm launch leaves all record reads to the native loader.
    """
    contract=compilation_contract(component,{'library_sha256':component['library_sha256']},component['native_layout'])
    if contract is None:return saved,dict(status='legacy',records=0)
    need(isinstance(saved,dict)and set(saved)=={'schema','kind','contract','root','nonce','cohort','library_sha256','records'}and
         type(saved['schema'])is int and saved['schema']==1 and saved['kind']=='verified-static-runtime-records'and
         saved['contract']==contract and saved['cohort']==cohort and
         isinstance(saved['records'],list)and len(saved['records'])<=100000,'complete static runtime publication scope')
    if saved['library_sha256']==component['library_sha256']:
        return saved,dict(status='unchanged',records=0)
    from game_module_admission import compiler_identity
    compiler=compiler_identity(component,component['library_sha256'],component['native_layout'],cohort)
    root=Path(gpu)/'automatic-game-inputs'/compiler
    need(str(root)==saved['root']and root==root.resolve(strict=True),'same witnessed static module root')
    base=Path(gpu)/'automatic-game-inputs/static-native-variants';counts=dict(unindexed_adopted=0,unindexed_retired=0);seen=set()
    for ref in saved['records']:
        check();need(set(ref)-{'origin'}=={'filename','input_identity','packet','packet_sha256','compilation_contract','wanted','profile'},'static runtime record reference')
        name=ref['filename'];wanted=ref['wanted'];profile=ref['profile']
        need(isinstance(name,str)and name not in seen and
             name==f"{profile}.{wanted['hardware_stage_value']}.{wanted['program_hash']}/{wanted['code_sha256']}.bbsv"and
             re.fullmatch(r'[0-9a-f]{64}\.[06]\.[0-9a-f]{16}/[0-9a-f]{64}\.bbsv',name),'exact static record role')
        seen.add(name);source=source_contract(ref,contract)
        packet_path=Path(ref['packet']);case=packet_path.parent.parent
        need(packet_path.name=='packet.json'and packet_path.parent.name=='input'and
             re.fullmatch('static-variant-'+re.escape(ref['input_identity'])+'-[0-9a-f]{12}',case.name),
             'same original static native input')
        # Absolute locations in copied warm contexts are provenance. Match
        # the original input case and exact packet bytes under CURRENT root,
        # just as record_context() does during full preparation.
        origin_scope=ref.get('origin')
        packet_root=_source_root(Path(gpu),component,component['native_layout'],origin_scope)if origin_scope is not None else root
        scope=origin_scope if origin_scope is not None else dict(nonce=saved['nonce'],cohort=cohort)
        _,packet=_source_packet(ref,packet_root,scope)
        need(packet['program_hash']==wanted['program_hash']and packet['code']['sha256']==wanted['code_sha256']and
             packet['profile']['sha256']==profile,'original native packet and runtime record association')
        original,data=original_producer_record(base,name,source,wanted,profile)
        h=WIRE.unpack_from(data);metadata=data[WIRE.size:WIRE.size+h[9]]
        _,sections=metadata_sections(metadata,component['native_layout']);spec=sections['specialization']
        need(spec['sha256']==packet['spec']['sha256'],'original native specialization publication')
        retain_producer_record(base,data,source,wanted,profile)
        current=base/component['library_sha256']/name;current.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        need(current.parent==current.parent.resolve(strict=True),'canonical current runtime record group')
        rebound=data[:192]+bytes.fromhex(component['library_sha256'])+data[224:]
        publish_record(current,rebound,dict(record_sha256=hashlib.sha256(rebound).hexdigest()),wanted,profile,component['library_sha256'],counts,producer_base=base)
    return {**saved,'library_sha256':component['library_sha256']},dict(status='compatible-records-published',records=len(seen),
        existing_reused=counts['unindexed_adopted'],retained_mismatches=counts['unindexed_retired'],native_compiler_invoked=False)


def prepare(*,records,units,layout,catalog,table,component,identity,root,gpu,nonce,cohort,
            check,native_runner,index,index_path,atomic_json,capabilities=None,seconds=120,source_products=None,
            selected_choices=None):
    if (capabilities or {}).get('static_variant_publication_schema')!=1:
        return dict(status='unavailable',reason='native static publication capability unavailable')
    root=Path(root);gpu=Path(gpu);start=time.monotonic()
    contract=compilation_contract(component,identity,layout)
    compiler=identity.get('renderer_provenance',identity)['library_sha256'];store=gpu/'automatic-game-inputs/static-native-variants'/compiler
    store.mkdir(parents=True,exist_ok=True,mode=0o700)
    need(store==store.resolve(strict=True),'canonical selected native variant directory')
    registry=index.setdefault('static_variants',{});refused=index.setdefault('static_variant_rejected',{})
    counts=dict(prepared=0,reused=0,rejected=0,deferred=0,unindexed_adopted=0,unindexed_retired=0,pipeline_contexts_prepared=0,pipeline_contexts_reused=0,pipeline_contexts_repaired=0,compiler_contracts_registered=0,compatible_records_published=0,compatible_records_repaired=0,cross_cohort_reuses=0);recipes=[];gaps={}
    choices=candidates(units,records)if selected_choices is None else selected_choices
    runtime_records=[]
    def remember_runtime(filename,entry,wanted,profile):
        if contract is not None:
            source_contract(entry,contract)
            old=Path(entry['packet']);case=old.parent.parent.name
            need(old.name=='packet.json'and old.parent.name=='input'and
                 re.fullmatch('static-variant-'+re.escape(entry['input_identity'])+'-[0-9a-f]{12}',case),
                 'same witnessed runtime native input case')
            # record_context() already checked these local bytes, or this
            # call just obtained the native receipt. Do not reopen the packet
            # or rewrite the original producer/index provenance to relocate it.
            ref={**{k:entry[k]for k in('input_identity','packet_sha256','compilation_contract')},
                'packet':str(root/case/'input/packet.json'),'filename':filename,'wanted':wanted,'profile':profile}
            if 'origin'in entry:ref['origin']=entry['origin'];ref['packet']=entry['packet']
            runtime_records.append(ref)
    from incremental_file_hashes import stat_stamp
    for choice in choices:
        check();wanted=choice['target']['identity'];profile=choice['unit']['profile']['reference']['sha256']
        filename=f"{profile}.{wanted['hardware_stage_value']}.{wanted['program_hash']}/{wanted['code_sha256']}.bbsv"
        (store/filename).parent.mkdir(mode=0o700,exist_ok=True)
        need((store/filename).parent==(store/filename).parent.resolve(strict=True),'canonical target record group')
        uid=input_uid(choice,profile,compiler)
        entry=registry.get(filename);origin=None;located=None
        if entry is None and contract is not None:
            located=_find_variant_locator(base=store.parent,gpu=gpu,compiler=compiler,component=component,
                layout=layout,contract=contract,uid=uid,filename=filename,profile=profile,choice=choice,check=check)
            if located is not None:
                candidate,data,artifacts,origin,pins=located
                try:
                    # The original immutable output also covers this one
                    # missing or damaged same-library mutable slot.
                    publish_record(store/filename,data,candidate,wanted,profile,compiler,counts,producer_base=store.parent)
                    need(all(stat_stamp(path.lstat())==stamp for path,stamp in pins.items()),
                         'original static variant source changed before reuse')
                except(OSError,ValueError,KeyError,TypeError):located=None;origin=None
                else:entry=registry[filename]=candidate;counts['cross_cohort_reuses']+=1
        if entry is not None:
            try:
                source_packet=None
                if 'origin'in entry and origin is None:
                    origin=_source_root(gpu,component,layout,entry['origin'])
                    _,source_packet=_source_packet(entry,origin,entry['origin'])
                saved=entry.get('compilation_contract')
                source_uid=uid
                if saved is not None:
                    saved=source_contract(entry,contract)
                    source_uid=input_uid(choice,profile,saved['producer_library_sha256'])
                current=entry.get('compiler_library_sha256')==compiler;repairing=current
                if current and located is None:
                    try:data=verify_record(store/filename,entry,wanted,profile,compiler)
                    except(ValueError,OSError,KeyError,TypeError):
                        if saved is None or saved['producer_library_sha256']==compiler:raise
                        current=False
                if current:
                    if located is None:
                        if selected_choices is not None and entry['input_identity']!=source_uid:
                            # The retained variant is healthy and represents a
                            # different template. A delta cannot replace the
                            # winner of the original complete catalogue.
                            counts['retained_other_inputs']=counts.get('retained_other_inputs',0)+1
                            continue
                        artifacts=record_context(data,entry,choice,origin or root,source_uid,layout,packet=source_packet)
                    if saved is None and contract is not None:
                        # Register only after the original full record/context
                        # checks under the CURRENT actual producer. Old stores
                        # cannot acquire a compatibility witness by mere lookup.
                        saved={**contract,'producer_library_sha256':compiler,'record_sha256':entry['record_sha256']}
                        entry['compilation_contract']=saved;counts['compiler_contracts_registered']+=1
                else:
                    saved=source_contract(entry,contract)
                    producer=saved['producer_library_sha256']
                    source,data=original_producer_record(store.parent,filename,saved,wanted,profile)
                    source_uid=input_uid(choice,profile,producer)
                    artifacts=record_context(data,entry,choice,origin or root,source_uid,layout,packet=source_packet)
                    source=retain_producer_record(store.parent,data,saved,wanted,profile)
                    # BBSVAR01's final digest is the actual CURRENT library, not
                    # a compiler-domain alias. Keep every payload/header byte
                    # other than that role binding, and retain the native source.
                    data=data[:192]+bytes.fromhex(compiler)+data[224:]
                    current_sha=hashlib.sha256(data).hexdigest()
                    publish_record(store/filename,data,dict(record_sha256=current_sha),wanted,profile,compiler,counts,producer_base=store.parent)
                    proof=dict(schema=1,kind='compatible-native-variant-publication',
                        source=dict(path=str(source),sha256=saved['record_sha256'],producer_library_sha256=producer),
                        compilation_contract=saved,current_library_sha256=compiler,current_record_sha256=current_sha,
                        original_native_input=entry['packet'],original_native_input_sha256=entry['packet_sha256'],
                        native_compiler_invoked=False,payload_unchanged=True)
                    encoded=json.dumps(proof,sort_keys=True,separators=(',',':')).encode()+b'\n'
                    proof_path=root/('static-record-adoption-'+hashlib.sha256(encoded).hexdigest()+'.json')
                    if proof_path.exists():checked_bytes(proof_path,limit=256*1024,expected=hashlib.sha256(encoded).hexdigest())
                    else:new_bytes(root,proof_path.name,encoded)
                    entry=copy.deepcopy(entry);entry.update(record_sha256=current_sha,compiler_library_sha256=compiler,
                        compatibility_provenance=dict(path=str(proof_path),sha256=hashlib.sha256(encoded).hexdigest()))
                    registry[filename]=entry
                    # Batch the metadata-only associations at the final index
                    # checkpoint. A stop retains the old indexed native source;
                    # exact current orphans are verified/reused on resumption.
                    counts['compatible_records_published']+=1
                    counts['compatible_records_repaired']+=int(repairing)
            except(ValueError,OSError,KeyError,TypeError):
                # Preserve a damaged/new-format record; never replace silently.
                if os.path.lexists(store/filename):
                    (store/filename).rename(store/(filename+'.retired-'+secrets.token_hex(8)))
                registry.pop(filename,None)
            else:
                counts['reused']+=1
                remember_runtime(filename,entry,wanted,profile)
                try:
                    recipes.extend(pipeline_contexts(choice,entry,data,root=root,uid=source_uid,layout=layout,check=check,counts=counts,
                        deadline=start+seconds,atomic_json=atomic_json,index_path=index_path,index=index,artifacts=artifacts,origin=origin))
                except(ValueError,OSError,KeyError,TypeError)as error:
                    reason=str(error);counts['rejected']+=1;gaps[reason]=gaps.get(reason,0)+1
                # Complete native bytes, current template and every pipeline
                # context were still validated above. pipeline_contexts saves
                # actual additions/repairs itself; unchanged reuse must not
                # rewrite the entire module index for every static variant.
                continue
        if uid in refused:
            counts['rejected']+=1;continue
        if time.monotonic()-start>=seconds:
            counts['deferred']+=1;continue
        case=root/('static-variant-'+uid+'-'+secrets.token_hex(6));case.mkdir(mode=0o700)
        try:
            packet=freeze(choice,layout=layout,catalog=catalog,output=case/'input',source_products=source_products)
            validate_derivation(packet,catalog,table,source_products=source_products)
            packet['automatic_preparation']=dict(schema=1,nonce=nonce,cohort=cohort)
            path=case/'input/packet.json';atomic_json(path,packet)
            result=native_runner(component,path,case/'output',case,gpu,nonce,cohort,check,identity)
            need(result.get('input_packet_sha256')==hashlib.sha256(path.read_bytes()).hexdigest() and
                 result.get('input_code_sha256')==packet['code']['sha256'] and
                 result.get('input_spec_sha256')==packet['spec']['sha256'] and
                 result.get('input_profile_sha256')==packet['profile']['sha256'] and
                 result.get('source_provenance')==packet['source_provenance'],
                 'exact current native input receipt')
            record=record_bytes(packet,result,case/'output',layout,compiler)
            recipe=pipeline_input(choice,packet,result,case/'output',layout,case/'pipeline-cache',check)
            recipe_path=case/'pipeline-input.json';atomic_json(recipe_path,recipe)
            record_sha=hashlib.sha256(record).hexdigest()
            # This path has an actual current native producer. An unindexed
            # shared record is adopted only if those independently verified
            # bytes match; otherwise it is retained before local replacement.
            publish_record(store/filename,record,dict(record_sha256=record_sha),wanted,profile,compiler,counts,producer_base=store.parent)
            registry[filename]=dict(input_identity=uid,record_sha256=record_sha,
                packet=str(path),packet_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                pipeline_input=str(recipe_path),pipeline_input_sha256=hashlib.sha256(recipe_path.read_bytes()).hexdigest(),
                target_code_sha256=wanted['code_sha256'],compiler_library_sha256=compiler)
            if contract is not None:
                registry[filename]['compilation_contract']={**contract,'producer_library_sha256':compiler,'record_sha256':record_sha}
            remember_runtime(filename,registry[filename],wanted,profile)
            counts['prepared']+=1
            recipes.extend(pipeline_contexts(choice,registry[filename],record,root=root,uid=uid,layout=layout,check=check,counts=counts,
                deadline=start+seconds,atomic_json=atomic_json,index_path=index_path,index=index))
            atomic_json(index_path,index)
            if contract is not None:
                _register_variant_locator(base=store.parent,compiler=compiler,component=component,layout=layout,
                    root=root,cohort=cohort,nonce=nonce,entry=registry[filename],receipt=case/'output/result.json')
        except(ValueError,OSError,KeyError,TypeError)as error:
            reason=str(error);counts['rejected']+=1;gaps[reason]=gaps.get(reason,0)+1
            if getattr(error,'deterministic',False):
                refused[uid]=dict(reason=reason,compiler_library_sha256=compiler)
            atomic_json(index_path,index)
    manifest=root/('static-variant-recipes-'+secrets.token_hex(8)+'.jsonl')
    with manifest.open('x')as stream:
        for recipe in recipes:stream.write(json.dumps(recipe,sort_keys=True,separators=(',',':'))+'\n')
    atomic_json(index_path,index)
    return dict(schema=1,status='prepared'if not counts['deferred']and not counts['rejected']else'partial',
        counts=counts,candidates=len(choices),gaps=gaps,recipes=len(recipes),
        manifest=dict(path=str(manifest),sha256=hashlib.sha256(manifest.read_bytes()).hexdigest()),
        elapsed_seconds=time.monotonic()-start,bulk_runtime_preload=False,
        static_only_complete_input_claim=False,descriptors_synthesized=False,
        runtime_records=dict(schema=1,kind='verified-static-runtime-records',contract=contract,root=str(root),nonce=nonce,
            cohort=cohort,library_sha256=compiler,records=runtime_records)if contract is not None else None)


def prepare_delta(records,choices,catalog,*,saved,gpu,component,cohort,environment,runtime_profile,check):
    """Use the existing producer for the static variants of selected PSOs."""
    from game_module_admission import compiler_identity
    from launcher_game_modules import atomic_json,coherent_component,run_module
    from launcher_game_catalog import directory
    from module_source_products import SourceProducts
    from static_program_links import lookup_table

    layout=component['native_layout']
    compiler=compiler_identity(component,component['library_sha256'],layout,cohort)
    root=directory(gpu/'automatic-game-inputs'/compiler)
    nonce=checked_bytes(root/'nonce',limit=64)[0].decode()
    contract=compilation_contract(component,{'library_sha256':component['library_sha256']},layout)
    header=dict(schema=1,kind='verified-static-runtime-records',contract=contract,root=str(root),
                nonce=nonce,cohort=cohort,library_sha256=component['library_sha256'])
    need(contract is not None and isinstance(saved,dict)and
         {k:v for k,v in saved.items()if k!='records'}==header and
         re.fullmatch('[0-9a-f]{64}',nonce),'same verified static publication for selected keys')
    previous=saved['records']
    need(isinstance(previous,list)and len(previous)<=100000,'bounded previous static runtime records')
    by_name={record['filename']:record for record in previous}
    need(len(by_name)==len(previous),'unique previous static runtime records')
    index_path=root/'index.json'
    index=json.loads(checked_bytes(index_path,limit=32*1024*1024)[0])
    need(index.get('schema')==1 and index.get('compiler_identity')==compiler,'same selected module index')
    capabilities={}
    backend_root=runtime_profile.bundle.stage if runtime_profile is not None else Path(component['worker']).parent.parent
    identity=coherent_component(component,gpu=gpu,selected_renderer=Path(environment['BB_GPU_PROCESS']),
        backend_root=backend_root,runtime_profile=runtime_profile,capability_sink=capabilities.update)
    if runtime_profile is not None:component={**component,'_runtime_profile':runtime_profile}
    with SourceProducts(gpu/'automatic-game-inputs/source-products-v1',check,
                        source_root=Path(catalog['game_root']))as products:
        report=prepare(records=(),units=(),layout=layout,catalog=catalog,table=lookup_table(records),
            component=component,identity=identity,root=root,gpu=gpu,nonce=nonce,cohort=cohort,
            check=check,native_runner=run_module,index=index,index_path=index_path,atomic_json=atomic_json,
            capabilities=capabilities,source_products=products,selected_choices=choices)
    if report['status']!='prepared':return report,saved
    current=report['runtime_records']
    need({k:v for k,v in current.items()if k!='records'}==header,'selected static publication changed scope')
    by_name.update((record['filename'],record)for record in current['records'])
    need(len(by_name)<=100000,'bounded extended static runtime records')
    return report,{**header,'records':list(by_name.values())}


def append_manifest(source,extra,destination,check):
    raw,_=checked_bytes(Path(extra['path']),limit=256*1024*1024,expected=extra['sha256'])
    need(len(raw.splitlines())<=100000,'static recipe count budget')
    from prepare_game_psos import rows
    count=0
    with Path(destination).open('xb')as stream:
        for path in (source,Path(extra['path'])):
            for row in rows(path):
                check();stream.write(json.dumps(row,sort_keys=True,separators=(',',':')).encode()+b'\n')
                if path!=source:count+=1
    return count
