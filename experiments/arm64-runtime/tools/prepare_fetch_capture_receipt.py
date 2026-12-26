"""Prepare only an explicit isolated producer identity receipt, not a game launch.

Existing static metadata supplies exact code identities. No game bytes, original
cache, shader binary, source or formal settings are written into this store.
"""
from pathlib import Path
import argparse,fcntl,hashlib,json,os,secrets,stat,struct
from static_program_links import rows,read_json,regular,need,runtime_stages
import gnm_shader_metadata as gnm
from game_shader_catalog import game_identity

MARKER=b'Blood Echoes isolated fetch input storage v1\n'
def sha(path,*,code_owners=None):
 path=regular(path,512*1024*1024);fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 with os.fdopen(fd,'rb')as stream:
  before=os.fstat(stream.fileno());need(before.st_uid in((os.getuid(),)if code_owners is None else code_owners)and before.st_nlink==1,'owned single-link producer input');value=hashlib.file_digest(stream,'sha256').digest();after=os.fstat(stream.fileno());stable=lambda s:(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns)
  need(stable(before)==stable(after),'producer source changed during hashing');return value
def receipt(*,game_root,catalog,index,backend,runtime_source_root=None,code_owners=None):
 game=Path(game_root);need(game.is_absolute()and game.resolve(strict=True)==game,'canonical fixed game root')
 catalog_path=regular(catalog);index=regular(index);backend=regular(backend,512*1024*1024)
 initial={p:sha(p,code_owners=code_owners if p==backend else None)for p in(catalog_path,index,backend,regular(game/'sce_sys/param.sfo',65536))}
 source_catalog=read_json(catalog_path);sfo=regular(game/'sce_sys/param.sfo',65536).read_bytes();identity=game_identity(sfo)
 need(identity==source_catalog['game_identity']and identity['APP_VER']=='01.09','fixed 1.09 game/catalog SFO identity')
 title=identity['TITLE_ID'].encode('ascii');version=identity['APP_VER'].encode('ascii');need(len(title)==9 and title.startswith(b'CUSA')and title[4:].isdigit()and len(version)==5,'title/version fixed receipt shape')
 canonical=set()
 for package in source_catalog['packages']:
  if package['kind']not in('shader','embedded')or package['debug']:continue
  records=package.get('binary_info',[])if package['kind']=='embedded'else[r for entry in package['entries']for r in entry['binary_info']]
  for r in records:
   if r.get('code_prefix_verified'):canonical.add((r['program_hash'],r.get('code_sha256'),r['binary_type_raw'],r['code_bytes']))
 source=Path(runtime_source_root)if runtime_source_root is not None else Path(__file__).resolve().parents[1]/'vendor/metal_api/shadps4'
 need(source.is_absolute()and source.resolve(strict=True)==source,'canonical selected runtime source root')
 runtime_header=regular(source/'shader_recompiler/runtime_info.h');native=runtime_stages(runtime_header)
 programs=[]
 for row in rows(index):
  need(row['schema']==1 and row['complete_pso']is False,'static program identity index')
  ident=row['identity'];lengths={v['code_bytes']for v in row['variants']};need(len(lengths)==1,'exact same code identity has contradictory lengths');length=lengths.pop()
  need(type(length)is int and 8<=length<=512*1024 and length%4==0,'owned code byte budget')
  stage=ident['hardware_stage_value'];need(type(stage)is int and 0<=stage<=6,'native hardware stage enum')
  need(native[ident['hardware_stage']]==stage,'native stage name/value mismatch')
  for variant in row['variants']:
   fact=variant['facts'];need(gnm.STAGES[fact['file_stage']]==ident['hardware_stage']and fact['binary_type']in gnm.BINARY_TYPES[fact['file_stage']],'verified static file/BinaryInfo/native stage mapping')
   need((ident['program_hash'],ident['code_sha256'],fact['binary_type'],length)in canonical,'static code not backed by independent catalog')
  programs.append((stage,int(ident['program_hash'],16),bytes.fromhex(ident['code_sha256']),length))
 programs.sort();need(0<len(programs)<=32768 and len({p[:3]for p in programs})==len(programs),'bounded unambiguous static program proofs')
 body=b''.join(struct.pack('<IQ32sI',*p)for p in programs)
 need(all(sha(p,code_owners=code_owners if p==backend else None)==value for p,value in initial.items()),'producer source changed during receipt preparation')
 header=struct.pack('<8sII',b'BEFPROD1',1,len(programs))+hashlib.sha256(sfo).digest()+initial[backend]+initial[index]+initial[catalog_path]+title+version+b'\0\0'
 need(len(header)==160,'receipt header extent');return header+body,dict(title_id=identity['TITLE_ID'],app_ver=identity['APP_VER'],programs=len(programs),static_index_sha256=initial[index].hex(),catalog_sha256=initial[catalog_path].hex(),backend_sha256=initial[backend].hex(),SFO_sha256=hashlib.sha256(sfo).hexdigest(),runtime_source_root=str(source),runtime_info_sha256=sha(runtime_header,code_owners=code_owners).hex())
