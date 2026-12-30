#!/usr/bin/env python3
"""Bind actual compiler/ABI inputs, with complete build provenance separately."""
from pathlib import Path
import argparse,hashlib,json,os,stat,struct,tempfile
from archive_identity import digests
P=Path(__file__).resolve().parents[1]
# Fixed wire-namespace salts preserve the established f43 compatibility IDs.
# These are NOT claimed to be hashes of today's source files. The actual
# builder, normalizer and producer source digests are recorded in provenance.
# Changing input admission/reporting or offline batching must not discard
# unchanged guest code. All actual compiler archives and ABI inputs stay bound.
V1_TOOL_NAMESPACE={
 'builder-source':'ccfd793317894f2299c75c8610738e633a6be9dee8ca6f44156be8e8bc1e71f1',
 'archive-normalizer-source':'aab93dfa33bc5487a05c88446f72fffb439b328c92879b77869522feaca62a18'}
V1_PRODUCER_NAMESPACE={'frontend-header-fex_disk_generate.h':
 'db7a38edf1279c3f49b7e1d4590be81db6f708825f0b39b1cf738bfbc72bb66b'}
# Exact reviewed transitions only. For the original two normal builds, the complete
# runtime archives and EVERY other bridge/ABI input were byte-identical.
# The path header only admits the original sealed Mod producer role before
# execution; the GPU change is compiler/PSO storage code with unchanged CPU
# adapter/ABI inputs. Actual source/library hashes remain in actual_input_parts
# and raw_input_sha256; signed runtime component admission still uses real bytes.
# Unknown headers/libraries and any other ABI/compiler change remain distinct.
REVIEWED_BRIDGE_ALIASES={
 # Metal disk identity only. The normalized CPU runtime and all other
 # bridge inputs reproduce the previous guest key without any ABI change.
 ('gpu-library','96bcb886240ebb12a094337d81a6f16a4025e597d7715ff6a9875458227fec49'):
 '6eb8bc5e1aa28328fd67d93a80024e26faeec463c246b7d5d9b790dc43c75b66',
 # Only remote_front.cpp and texture_cache.cpp changed (command lifetime and retirement).
 # The FEX guest ABI, compiler archives and all other bridge inputs match.
 ('gpu-library','9128966644f4b37e75b21ac9604622b2385ab93f2122e298ebc4248ea31ba209'):
 '6eb8bc5e1aa28328fd67d93a80024e26faeec463c246b7d5d9b790dc43c75b66',
 ('frontend-header-launcher_bundled_paths.h','f6817d16fab743a7d743be79da03e412cb128d5ba21a9ac5a5f5a5e4e517e8f0'):
 'ad100133c110d8de906902ca5f52bc4762db2e42b169cbe94922f2a22a12fa1b',
 ('gpu-library','d94bdee7d8287fdc6e663f809074ac9af5be7423b804434aed7479f7564ef7e4'):
 'd6cf72750b6e0bf153b9e5b0ee04191a419edea4e3388f53ae1156784f2065e1',
 # Exact capture-only path routing and additive export report field.
 ('game-frontend','83b41c456e4f94b177a4c389c956df1fbc05183fffaac2856b4a8709aea8b2cc'):
 '21439345396b56fcf0a438195e335c283327b6e7c02b9e8ab64bb064161ce6a3',
 ('frontend-header-fex_launcher_paths.h','0e0dd5c9fe61341ff54a8055677138326f7177944ff484b0efc16304e3b50563'):
 '1512758f202cab549ff3462446e8b66427360b81f20968b9f5e389352846e062',
 # Scoped catalogue admission affects only the GPU preparation workers.
 # The actual FEX and BBCPU compiler depfiles contain no consumer of this
 # header. Preserve the exact audited transition in the CPU bridge namespace.
 ('frontend-header-preparation_runtime_paths.h','a45321d68c9661e4c5785e761b5e858b0bfa932a3e73c2a1f82db1796b80ba38'):
 '853d1e9cfb3d5c52534ec719367fdac822a4c61fc4407991de38c8d1435c2e54',
}
def reviewed_bridge_inputs(parts):
 result=dict(parts);reviewed={}
 for label,value in parts.items():
  canonical=REVIEWED_BRIDGE_ALIASES.get((label,value))
  if canonical is not None:
   result[label]=canonical;reviewed[label]=dict(actual=value,compatibility=canonical)
 return result,reviewed
def need(value,why):
 if not value:raise ValueError(why)
def directory(path):
 path=Path(path).absolute();info=path.lstat()
 need(path==path.resolve(strict=True)and stat.S_ISDIR(info.st_mode)and info.st_uid==os.getuid(),'owned canonical build/source directory required')
 return path
def stamp(info):return(info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_uid)
def digest_pair(path,roots=None):
 path=Path(path).absolute();roots=roots or(P,)
 need(path==path.resolve(strict=True)and any(path.is_relative_to(root)for root in roots),'build identity input escaped declared roots or is linked')
 before=path.lstat();need(stat.S_ISREG(before.st_mode)and before.st_uid==os.getuid()and 0<before.st_size<=64*1024*1024,'owned bounded regular build identity input required')
 fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
 with os.fdopen(fd,'rb')as stream:
  need(stamp(os.fstat(stream.fileno()))==stamp(before),'build identity input changed before open')
  raw,content,count=digests(stream,64*1024*1024)
  need(count==before.st_size,'build identity input extent changed')
  need(stamp(os.fstat(stream.fileno()))==stamp(before),'build identity input changed while reading')
 need(path==path.resolve(strict=True)and stamp(path.lstat())==stamp(before),'build identity path changed while reading')
 return raw,content
