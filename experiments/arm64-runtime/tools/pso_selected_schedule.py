"""Selected complete recipe proofs, indexed once and checked by actual events.

Watch a small owned cover, not hundreds of individual input directories. Only
the prior successful recipes' exact read set can satisfy the aggregate. This
never imports native artifacts or manufactures a worker result.
"""
from pathlib import Path
import hashlib,json,os,re,sqlite3,stat
from incremental_file_hashes import digest,stat_stamp,replaceable
from game_pso_owned_audit import checked_bytes
from launcher_game_catalog import directory,write_json
from recipe_preparation_schedule import input_cache,geometry_scope,geometry_protocol,pin,file_sha
from startup_change_journal import query,unchanged,checkpoint,event_rows,MAX_ROOTS,MAX_MESSAGE
from warm_product_inventory import Writer,Reader,plain,selection

HEX=re.compile('[0-9a-f]{64}')
MAX_RECIPES=100000

def need(value,message):
    if not value:raise ValueError(message)

def covered(path,roots):
    return any(path==root or path.is_relative_to(root)for root in roots)

def folder_pin(path):
    path=directory(path);s=path.stat()
    need(not s.st_mode&0o022,'owned nonpublic batch directory')
    return ['directory',s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid]

class Plan:
    def __init__(self,gpu,artifact,requests,libraries):
        self.gpu=gpu;self.artifact=artifact;self.requests=requests;self.libraries=libraries
        self.dependencies={artifact,requests,libraries};self.generations=set();self.ids=set();self.count=0;self.extended=False

    def add(self,unit):
        need(unit.get('record_type')=='offline-pso-input','original required recipe')
        from game_pso_progress_identity import input_identity
        cache=input_cache(self.gpu,input_identity(unit)['cache']);self.dependencies.add(cache)
        if not cache.is_relative_to(self.gpu/'cache'):
            self.generations.add(cache.parent.parent);self.extended=True
        geometry=geometry_scope(self.gpu,unit)
        if geometry is not None:
            ref=unit['owned_geometry_pso']['packet']
            need(type(ref['bytes'])is int and 0<ref['bytes']<=256*1024 and HEX.fullmatch(ref['sha256']),'bounded indexed GS packet')
            self.dependencies.add(geometry);self.generations.add(geometry.parent);self.extended=True
        self.ids.add(digest(unit));self.count+=1
        need(self.count<=MAX_RECIPES,'bounded required batch')

    def scope(self):
        need(self.extended and self.count==len(self.ids)and self.generations,'exact unique extended batch')
        roots={self.gpu/'cache',self.requests,self.libraries,*self.generations}
        need(len(roots)<=MAX_ROOTS,'bounded native event cover')
        for root in roots:directory(root)
        return dict(roots=sorted(map(str,roots)),dependencies=sorted(map(str,self.dependencies)),generation=str(sorted(self.generations)[0]))