RECEIPT='fetch-producer.receipt'
MARKER_NAME='fetch-register-development.marker'
ORIGIN='fetch-producer-origin.json'
ORIGIN_KIND='original-fetch-producer-receipt-source-v1'
RECEIPT_LIMIT=160+32768*48

def _stamp(value):
 return [value.st_dev,value.st_ino,value.st_mode,value.st_uid,value.st_nlink,value.st_size,value.st_mtime_ns,value.st_ctime_ns]

def _read_at(fd,name,limit,*,optional=False):
 try:named=os.stat(name,dir_fd=fd,follow_symlinks=False)
 except FileNotFoundError:
  if optional:return None
  raise
 need(stat.S_ISREG(named.st_mode)and named.st_uid==os.getuid()and named.st_nlink==1 and stat.S_IMODE(named.st_mode)==0o600 and 0<named.st_size<=limit,'owned bounded original receipt file: '+name)
 descriptor=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=fd)
 with os.fdopen(descriptor,'rb')as stream:
  before=os.fstat(stream.fileno());need(_stamp(before)==_stamp(named),'original receipt replaced before read')
  raw=stream.read(limit+1)
  need(len(raw)==before.st_size and _stamp(os.fstat(stream.fileno()))==_stamp(before)and _stamp(os.stat(name,dir_fd=fd,follow_symlinks=False))==_stamp(before),'original receipt changed during read')
 return raw,_stamp(before)

def _receipt_shape(raw):
 # Original public format only. This is NOT native inventory/code/ABI approval.
 need(isinstance(raw,bytes)and 160<=len(raw)<=RECEIPT_LIMIT and raw[:8]==b'BEFPROD1','original producer receipt header')
 version,count=struct.unpack_from('<II',raw,8)
 need(version==1 and 0<count<=32768 and len(raw)==160+48*count and raw[158:160]==bytes(2),'original producer receipt shape')
 need(all(any(raw[at:at+32])for at in(16,48,80,112))and raw[144:148]==b'CUSA'and raw[148:153].isdigit()and raw[153:158]==b'01.09','original producer receipt identity')
 previous=None
 for stage,program,code,length in struct.iter_unpack('<IQ32sI',raw[160:]):
  key=(stage,program,code)
  need(stage<=6 and program and any(code)and 0<length<=512*1024 and length%4==0 and(previous is None or previous<key),'original producer program identity/order')
  previous=key

def _write_at(fd,name,raw):
 descriptor=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
 with os.fdopen(descriptor,'wb')as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
 need(_read_at(fd,name,max(len(raw),1))[0]==raw,'published source bytes changed')

def _directory(fd,*,private):
 value=os.fstat(fd);need(stat.S_ISDIR(value.st_mode)and value.st_uid==os.getuid()and not value.st_mode&0o022 and(not private or stat.S_IMODE(value.st_mode)==0o700),'owned receipt directory')
 return value

def _fence(root,parent,fd):
 named_parent=root.parent.lstat();named_root=os.stat(root.name,dir_fd=parent,follow_symlinks=False)
 for held,named,private in((parent,named_parent,False),(fd,named_root,True)):
  value=_directory(held,private=private);need((value.st_dev,value.st_ino)==(named.st_dev,named.st_ino)and stat.S_ISDIR(named.st_mode),'receipt directory replaced')

def _pins_current(fd,files):
 return all(_stamp(os.stat(name,dir_fd=fd,follow_symlinks=False))==pin for name,(_,pin)in files.items())