def digest_file(path,roots=None):return digest_pair(path,roots)[0]
def output_path(path,build):
 path=Path(path).absolute()
 need(path.is_relative_to(build)and path!=build and path.parent==path.parent.resolve(),'identity output must stay inside the independent build root')
 if path.exists()or path.is_symlink():
  need(path==path.resolve(strict=True)and stat.S_ISREG(path.lstat().st_mode)and path.stat().st_uid==os.getuid(),'identity output is linked or unowned')
 return path
def write_output(path,text,build):
 path=output_path(path,build);path.parent.mkdir(parents=True,exist_ok=True);directory(path.parent)
 if path.exists():
  if path.read_text()==text:return
 fd,temporary=tempfile.mkstemp(prefix=path.name+'.',suffix='.new',dir=path.parent)
 try:
  with os.fdopen(fd,'w')as stream:stream.write(text);stream.flush();os.fsync(stream.fileno())
  need(path.parent==path.parent.resolve(strict=True),'identity output parent changed')
  os.replace(temporary,path)
 finally:
  if os.path.exists(temporary):os.unlink(temporary)

def combine(domain,rows):
 h=hashlib.sha256();h.update(domain.encode()+b'\0')
 for label,digest in sorted(rows.items()):
  raw=label.encode();h.update(struct.pack('<Q',len(raw)));h.update(raw);h.update(bytes.fromhex(digest))
 return h.hexdigest()

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--runtime-part',action='append',default=[]);ap.add_argument('--bridge-part',action='append',default=[]);ap.add_argument('--provenance-part',action='append',default=[]);ap.add_argument('--header',type=Path,required=True);ap.add_argument('--manifest',type=Path,required=True)
 ap.add_argument('--source-root',type=Path,default=P);ap.add_argument('--build-root',type=Path);ap.add_argument('--renderer-root',type=Path);a=ap.parse_args()
 source=directory(a.source_root);build=directory(a.build_root or source);renderer=directory(a.renderer_root or source);roots=tuple(dict.fromkeys((source,build,renderer)))
 output_path(a.header,build);output_path(a.manifest,build)
 raw_parts={}
 def parts(args,domain,required=True):
  out={}
  for row in args:
   label,path=row.split('=',1);need(label and label.isascii()and label not in out,'unique ASCII build identity label required')
   raw,content=digest_pair(Path(path),roots);out[label]=content if required else raw;raw_parts.setdefault(domain,{})[label]=raw
  if required:
   need(out,'build identity parts required')
   need(not(out.keys()&V1_TOOL_NAMESPACE.keys()),'reserved compatibility namespace label')
  return out
 runtime,bridge=parts(a.runtime_part,'runtime'),parts(a.bridge_part,'bridge')
 provenance=parts(a.provenance_part,'provenance',False)
 # Accept the old CMake argument spelling too; classify only this reviewed
 # offline producer header. It has no guest ABI declarations. Other/unknown
 # headers and the runtime service interface retain their original dependency.
 producer='frontend-header-fex_disk_generate.h';stored='storage-header-fex_disk_generate.h'
 if producer in bridge:
  need(stored not in provenance,'duplicate producer source role')
  bridge.pop(producer);provenance[stored]=raw_parts['bridge'].pop(producer)
  raw_parts.setdefault('provenance',{})[stored]=provenance[stored]
 need(bridge,'bridge inputs required outside producer scheduling')
 namespaces=dict(runtime=dict(V1_TOOL_NAMESPACE),bridge=dict(V1_TOOL_NAMESPACE))
 if stored in provenance:namespaces['bridge'].update(V1_PRODUCER_NAMESPACE)
 actual_parts=dict(runtime=dict(runtime),bridge=dict(bridge))
 bridge,reviewed=reviewed_bridge_inputs(bridge)
 for label,path in [('identity-builder-source',Path(__file__)),('archive-normalizer-source',Path(__file__).with_name('archive_identity.py'))]:
  need(label not in provenance,'reserved identity provenance label');provenance[label]=digest_file(path,roots)
 runtime.update(namespaces['runtime']);bridge.update(namespaces['bridge'])
 report=dict(schema=3,runtime_parts=runtime,bridge_parts=bridge,actual_input_parts=actual_parts,
  compatibility_namespaces=namespaces,reviewed_bridge_aliases=reviewed,namespace_contract='fixed-v1-salts-not-source-provenance',
  provenance_parts=provenance,raw_input_sha256=raw_parts,
  archive_normalization='complete-members-v1; only ar date/uid/gid excluded',runtime_build=combine('BE-common-runtime-build-v1',runtime),bridge_build=combine('BE-common-bridge-build-v1',bridge),source_root=str(source),build_root=str(build),renderer_root=str(renderer))
 def literal(hex):return ','.join('0x'+hex[i:i+2]for i in range(0,len(hex),2))
 header='// Generated from actual linked archives and frontend/bridge inputs; do not edit.\n#pragma once\n#include "bb_cpu_cache_identity.h"\nnamespace BbCacheBuild {\n'
 header+='inline constexpr BbCpuCache::Digest Runtime={'+literal(report['runtime_build'])+'};\n'
 header+='inline constexpr BbCpuCache::Digest Bridge={'+literal(report['bridge_build'])+'};\n}\n'
 for path,text in [(a.header,header),(a.manifest,json.dumps(report,indent=2)+'\n')]:
  write_output(path,text,build)
 print('CPU cache common build identity:',report['runtime_build'])
if __name__=='__main__':main()