class Batch:
    def __init__(self,manifest,*,context,local,gpu,artifact,progress,code_identity,fingerprint,rows,check):
        self.manifest=Path(manifest);self.gpu=gpu;self.artifact=artifact;self.progress=progress
        self.check=check;self.rows=rows;self.fingerprint=fingerprint;self.local=local
        base=directory(local['BB_MTL_LOCAL_AOT_ROOT']);cohort=local['BB_MTL_LOCAL_AOT_COHORT'];build=local['BB_MTL_LOCAL_AOT_BUILD_ID']
        self.requests=directory(base/cohort/'requests');self.libraries=directory(base/cohort/'artifacts'/build)
        self.manifest_pin=stat_stamp(self.manifest.lstat());sha=fingerprint(self.manifest,check)
        need(stat_stamp(self.manifest.lstat())==self.manifest_pin,'batch manifest changed')
        readers={}
        for name in ('pso_selected_schedule.py','warm_product_inventory.py'):
            raw,_=checked_bytes(Path(__file__).parent/name,limit=4*1024*1024,code_owners=(0,os.getuid()))
            value=hashlib.sha256(raw).hexdigest()
            if name=='pso_selected_schedule.py':
                # Share the exact reviewed transport identity used by the outer
                # schedule. Unknown readers still bind their actual full bytes.
                from quick_restart_preparation import _gpu_tool_identity
                value=_gpu_tool_identity(name,value)
            readers[name]=value
        # The exact SAME contract used by the individual native proofs. Queue
        # order, catalogue discovery and journal dispatch do not compile a
        # different current unit; their output manifest is bound in full.
        if isinstance(code_identity,dict)and code_identity.get('kind')=='pso-scheduling-protocols':
            from compilation_domains import recipe_schedule_identity
            code_identity=recipe_schedule_identity(code_identity)
            from quick_restart_preparation import recipe_reader_identity
            code_identity=recipe_reader_identity(code_identity)
        self.binding=dict(schema=1,kind='selected-verified-recipe-batch',manifest=sha,context=context,local=local,
            code=code_identity,readers=readers,geometry=geometry_protocol(check))
        self.path=progress/('selected-schedule-'+digest(self.binding)+'.json')
        self.previous=None;self.token=None;self.roots=[];self.scope=None;self.plan=None;self.writer=None;self.reader=None
        self.accepted=set();self.directory_rows={};self.failed=False;self.closed=False
        self.stats=dict(manifest_rows=0,proofs_collected=0,index_full_checks=0,row_lookups=0,verified_bytes=0,
            event_paths=0,unselected_events=0,changed_file_hashes=0,published=False,reused=False)

    def manifest_current(self):
        need(self.manifest==self.manifest.resolve(strict=True)and stat_stamp(self.manifest.lstat())==self.manifest_pin,'batch manifest changed after read')

    def validate_scope(self,scope):
        need(set(scope)=={'roots','dependencies','generation'},'batch scope fields')
        roots=[Path(p)for p in scope['roots']];deps=[Path(p)for p in scope['dependencies']]
        need(0<len(roots)<=MAX_ROOTS and len(set(roots))==len(roots)and 0<len(deps)<=MAX_RECIPES,'batch scope budgets')
        fixed={self.gpu/'cache',self.requests,self.libraries};auto=self.gpu/'automatic-game-inputs'
        need(fixed<=set(roots),'complete local/cache event cover')
        for root in roots:
            need(root in fixed or(root.parent==auto and HEX.fullmatch(root.name)),'exact selected compiler event root')
        generation=Path(scope['generation']);need(generation in roots and generation.parent==auto and HEX.fullmatch(generation.name),'indexed batch generation')
        for dep in deps:
            need(dep.is_absolute()and '..'not in dep.parts and covered(dep,roots),'selected dependency scope')
            if dep.is_relative_to(auto):
                parts=dep.relative_to(auto).parts
                need((len(parts)==2 and re.fullmatch('recipe-[0-9a-f]{64}',parts[1]))or
                     (len(parts)==3 and re.fullmatch('static-variant-[0-9a-f]{64}-[0-9a-f]{12}',parts[1])and parts[2]=='pipeline-cache'),'original GS/static dependency role')
        return roots

    def restore(self):
        try:
            self.check();s=self.path.lstat();need(s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,'private batch hint')
            saved=json.loads(checked_bytes(self.path,limit=MAX_MESSAGE)[0]);body=saved['body']
            need(set(saved)=={'body','sha256'}and digest(body)==saved['sha256'],'batch envelope')
            need(set(body)=={'schema','binding','recipes','scope','inventory','index_pin','journal','previous_full_native_recipe_proofs','artifact_authority'}
                and type(body['schema'])is int and body['schema']==1 and body['binding']==self.binding
                and body['previous_full_native_recipe_proofs']is True and body['artifact_authority']is False,'actual prior recipe aggregate')
            need(type(body['recipes'])is int and 0<body['recipes']<=MAX_RECIPES,'verified recipe count')
            need(isinstance(body['index_pin'],list)and len(body['index_pin'])==9 and all(type(v)is int for v in body['index_pin']),'complete private index pin')
            roots=self.validate_scope(body['scope']);selection(body['inventory'],body['scope'])
            self.previous=body;self.scope=body['scope'];self.roots=roots;self.token=body['journal']
            self.index_current();self.manifest_current();return True
        except(OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):
            self.previous=None;self.close_reader();return False

    def configure(self,plan):
        self.close_writer();self.plan=plan;self.scope=plan.scope();self.roots=self.validate_scope(self.scope)
        self.manifest_current();self.token=query(self.roots);self.previous=None;self.failed=False

    def close_reader(self):
        if self.reader is not None:self.reader.close();self.reader=None

    def close_writer(self):
        if self.writer is not None:self.writer.close();self.writer=None

    def index_current(self):
        descriptor=self.previous['inventory'];path,_=selection(descriptor,self.scope)
        current=plain(path,64*1024*1024)
        if self.reader is not None:need(current==self.reader.pin,'batch index changed while reading')
        if list(current)!=self.previous['index_pin']:
            self.get_reader();self.previous={**self.previous,'index_pin':list(self.reader.pin)}

    def get_reader(self):
        if self.reader is None:
            self.reader=Reader(self.previous['inventory'],self.scope,self.check)
            self.stats['index_full_checks']+=1;self.stats['verified_bytes']+=self.previous['inventory']['bytes']
        return self.reader

    def lookup(self,path):
        self.stats['row_lookups']+=1;return self.get_reader().get(str(path))

    def relevant(self,path):
        # A complete read set has a row for EVERY ancestor below the cover.
        # Reports/other products outside those exact dependencies cannot alter
        # an already verified current input manifest or its compiled products.
        return any(path==Path(p)or path.is_relative_to(p)or Path(p).is_relative_to(path)for p in self.scope['dependencies'])

    def current(self):
        self.manifest_current();self.index_current();old=self.token;value=query(self.roots,old)
        if value is None:return None
        if value.get('unchanged')is True:return value
        known={json.dumps(row,separators=(',',':'))for row in event_rows(old)};mounts={}
        for s in old['pins'].values():
            if s[0]in mounts and mounts[s[0]]!=s[-1]:return None
            mounts[s[0]]=s[-1]
        paths=set()
        for event in event_rows(value):
            if json.dumps(event,separators=(',',':'))in known:continue
            relative=Path(event[3].lstrip('/'))
            if '..'in relative.parts or event[0]not in mounts:return None
            paths.add(Path(mounts[event[0]])/relative)
        for path in paths:
            self.check();self.stats['event_paths']+=1
            if not self.relevant(path):self.stats['unselected_events']+=1;continue
            row=self.lookup(path)
            if row is None:self.stats['unselected_events']+=1;continue
            if row[0]=='directory':
                if folder_pin(path)!=row:return None
            elif row[0]=='file':
                need(len(row)==4 and isinstance(row[1],list)and len(row[1])==9 and type(row[3])is int and row[1][6]==row[3]and HEX.fullmatch(row[2]),'complete indexed file proof')
                before=pin(path)
                if before!=row[1]:
                    self.stats['changed_file_hashes']+=1
                    if file_sha(path,self.check)!=(row[2],row[3])or pin(path)!=before:return None
            else:return None
        self.check();self.manifest_current()
        return value if unchanged(value,self.roots)else None

    def save(self,body):
        saved=dict(body=body,sha256=digest(body))
        if len(json.dumps(saved,separators=(',',':')).encode())>MAX_MESSAGE or not replaceable(self.path):return False
        write_json(self.path,saved);return True

    def reuse(self):
        if self.previous is None:return None
        try:
            current=self.current()
            if current is None:return None
            self.check();self.manifest_current();self.index_current()
            if current.get('unchanged')is not True:
                token=checkpoint(current)
                if token is None:return None
                body={**self.previous,'journal':token}
                if not self.save(body):return None
                self.previous=body;self.token=token
            self.stats['reused']=True
            return dict(status='unchanged-schedule-reused',completed=self.previous['recipes'],persistent_schedule_reused=True,
                schedule_reuse_proof='selected-recipe-events',previous_actual_native_verification=True,full_manifest_preparation_verified=False,
                native_verification_invoked_this_call=False,runtime_full_key_and_artifact_checks_retained=True,runtime_cache_import_allowed=False)
        except(OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):return None
        finally:self.close_reader()

    def accept(self,unit,files):
        if self.failed:return
        try:
            if self.plan is None:
                plan=Plan(self.gpu,self.artifact,self.requests,self.libraries)
                for item in self.rows(self.manifest):self.check();self.stats['manifest_rows']+=1;plan.add(item)
                self.configure(plan)
            uid=digest(unit);need(uid in self.plan.ids,'same current required unit')
            if uid in self.accepted:return
            cache=input_cache(self.gpu,unit['namespace']['cache']);geometry=geometry_scope(self.gpu,unit)
            need(isinstance(files,list)and 0<len(files)<=128,'full original recipe read set')
            if self.writer is None:self.writer=Writer(self.scope,self.check)
            for ref in files:
                path=Path(ref['path']);need(covered(path,self.roots)and(path.is_relative_to(self.gpu/'cache')or path.is_relative_to(self.requests)or path.is_relative_to(self.libraries)or path.is_relative_to(cache)or geometry is not None and path.parent==geometry),'exact original recipe file role')
                need(set(ref)=={'path','pin','sha256','bytes'}and isinstance(ref['pin'],list)and len(ref['pin'])==9 and all(type(v)is int for v in ref['pin'])and type(ref['bytes'])is int and ref['bytes']==ref['pin'][6]and HEX.fullmatch(ref['sha256']),'original complete file proof')
                row=['file',ref['pin'],ref['sha256'],ref['bytes']]
                previous=self.writer.connection.execute('SELECT value FROM records WHERE path=?',(str(path),)).fetchone()
                if previous is None:self.writer.add(str(path),row)
                else:
                    old=json.loads(previous[0]);need(old[0]=='file'and old[2:]==row[2:],'consistent shared recipe bytes')
                    if old!=row:self.writer.connection.execute('UPDATE records SET value=? WHERE path=?',(json.dumps(row,separators=(',',':')),str(path)))
                parent=path.parent
                while covered(parent,self.roots):
                    key=str(parent)
                    if key not in self.directory_rows:
                        value=folder_pin(parent);self.directory_rows[key]=value;self.writer.add(key,value)
                    if parent in self.roots:break
                    parent=parent.parent
            self.accepted.add(uid);self.stats['proofs_collected']+=1
        except(OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):self.failed=True;self.close_writer()

    def publish(self,result,count):
        try:
            if self.failed or self.plan is None or self.writer is None or self.token is None:return False
            need(result.get('status')=='completed'and result.get('required_preparation_complete')is True
                and type(count)is int and count==self.plan.count==len(self.accepted),'all current recipes actually verified')
            need(result.get('manifest_sha256')==self.binding['manifest'],'same completed native queue manifest')
            self.check();self.manifest_current()
            descriptor=self.writer.finish();self.writer=None
            path,_=selection(descriptor,self.scope)
            body=dict(schema=1,binding=self.binding,recipes=count,scope=self.scope,inventory=descriptor,index_pin=list(plain(path,64*1024*1024)),
                journal=self.token,previous_full_native_recipe_proofs=True,artifact_authority=False)
            self.previous=body;current=self.current()
            if current is None:return False
            token=checkpoint(current)
            if token is None:return False
            body={**self.previous,'journal':token};self.manifest_current()
            if not self.save(body):return False
            self.previous=body;self.token=token;self.stats['published']=True;return True
        except(OSError,ValueError,KeyError,TypeError,sqlite3.DatabaseError):return False
        finally:self.close_reader();self.close_writer()

    def close(self):
        self.close_reader();self.close_writer();self.closed=True
