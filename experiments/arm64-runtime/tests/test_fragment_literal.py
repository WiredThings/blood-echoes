"""Current C++ vs frozen pre-change grammar; optional read-only real MSL corpus."""
from pathlib import Path
import argparse,hashlib,json,subprocess,tempfile,time,sys
P=Path(__file__).resolve().parents[1];sys.path.insert(0,str(P/'tools'))
from qa_build_guard import require_no_games
ap=argparse.ArgumentParser();ap.add_argument('--cache-root',type=Path);ap.add_argument('--output',type=Path,required=True);a=ap.parse_args();require_no_games()
header=P/'vendor/metal_api/shadps4/video_core/renderer_metal/mtl_fragment_uniforms.h'
before=P/'tests/fixtures/fragment_uniforms_before_literal.h';assert before.is_file()
files=[];sha=lambda p:hashlib.file_digest(p.open('rb'),'sha256').hexdigest()
if a.cache_root:
 root=a.cache_root.absolute();shared=Path('/Users/Shared/BloodEchoesDevelopment/arm64-runtime-prototype/state')
 assert root==root.resolve(strict=True)and root.is_relative_to(shared)
 candidates=sorted(root.rglob('*.metal'))
 assert all(p.is_file()and not p.is_symlink()and p.stat().st_size<=2*1024*1024 for p in candidates)
 # The same cache tree also contains offline compiler's already-transformed
 # bare sources. This corpus is the actual pre-rewrite runtime MSL cache.
 for p in candidates:
  with p.open('rb')as stream:
   if stream.read(64).startswith(b'// bbport-msl '):files.append(p)
original={str(p):sha(p)for p in files}
with tempfile.TemporaryDirectory(prefix='bb-fragment-literal-',dir='/private/tmp')as temporary:
 scratch=Path(temporary);(scratch/'reference.h').write_text(before.read_text().replace('namespace Metal {','namespace LiteralReference {'))
 exe=scratch/'literal-test'
 command=['/usr/bin/clang++','-std=c++20','-O2','-arch','arm64','-UNDEBUG','-I'+str(header.parent),'-I'+str(scratch),str(P/'tests/test_fragment_literal.cpp'),'-o',str(exe)]
 subprocess.run(command,check=True,timeout=60)
 assert all('\n'not in str(p)for p in files)
 inputs=scratch/'corpus-paths.txt';inputs.write_text(''.join(str(p)+'\n'for p in files))
 result=subprocess.run([str(exe),'--file-list',str(inputs)],capture_output=True,text=True,timeout=120)
 assert result.returncode==0,result.stdout+result.stderr
 assert {str(p):sha(p)for p in files}==original
 report=dict(status='passed',source_header_sha256=sha(header),reference_header_sha256=sha(before),corpus_files=len(files),corpus_sha256=original,
  console=result.stdout,original_cache_unchanged=True,game_started=False,formal_modified=False,
  qualification='Exact host transformation outputs and microbenchmark; no game startup or native compiler compatibility claim')
assert not Path(temporary).exists();report['temporary_fixture_removed']=True
a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(json.dumps(report,indent=2)+'\n')
print(result.stdout,flush=True)
