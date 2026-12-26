"""Fresh GUI QA paths from explicit current code and a read-only save seed.

No old QA application, state seed, Shared helper, runtime launch or preferences
mutation. The caller signs the completed payload and seeds its fresh QA domain.
"""
from pathlib import Path
import hashlib,json,os,plistlib,secrets,shutil,stat,time
from launcher_source_view import clone
from prepare_local_aot_stage import PRIVATE_PROJECT
from manual_qa_policy import validate_manual_environment

def need(value,reason):
    if not value:raise ValueError(reason)

def directory(path):
    p=Path(path).absolute();s=p.lstat()
    need(p==p.resolve(strict=True)and stat.S_ISDIR(s.st_mode)and s.st_uid==os.getuid(),'owned canonical QA namespace directory required')
    return p

def pin(path):
    p=Path(path);s=p.lstat()
    need(p==p.resolve(strict=True)and stat.S_ISREG(s.st_mode)and s.st_uid==os.getuid()and s.st_nlink==1,'plain unlinked QA seed file required')
    return [s.st_dev,s.st_ino,s.st_uid,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns]

def digest(path):
    before=pin(path)
    with Path(path).open('rb')as stream:value=hashlib.file_digest(stream,'sha256').hexdigest()
    need(pin(path)==before,'QA seed changed during hashing');return value

def read_config(path):
    before=pin(path);need(before[5]<=4<<20,'bounded QA seed configuration required')
    with Path(path).open('rb')as stream:raw=stream.read((4<<20)+1)
    need(len(raw)==before[5]and pin(path)==before,'QA configuration changed during read')
    return raw,before

def snapshot(root):
    root=directory(root);rows={};total=0
    for parent,dirs,files in os.walk(root,followlinks=False):
        for name in dirs:directory(Path(parent)/name)
        for name in files:
            p=Path(parent)/name;row=pin(p);total+=row[5];rows[str(p.relative_to(root))]=row
            need(len(rows)<=4096 and total<=2<<30,'bounded explicit QA save seed required')
    need(rows,'empty QA save seed');return rows

def create(*,source_app,seed_user,settings_root,project=PRIVATE_PROJECT):
    project=directory(project);need(project==PRIVATE_PROJECT,'fixed Shared QA namespace required')
    source_app=directory(source_app);seed_user=directory(seed_user);settings_root=directory(settings_root)
    save=directory(seed_user/'savedata');before=snapshot(save)
    selected={name:read_config(settings_root/name)for name in ('bbport.ini','mods.json','patches.json')}
    configs={name:row[0]for name,row in selected.items()};config_pins={name:row[1]for name,row in selected.items()}
    info=plistlib.loads((source_app/'Contents/Info.plist').read_bytes());need(info.get('CFBundleIdentifier')=='io.github.bbport.optimized','current normal GUI source required')
    label=str(time.time_ns());state=project/'state';state.mkdir(mode=0o700,exist_ok=True);directory(state)
    evidence=project/'evidence'/('launcher-gui-run-'+label);evidence.mkdir(mode=0o700)
    root=state/('gui-root-'+label);data=root/'optimized-launcher';data.mkdir(parents=True,mode=0o700);out=data/'out';out.mkdir(mode=0o700)
    user=state/('gui-user-'+label);user.mkdir(mode=0o700);(user/'savedata').mkdir(mode=0o700)
    saved={}
    for name,expected in before.items():
        src=save/name;target=user/'savedata'/name;target.parent.mkdir(parents=True,exist_ok=True)
        need(pin(src)==expected,'QA save seed changed before copy');clone(src,target)
        saved[name]=digest(target);need(pin(src)==expected and digest(src)==saved[name],'QA save clone differs from source')
    need(snapshot(save)==before,'QA save source membership changed')
    # The existing QA/game protocol uses the CUSA00207 user namespace. Rename
    # only the new copy when an explicit source uses the equivalent title ID.
    one=user/'savedata/1'
    if one.is_dir():
        for name in ('CUSA03173','CUSA03173.memory'):
            p=one/name
            if p.exists():
                target=one/('CUSA00207'+name[9:]);need(not target.exists(),'ambiguous QA title save namespaces');p.rename(target)
    for name,raw in configs.items():
        need(pin(settings_root/name)==config_pins[name]and (settings_root/name).read_bytes()==raw,'QA source settings changed')
        (data/name).write_bytes(raw)
    nonce=secrets.token_hex(16);pad=root/'pad.txt';pad.write_text('');game=directory(project.parent/'assets/CUSA03173-1.09')
    (user/'.arm-runtime-session').write_text('ARMQA1\n'+str(out/'boot-linked.bin')+'\n'+str(game)+'\n'+str(out/'content.bin')+'\n'+nonce+'\n')
    extra=dict(BB_ARM_LAUNCHER_COMPAT='1',BB_ARM_SESSION_NONCE=nonce,BB_ARM_RESTART_NONCE=secrets.token_hex(16),BB_AUDIO='none',
        BB_ARM_PACKED_VENEERS='1',BB_ARM_RESOURCE_HOOKS='1',BB_GUEST_HOOKS='1',BB_ARM_RESOURCE_FAST='1',BB_ARM_RESOURCE_LEAF='1',BB_ARM_EXTRA_HEAPS='1')
    validate_manual_environment(extra)
    prefs=dict(optimizedFoldersImported=True,gameFolder=str(game),repoOverride='',userFolder=str(user),language='11',communityChinese=True,
        chineseSimplifiedFolder=str(directory(project.parent/'assets/chinese-retranslation-11')),chineseTraditionalFolder='',uiLanguage='zh-Hans',renderer='metal',
        fullscreen=False,quicksave=True,online=False,cloudSaves=False,modsEnabled=True,cpuProfile=False,gpuProfile=False,
        extraEnv='\n'.join(k+'='+v for k,v in extra.items()))
    preferences=root/'preferences.plist';preferences.write_bytes(plistlib.dumps(prefs))
    app=project/'apps'/('Blood Echoes ARM64 GUI QA '+label+'.app');resources=app/'Contents/Resources';(app/'Contents/MacOS').mkdir(parents=True);resources.mkdir()
    clone(source_app/'Contents/MacOS/bbport',app/'Contents/MacOS/bbport')
    shutil.copytree(source_app/'Contents/Resources/BBLauncher_BBLauncher.bundle',resources/'BBLauncher_BBLauncher.bundle',copy_function=lambda s,d:(clone(Path(s),Path(d)),str(d))[1])
    clone(source_app/'Contents/Resources/AppIcon.icns',resources/'AppIcon.icns')
    bid='io.github.bbport.optimized.options-qa.arm64.gui.'+label
    info.update(CFBundleIdentifier=bid,CFBundleName='Blood Echoes Dual CPU QA',CFBundleDisplayName='Blood Echoes Dual CPU QA',
        BBPreviewDataPath=str(root),BBPreviewPreferencesPath=str(preferences));info.pop('BBRepoPath',None)
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    case=dict(evidence=str(evidence),app=str(app),bundle_id=bid,root=str(root),data=str(data),user=str(user),pad=str(pad),preferences=str(preferences),
        cpu_sha256=digest(source_app/'Contents/Resources/bbport/bin/bb-probe-metal'),silent=True,online=False,formal_data_modified=False,FPS_claim=False,
        explicit_save_seed=str(save),save_seed_sha256=saved,save_source_modified=False)
    (evidence/'case.json').write_text(json.dumps(case,indent=2)+'\n');return case
