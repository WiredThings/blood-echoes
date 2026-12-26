#!/usr/bin/env python3
"""Small real writer metadata controls; no FEX compiler or game is linked.

Build exact CodeMapWriter source methods with their actual header, allocator,
logging and synchronization helpers. Only the write syscall has an observation
wrapper. Authored offsets are decoded by the original strict Python reader.
This does not qualify a full normal FEX build, runtime adoption or performance.
"""
from pathlib import Path
import argparse,hashlib,json,os,selectors,signal,subprocess,sys,time

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--cpu-build',type=Path,required=True,help='Existing normal FEX build; only its configured allocator archives are linked')
    ap.add_argument('--baseline-header',type=Path)
    ap.add_argument('--baseline-source',type=Path)
    ap.add_argument('--sanitize',action='store_true')
    a=ap.parse_args()
    rt=Path(__file__).resolve().parents[1];sys.path.insert(0,str(rt/'tools'))
    from qa_build_guard import require_no_games
    from cpu_code_map import parse
    require_no_games()
    out=a.output.absolute();out.mkdir(mode=0o700)
    fex=rt/'vendor/aether/runtime/sources/fexcore-darwin'
    header=a.baseline_header or fex/'FEXCore/include/FEXCore/Core/CodeCache.h'
    source=a.baseline_source or fex/'FEXCore/Source/Interface/Core/CodeCache.cpp'
    baseline=bool(a.baseline_header)
    assert baseline==bool(a.baseline_source)
    text=source.read_text()
    start=text.index('CodeMapWriter::CodeMapWriter(')
    end=text.index('\n} // namespace FEXCore',start)
    methods=text[start:end]
    definitions='namespace FEXCore {\nExecutableFileInfo::~ExecutableFileInfo() = default;\n'+methods+'\n}\n'
    (out/'writer-definitions.inc').write_text(definitions)
    include=out/'include/FEXCore/Core';include.mkdir(parents=True)
    (include/'CodeCache.h').write_bytes(header.read_bytes())
    binary=out/'writer-controls'
    allocator=fex/'FEXCore/Source/Utils/AllocatorHooks.cpp';logging=fex/'FEXCore/Source/Utils/LogManager.cpp'
    forced_assert=fex/'FEXCore/Source/Utils/ForcedAssert.cpp'
    build=a.cpu_build.resolve(strict=True)
    assert 'ENABLE_FEX_ALLOCATOR:BOOL=ON'in(build/'CMakeCache.txt').read_text()
    configured=json.loads((build/'compile_commands.json').read_text())
    allocator_unit=next(row for row in configured if Path(row['file']).name=='AllocatorHooks.cpp')
    assert hashlib.sha256(Path(allocator_unit['file']).read_bytes()).digest()==hashlib.sha256(allocator.read_bytes()).digest()
    archives=[build/'FEXCore/Source/libJemallocLibs.a',build/'External/rpmalloc/librpmalloc.a']
    driver=rt/'tests/test_fex_code_map_writer.cpp'
    command=['/usr/bin/clang++','-std=c++20','-O1','-DFMT_HEADER_ONLY','-DARCHITECTURE_arm64=1',
      '-I'+str(out/'include'),'-I'+str(out),'-I'+str(fex/'FEXCore/include'),
      '-I'+str(fex/'External/fmt/include'),'-I'+str(fex/'External/unordered_dense/include'),
      '-I'+str(fex/'FEXHeaderUtils'),str(driver),str(logging),str(forced_assert),*map(str,archives),'-o',str(binary)]
    if a.sanitize:command[1:1]=['-fsanitize=address,undefined','-fno-sanitize-recover=all']
    inputs={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in(header,source,driver,allocator,logging,forced_assert,*archives)}
    began=time.monotonic()
    with(out/'build.log').open('x')as log:subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=45)
    manifest=dict(identity_sha256='01'*32,source='/authored/game.elf',image_bytes=1024*1024,
      sections=[[0,1024*1024]],eligible_bytes=1024*1024,file_id='101010101010101')
    rows=[]
    for mode in('single','cadence','destructor','fork','disabled','filtered','concurrent','long-library'):
      require_no_games();case=out/mode;case.mkdir(mode=0o700)
      p=subprocess.Popen([str(binary),mode,str(case)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
      try:
        selector=selectors.DefaultSelector();selector.register(p.stdout,selectors.EVENT_READ)
        try:
          assert selector.select(10),'writer metadata control timed out'
          line=p.stdout.readline()
          if not line:
            stdout,stderr=p.communicate(timeout=5)
            raise RuntimeError((mode,p.returncode,stderr))
        finally:selector.close()
        result=json.loads(line)
        if mode in('single','cadence'):
          assert p.poll()is None
          p.terminate()
        stdout,stderr=p.communicate(timeout=10)
        assert p.returncode==(-signal.SIGTERM if mode in('single','cadence')else 0),(mode,p.returncode,stderr)
        path=case/'capture.map';raw=path.read_bytes()if path.exists()else b''
        if mode in('disabled','filtered'):
          assert not path.exists()and result['write_calls']==0
          decoded=None
        elif baseline and mode in('single','cadence'):
          assert raw==b'';decoded=None
        else:
          expected=dict(manifest)
          if mode=='long-library':expected['source']+='x'*4030
          decoded=parse(raw,expected)
          expected_blocks=1 if mode=='single'else 65 if mode=='cadence'else result['appended']
          assert decoded['unique_blocks']==expected_blocks,(mode,decoded['unique_blocks'],expected_blocks)
          assert decoded['blocks']==list(range(expected_blocks))
        child=None
        if mode=='fork':
          child_raw=(case/'child.map').read_bytes()
          if baseline:assert child_raw==b''
          else:
            child=parse(child_raw,manifest);assert child['blocks']==list(range(65))
        if mode=='single'and not baseline:assert result['write_calls']==1
        if mode=='cadence'and not baseline:assert result['write_calls']==2
        if mode in('concurrent','long-library'):
          assert result['write_calls']<result['appended']//8,'accidental per-block IO'
        rows.append(dict(mode=mode,exit_code=p.returncode,result=result,bytes=len(raw),
          parsed_records=None if decoded is None else decoded['records'],
          parsed_unique_blocks=None if decoded is None else decoded['unique_blocks'],
          child_unique_blocks=None if child is None else child['unique_blocks']))
        print(json.dumps(rows[-1]),flush=True)
      finally:
        if p.poll()is None:p.kill();p.wait(timeout=5)
    assert inputs=={name:hashlib.sha256(Path(name).read_bytes()).hexdigest()for name in inputs}
    report=dict(status='actual-writer-metadata-controls-passed',baseline=baseline,rows=rows,
      seconds=time.monotonic()-began,command=command,source_sha256=inputs,sanitized=a.sanitize,
      binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),source_methods_sha256=hashlib.sha256(methods.encode()).hexdigest(),
      allocator_configured_source=allocator_unit,
      exact_source_methods=True,actual_header_containers_allocator_and_locks=True,write_syscall_observation_wrapper=True,
      game_started=False,GPU_started=False,guest_compiler_linked=False,normal_FEX_build_verified=False,
      qualification='Exact real writer source methods and real declarations/helpers, authored metadata-only process. Baseline and candidate short captures terminate by actual SIGTERM. Original strict map parser, concurrent overflow/registration, destructor, reset-after-fork, disabled and filtered controls. No shader/FEX guest compilation, executable cache loading, runtime adoption, throughput or coverage acceptance.')
    (out/'result.json').write_text(json.dumps(report,indent=2)+'\n')

if __name__=='__main__':main()