def _retained(parent,name,marker,receipt):
 descriptor=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent)
 try:
  _directory(descriptor,private=True)
  need(_read_at(descriptor,MARKER_NAME,128)[0]==marker and _read_at(descriptor,RECEIPT,RECEIPT_LIMIT)[0]==receipt,'retained original receipt differs')
  origin=json.loads(_read_at(descriptor,ORIGIN,16384)[0])
  need(set(origin)=={'schema','kind','role','original_root','original_files','receipt_sha256','marker_sha256'}and type(origin['schema'])is int and origin['schema']==1 and origin['kind']==ORIGIN_KIND and origin['role']=='source-only'and isinstance(origin['original_root'],str)and Path(origin['original_root']).is_absolute()and origin['receipt_sha256']==hashlib.sha256(receipt).hexdigest()and origin['marker_sha256']==hashlib.sha256(marker).hexdigest(),'retained source provenance differs')
  need(set(origin['original_files'])=={MARKER_NAME,RECEIPT}and all(origin['original_files'][key]['sha256']==hashlib.sha256(raw).hexdigest()and isinstance(origin['original_files'][key]['stamp'],list)and len(origin['original_files'][key]['stamp'])==8 for key,raw in((MARKER_NAME,marker),(RECEIPT,receipt))),'retained original byte provenance')
  child=os.open('fetch-compiler-companions-v1',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=descriptor)
  try:
   _directory(child,private=True);lock=os.stat('.lock',dir_fd=child,follow_symlinks=False)
   need(stat.S_ISREG(lock.st_mode)and lock.st_uid==os.getuid()and lock.st_nlink==1 and stat.S_IMODE(lock.st_mode)==0o600,'owned original source store lock')
  finally:os.close(child)
 finally:os.close(descriptor)

def _empty_store(stage):
 # Match fetch_companion_store.cpp Store::Open/Keys/Lock exactly. This is only
 # empty input-store scaffolding: no compound, inventory fact or ready flag.
 os.mkdir('fetch-compiler-companions-v1',0o700,dir_fd=stage)
 child=os.open('fetch-compiler-companions-v1',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=stage)
 try:
  _directory(child,private=True)
  lock=os.open('.lock',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=child)
  try:os.fsync(lock)
  finally:os.close(lock)
  os.fsync(child)
 finally:os.close(child)

def _retain_original(root,parent,fd,files):
 marker,receipt=files[MARKER_NAME][0],files[RECEIPT][0]
 identity=hashlib.sha256(b'BE-FETCH-RECEIPT-ORIGIN-1\0'+marker+receipt).hexdigest();name='runtime-'+identity
 try:os.stat(name,dir_fd=parent,follow_symlinks=False)
 except FileNotFoundError:pass
 else:_retained(parent,name,marker,receipt);return name
 pending='.fetch-receipt-source-pending-'+secrets.token_hex(16);os.mkdir(pending,0o700,dir_fd=parent)
 stage=os.open(pending,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent);published=False
 try:
  _directory(stage,private=True)
  origin=dict(schema=1,kind=ORIGIN_KIND,role='source-only',original_root=str(root),original_files={key:dict(sha256=hashlib.sha256(raw).hexdigest(),stamp=pin)for key,(raw,pin)in files.items()},receipt_sha256=hashlib.sha256(receipt).hexdigest(),marker_sha256=hashlib.sha256(marker).hexdigest())
  raw=json.dumps(origin,sort_keys=True,separators=(',',':')).encode()+b'\n';need(len(raw)<=16384,'bounded original provenance')
  for key,data in((RECEIPT,receipt),(MARKER_NAME,marker),(ORIGIN,raw)):_write_at(stage,key,data)
  _empty_store(stage)
  os.fsync(stage);_fence(root,parent,fd);need(_pins_current(fd,files),'original receipt changed before source publication')
  # All publishers lock the SAME parent before their runtime root. Completed
  # history roots are immutable; no partial directory has a discoverable name.
  try:os.stat(name,dir_fd=parent,follow_symlinks=False)
  except FileNotFoundError:os.rename(pending,name,src_dir_fd=parent,dst_dir_fd=parent);published=True;os.fsync(parent)
  else:_retained(parent,name,marker,receipt)
  return name
 finally:
  if not published:
   try:
    child=os.open('fetch-compiler-companions-v1',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=stage)
    try:os.unlink('.lock',dir_fd=child)
    finally:os.close(child)
    os.rmdir('fetch-compiler-companions-v1',dir_fd=stage)
   except FileNotFoundError:pass
   for key in(RECEIPT,MARKER_NAME,ORIGIN):
    try:os.unlink(key,dir_fd=stage)
    except FileNotFoundError:pass
   try:os.rmdir(pending,dir_fd=parent)
   except OSError:pass
  os.close(stage)

