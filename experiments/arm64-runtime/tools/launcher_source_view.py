"""Admit the ORIGINAL mod view without weakening canonical shader readers.

Replay the admitted original merge algorithm into our own temporary link tree,
compare it to the actual final app0, then clonefile each exact canonical source
into an immutable local CoW snapshot. Never hardlink, copy fallback, edit a game
file, replace a mod, or change the actual exec arguments.
"""
from pathlib import Path
from fnmatch import fnmatchcase
import contextlib, ctypes, errno, fcntl, hashlib, importlib.util, io, json, os, re, secrets, shutil, stat, sys, tempfile, time
from launcher_game_catalog import directory, file_sha, digest, write_json
from incremental_file_hashes import Hashes,replaceable,stat_stamp,unique
from bisect import bisect_left

MAX_FILES=100000
MAX_BYTES=128*1024*1024*1024
# Native history already has bounded roots/events and a 1 MiB wire limit.
# A complete valid overlap can exceed the old 16 KiB selection envelope.
# Preserve it verbatim; keep the small non-journal envelope bounded separately.
from startup_change_journal import MAX_MESSAGE as JOURNAL_MAX_BYTES
SELECTION_ENVELOPE_MAX_BYTES=16384
SELECTION_MAX_BYTES=JOURNAL_MAX_BYTES+SELECTION_ENVELOPE_MAX_BYTES+len(',"journal":\n')


class SnapshotUnavailable(OSError):
    pass


def need(value,message):
    if not value:raise ValueError(message)


def clone_metadata(path,size):
    """Structural checks only; final whole-read-set hashes remain authoritative."""
    path=Path(path).absolute()
    need(path==path.resolve(strict=True),'linked CoW source or destination refused')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        info=os.fstat(fd)
        need(stat.S_ISREG(info.st_mode)and info.st_uid==os.getuid()and info.st_size==size,
             'owned regular CoW file with recorded size required')
        return info
    finally:os.close(fd)


def clone(source,target):
    """Real APFS CoW only. A failure never falls through to a large copy."""
    api=ctypes.CDLL('/usr/lib/libSystem.B.dylib',use_errno=True).clonefile
    api.argtypes=(ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int);api.restype=ctypes.c_int
    if api(os.fsencode(source),os.fsencode(target),0):
        code=ctypes.get_errno()
        raise SnapshotUnavailable(code,'APFS source snapshot unavailable: '+os.strerror(code))

# Only this real kernel-backed function enables the sealed-source optimization.
# Custom/injected clone callbacks retain full destination byte verification.
KERNEL_CLONE=clone


def previous_snapshot(views,check):
    """A retained fully verified readonly view, never a guessed file digest."""
    from game_pso_owned_audit import checked_bytes
    try:
        saved=json.loads(checked_bytes(views/'last-verified-view.json',limit=4096)[0])
        need(type(saved['schema'])is int and saved['schema']==1,'retained view schema')
        name=saved['generation'];identity=saved['identity']
        need(isinstance(identity,str)and len(identity)==64 and all(c in '0123456789abcdef'for c in identity),'retained view identity')
        need(isinstance(name,str)and Path(name).name==name and(name==identity or name.startswith(identity+'-retry-')),'retained view generation')
        generation=directory(views/name);view=directory(generation/'view')
        raw,_=checked_bytes(generation/'READY.json',limit=32*1024*1024,expected=saved['ready_sha256']);ready=json.loads(raw)
        need(type(ready['schema'])is int and ready['schema']==1 and ready['identity']==identity and digest(ready['proof'])==identity,'retained complete source proof')
        records=ready['proof']['files'];need(isinstance(records,list)and 0<len(records)<=MAX_FILES,'retained source count')
        for row in records:
            relative=Path(row['path']);need(not relative.is_absolute()and '..'not in relative.parts and str(relative)==row['path'],'retained source relative path')
        hashes=Hashes(views/('snapshot-metadata-'+name+'.json'),
            digest(dict(schema=1,role='readonly-mod-view',identity=identity,view=str(view))),
            hasher=file_sha,check=check,watch_roots=[view],recheck_events=True)
        if not hashes.journal_valid:return None
        verify_snapshot(view,records,check,hashes)
        hashes.verify()
        if not hashes.journal_valid:return None
        rows={}
        for row in records:
            source=view/row['path'];entry=hashes.seen[str(source)]
            rows[(row['source'],row['sha256'],row['bytes'])]=(source,entry)
        return dict(view=view,rows=rows)
    except(OSError,ValueError,KeyError,TypeError):return None


def sealed_clone(source,target,entry):
    """Retained readonly snapshot copy; keep its original stricter admission."""
    return verified_clone(source,target,entry,readonly_source=True)


def verified_clone(source,target,entry,*,readonly_source=False):
    """Clone the exact already hashed inode with fclonefileat, no byte reread.

    Both fstat pins include inode, mode, link count, size, mtime and ctime. A
    current source may be writable: its full digest was read in this call,
    the kernel clones that pinned descriptor, and a changed pin rejects the
    construction. Seal the new private destination before carrying its proof.
    Final source/read-set, mapping and snapshot checks remain authoritative.
    Only the real kernel clone path calls this helper; injected copy callbacks
    still require complete destination hashing. No new compiler admission.
    """
    source=Path(source);target=Path(target)
    need(source==source.resolve(strict=True)and target.parent==target.parent.resolve(strict=True),'canonical sealed clone paths')
    fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC);parent=None
    try:
        parent=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
        before=os.fstat(fd)
        if stat_stamp(before)!=entry['stamp']:return None
        if readonly_source and(stat.S_IMODE(before.st_mode)!=0o400 or before.st_nlink!=1):return None
        need(stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid(),'owned verified clone source')
        api=ctypes.CDLL('/usr/lib/libSystem.B.dylib',use_errno=True).fclonefileat
        api.argtypes=(ctypes.c_int,ctypes.c_int,ctypes.c_char_p,ctypes.c_int);api.restype=ctypes.c_int
        if api(fd,parent,os.fsencode(target.name),0):
            code=ctypes.get_errno();raise SnapshotUnavailable(code,'verified APFS clone failed: '+os.strerror(code))
        need(stat_stamp(os.fstat(fd))==entry['stamp'],'verified source changed during kernel clone')
        if not readonly_source:target.chmod(0o400)
        dest=clone_metadata(target,entry['bytes'])
        need(dest.st_nlink==1 and(dest.st_dev,dest.st_ino)!=(before.st_dev,before.st_ino)
             and stat.S_IMODE(dest.st_mode)==0o400 and dest.st_mtime_ns==before.st_mtime_ns,'verified clone inode/attributes differ')
        return dict(stamp=stat_stamp(dest),sha256=entry['sha256'],bytes=entry['bytes'])
    finally:
        if parent is not None:os.close(parent)
        os.close(fd)


def remember_snapshot(views,view,identity,check):
    path=views/'last-verified-view.json'
    if not replaceable(path):return False
    value=dict(schema=1,generation=view.parent.name,identity=identity,
        ready_sha256=file_sha(view.parent/'READY.json',check)[0])
    from game_pso_owned_audit import checked_bytes
    try:
        if stat.S_IMODE(path.lstat().st_mode)==0o600 and json.loads(checked_bytes(path,limit=4096)[0])==value:return True
    except(OSError,ValueError,KeyError,TypeError):pass
    write_json(path,value);return True


def absolute(value,stage):
    path=Path(value)
    # The original shell runs from stage and mods.build_overlay resolves the
    # selected input path. Normalize at this admission boundary, then retain
    # the strict canonical/ownership checks in all actual source readers.
    return(path if path.is_absolute()else stage/path).resolve(strict=False)


