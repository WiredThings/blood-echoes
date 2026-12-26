"""Physical storage of independently verified native static records.

No wire/packet/Spec/ABI interpretation, input construction or compiler identity
lives here. The admitted caller supplies actual byte validators and its original
writer. Change the storage protocol if these callback/ownership guarantees change.
"""
from pathlib import Path
import os,re,secrets


def producer_record_path(base,source):
    return Path(base)/'producer-records-v1'/source['producer_library_sha256']/(source['record_sha256']+'.bbsv')


def retain_producer_record(base,data,source,*,verify_data,verify_record,write,need):
    # Verification belongs to the caller's independently bound native reader;
    # do it before creating directories, retaining damage or writing any bytes.
    verify_data(data)
    path=producer_record_path(base,source)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    need(path.parent==path.parent.resolve(strict=True),'canonical immutable producer directory')
    identity=lambda st:(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_mode,st.st_uid)
    for attempt in range(4):
        if os.path.lexists(path):
            try:before=path.lstat()
            except FileNotFoundError:continue
            try:
                verify_record(path)
                return path
            except(ValueError,OSError,KeyError,TypeError):
                try:
                    if identity(before)!=identity(path.lstat()):continue
                    path.rename(path.with_name(path.name+'.retired-'+secrets.token_hex(8)))
                except FileNotFoundError:continue
        temporary=path.with_name(path.name+'.new-'+secrets.token_hex(8))
        write(temporary.parent,temporary.name,data)
        try:
            try:os.link(temporary,path,follow_symlinks=False)
            except FileExistsError:continue
            return path
        finally:temporary.unlink()
    need(False,'immutable native producer publication changed concurrently')


def original_producer_record(base,filename,source,*,verify_record,need):
    """Exact immutable source first; legacy siblings only when it is absent.

    The caller's reader rejects damaged original bytes. A bad immutable file
    propagates that refusal; it is never a request to search for a substitute.
    """
    immutable=producer_record_path(base,source)
    if os.path.lexists(immutable):return immutable,verify_record(immutable)
    original=Path(base)/source['producer_library_sha256']/filename
    need(original.parent==original.parent.resolve(strict=True),'canonical original native record group')
    try:return original,verify_record(original)
    except(ValueError,OSError,KeyError,TypeError):pass
    matched=0
    with os.scandir(original.parent)as records:
        for count,record in enumerate(records,1):
            need(count<=1024,'bounded legacy native record group')
            if not re.fullmatch(re.escape(original.name)+r'\.retired-[0-9a-f]{16}',record.name):continue
            matched+=1;need(matched<=64,'bounded legacy retained native records')
            path=original.parent/record.name
            try:return path,verify_record(path)
            except(ValueError,OSError,KeyError,TypeError):pass
    need(False,'exact original native producer record missing or damaged')


def publish_record(path,data,*,verify_record,write,counts):
    """Publish bytes the caller has already retained after exact validation."""
    path=Path(path)
    if os.path.lexists(path):
        try:verify_record(path)
        except(ValueError,OSError,KeyError,TypeError):
            path.rename(path.with_name(path.name+'.retired-'+secrets.token_hex(8)))
            counts['unindexed_retired']+=1
        else:
            counts['unindexed_adopted']+=1
            return
    temporary=path.with_name(path.name+'.new-'+secrets.token_hex(8));write(temporary.parent,temporary.name,data)
    try:os.link(temporary,path,follow_symlinks=False)
    finally:temporary.unlink()