class PublicationRefused(ValueError):
 """Local original-source preservation refused; never a game/code validator."""

def _publish(root,data):
 root=Path(root);need(root.is_absolute()and root.resolve(strict=True)==root,'canonical existing QA root')
 parent=os.open(root.parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC);fd=-1
 try:
  _directory(parent,private=False);fcntl.flock(parent,fcntl.LOCK_EX)
  fd=os.open(root.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=parent);_directory(fd,private=True);fcntl.flock(fd,fcntl.LOCK_EX);_fence(root,parent,fd)
  marker=_read_at(fd,MARKER_NAME,128,optional=True);previous=_read_at(fd,RECEIPT,RECEIPT_LIMIT,optional=True)
  if marker is not None:need(marker[0]==MARKER,'exact private QA marker')
  if previous is not None:
   need(marker is not None,'original receipt marker missing; original bytes retained')
   if previous[0]==data:_fence(root,parent,fd);need(_pins_current(fd,{MARKER_NAME:marker,RECEIPT:previous}),'unchanged receipt changed');return root/RECEIPT
   _receipt_shape(previous[0])
  need(_read_at(fd,ORIGIN,16384,optional=True)is None,'retained source roots are immutable')
  _fence(root,parent,fd)
  if previous is not None:_retain_original(root,parent,fd,{MARKER_NAME:marker,RECEIPT:previous})
  _fence(root,parent,fd)
  if marker is None:_write_at(fd,MARKER_NAME,MARKER)
  else:need(_pins_current(fd,{MARKER_NAME:marker}),'original marker changed before receipt commit')
  pending='.fetch-receipt-'+secrets.token_hex(16)
  try:
   _write_at(fd,pending,data);_fence(root,parent,fd)
   if previous is not None:need(_pins_current(fd,{MARKER_NAME:marker,RECEIPT:previous}),'original receipt changed before replacement')
   else:need(not os.path.lexists(root/RECEIPT),'new receipt appeared before publication')
   os.replace(pending,RECEIPT,src_dir_fd=fd,dst_dir_fd=fd);os.fsync(fd);_fence(root,parent,fd)
  finally:
   try:os.unlink(pending,dir_fd=fd)
   except FileNotFoundError:pass
  return root/RECEIPT
 finally:
  if fd>=0:os.close(fd)
  os.close(parent)
def publish(root,data):
 _receipt_shape(data) # New serialized input errors are not optional old-source failures.
 try:return _publish(root,data)
 except(ValueError,OSError)as error:
  raise PublicationRefused(str(error))from error

def configure_capture(*,root,game_root,catalog,index,backend,runtime_source_root=None,code_owners=None):
 """Original launcher/prepare stage entrypoint; no separate launch or user option.

 The caller supplies its already-selected game, final DSO and owned cohort root.
 Only a verified receipt is published; the returned map is passed to that same
 existing runtime process. Native configure_v1 is an equivalent direct hook.
 """
 root=Path(root);data,proof=receipt(game_root=game_root,catalog=catalog,index=index,backend=backend,runtime_source_root=runtime_source_root,code_owners=code_owners)
 try:path=publish(root,data)
 except PublicationRefused as error:
  return dict(schema=1,status='unavailable',reason='original-receipt-publication-refused',error=str(error)[:256],capture_environment={},original_preserved=True,game_started=False,formal_data_modified=False)
 return dict(schema=1,status='configured',capture_environment={'BB_FETCH_CAPTURE_ROOT':str(root),'BB_FETCH_CAPTURE_GAME_ROOT':str(Path(game_root))},receipt=dict(path=str(path),sha256=hashlib.sha256(data).hexdigest(),bytes=len(data)),proof=proof,game_started=False,formal_data_modified=False)
def main():
 p=argparse.ArgumentParser();p.add_argument('--qa-root',type=Path,required=True);p.add_argument('--game-root',type=Path,required=True);p.add_argument('--catalog',type=Path,required=True);p.add_argument('--index',type=Path,required=True);p.add_argument('--backend',type=Path,required=True);p.add_argument('--runtime-source-root',type=Path);a=p.parse_args();print(json.dumps(configure_capture(root=a.qa_root,game_root=a.game_root,catalog=a.catalog,index=a.index,backend=a.backend,runtime_source_root=a.runtime_source_root),indent=2))
if __name__=='__main__':main()