def load_original(stage,runtime_profile=None):
    stage=runtime_profile.code(stage)if runtime_profile is not None else directory(stage)
    if runtime_profile is not None:
        from launcher_runtime_profile import code_bytes
        parity=json.loads(code_bytes(stage/'SOURCE-PARITY.json')[0])
        path=stage/'scripts/mods.py';value=code_bytes(path,limit=4*1024*1024,content=False)[1]['sha256']
    else:
        parity=json.loads((stage/'SOURCE-PARITY.json').read_text())
        path=stage/'scripts/mods.py';value,_=file_sha(path)
    need(value==parity['effective_sources']['scripts/mods.py'],'original mod algorithm changed')
    spec=importlib.util.spec_from_file_location('_blood_echoes_admitted_mods_'+value,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module,value


def plain_tree(root,check,*,snapshot=False):
    """Inventory owned canonical leaves without following any directory links."""
    root=directory(root);seen=set();files={}
    def traversal_error(error):raise error
    for parent,dirs,names in os.walk(root,followlinks=False,onerror=traversal_error):
        check();folder=Path(parent);info=folder.lstat()
        need(folder==folder.resolve(strict=True)and stat.S_ISDIR(info.st_mode)and info.st_uid==os.getuid(),
             'owned canonical source directory')
        stamp=(info.st_dev,info.st_ino)
        need(stamp not in seen,'source-view alias or cycle');seen.add(stamp)
        if snapshot:need(not(info.st_mode&0o222),'source snapshot directory must remain readonly')
        # os.walk will skip linked directories, but they must be rejected even
        # when the link would contribute no leaves to the inventory.
        for name in dirs:directory(folder/name)
        for name in sorted(names):
            path=folder/name
            need(path==path.resolve(strict=True),'linked original game source refused')
            info=path.lstat();need(stat.S_ISREG(info.st_mode)and info.st_uid==os.getuid(),'owned original game source')
            if snapshot:
                need(not(info.st_mode&0o222),'source snapshot file must remain readonly')
                need(info.st_nlink==1,'source snapshot file has an alias')
            files[str(path.relative_to(root))]=path
            need(len(files)<=MAX_FILES,'original source file-count budget')
    return files


def mapping(root,origins,check):
    root=directory(root);seen=set();files={}
    for parent,dirs,names in os.walk(root,followlinks=True):
        check();actual=Path(parent).resolve(strict=True)
        need(actual==root or actual.is_relative_to(root)or any(actual==origin or actual.is_relative_to(origin)for origin in origins),
             'source-view directory outside original selected sources')
        s=actual.stat();need(stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid(),'owned source-view directory')
        stamp=(s.st_dev,s.st_ino);need(stamp not in seen,'source-view alias or cycle');seen.add(stamp)
        for name in dirs:
            p=(Path(parent)/name).resolve(strict=True)
            need(p==root or p.is_relative_to(root)or any(p==origin or p.is_relative_to(origin)for origin in origins),'source-view directory escape')
        for name in sorted(names):
            p=Path(parent)/name;source=p.resolve(strict=True)
            need(any(source.is_relative_to(origin)for origin in origins),'source-view file escape')
            info=source.lstat();need(stat.S_ISREG(info.st_mode)and info.st_uid==os.getuid(),'owned regular source-view file')
            relative=str(p.relative_to(root));need(relative not in files,'duplicate virtual source path')
            files[relative]=source;need(len(files)<=MAX_FILES,'source-view file-count budget')
    return files


class RegisteredSources:
    """Keep the base inventory independent of the selected Mod combination.

    An unchanged base journal admits its previously complete file set, including
    files hidden by Mods. A lost journal returns to the original complete base
    check. Each Mod has its own hash history; original mods.py still decides
    membership, precedence and case. These hints never admit a Metal product.
    """
    def __init__(self,views,base,origins,algorithm,check):
        self.base=base;self.check=check;self.hashes={};self.current_digests={}
        def read_current(path,check):
            result=file_sha(path,check);self.current_digests[str(path)]=result
            return result
        for root in dict.fromkeys([base,*origins]):
            identity=digest(dict(schema=1,role='independent-source-origin',root=str(root),algorithm=algorithm))
            self.hashes[root]=Hashes(views/('origin-metadata-'+identity+'.json'),identity,
                hasher=read_current,check=check,watch_roots=[root],recheck_events=True)
        hashes=self.hashes[base];self.base_registered=hashes.journal_valid
        self.legacy_candidates=0
        if not hashes.previous:
            # Old mixed-source hints remain intact. They may contain only a
            # subset of base files (Mods hid others), so never treat them as a
            # complete inventory/journal. Reuse their per-file byte proofs only
            # after get() matches the CURRENT full mutation-sensitive stamp.
            legacy=digest(dict(schema=1,role='selected-file-content',algorithm=algorithm,base=str(base)))
            old=Hashes(views/('source-metadata-'+legacy+'.json'),legacy,hasher=file_sha,check=check)
            if old.receipt_status=='verified':
                for name,row in old.previous.items():
                    if Path(name).is_relative_to(base):hashes.previous[name]=row;self.legacy_candidates+=1
        if self.base_registered:
            files={}
            for name in hashes.previous:
                p=Path(name);need(p.is_relative_to(base)and p!=base,'registered base inventory escape')
                relative=p.relative_to(base)
                need('..'not in relative.parts and '.'not in relative.parts,'registered base inventory path')
                files[str(relative)]=p
            need(0<len(files)<=MAX_FILES,'registered base inventory size')
        else:
            files=plain_tree(base,check)
        self.files=files;self.paths=sorted(files)
        # Preserve ALL base entries, even when currently covered by a Mod.
        for p in files.values():hashes.get(p,check)
        for root,hint in self.hashes.items():
            if root!=base and hint.journal_valid:
                for name in hint.previous:
                    need(Path(name).is_relative_to(root),'registered Mod hash escape')
                    hint.get(name,check)

    def selected(self,root,shape,origins):
        if root==self.base:return dict(self.files)
        result={}
        def add(relative,source):
            need(relative not in result,'duplicate virtual source path')
            result[relative]=source;need(len(result)<=MAX_FILES,'source-view file-count budget')
        for row in shape:
            self.check()
            if row[1]!='link':continue
            relative,target=row[0],Path(row[2])
            if target.is_relative_to(self.base):
                key=str(target.relative_to(self.base))
                if key in self.files:add(relative,target);continue
                # Only a base directory may be expanded from the registered
                # complete base inventory. Unknown targets use the original
                # strict mapper; no guessed descriptor or fabricated member.
                prefix=key+'/' if key!='.'else ''
                start=bisect_left(self.paths,prefix);found=False
                for name in self.paths[start:]:
                    if not name.startswith(prefix):break
                    found=True;add(str(Path(relative)/name[len(prefix):]),self.files[name])
                if found:continue
                # An empty directory contributes no leaves. Verify its kind.
                if target.is_dir():continue
                raise ValueError('registered base target missing')
            info=target.lstat()
            if not stat.S_ISREG(info.st_mode):return mapping(root,origins,self.check)
            need(info.st_uid==os.getuid(),'owned regular Mod source required')
            add(relative,target)
        return result

    def get(self,path,check):
        # Most specific origin prevents nested Mod roots from borrowing a
        # broader root's incomplete journal/hash registration.
        roots=[p for p in self.hashes if path.is_relative_to(p)]
        need(bool(roots),'selected source has no registered origin')
        return self.hashes[max(roots,key=lambda p:len(p.parts))].get(path,check)

    def clone_selected(self,source,target,row):
        # Carry only an actual digest from this invocation, not a persisted
        # metadata hint. Retained snapshots have their own stricter path above;
        # other metadata-only sources still get original destination hashing.
        if self.current_digests.get(str(source))!=(row['sha256'],row['bytes']):return None
        roots=[p for p in self.hashes if source.is_relative_to(p)]
        need(bool(roots),'selected clone has no registered origin')
        entry=self.hashes[max(roots,key=lambda p:len(p.parts))].seen[str(source)]
        need((entry['sha256'],entry['bytes'])==(row['sha256'],row['bytes']),
             'selected clone read proof changed')
        return verified_clone(source,target,entry)

    def verify(self):
        hashes=self.hashes[self.base];anchor=None
        if not hashes.journal_valid:
            # Initial discovery/clone writes can settle after the construction
            # cursor. A fresh cursor is safe only BEFORE the complete leaf and
            # namespace verification below, never after it.
            from startup_change_journal import query
            anchor=query([self.base])
        for hint in self.hashes.values():hint.verify()
        if not self.hashes[self.base].journal_valid:
            # Stamp equality on known leaves cannot detect an added/renamed
            # file. When history cannot prove membership, retain the original
            # complete canonical membership check as well.
            need(plain_tree(self.base,self.check)==self.files,
                 'selected source contents changed: base file set changed')
            # This complete namespace check and the leaf stamp verification
            # above already validate the BEFORE cursor. Reuse that
            # interval during the rest of this preparation, as for the readonly
            # snapshot below; do not repeat the same whole base tree at every
            # publication helper. Never create a later cursor after the check.
            if anchor is not None:
                from startup_change_journal import unchanged
                if unchanged(anchor,[self.base]):
                    hashes.journal_token=anchor
                    hashes.previous=dict(hashes.seen);hashes.journal_valid=True

    def publish(self):
        self.verify()
        for hint in self.hashes.values():hint.publish()

    def report(self):
        reports=[h.report()for h in self.hashes.values()]
        return dict(receipt='independent-origins',base_receipt=self.hashes[self.base].receipt_status,base_inventory_reused=self.base_registered,
            legacy_base_hash_candidates=self.legacy_candidates,
            hashed_files=sum(r['hashed_files']for r in reports),hashed_bytes=sum(r['hashed_bytes']for r in reports),
            reused_files=sum(r['reused_files']for r in reports),metadata_only=all(r['metadata_only']for r in reports),
            journal_rechecked_files=sum(r.get('journal_rechecked_files',0)for r in reports),
            journal_reused=all(r['journal_reused']for r in reports))


def overlay_shape(root,base,origins,check):
    """Compare the original sparse link tree, never descend into base links.

    Full source registration remains authoritative. This only proves that the
    new ephemeral app0 selects the SAME registered sources as the original
    merger; continuous history separately proves those sources did not change.
    """
    root=directory(root)
    if root==base:return [('base',str(base))]
    rows=[]
    for parent,dirs,names in os.walk(root,followlinks=False):
        check();folder=directory(parent)
        for name in sorted(dirs+names):
            p=folder/name;info=p.lstat();relative=str(p.relative_to(root))
            if stat.S_ISLNK(info.st_mode):
                target=p.resolve(strict=True)
                need(any(target==origin or target.is_relative_to(origin)for origin in origins),'source-view shape escape')
                rows.append((relative,'link',str(target)))
            else:
                need(stat.S_ISDIR(info.st_mode)and info.st_uid==os.getuid(),'original overlay has a non-link leaf')
                rows.append((relative,'directory'))
            need(len(rows)<=MAX_FILES,'source-view shape budget')
    return sorted(rows)


def selection_binding(selection,algorithm,layers,shape):
    # Deliberately no temporary overlay path or entire launcher/UI identity.
    return dict(schema=1,original_algorithm=algorithm,
        selection=json.loads(json.dumps(selection,default=str,sort_keys=True)),
        layers=layers,overlay_shape_sha256=digest(shape))


def effective_path(views,bound):
    return views/('effective-selection-'+digest(dict(schema=1,algorithm=bound['original_algorithm'],
        base=str(bound['selection']['base']),shape=bound['overlay_shape_sha256']))+'.json')


def remember_effective(views,bound,check):
    """Only an already published original selection certificate is indexed."""
    from game_pso_owned_audit import checked_bytes
    try:
        path=effective_path(views,bound);certificate=views/('selection-'+digest(bound)+'.json')
        if not replaceable(path):return False
        info=certificate.lstat();need(info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600,'effective certificate mode/link')
        raw,_=checked_bytes(certificate,limit=SELECTION_MAX_BYTES);saved=json.loads(raw)
        need(type(saved['schema'])is int and saved['schema']==1 and saved['binding']==bound,'published effective certificate')
        value=dict(schema=1,selection=digest(bound),sha256=hashlib.sha256(raw).hexdigest())
        try:
            if stat.S_IMODE(path.lstat().st_mode)==0o600 and json.loads(checked_bytes(path,limit=4096)[0])==value:return True
        except(OSError,ValueError,KeyError,TypeError):pass
        write_json(path,value)
        return True
    except(OSError,ValueError,KeyError,TypeError):return False


def reuse_effective(views,bound,origins,check,verify_current):
    """Changed Mod recipe, SAME actual sparse source mapping and source bytes.

    Reuse the old complete source certificate, then register today's selection
    separately. New hidden/ineffective Mod roots never cause a base scan/clone.
    A different physical target, changed source or lost history cannot enter.
    """
    from game_pso_owned_audit import checked_bytes
    try:
        hint=json.loads(checked_bytes(effective_path(views,bound),limit=4096)[0])
        need(type(hint['schema'])is int and hint['schema']==1 and isinstance(hint['selection'],str)
            and len(hint['selection'])==64 and all(c in '0123456789abcdef'for c in hint['selection']),'effective source hint')
        path=views/('selection-'+hint['selection']+'.json')
        saved=json.loads(checked_bytes(path,limit=SELECTION_MAX_BYTES,expected=hint['sha256'])[0]);previous=saved['binding']
        need(digest(previous)==hint['selection']and effective_path(views,previous)==effective_path(views,bound),'same actual original source shape')
        old_origins=list(dict.fromkeys([directory(previous['selection']['base']),
            *[directory(row['root'])for row in previous['layers']]]))
        def prior():return reuse_selection(views,previous,old_origins,check,verify_current)
        result=prior()
        if result is None:return None
        view=result['game_root'];raw,_=checked_bytes(view.parent/'READY.json',limit=32*1024*1024,expected=saved['ready_sha256']);ready=json.loads(raw)
        records=ready['proof']['files']
        def verify():
            need(prior()is not None,'actual source selection changed during reuse')
            verify_current()
        registered=publish_selection(views,bound,origins,view,result['report']['source_identity'],records,
            result['report']['logical_bytes'],check,verify)
        if registered:remember_effective(views,bound,check)
        result['report'].update(reuse_mode='same-effective-source-selection',launch_selection_identity=digest(bound),
            current_selection_registered=bool(registered),original_source_mapping_unchanged=True)
        return result
    except(OSError,ValueError,KeyError,TypeError):return None


def reuse_selection(views,bound,origins,check,verify_current=lambda:None):
    """Unchanged registered selection; uncertainty returns to full admission."""
    from game_pso_owned_audit import checked_bytes
    from startup_change_journal import unchanged
    path=views/('selection-'+digest(bound)+'.json')
    try:
        info=path.lstat()
        need(info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600,'selection receipt mode/link identity')
        check();raw,_=checked_bytes(path,limit=SELECTION_MAX_BYTES);saved=json.loads(raw)
        need(set(saved)=={'schema','binding','generation','ready_sha256','identity','files','logical_bytes','journal'},'selection receipt fields')
        need(selection_size_valid(saved),'selection receipt size bounds')
        need(type(saved['schema'])is int and saved['schema']==1 and saved['binding']==bound,'selection receipt binding')
        name=saved['generation'];identity=saved['identity']
        need(isinstance(name,str)and Path(name).name==name and isinstance(identity,str)and len(identity)==64
            and all(c in '0123456789abcdef'for c in identity)
            and(name==identity or name.startswith(identity+'-retry-')),'registered selection generation')
        need(type(saved['files'])is int and 0<saved['files']<=MAX_FILES and type(saved['logical_bytes'])is int
            and 0<=saved['logical_bytes']<=MAX_BYTES,'registered selection bounds')
        generation=directory(views/name);view=directory(generation/'view')
        need(stat.S_IMODE(view.stat().st_mode)==0o500,'registered readonly view')
        roots=list(dict.fromkeys([*origins,view]))
        if not unchanged(saved['journal'],roots):return None
        need(file_sha(generation/'READY.json',check)[0]==saved['ready_sha256'],'registered selection receipt changed')
        verify_current();check()
        if not unchanged(saved['journal'],roots):return None
        counts=dict(hashed_files=0,hashed_bytes=0,reused_files=saved['files'],metadata_only=True,journal_reused=True)
        return dict(game_root=view,_snapshot_history=dict(roots=list(map(str,roots)),journal=saved['journal']),report=dict(status='reused',reuse_mode='registered-selection',source_identity=identity,
            files=saved['files'],logical_bytes=saved['logical_bytes'],CoW=True,original_app0_preserved=True,
            source_hashes=counts,snapshot_hashes=dict(counts),full_tree_enumerated=False))
    except(OSError,ValueError,KeyError,TypeError):return None


def selection_size_valid(saved):
    encode=lambda value:len(json.dumps(value,separators=(',',':')).encode())
    return encode(saved['journal'])<=JOURNAL_MAX_BYTES and encode({k:v for k,v in saved.items()if k!='journal'})<=SELECTION_ENVELOPE_MAX_BYTES


def publish_selection(views,bound,origins,view,identity,records,total,check,verify):
    """Publish only AFTER the existing complete source/view validation.

    Anchor history before a final original validation; never put a cursor after
    an unobserved mutation. A missing/dropped journal never grants reuse.
    """
    from startup_change_journal import query,unchanged
    path=views/('selection-'+digest(bound)+'.json')
    if not replaceable(path):return False
    roots=list(dict.fromkeys([*origins,view]));token=query(roots)
    if token is None:return False
    verify();check()
    ready=file_sha(view.parent/'READY.json',check)[0]
    if not unchanged(token,roots):return False
    saved=dict(schema=1,binding=bound,generation=view.parent.name,ready_sha256=ready,
        identity=identity,files=len(records),logical_bytes=total,journal=token)
    if not selection_size_valid(saved):return False
    write_json(path,saved)
    # This interval already surrounds a complete CURRENT source/snapshot
    # validation. Carry its actual proof to the caller instead of discarding
    # it when the earlier per-file history was unavailable during tree creation.
    # The caller still queries this exact history before consuming the view.
    return dict(roots=list(map(str,roots)),journal=token)


def catalogue_source_adopter(result,views,bound,origins,check,verify_current):
    """Keep selection history on the actual byte-equal retained compiler view.

    Catalogue already compared the COMPLETE file set/bytes. Do not repeat it or
    relabel its products: transfer the existing live-selection certificate only
    while both original histories and the exact retained READY still hold.
    """
    selected=result['game_root']
    def adopt(proof):
        from launcher_game_catalog import _RetainedSource
        try:
            need(type(proof)is _RetainedSource and proof.selected==selected,
                 'same-call catalogue source equivalence required')
            retained=directory(proof.retained)
            need(retained.parent.parent==views,'retained catalogue source namespace')
            def verify():
                need(reuse_selection(views,bound,origins,check,verify_current)is not None,
                     'current selection history unavailable during catalogue adoption')
                proof.verify(check)
            receipt=proof.receipt;records=receipt['records'];total=sum(row['bytes']for row in records)
            history=publish_selection(views,bound,origins,retained,receipt['identity'],records,total,check,verify)
            if history is None:return False
            result['game_root']=retained;result['_snapshot_history']=history
            result['report'].update(source_identity=receipt['identity'],
                catalogue_source_registered=True,selected_snapshot=str(selected))
            remember_effective(views,bound,check)
            remember_snapshot(views,retained,receipt['identity'],check)
            return True
        except(OSError,ValueError,KeyError,TypeError):return False
    result['_retain_catalogue_source']=adopt
    return result


def recipe(stage,environment,runtime_profile=None):
    stage=runtime_profile.code(stage)if runtime_profile is not None else directory(stage);env=environment
    base=directory(absolute(env.get('BB_GAME_DIR','../CUSA03173'),stage))
    data=absolute(env.get('BB_DATA_DIR','.'),stage)
    mods=absolute(env.get('BB_MODS_DIR',str(data/'mods')),stage)
    config=absolute(env.get('BB_MODS_CONFIG',str(data/'mods.json')),stage)
    from image_preparation_products import mod_configuration
    config_proof=mod_configuration(config)if env.get('BB_MODS_ENABLED','1')=='1'else None
    source=env.get('BB_CHINESE_SOURCE','official')
    need(source in('official','community'),'unknown original language source')
    last=None
    if source=='community':
        need(env.get('BB_CHINESE_LANGUAGE')in('10','11')and env.get('BB_CHINESE_TRANSLATION_DIR'),
             'original community language admission is missing')
        last=directory(absolute(env['BB_CHINESE_TRANSLATION_DIR'],stage))
    return dict(base=base,data=data,mods=mods,config=config,config_proof=config_proof,
                enabled=env.get('BB_MODS_ENABLED','1'),last=last)


def verify_snapshot(view,records,check,hashes=None):
    """A receipt authorizes exactly this file set, not merely its named subset."""
    if hashes is not None and hashes.journal_valid:
        view=directory(view)
        need(not(view.stat().st_mode&0o222),'source snapshot directory must remain readonly')
        need(set(hashes.previous)=={str(view/row['path'])for row in records},'source snapshot file set changed')
        for row in records:
            need(hashes.previous[str(view/row['path'])]['stamp'][5]==1,'source snapshot file has an alias')
            need(hashes.get(view/row['path'],check)==(row['sha256'],row['bytes']),'source snapshot contents changed')
        hashes.verify()
        return
    actual=plain_tree(view,check,snapshot=True)
    need(set(actual)=={row['path']for row in records},'source snapshot file set changed')
    for row in records:
        path=actual[row['path']]
        if hashes is None:
            value=file_sha(path,check)
        else:
            value=hashes.get(path,check)
            # Use the stamp already pinned to the byte proof to close changes
            # to the leaf after the namespace walk, without another stat.
            stamp=hashes.seen[str(path)]['stamp']
            need(not(stamp[2]&0o222),'source snapshot file must remain readonly')
            need(stamp[5]==1,'source snapshot file has an alias')
        need(value==(row['sha256'],row['bytes']),'source snapshot contents changed')
    if hashes is not None:
        # One complete real membership/byte-or-kernel-clone validation is
        # sufficient. Keep its BEFORE cursor; do not repeat the same full tree
        # in later publication helpers when history remained continuous.
        hashes.verify()
        from startup_change_journal import unchanged
        if hashes.journal_token is not None and unchanged(hashes.journal_token,[view]):
            hashes.previous=dict(hashes.seen);hashes.journal_valid=True


def verify_live_selection(actual,origins,observed,records,stage,environment,selection,check,runtime_profile=None,hashes=None,mapping_fn=None):
    current=lambda:mapping(actual,origins,check)if mapping_fn is None else mapping_fn()
    need(current()==observed,'final app0 mapping changed while snapshotting')
    need(recipe(stage,environment,runtime_profile)==selection,'original mod selection changed while snapshotting')
    # Comparing mappings alone does not catch an earlier file changing after its
    # clone has completed. Revalidate the whole source read-set before adoption.
    if hashes is not None:hashes.verify()
    else:
        for row in records:
            check()
            need(file_sha(Path(row['source']),check)==(row['sha256'],row['bytes']),
                 'selected source contents changed while snapshotting')
    need(current()==observed,'final app0 mapping changed during source validation')
    need(recipe(stage,environment,runtime_profile)==selection,'original mod selection changed during source validation')


def _original_mod_view(module,stage,selection,out):
    """Run the admitted original merge and record the physical layer roots."""
    origins=[];layers=[];build=module.build_overlay
    def original_build(game,destination,mods):
        origins.append(directory(game))
        for name,path in mods:
            parsed=module.content_root(path);need(parsed is not None,'admitted mod layout')
            origins.append(directory(Path(parsed[0]).resolve(strict=True)))
            layers.append(dict(name=name,root=str(origins[-1])))
        return build(game,destination,mods)
    module.build_overlay=original_build
    args=[str(selection['base']),'--out',str(out),'--mods-dir',str(selection['mods']),
          '--config',str(selection['config']),'--enabled',selection['enabled']]
    if selection['last'] is not None:args+=['--last-mod',str(selection['last'])]
    original_argv=sys.argv;stdout=io.StringIO()
    try:
        sys.argv=[str(stage/'scripts/mods.py'),*args]
        with contextlib.redirect_stdout(stdout):module.main()
    finally:
        sys.argv=original_argv
        module.build_overlay=build
    lines=stdout.getvalue().splitlines();need(len(lines)==1,'original mod view result envelope')
    return directory(Path(lines[0])),origins,layers


CATALOGUE_SOURCE_KIND='catalogue-scoped-source-v1'
CATALOGUE_SOURCE_NAMESPACE='catalogue-source-views-v1'
# Keep these in step with game_shader_catalog.inventory. The discovery
# equivalence test compares the actual reader against this selection.
CATALOGUE_FIXED_ROLES=('sce_sys/param.sfo','eboot.bin','dvdroot_ps4/mtd/allmaterialbnd.mtdbnd.dcx')
CATALOGUE_DISCOVERY_ROLES=(('dvdroot_ps4/shader','*.shaderbnd*.dcx'),('sce_module','*.prx'))
CATALOGUE_ROLE_POLICY_SHA256=digest(dict(schema=1,fixed=CATALOGUE_FIXED_ROLES,discovery=CATALOGUE_DISCOVERY_ROLES))
_CATALOGUE_GENERATION=re.compile(r'([0-9a-f]{64})(?:-retry-[0-9a-f]{32})?')
_CATALOGUE_HEX=re.compile(r'[0-9a-f]{64}')
_CATALOGUE_READY_LIMIT=32*1024*1024
_CATALOGUE_PROOF=object()


def _catalogue_mapping(root,origins,check):
    """Map only the static catalogue's exact physical inputs and directory roles."""
    root=directory(root)
    origins=tuple(sorted(set(origins),key=lambda path:len(path.parts),reverse=True))
    pins={}
    def pin(path):
        check()
        info=path.lstat()
        mode=info.st_mode
        need(info.st_uid==os.getuid(),'owned catalogue input path required')
        stamp=stat_stamp(info)
        # Directory identity/permissions fence the walk. Complete eligible
        # membership is observed separately, so an unrelated child is not an input.
        observed=tuple(stamp[:5] if stat.S_ISDIR(mode) else stamp)
        need(pins.setdefault(path,observed)==observed,'catalogue input path changed while resolving')
        return info

    def locate(relative,*,folder=False):
        # The original sparse overlay may supply a direct symlink. Its absolute
        # target and each physical component must stay beneath an admitted root
        # and may never use a second symlink behind the selected layer.
        path=root;overlay=root not in origins
        parts=Path(relative).parts
        for at,part in enumerate(parts):
            path=path/part;info=pin(path)
            if stat.S_ISLNK(info.st_mode):
                raw=os.readlink(path);target=Path(raw)
                need(overlay and target.is_absolute() and str(target)==raw and '..' not in target.parts,
                     'unsafe catalogue overlay link')
                origin=next((base for base in origins if target.is_relative_to(base)),None)
                need(origin is not None,'catalogue overlay link escapes selected sources')
                path=directory(origin);info=pin(path)
                physical=target.relative_to(origin).parts
                for index,name in enumerate(physical):
                    path=path/name;info=pin(path)
                    if index+1<len(physical):
                        need(stat.S_ISDIR(info.st_mode),'linked catalogue input ancestor')
                overlay=False
            if folder or at+1<len(parts):
                need(stat.S_ISDIR(info.st_mode),'invalid catalogue input directory')
            else:
                need(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and info.st_size>0,
                     'owned regular single-link catalogue input required')
        need(path==path.resolve(strict=True),'linked catalogue input source')
        return path

    pin(root)
    files={role:locate(role) for role in CATALOGUE_FIXED_ROLES}
    for role,pattern in CATALOGUE_DISCOVERY_ROLES:
        if role=='sce_module' and not os.path.lexists(root/role):
            continue
        location=locate(role,folder=True)
        before=stat_stamp(location.lstat())
        names=[]
        with os.scandir(location) as entries:
            for entry in entries:
                if fnmatchcase(entry.name,pattern):
                    names.append(entry.name)
                    need(len(files)+len(names)<=MAX_FILES,'catalogue role file-count budget')
        need(stat_stamp(location.lstat())==before,'catalogue role directory changed while listing')
        if role=='dvdroot_ps4/shader':need(names,'shader bundles missing')
        for name in sorted(names):
            relative=role+'/'+name
            files[relative]=locate(relative)
    return files,pins


def _catalogue_hash(path,stamp,check):
    """Hash the held inode that actually passed scoped path admission."""
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    with os.fdopen(fd,'rb')as stream:
        need(tuple(stat_stamp(os.fstat(fd)))==stamp,'catalogue input replaced before hashing')
        value=hashlib.sha256()
        for piece in iter(lambda:stream.read(1024*1024),b''):
            check();value.update(piece)
        need(tuple(stat_stamp(os.fstat(fd)))==tuple(stat_stamp(path.lstat()))==stamp,
             'catalogue input changed while hashing')
    return value.hexdigest(),stamp[6]


@contextlib.contextmanager
def select_catalogue_source(*,stage,actual,environment,scratch,check=lambda:None,runtime_profile=None):
    """Pin the cold static input read set before any full source registration.

    This proof is for this call and exact original app0 only. Consumers must
    finish staging and exit the context before publishing any persistent view.
    """
    stage=runtime_profile.code(stage)if runtime_profile is not None else directory(stage)
    actual=directory(actual);scratch=directory(scratch)
    need(not scratch.stat().st_mode&0o077,'private catalogue selection scratch required')
    module,algorithm=load_original(stage,runtime_profile)
    selection=recipe(stage,environment,runtime_profile)
    input_roots=[actual,selection['base'],selection['mods'],Path(str(selection['base'])+'-mods')]
    if selection['last'] is not None:input_roots.append(selection['last'])
    need(not any(scratch.is_relative_to(root) for root in input_roots),'catalogue scratch overlaps original inputs')
    with tempfile.TemporaryDirectory(prefix='catalogue-source-check-',dir=scratch)as temporary:
        expected,origins,layers=_original_mod_view(module,stage,selection,Path(temporary))
        shape=overlay_shape(expected,selection['base'],origins,check)
        need(overlay_shape(actual,selection['base'],origins,check)==shape,
             'final app0 differs from original selected mod view')
        wanted,_=_catalogue_mapping(expected,origins,check)
        observed,pins=_catalogue_mapping(actual,origins,check)
        need(wanted==observed,'catalogue source differs from original selected mod view')
        from game_shader_catalog import LIMIT
        records=[];total=0
        for name,path in sorted(observed.items()):
            stamp=pins[path];size=stamp[6]
            need(size<=(65536 if name=='sce_sys/param.sfo' else LIMIT),'catalogue input file byte budget')
            total+=size;need(total<=MAX_BYTES,'catalogue source byte budget')
            value,size=_catalogue_hash(path,stamp,check)
            records.append(dict(path=name,source=str(path),sha256=value,bytes=size,stamp=list(pins[path])))

        def verify():
            need(recipe(stage,environment,runtime_profile)==selection,'original catalogue selection changed')
            need(_catalogue_mapping(actual,origins,check)==(observed,pins),'catalogue source membership or pins changed')
        verify()
        yield dict(files=records,original_algorithm=algorithm,layers=layers,logical_bytes=total)
        verify()


def catalogue_projection_identity(gpu_root,game_root):
    """Validate the lexical source role, including a retired provenance path."""
    game=Path(game_root)
    namespace=Path(gpu_root)/'automatic-game-inputs'/CATALOGUE_SOURCE_NAMESPACE
    match=_CATALOGUE_GENERATION.fullmatch(game.parent.name)
    need(game.is_absolute()and '..' not in game.parts and game.name=='view'
         and game.parent.parent==namespace and match is not None,
         'outside catalogue projection namespace')
    return match[1]


def catalogue_projection_path(gpu_root,game_root,*,expected_identity=None):
    """Recognize the isolated projection role without granting byte authority."""
    gpu=directory(gpu_root);game=directory(game_root)
    identity=catalogue_projection_identity(gpu,game)
    need(expected_identity is None or identity==expected_identity,'catalogue projection generation identity')
    for path in (game.parent.parent,game.parent):
        need(stat.S_IMODE(directory(path).stat().st_mode)==0o700,'private catalogue projection generation')
    need(stat.S_IMODE(game.stat().st_mode)==0o500,'readonly catalogue projection required')
    return game


def _catalogue_receipt(rows):
    inputs=[{key:row[key] for key in ('path','sha256','bytes')} for row in rows]
    body=dict(schema=1,kind=CATALOGUE_SOURCE_KIND,role_policy_sha256=CATALOGUE_ROLE_POLICY_SHA256,inputs=inputs)
    return dict(body,identity=digest(body))


def _check_catalogue_receipt(saved):
    from game_shader_catalog import LIMIT
    need(set(saved)=={'schema','kind','identity','role_policy_sha256','inputs'} and type(saved['schema'])is int
         and saved['schema']==1 and saved['kind']==CATALOGUE_SOURCE_KIND
         and saved['role_policy_sha256']==CATALOGUE_ROLE_POLICY_SHA256,'catalogue projection READY protocol')
    rows=saved['inputs']
    need(isinstance(rows,list) and 0<len(rows)<=MAX_FILES,'catalogue projection input count')
    previous='';fixed=set(CATALOGUE_FIXED_ROLES);has_shader=False;size=0
    patterns=dict(CATALOGUE_DISCOVERY_ROLES)
    for row in rows:
        need(isinstance(row,dict) and set(row)=={'path','sha256','bytes'},'catalogue projection input row')
        name=row['path'];value=row['sha256'];count=row['bytes']
        need(isinstance(name,str) and name>previous and '\\' not in name and '\0' not in name,
             'catalogue projection input order or path')
        path=Path(name);pattern=patterns.get(path.parent.as_posix())
        need(not path.is_absolute() and '..' not in path.parts and path.as_posix()==name
             and (name in CATALOGUE_FIXED_ROLES or (pattern is not None and fnmatchcase(path.name,pattern))),
             'invalid catalogue projection input role')
        need(isinstance(value,str) and _CATALOGUE_HEX.fullmatch(value) and type(count)is int
             and 0<count<=(65536 if name=='sce_sys/param.sfo' else LIMIT),'catalogue projection input byte proof')
        previous=name;fixed.discard(name);has_shader|=path.parent.as_posix()=='dvdroot_ps4/shader'
        size+=count;need(size<=MAX_BYTES,'catalogue projection total byte budget')
    need(not fixed and has_shader,'catalogue projection required role missing')
    need(saved==_catalogue_receipt(rows),'catalogue projection READY identity changed')


class CatalogueProjectionProof:
    """Process-local proof for this exact sealed view and held READY."""
    __slots__=('_game_root','_receipt','_ready_sha256','_ready_stamp','_hashes')
    def __init__(self,authority,game,ready,ready_sha,ready_stamp,hashes):
        need(authority is _CATALOGUE_PROOF,'private catalogue projection authority')
        self._game_root=game;self._receipt=ready;self._ready_sha256=ready_sha
        self._ready_stamp=ready_stamp;self._hashes=hashes

    @property
    def game_root(self):return self._game_root

    @property
    def source_identity(self):return self._receipt['identity']

    @property
    def ready_sha256(self):return self._ready_sha256

    @property
    def inputs(self):return [dict(row) for row in self._receipt['inputs']]

    @property
    def snapshot_history(self):
        if self._hashes.journal_valid:
            return dict(roots=[str(self.game_root)],journal=self._hashes.journal_token)
        return None

    def verify(self,check=lambda:None):
        from startup_change_journal import query,unchanged
        game=self.game_root;ready=game.parent/'READY.json';hashes=self._hashes
        check()
        need(stat_stamp(ready.lstat())==self._ready_stamp,'catalogue projection READY replaced')
        need(stat.S_IMODE(directory(game).stat().st_mode)==0o500,'readonly catalogue projection required')
        if not hashes.journal_valid or not unchanged(hashes.journal_token,[game]):
            hashes.journal_valid=False;hashes.journal_token=query([game])
            verify_snapshot(game,self._receipt['inputs'],check,hashes)
            if not hashes.journal_valid:
                # Without continuous history, close the membership interval
                # after reading the known leaves as well as checking their pins.
                need(plain_tree(game,check,snapshot=True).keys()=={row['path'] for row in self._receipt['inputs']},
                     'catalogue projection membership changed')
                hashes.verify()
        need(stat_stamp(ready.lstat())==self._ready_stamp,'catalogue projection READY changed')


def _admit_catalogue_projection(gpu_root,game_root,expected_identity,expected_ready_sha256,check,clones=None):
    from launcher_game_catalog import _receipt_bytes
    game=catalogue_projection_path(gpu_root,game_root,expected_identity=expected_identity)
    ready=game.parent/'READY.json';pin=stat_stamp(ready.lstat())
    need(stat.S_IMODE(pin[2])==0o600 and pin[5]==1,'private catalogue projection READY')
    raw=_receipt_bytes(ready,_CATALOGUE_READY_LIMIT,check)
    ready_sha=hashlib.sha256(raw).hexdigest()
    need(stat_stamp(ready.lstat())==pin and (expected_ready_sha256 is None or ready_sha==expected_ready_sha256),
         'catalogue projection READY changed')
    saved=json.loads(raw,object_pairs_hook=unique);_check_catalogue_receipt(saved)
    catalogue_projection_path(gpu_root,game,expected_identity=saved['identity'])
    hashes=Hashes(game.parent/'source-pins.json',
                  dict(schema=1,role=CATALOGUE_SOURCE_KIND,view=str(game),ready_sha256=ready_sha),
                  hasher=file_sha,check=check,watch_roots=[game],recheck_events=True)
    if clones is not None:
        hashes.seen.update({str(game/name):pin for name,pin in clones.items()})
        hashes.reused_files+=len(clones)
    if hashes.journal_valid:
        expected={str(game/row['path']):(row['sha256'],row['bytes']) for row in saved['inputs']}
        accepted=all(stat.S_ISREG(row['stamp'][2]) and not row['stamp'][2]&0o222 and row['stamp'][5]==1
                     and row['stamp'][3]==os.getuid() for row in hashes.previous.values())
        if not accepted or expected!={name:(row['sha256'],row['bytes']) for name,row in hashes.previous.items()}:
            hashes.journal_valid=False;hashes.previous={}
        else:
            hashes.seen.update(hashes.previous)
            hashes.reused_files+=len(hashes.previous)
    proof=CatalogueProjectionProof(_CATALOGUE_PROOF,game,saved,ready_sha,pin,hashes)
    proof.verify(check)
    return proof


def _projection_result(proof,status,cache_recovery=None,source_count=0,source_bytes=0):
    inputs=proof.inputs
    return dict(game_root=proof.game_root,source_kind=CATALOGUE_SOURCE_KIND,
                source_identity=proof.source_identity,ready_sha256=proof.ready_sha256,inputs=inputs,
                _projection_proof=proof,_snapshot_history=proof.snapshot_history,
                report=dict(status=status,source_kind=CATALOGUE_SOURCE_KIND,source_identity=proof.source_identity,
                            files=len(inputs),logical_bytes=sum(row['bytes'] for row in inputs),
                            source_hashes=dict(hashed_files=source_count,hashed_bytes=source_bytes),
                            snapshot_hashes=proof._hashes.report(),cache_recovery=cache_recovery,
                            full_tree_enumerated=False,original_app0_preserved=True))


def load_catalogue_projection(*,gpu_root,game_root,expected_identity=None,expected_ready_sha256=None,check=lambda:None):
    """Read-only admission of the exact owned projection and its logical bytes."""
    proof=_admit_catalogue_projection(gpu_root,game_root,expected_identity,expected_ready_sha256,check)
    return _projection_result(proof,'reused')


@contextlib.contextmanager
def _projection_lock(path,check):
    fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        info=os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_nlink==1
             and stat.S_IMODE(info.st_mode)==0o600 and stat_stamp(info)==stat_stamp(path.lstat()),
             'unsafe catalogue projection lock')
        deadline=time.monotonic()+30
        while True:
            check()
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except BlockingIOError:
                need(time.monotonic()<deadline,'catalogue projection lock timed out')
                time.sleep(.025)
        need(stat_stamp(info)==stat_stamp(path.lstat()),'catalogue projection lock replaced')
        yield
    finally:os.close(fd)


