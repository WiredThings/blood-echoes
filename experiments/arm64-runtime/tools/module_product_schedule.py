"""Scheduling reuse of source-validated modules; never native import authority.

The existing controller retains target discovery, new captures, native misses
and final receipt checks. Only redundant original-container extraction is
skipped with unchanged module bytes and actual selected-source byte proofs.
"""
from pathlib import Path
import json,os,re,stat
from launcher_game_catalog import directory,digest,file_sha,write_json
from game_pso_owned_audit import checked_bytes
from incremental_file_hashes import Hashes,replaceable,stat_stamp
from startup_change_journal import query,unchanged
from game_shader_catalog import LIMIT

MAX_RECEIPT=16*1024*1024
CASE=re.compile(r'module-[0-9a-f]{64}-[0-9a-f]{16}')
# Actual admission/association/source readers. Discovery, CLI runners and
# reports are outside this proof; concrete module inputs and native compiler
# identities remain in the original per-module key and full file read set.
VALIDATORS=('game_module_admission.py',
 'geometry_packet_admission.py',
 'game_module_inputs.py',
 'game_shader_catalog.py',
 'gnm_shader_metadata.py',
 'decode_shader_cache.py',
 'game_pso_owned_audit.py',
 'game_pso_progress_identity.py',
 'fetch_projection_inputs.py')
# Exact reviewed extraction, including shared receipt/ABI/fetch readers and
# the original decoder's SELF support closure. Unknown versions cannot adopt.
SEPARATED_VALIDATORS={'game_module_admission.py': 'dd0a4ff11d5f1613b9243bf45b5bb4a19b0d30b925e92e0c45f22a1b2c28174e',
 'geometry_packet_admission.py': '94f1cc22eb57c4c32c6f66c5a83c0e50e8fde6be8778277aeae840584f9c91fb',
 'game_module_inputs.py': 'a620375e0359f4bfc6cf5277b69c7cc7d405c6b542e1eea7233746fdf33a9df0',
 'game_shader_catalog.py': '9fbd13deb17d81493ddac5d7217c922e0bd0381fe7a1fd3456d93b9ca1cb3117',
 'gnm_shader_metadata.py': '158c5e3f429ee797f5a7c08930196ac0e4c06e85ad802cff3d81493213cc178b',
 'decode_shader_cache.py': '28fb8ed74afaeb1adffe466da9a7a92247bea7382f011645988242e0292117d5',
 'game_pso_owned_audit.py': '5362e76ced0ce5f1b865f2a141f328b96f15f4c452fc0eaa909f1583c03999d5',
 'game_pso_progress_identity.py': 'de4d4ddd075d4d1076a13e0f0712290f5dfe819d4495cf190258bb821e858ed7',
 'fetch_projection_inputs.py': '14d83ab9cfb1043b19964654c97ba8a75d44c27ee38587fe44cee36645423536',
 'source_decoder': '7b02bcdaaa1315beeed6463414bbe1ea8f7fa1cb28bbe1113b0c4ffb50c18a57'}
PREVIOUS_V4_VALIDATORS={'run_game_module_contracts.py': '9e3188baad02ad85326d3554c0fa9db821114ac2a8beedf2dd02cca410990c1b',
 'run_owned_geometry_contracts.py': '0475a6b30d53c2ed890034929ee9c0061b0ee08fb2672bffea8d1887bfbc3e31',
 'complete_geometry_psos.py': 'ab244df4995a484d1263c28fa6a07d55a25e8a21c955b0637463b402c4f3d21a',
 'game_module_inputs.py': 'a620375e0359f4bfc6cf5277b69c7cc7d405c6b542e1eea7233746fdf33a9df0',
 'game_shader_catalog.py': '9fbd13deb17d81493ddac5d7217c922e0bd0381fe7a1fd3456d93b9ca1cb3117',
 'gnm_shader_metadata.py': '158c5e3f429ee797f5a7c08930196ac0e4c06e85ad802cff3d81493213cc178b',
 'decode_shader_cache.py': '28fb8ed74afaeb1adffe466da9a7a92247bea7382f011645988242e0292117d5',
 'launcher_game_modules.py': '258aa1f2b634344a1f8327f4fad46da8009d5605c27844b7fdd1c0ce25c50a32'}
