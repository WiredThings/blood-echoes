"""Exercise the normal native producer/consumer with authored x86 bytes only.

Usage: python3 -B run_fex_batch_recovery.py /path/to/test_fex_prepared_disk
No game data, cache seeding, private GUI, or compilation is performed here.
"""
from pathlib import Path
import hashlib,json,subprocess,sys,tempfile

def check(binary):
    events=[];commands=0
    def run(mode,root,label):
        nonlocal commands
        address='0x7000000000'if mode.startswith('generate')else'0x7100000000'
        result=subprocess.run([str(binary),mode,str(root),address],capture_output=True,text=True,timeout=40)
        commands+=1
        if result.returncode:raise RuntimeError(label+' failed:\n'+result.stdout+result.stderr)
        done=[json.loads(line)for line in result.stdout.splitlines()if line.startswith('{"event":"done"')]
        if done:
            assert len(done)==1 and done[0]['guest_executed']is False
            events.append(dict(label=label,**done[0]));return done[0]
    def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
    def pins(root):
        return {p.name:(p.stat().st_ino,p.stat().st_size,p.stat().st_mtime_ns,p.stat().st_ctime_ns,sha(p))
                for p in root.iterdir()if p.name=='batch-partitions.bin'or p.suffix=='.becc'or p.name.startswith('units-shard-')or p.name.endswith('.seed')}
    with tempfile.TemporaryDirectory(prefix='blood-echoes-fex-batch-recovery-',dir=Path(tempfile.gettempdir()).resolve(strict=True))as temporary:
        base=Path(temporary)
        for label,mode in [('normal','generate-isolated'),('old-empty','generate-isolated-old-empty'),('budget','generate-isolated-budget'),('tight','generate-isolated-tight'),('reclaimed','generate-isolated-reclaimed')]:
            root=base/label;root.mkdir();first=run(mode,root,label+'-generate');before=pins(root)
            repeat=run(mode,root,label+'-repeat')
            assert repeat['compiled']==repeat['compiled_shards']==repeat['fallback_splits']==0
            assert before==pins(root),'unchanged physical products or scheduling proof rewritten'
            if label=='budget':assert first['shards']<=2 and first['fallback_budget_deferred']>0
            elif label!='reclaimed':run('load-isolated',root,label+'-load')
            if label=='tight':assert first['shards']<=3 and first['fallback_budget_deferred']==0
            if label=='reclaimed':assert first['shards']<=2 and first['fallback_budget_deferred']==0 and first['unavailable_entries']==2
            if label=='normal':
                proof=root/'batch-partitions.bin';bad=bytearray(proof.read_bytes());bad[-1]^=1;proof.write_bytes(bad)
                restored=run(mode,root,'damaged-partitions')
                assert restored['cached_entries']==first['cached_entries']and restored['compiled_shards']==0 and restored['fallback_splits']>0
                payload=next(root.glob('shard-*.becc'));peers={p.name:sha(p)for p in root.glob('shard-*.becc')if p!=payload}
                payload.rename(payload.with_suffix('.becc.preserved-for-test'))
                repaired=run(mode,root,'missing-leaf');assert repaired['compiled_shards']==1
                assert all(sha(root/name)==digest for name,digest in peers.items())
        for label,producer,consumer in [('plain','generate','load'),('changed','generate','load-file-changed'),
                ('bad','generate','load-bad-catalog'),('missing','generate','load-missing-catalog'),
                ('other','generate','load-other-metadata-corrupt'),('flat','generate-flat','load-flat'),
                ('legacy','generate-legacy','load-legacy')]:
            root=base/label;root.mkdir();run(producer,root,label+'-generate');run(consumer,root,label+'-load')
            assert not(root/'batch-partitions.bin').exists(),'successful batches must retain the original path'
    return dict(status='passed',native_commands=commands,events=events,temporary_fixture_removed=True,
                authored_guest_bytes=True,actual_game_coverage=False)

if __name__=='__main__':
    assert len(sys.argv)==2
    print(json.dumps(check(Path(sys.argv[1]).resolve(strict=True)),indent=2))