def _projection_candidate(namespace,identity):
    from launcher_game_catalog import _receipt_bytes
    pointer=namespace/(identity+'.json')
    try:
        value=json.loads(_receipt_bytes(pointer,4096,lambda:None),object_pairs_hook=unique)
        name=value['generation'];match=_CATALOGUE_GENERATION.fullmatch(name)
        ready_sha=value['ready_sha256']
        need(set(value)=={'schema','kind','identity','generation','ready_sha256'} and type(value['schema'])is int
             and value['schema']==1 and value['kind']==CATALOGUE_SOURCE_KIND and value['identity']==identity
             and match is not None and match[1]==identity and _CATALOGUE_HEX.fullmatch(ready_sha),
             'catalogue projection pointer protocol')
        return namespace/name,ready_sha
    except(OSError,ValueError,KeyError,TypeError):return namespace/identity,None


def _unseal_staging(path):
    if path.is_dir() and not path.is_symlink():
        for folder,_,_ in os.walk(path,followlinks=False):Path(folder).chmod(0o700)


def prepare_catalogue_projection(*,project,gpu_root,stage,arguments,environment,check=lambda:None,runtime_profile=None):
    """Atomically retain only the original app0's independently admitted catalogue roles."""
    project=directory(project);gpu=directory(gpu_root)
    if runtime_profile is not None:runtime_profile.work(project);runtime_profile.gpu(gpu)
    else:need(gpu.is_relative_to(project/'state') and gpu!=project/'state','isolated catalogue projection GPU root')
    need(arguments.count('--app0')==1 and arguments.index('--app0')+1<len(arguments),
         'one original app0 argument required')
    actual=directory(Path(arguments[arguments.index('--app0')+1]).absolute())
    # Reject overlap before any projection state is created.
    selected_roots=recipe(stage,environment,runtime_profile)
    originals=[actual,selected_roots['base'],selected_roots['mods'],Path(str(selected_roots['base'])+'-mods')]
    if selected_roots['last'] is not None:originals.append(selected_roots['last'])
    need(not any(gpu.is_relative_to(root) for root in originals),'catalogue projection overlaps original inputs')
    cache=gpu/'automatic-game-inputs';cache.mkdir(mode=0o700,exist_ok=True);directory(cache)
    namespace=cache/CATALOGUE_SOURCE_NAMESPACE
    namespace.mkdir(mode=0o700,exist_ok=True)
    need(stat.S_IMODE(directory(namespace).stat().st_mode)==0o700,'private catalogue projection namespace')
    stage_generation=None;clones={};failure=None;admitted=None
    with contextlib.ExitStack() as stack:
        with select_catalogue_source(stage=stage,actual=actual,environment=environment,scratch=namespace,
                                     check=check,runtime_profile=runtime_profile) as selected:
            saved=_catalogue_receipt(selected['files']);_check_catalogue_receipt(saved);identity=saved['identity']
            stack.enter_context(_projection_lock(namespace/(identity+'.lock'),check))
            current=_projection_candidate(namespace,identity)
            for candidate,ready_sha in dict.fromkeys((current,(namespace/identity,None))):
                try:
                    proof=_admit_catalogue_projection(gpu,candidate/'view',identity,ready_sha,check)
                    need(proof.inputs==saved['inputs'],'retained catalogue bytes differ from original selected app0')
                    admitted=proof
                    break
                except InterruptedError:raise
                except(OSError,ValueError,KeyError,TypeError):
                    if os.path.lexists(candidate):failure='catalogue-projection-invalid'
            if admitted is None:
                stage_generation=Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='.catalogue-pending-',dir=namespace)))
                view=stage_generation/'view';view.mkdir(mode=0o700)
                stack.callback(_unseal_staging,view)
                for row in selected['files']:
                    check();target=view/row['path'];target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                    pin=verified_clone(Path(row['source']),target,row)
                    need(pin is not None,'catalogue source changed before clone')
                    clones[row['path']]=pin
                for folder,_,_ in os.walk(view,topdown=False):Path(folder).chmod(0o500)
                sealed=Hashes(stage_generation/'unused-staging-hint.json','staged-catalogue-projection',
                              hasher=file_sha,check=check)
                sealed.seen.update({str(view/name):pin for name,pin in clones.items()})
                verify_snapshot(view,saved['inputs'],check,sealed)
                write_json(stage_generation/'READY.json',saved)
        # The original app0 proof closed successfully. Only now can a READY
        # appear in the visible generation namespace.
        if stage_generation is not None:
            generation=namespace/identity
            if os.path.lexists(generation):generation=namespace/(identity+'-retry-'+secrets.token_hex(16))
            need(not os.path.lexists(generation),'catalogue projection generation already exists')
            # Rename is the commit point for the complete generation. After
            # this point readers may hold it; an interrupted hint write must
            # never remove a completed view or change the older pointer.
            os.rename(stage_generation,generation)
            admitted=_admit_catalogue_projection(gpu,generation/'view',identity,None,check,clones=clones)
            need(admitted.inputs==saved['inputs'],'published catalogue projection differs from original selected app0')
            admitted._hashes.publish()
        admitted.verify(check)
        if stage_generation is not None or failure is not None:
            pointer=namespace/(identity+'.json')
            if replaceable(pointer):
                write_json(pointer,dict(schema=1,kind=CATALOGUE_SOURCE_KIND,identity=identity,
                                        generation=admitted.game_root.parent.name,ready_sha256=admitted.ready_sha256))
        return _projection_result(admitted,'snapshotted' if stage_generation is not None else 'reused',
                                  failure,len(selected['files']),selected['logical_bytes'])