PREVIOUS_V4_READER='c00845ac2ca2c815237af3b57c7b9f935e98d9a2961d8f3a605361a252895eec'
# Storage/reporting edits do not change full native validation. Bump this
# protocol if source/read-set admission semantics change, not for text edits.
READER_PROTOCOL='full-readset-source-epoch-v4'
# Reviewed schema3 reader, not a salt or today's source digest. Legacy reuse
# additionally requires ALL eight actual semantic validators to match; only
# generic source/native proofs are eligible, never typed/inventory contracts.
LEGACY_V3_READER_SHA256='61c902c4aaf9112ba928c94693c4b800fc2d35015cf1d849eb962bca7dc5fef5'
LEGACY_READERS={'full-readset-source-epoch-v4':{LEGACY_V3_READER_SHA256}}

class ModuleProducts:
    def __init__(self,*,root,source,compiler,catalog,check,catalog_value=None):
        self.root=directory(root);self.source=directory(source);self.check=check
        self.readonly_source=stat.S_IMODE(self.source.stat().st_mode)==0o500
        self.catalog_path=Path(catalog);self.catalog_sha=file_sha(catalog,check)[0]
        self.catalog=catalog_value;self.source_hashes=None;self.legacy_hits=0;self.leaf_hits=0;self.native_legacy_hits=0
        tools=Path(__file__).parent
        from module_source_products import decoder_identity
        self.binding=dict(schema=5,reader_protocol=READER_PROTOCOL,compiler=compiler,
            validators={**{name:file_sha(tools/name,check)[0]for name in VALIDATORS},'source_decoder':decoder_identity()})
        self.producer=dict(reader_source_sha256=file_sha(tools/'module_product_schedule.py',check)[0],
            typed_validator_sha256=file_sha(tools/'game_companion_modules.py',check)[0])
        self.path=self.root.parent/('module-products-'+compiler+'-'+digest(self.binding)+'.json')
        self.source_token=None;self.source_queried=False;self.origin_matches={};self.prior={};self.verified={};self.hits=0
        self.native_prior={};self.native_verified={};self.native_hits=0
        self.legacy_loaded=False;self.legacy_prior={};self.legacy_native={};self.legacy_reads=0
        self.compatible_loaded=False;self.compatible_prior={};self.compatible_native={};self.compatible_reads=0;self.compatible_hits=0
        self.receipt_digest=None;self.receipt_stamp=None
        try:
            info=self.path.lstat()
            if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:return
            saved=json.loads(checked_bytes(self.path,limit=MAX_RECEIPT)[0]);body=saved['body']
            if set(saved)!={'body','sha256'}or digest(body)!=saved['sha256']or body['binding']!=self.binding:return
            if not isinstance(body['verified'],dict)or len(body['verified'])>100000:return
            native=body.get('native_verified',{})
            if not isinstance(native,dict)or len(native)>100000:return
            self.prior=body['verified'];self.native_prior=native
            # This exact body was authenticated above. A matching full file
            # stamp later permits a quiet publication only after the original
            # source/read-set verification, never as permission to skip it.
            after=self.path.lstat()
            if stat_stamp(after)==stat_stamp(info):
                self.receipt_digest=saved['sha256'];self.receipt_stamp=stat_stamp(after)
        except(OSError,ValueError,KeyError,TypeError):pass

    def _compatible_v4(self):
        if self.compatible_loaded:return
        self.compatible_loaded=True
        if self.binding['validators']!=SEPARATED_VALIDATORS:return
        binding=dict(schema=4,reader_protocol=READER_PROTOCOL,compiler=self.binding['compiler'],validators=PREVIOUS_V4_VALIDATORS)
        path=self.root.parent/('module-products-'+self.binding['compiler']+'-'+digest(binding)+'.json')
        try:
            self.check();info=path.lstat()
            if info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:return
            saved=json.loads(checked_bytes(path,limit=MAX_RECEIPT)[0]);body=saved['body']
            if set(saved)!={'body','sha256'}or digest(body)!=saved['sha256']or body['binding']!=binding:return
            producer=body['producer']
            if set(producer)!={'reader_source_sha256','typed_validator_sha256'}or producer['reader_source_sha256']!=PREVIOUS_V4_READER:return
            if not isinstance(producer['typed_validator_sha256'],str)or not re.fullmatch(r'[0-9a-f]{64}',producer['typed_validator_sha256']):return
            source=body['verified'];native=body.get('native_verified',{})
            if not isinstance(source,dict)or not isinstance(native,dict)or max(len(source),len(native))>100000:return
            self.compatible_prior=source;self.compatible_native=native;self.compatible_reads+=1
        except(OSError,ValueError,KeyError,TypeError):pass

    def _legacy_generic(self):
        if self.legacy_loaded:return
        self.legacy_loaded=True
        if self.binding['validators']!=SEPARATED_VALIDATORS:return
        # One lazy migration, bounded by the original receipt byte budget.
        # Ordinary complete hits do not enumerate other ledgers. Old files are
        # read only; each used row still passes the current epoch/file checks.
        candidates=[];prefix='module-products-'+self.binding['compiler']+'-'
        for path in self.root.parent.glob(prefix+'*.json'):
            if path==self.path or not re.fullmatch(re.escape(prefix)+r'[0-9a-f]{64}\.json',path.name):continue
            try:
                info=path.lstat()
                if info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600 and 0<info.st_size<=MAX_RECEIPT:candidates.append((info.st_mtime_ns,path,info.st_size))
            except OSError:continue
        read=0
        for _,path,size in sorted(candidates,reverse=True):
            if read+size>MAX_RECEIPT:continue
            read+=size;self.check()
            try:
                saved=json.loads(checked_bytes(path,limit=MAX_RECEIPT)[0]);body=saved['body'];binding=body['binding'];values=binding['validators']
                if set(saved)!={'body','sha256'}or saved['sha256']!=digest(body):continue
                if type(binding.get('schema'))is not int or binding['schema']!=3 or binding.get('compiler')!=self.binding['compiler']:continue
                if set(binding)!={'schema','compiler','validators'}or set(values)!=set(PREVIOUS_V4_VALIDATORS)|{'module_product_schedule.py','game_companion_modules.py'}:continue
                if values['module_product_schedule.py']not in LEGACY_READERS.get(self.binding['reader_protocol'],())or not re.fullmatch(r'[0-9a-f]{64}',values['game_companion_modules.py']):continue
                if any(values[n]!=sha for n,sha in PREVIOUS_V4_VALIDATORS.items()):continue
                source=body['verified'];native=body.get('native_verified',{})
                if not isinstance(source,dict)or not isinstance(native,dict)or max(len(source),len(native))>100000:continue
                self.legacy_reads+=1
                for key,row in source.items():self.legacy_prior.setdefault(key,row)
                for key,row in native.items():self.legacy_native.setdefault(key,row)
            except(OSError,ValueError,KeyError,TypeError):continue

    def _origin(self):
        if not self.source_queried:
            self.source_token=query([self.source]);self.source_queried=True
        return dict(source=str(self.source),catalog=self.catalog_sha,journal=self.source_token)

    def _same_origin(self,origin):
        if not(isinstance(origin,dict)and origin.get('source')==str(self.source)
            and origin.get('catalog')==self.catalog_sha and self.readonly_source):return False
        # One preparation phase may reuse many contracts from the exact same
        # source epoch. Every file pin is still checked on use; publish makes a
        # fresh source-history query before the controller returns any result.
        key=digest(origin)
        if self.origin_matches.get(key) is True:return True
        if (key in self.origin_matches and self.source_token is not None
                and self.source_token!=origin.get('journal')):return False
        matched=unchanged(origin.get('journal'),[self.source])
        if matched and not self.source_queried:
            self.source_token=origin['journal'];self.source_queried=True
        # Alternating valid and stale epochs must not re-query earlier rows.
        # A refusal only selects the original full per-module validator.
        self.origin_matches[key]=matched
        return matched

    def _source_stamp(self,path):
        p=Path(path)
        if p!=p.resolve(strict=True)or not p.is_relative_to(self.source):raise ValueError('selected module source scope')
        s=p.lstat()
        maximum=65536 if p==self.source/'sce_sys/param.sfo'else LIMIT
        if not stat.S_ISREG(s.st_mode)or s.st_uid!=os.getuid()or s.st_nlink!=1 or s.st_mode&0o222 or not 0<s.st_size<=maximum:raise ValueError('bounded readonly selected module source required')
        return stat_stamp(s)

    def _current_source(self,proof):
        """A previous full extraction stays valid for these exact source bytes.

        A catalog is selection, not byte authority. Recheck the selected SFO
        and container against actual mutation-sensitive file/digest proofs.
        Unrelated containers, catalog rows and source-view paths do not matter.
        """
        if not self.readonly_source or not isinstance(proof,dict):return False
        if self.catalog is None:self.catalog=json.loads(checked_bytes(self.catalog_path,limit=32*1024*1024,expected=self.catalog_sha)[0])
        catalog=self.catalog
        if Path(catalog['game_root'])!=self.source:return False
        game=catalog['game_identity']
        if (proof['title_id'],proof['app_ver'],proof['sfo_sha256'])!=(game['TITLE_ID'],game['APP_VER'],game['sfo_sha256']):return False
        rel=Path(proof['container_path'])
        if rel.is_absolute()or '..'in rel.parts or str(rel)!=proof['container_path']:return False
        matches=[p for p in catalog['packages']if p['path']==str(rel)]
        if len(matches)!=1:return False
        package=matches[0]
        if package['kind']not in('shader','embedded')or package.get('debug')is not False or package['sha256']!=proof['container_sha256']or proof['code_prefix_verified']is not True:return False
        if self.source_hashes is None:
            path=self.root.parent/('module-source-leaves-'+digest(str(self.source))+'.json')
            self.source_hashes=Hashes(path,dict(schema=1,role='selected-module-source-leaves',source=str(self.source)),
                hasher=file_sha,check=self.check,source_stamp=self._source_stamp)
        for path,want in((self.source/'sce_sys/param.sfo',proof['sfo_sha256']),(self.source/rel,proof['container_sha256'])):
            if self.source_hashes.get(path)[0]!=want:return False
        return True

    def identity(self,entry):
        # No reference can hide in the skipped administrative/inventory area.
        packet=Path(entry['packet']);case=packet.parent.parent
        if case.parent!=self.root or not CASE.fullmatch(case.name):return None
        if packet!=case/'input/packet.json'or Path(entry['receipt'])!=case/'output/result.json'or Path(entry['spirv'])!=case/'output/module.spv':return None
        return digest(entry)

    def packet(self,uid,entry):
        self.check();key=self.identity(entry)
        row=self.prior.get(uid)
        if key is not None and row is None:
            self._compatible_v4();row=self.compatible_prior.get(uid)
            if row is None:self._legacy_generic();row=self.legacy_prior.get(uid)
        if key is None or not isinstance(row,dict)or row.get('identity')!=key:return None
        path=Path(entry['packet'])
        info=path.lstat()
        if info.st_nlink!=1 or info.st_mode&0o022:raise ValueError('linked or writable module packet')
        packet=json.loads(checked_bytes(path,limit=256*1024,expected=entry['packet_sha256'])[0])
        proof=packet.get('source_provenance')
        if row.get('source')!=proof:return None
        if proof is not None:
            if not self._current_source(proof):return None
            self.leaf_hits+=1
        elif self._same_origin(row.get('origin')):self.legacy_hits+=1
        else:return None
        # Keep all actual frozen input byte/length/path checks. The only omitted
        # work is re-extracting the SAME code from its unchanged source archive.
        total=0
        for name in ('code','profile','spec','flat','expected_spirv','walker'):
            ref=packet[name]
            if ref is None:
                if name!='walker'or packet['walker_bytes']!=0:raise ValueError('module null input')
                continue
            p=Path(ref['path'])
            if p.parent!=path.parent or p.name!=ref['name']:raise ValueError('module frozen input root')
            info=p.lstat()
            if info.st_nlink!=1 or info.st_mode&0o022:raise ValueError('linked or writable module input')
            raw,_=checked_bytes(p,expected=ref['sha256']);total+=len(raw)
            if len(raw)!=ref['bytes']or total>2*1024*1024:raise ValueError('module frozen input extent')
        self.hits+=1;return packet

    def record(self,uid,entry):
        key=self.identity(entry)
        if key is not None:
            packet=json.loads(checked_bytes(Path(entry['packet']),limit=256*1024,expected=entry['packet_sha256'])[0])
            proof=packet.get('source_provenance')
            if proof is not None and not self._current_source(proof):return
            self.verified[uid]=dict(identity=key,source=proof,origin=self._origin()if proof is None else None)

    def _legacy_case(self,entry):
        """One indexed generic module from the SAME compiler, not a search root.

        COW cache migration retains original packet/receipt paths. The normal
        full validator already admits these; retain that real provenance rather
        than rewriting packets or receipts to manufacture local-path matches.
        """
        try:
            packet=Path(entry['packet']).absolute();case=packet.parent.parent;root=case.parent
            if root==self.root:return None
            if not CASE.fullmatch(case.name)or packet!=case/'input/packet.json':return None
            if Path(entry['receipt'])!=case/'output/result.json'or Path(entry['spirv'])!=case/'output/module.spv':return None
            if root.name!=self.root.name or root.parent.name!=self.root.parent.name or self.root.parent.name!='automatic-game-inputs':return None
            def state(gpu):
                if gpu.name=='arm64-native-v1':gpu=gpu.parent
                if not re.fullmatch(r'gui-gpu-local-aot-[0-9]+',gpu.name):raise ValueError('registered GPU root')
                return gpu.parent
            if state(root.parent.parent)!=state(self.root.parent.parent):return None
            return case
        except(OSError,ValueError,KeyError,TypeError):return None

    def _native_pin(self,path,entry=None):
        path=Path(path).absolute()
        allowed=(self.root,self.root.parent.parent/'cache')
        legacy=self._legacy_case(entry)if entry is not None else None
        if legacy is not None:allowed+= (legacy,)
        if path!=path.resolve(strict=True)or not any(path.is_relative_to(r)for r in allowed):raise ValueError('native module proof scope')
        info=path.lstat()
        if not stat.S_ISREG(info.st_mode)or info.st_uid!=os.getuid()or info.st_nlink!=1 or info.st_mode&0o022 or not 0<info.st_size<=2*1024*1024:raise ValueError('native module proof file')
        return stat_stamp(info)

    def native_key(self,kind,entry,current):
        value=dict(schema=3,kind=kind,entry=entry,current=current)
        if kind!='generic-module':value.update(source=str(self.source),catalog=self.catalog_sha,
            typed_validator=self.producer['typed_validator_sha256'])
        key=digest(value)
        return key if kind=='generic-module'else'typed:'+self.producer['typed_validator_sha256']+':'+key

    def _native_directory_pin(self,path,entry=None):
        path=Path(path).absolute()
        legacy=self._legacy_case(entry)if entry is not None else None
        if path!=path.resolve(strict=True)or path==self.root or not(path.is_relative_to(self.root)or legacy is not None and path.is_relative_to(legacy)):raise ValueError('native module directory scope')
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode)or info.st_uid!=os.getuid()or info.st_mode&0o022:raise ValueError('native module directory')
        return stat_stamp(info)

    def reuse_native(self,kind,entry,current):
        """Reuse only a successful exact contract with unchanged entire read set.

        Generic modules check their selected source leaves; other contracts
        retain source continuity through phase publication.
        Changed files go through the original complete validator, never a fake
        successful native result. No runtime importer uses this proof.
        """
        key=self.native_key(kind,entry,current)
        row=self.native_verified.get(key,self.native_prior.get(key))
        compatible=False
        if row is None and self.readonly_source:
            self._compatible_v4();row=self.compatible_native.get(key);compatible=row is not None
        if row is None and kind=='generic-module'and self.readonly_source:
            self._legacy_generic();row=self.legacy_native.get(key)
        try:
            if row is None or not self.readonly_source:return False
            files=row['files']
            if set(row)!={'files','directories','origin','source'}or not isinstance(files,dict)or not 1<=len(files)<=128:return False
            if row['source']is not None:
                if kind!='generic-module'or not self._current_source(row['source']):return False
            elif not self._same_origin(row['origin']):return False
            dirs=row['directories']
            legacy=self._legacy_case(entry)
            expected={str(Path(p).parent)for p in files if Path(p).parent.is_relative_to(self.root)or legacy is not None and Path(p).parent.is_relative_to(legacy)}
            if not isinstance(dirs,dict)or set(dirs)!=expected:return False
            if any(self._native_directory_pin(p,entry)!=pin for p,pin in dirs.items()):return False
            for path,pin in files.items():
                self.check()
                if self._native_pin(path,entry)!=pin:return False
            self.native_verified[key]=row;self.native_hits+=1
            if compatible:self.compatible_hits+=1
            if row['source']is None:self.native_legacy_hits+=1
            return True
        except(OSError,ValueError,KeyError,TypeError):return False

    def begin_native(self,kind,entry,current,paths,*,source_proof=None):
        try:
            if not self.readonly_source:return None
            if source_proof is not None and(kind!='generic-module'or not self._current_source(source_proof)):return None
            files={str(Path(p).absolute()):self._native_pin(p,entry)for p in paths}
            if not 1<=len(files)<=128:return None
            legacy=self._legacy_case(entry)
            dirs={str(Path(p).parent):self._native_directory_pin(Path(p).parent,entry)for p in files if Path(p).parent.is_relative_to(self.root)or legacy is not None and Path(p).parent.is_relative_to(legacy)}
            return self.native_key(kind,entry,current),dict(files=files,directories=dirs,origin=self._origin()if source_proof is None else None,source=source_proof),entry
        except(OSError,ValueError,KeyError,TypeError):return None

    def record_native(self,attempt):
        """Call only AFTER the original successful full semantic validation."""
        if attempt is None:return False
        key,row,entry=attempt
        try:
            if any(self._native_pin(p,entry)!=pin for p,pin in row['files'].items()):return False
            if any(self._native_directory_pin(p,entry)!=pin for p,pin in row['directories'].items()):return False
            self.native_verified[key]=row;return True
        except(OSError,ValueError,KeyError,TypeError):return False

    def publish(self):
        self.check()
        self.origin_matches.clear() # A later phase must prove its source epoch anew.
        stable_source=unchanged(self.source_token,[self.source])
        if (self.legacy_hits or self.native_legacy_hits)and not stable_source:raise ValueError('registered source changed during module reuse')
        if self.source_hashes is not None:
            if directory(self.source)!=self.source or stat.S_IMODE(self.source.stat().st_mode)!=0o500:raise ValueError('selected source readonly scope changed')
            self.source_hashes.publish()
        if not self.readonly_source or not(self.verified or self.native_verified)or not replaceable(self.path):return False
        # This is a per-input SOURCE proof. Packet SHA and every frozen input
        # are rechecked on use, while the original controller still checks the
        # native receipt/SPIR-V/nonce/cohort. Unrelated products and report files
        # cannot invalidate an already proved packet. No whole-cache read pass.
        # Generic rows keep their stable keys. Superseded typed validator
        # namespaces need not grow this one original bounded receipt forever.
        typed='typed:'+self.producer['typed_validator_sha256']+':'
        native={k:v for k,v in self.native_prior.items()if not k.startswith('typed:')or k.startswith(typed)}
        body=dict(binding=self.binding,producer=self.producer,
            verified={**self.prior,**self.verified},native_verified={**native,**self.native_verified})
        saved=dict(body=body,sha256=digest(body))
        if saved['sha256']==self.receipt_digest:
            try:
                if stat_stamp(self.path.lstat())==self.receipt_stamp:return True
            except OSError:pass
        if len(json.dumps(saved,separators=(',',':')).encode())>MAX_RECEIPT:return False
        write_json(self.path,saved);return True