def prepare_automatic_source(*,catalogue_scoped,**values):
    """Select the scoped compiler input when the actual package supports it."""
    if catalogue_scoped:
        try:return prepare_catalogue_projection(**values)
        except InterruptedError:raise
        except(OSError,ValueError)as error:
            original=prepare(**values)
            original['report']['catalogue_projection_fallback']=str(error)[:240]
            return original
    return prepare(**values)


def prepare(*,project,gpu_root,stage,arguments,environment,check=lambda:None,clone_file=clone,runtime_profile=None):
    """Startup-only callable. The caller keeps original app0 for final exec."""
    project=directory(project);gpu=directory(gpu_root);stage=runtime_profile.code(stage)if runtime_profile is not None else directory(stage)
    if runtime_profile is not None:runtime_profile.work(project);runtime_profile.gpu(gpu)
    else:need(gpu.is_relative_to(project/'state')and gpu!=project/'state','isolated source snapshot GPU root')
    actual=directory(Path(arguments[arguments.index('--app0')+1]).absolute())
    module,algorithm=load_original(stage,runtime_profile);selection=recipe(stage,environment,runtime_profile)
    cache=gpu/'automatic-game-inputs';cache.mkdir(mode=0o700,exist_ok=True);directory(cache)
    views=cache/'source-views';views.mkdir(mode=0o700,exist_ok=True);directory(views)
    with tempfile.TemporaryDirectory(prefix='source-view-check-',dir=views)as temporary:
        expected,origins,layers=_original_mod_view(module,stage,selection,Path(temporary))
        expected_shape=overlay_shape(expected,selection['base'],origins,check)
        actual_shape=overlay_shape(actual,selection['base'],origins,check)
        need(expected_shape==actual_shape,'final app0 differs from original selected mod view')
        bound=selection_binding(selection,algorithm,layers,expected_shape)
        def verify_current():
            need(recipe(stage,environment,runtime_profile)==selection,'original mod selection changed during registered reuse')
            need(overlay_shape(actual,selection['base'],origins,check)==actual_shape,'final app0 shape changed during registered reuse')
        reused=reuse_selection(views,bound,origins,check,verify_current)
        if reused is None:reused=reuse_effective(views,bound,origins,check,verify_current)
        if reused is not None:
            remember_effective(views,bound,check)
            remember_snapshot(views,reused['game_root'],reused['report']['source_identity'],check)
            return catalogue_source_adopter(reused,views,bound,origins,check,verify_current)
        live_hashes=RegisteredSources(views,selection['base'],origins,algorithm,check)
        def selected_mapping():
            shape=overlay_shape(actual,selection['base'],origins,check)
            return live_hashes.selected(actual,shape,origins)
        wanted=live_hashes.selected(expected,expected_shape,origins)
        observed=selected_mapping()
        need(wanted==observed,'final app0 differs from original selected mod view')
        total=0;records=[]
        for relative,path in sorted(wanted.items()):
            check();value,size=live_hashes.get(path,check);total+=size
            need(total<=MAX_BYTES,'logical source snapshot size budget')
            records.append(dict(path=relative,source=str(path),sha256=value,bytes=size))
        proof=dict(schema=1,original_algorithm=algorithm,base=str(selection['base']),layers=layers,
                   config=selection['config_proof'],enabled=selection['enabled'],files=records)
        identity=digest(proof);generation=views/identity;pointer=views/(identity+'.json')
        cache_problem=None
        if pointer.exists() or pointer.is_symlink():
            try:
                file_sha(pointer);need(pointer.stat().st_size<=4096,'source view pointer budget')
                selected=json.loads(pointer.read_text());name=selected.get('generation')
                need(isinstance(name,str)and Path(name).name==name and(name==identity or name.startswith(identity+'-retry-')),
                     'source view pointer path/identity')
                generation=views/name
            except(OSError,ValueError,KeyError,TypeError):cache_problem='source-view-pointer-invalid'
        ready=generation/'READY.json'
        if cache_problem is None and ready.exists():
            try:
                file_sha(ready);need(ready.stat().st_size<=32*1024*1024,'source snapshot receipt budget')
                previous=json.loads(ready.read_text());need(previous['identity']==identity and previous['proof']==proof,'source snapshot identity changed')
                view=directory(generation/'view')
                snapshot_hashes=Hashes(views/('snapshot-metadata-'+generation.name+'.json'),
                    digest(dict(schema=1,role='readonly-mod-view',identity=identity,view=str(view))),hasher=file_sha,check=check,watch_roots=[view],recheck_events=True)
                verify_snapshot(view,records,check,snapshot_hashes)
            except(OSError,ValueError,KeyError,TypeError):cache_problem='source-snapshot-invalid'
            else:
                verify_live_selection(actual,origins,observed,records,stage,environment,selection,check,runtime_profile,live_hashes,selected_mapping)
                snapshot_hashes.verify();live_hashes.publish();snapshot_hashes.publish()
                def verify_registered():
                    verify_snapshot(view,records,check,snapshot_hashes)
                    verify_live_selection(actual,origins,observed,records,stage,environment,selection,check,runtime_profile,live_hashes,selected_mapping)
                published_history=publish_selection(views,bound,origins,view,identity,records,total,check,verify_registered)
                remember_effective(views,bound,check)
                remember_snapshot(views,view,identity,check)
                return catalogue_source_adopter(dict(game_root=view,_snapshot_history=published_history or (dict(roots=[str(view)],journal=snapshot_hashes.journal_token)if snapshot_hashes.journal_valid else None),report=dict(status='reused',source_identity=identity,files=len(records),logical_bytes=total,CoW=True,original_app0_preserved=True,
                    source_hashes=live_hashes.report(),snapshot_hashes=snapshot_hashes.report())),views,bound,origins,check,verify_current)
        if generation.exists()or generation.is_symlink():generation=views/(identity+'-retry-'+str(time.time_ns()))
        retained=previous_snapshot(views,check)if clone_file is KERNEL_CLONE else None
        generation.mkdir(mode=0o700);view=generation/'view';view.mkdir(mode=0o700)
        cloned_proofs={};sealed_clones=0;selected_clones=0
        for row in records:
            check();source=Path(row['source']);destination=view/row['path'];destination.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            previous=retained['rows'].get((row['source'],row['sha256'],row['bytes']))if retained is not None else None
            if previous is not None:
                copied=sealed_clone(previous[0],destination,previous[1])
                if copied is not None:
                    cloned_proofs[str(destination)]=copied;sealed_clones+=1
                    continue
            if clone_file is KERNEL_CLONE:
                copied=live_hashes.clone_selected(source,destination,row)
                if copied is not None:
                    cloned_proofs[str(destination)]=copied;selected_clones+=1
                    continue
            before=clone_metadata(source,row['bytes'])
            clone_file(source,destination)
            target=clone_metadata(destination,row['bytes']);after=clone_metadata(source,row['bytes'])
            need(target.st_nlink==1 and (target.st_dev,target.st_ino)not in
                 ((before.st_dev,before.st_ino),(after.st_dev,after.st_ino)),
                 'CoW snapshot must not alias its source')
            destination.chmod(0o400)
        for root,dirs,files in os.walk(view,topdown=False):Path(root).chmod(0o500)
        snapshot_hashes=Hashes(views/('snapshot-metadata-'+generation.name+'.json'),
            digest(dict(schema=1,role='readonly-mod-view',identity=identity,view=str(view))),hasher=file_sha,check=check,watch_roots=[view],recheck_events=True)
        # A successful fclonefileat proves data equality with its exact pinned,
        # previously hashed inode. Carry that real byte proof, not a
        # newly claimed hash. get()/verify() still reject later target mutation;
        # custom clone callbacks above cannot produce these certificates.
        snapshot_hashes.seen.update(cloned_proofs);snapshot_hashes.reused_files+=len(cloned_proofs)
        verify_snapshot(view,records,check,snapshot_hashes)
        verify_live_selection(actual,origins,observed,records,stage,environment,selection,check,runtime_profile,live_hashes,selected_mapping)
        live_hashes.publish();snapshot_hashes.publish()
        write_json(generation/'READY.json',dict(schema=1,identity=identity,proof=proof,
            construction=dict(sealed_kernel_clones=sealed_clones,selected_kernel_clones=selected_clones,
                kernel='fclonefileat'if cloned_proofs else None)))
        # Existing invalid links/foreign nodes are retained; never follow or
        # delete them to publish a speed hint. A future launch rechecks safely.
        if replaceable(pointer):write_json(pointer,dict(generation=generation.name))
        def verify_registered():
            verify_snapshot(view,records,check,snapshot_hashes)
            verify_live_selection(actual,origins,observed,records,stage,environment,selection,check,runtime_profile,live_hashes,selected_mapping)
        published_history=publish_selection(views,bound,origins,view,identity,records,total,check,verify_registered)
        remember_effective(views,bound,check)
        remember_snapshot(views,view,identity,check)
        return catalogue_source_adopter(dict(game_root=view,_snapshot_history=published_history or (dict(roots=[str(view)],journal=snapshot_hashes.journal_token)if snapshot_hashes.journal_valid else None),report=dict(status='snapshotted',source_identity=identity,files=len(records),logical_bytes=total,CoW=True,original_app0_preserved=True,
            source_hashes=live_hashes.report(),snapshot_hashes=snapshot_hashes.report(),cache_recovery=cache_problem,
            sealed_kernel_clones=sealed_clones,selected_kernel_clones=selected_clones)),views,bound,origins,check,verify_current)
