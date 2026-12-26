from pathlib import Path
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import launcher_source_view as view

SOURCE = Path(os.environ.get('SOURCE_REPO', str(Path(__file__).resolve().parents[3])))/'scripts/mods.py'
SHADER = 'dvdroot_ps4/shader/test.shaderbnd.dcx'
PRX = 'sce_module/libA.prx'


class ScopedCatalogueSource(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.base=self.root/'base'
        for name in ('sce_sys/param.sfo','eboot.bin','dvdroot_ps4/mtd/allmaterialbnd.mtdbnd.dcx',SHADER,PRX):
            self.write(self.base/name,b'base input')
        self.mods=self.root/'mods';self.mods.mkdir()
        self.config=self.root/'mods.json';self.config.write_text('{}')
        self.stage=self.root/'stage';(self.stage/'scripts').mkdir(parents=True)
        shutil.copyfile(SOURCE,self.stage/'scripts/mods.py')
        parity={'effective_sources':{'scripts/mods.py':hashlib.sha256(SOURCE.read_bytes()).hexdigest()}}
        (self.stage/'SOURCE-PARITY.json').write_text(json.dumps(parity))
        self.scratch=self.root/'scratch';self.scratch.mkdir(mode=0o700)
        self.output=self.root/'actual';self.output.mkdir()
        self.env=dict(BB_GAME_DIR=str(self.base),BB_DATA_DIR=str(self.root),
                      BB_MODS_DIR=str(self.mods),BB_MODS_CONFIG=str(self.config))

    def write(self,path,data):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        return path

    def actual(self,layers=()):
        mod,_=view.load_original(self.stage)
        return mod.build_overlay(self.base,self.output,list(layers))

    def selection(self,actual=None):
        return view.select_catalogue_source(stage=self.stage,actual=actual or self.actual(),
                    environment=self.env,scratch=self.scratch)

    def test_cold_hashes_only_role_leaves_and_never_registers_full_base(self):
        self.write(self.base/'dvdroot_ps4/map/horizon.map',b'unrelated map')
        self.write(self.base/'dvdroot_ps4/shader/sub/ignored.shaderbnd.dcx',b'not direct')
        self.write(self.base/'dvdroot_ps4/shader/note.txt',b'not a bundle')
        actual=self.actual()
        with patch.object(view,'plain_tree',side_effect=AssertionError('full tree')), \
             patch.object(view,'RegisteredSources',side_effect=AssertionError('full bytes')), \
             patch.object(view,'_catalogue_hash',wraps=view._catalogue_hash)as hashed:
            with self.selection(actual)as proof:
                paths={r['path'] for r in proof['files']}
                self.assertEqual(paths,{'sce_sys/param.sfo','eboot.bin',
                    'dvdroot_ps4/mtd/allmaterialbnd.mtdbnd.dcx',SHADER,PRX})
                self.assertEqual(proof['logical_bytes'],len(paths)*len(b'base input'))
                self.assertEqual(hashed.call_count,len(paths))
        self.assertFalse(list(self.scratch.iterdir()))

    def test_original_mod_order_and_chinese_last_select_exact_physical_leaf(self):
        a=self.mods/'a';b=self.mods/'b';last=self.root/'translation'
        self.write(a/SHADER,b'layer A')
        self.write(b/'shader'/Path(SHADER).name,b'layer B with implicit dvdroot')
        last_source=self.write(last/'app0'/SHADER,b'last wrapper')
        self.config.write_text(json.dumps({'order':['b','a']}))
        with self.selection(self.actual([('b',b),('a',a)])) as proof:
            role=next(r for r in proof['files'] if r['path']==SHADER)
            self.assertEqual(role['source'],str(a/SHADER))
        self.env.update(BB_CHINESE_SOURCE='community',BB_CHINESE_LANGUAGE='11',
                        BB_CHINESE_TRANSLATION_DIR=str(last))
        with self.selection(self.actual([('b',b),('a',a),('Chinese Retranslation',last)])) as proof:
            role=next(r for r in proof['files'] if r['path']==SHADER)
            self.assertEqual(role['source'],str(last_source))
            self.assertEqual(role['sha256'],hashlib.sha256(b'last wrapper').hexdigest())

    def test_original_case_matching_retains_game_spelling(self):
        source=self.write(self.mods/'a'/'DVDROOT_PS4'/'SHADER'/Path(SHADER).name.upper(),b'case override')
        with self.selection(self.actual([('a',self.mods/'a')])) as proof:
            role=next(r for r in proof['files'] if r['path']==SHADER)
            self.assertEqual(role['source'],str(source))

    def test_exact_role_membership_matches_original_decoder_discovery(self):
        import game_shader_catalog as decoder
        self.write(self.base/'sce_module/.prx',b'hidden wildcard member')
        self.write(self.base/'dvdroot_ps4/shader/b.shaderbnddebug.dcx',b'debug package')
        self.write(self.base/'dvdroot_ps4/shader/sub/b.shaderbnd.dcx',b'nested non-member')
        def authored_package(root,path,embedded):
            return dict(path=str(path.relative_to(root)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                        kind='embedded' if embedded else 'shader',debug=False,entry_count=0,entries=[],binary_info=[])
        with patch.object(decoder,'read_package',side_effect=authored_package), \
             patch.object(decoder,'game_identity',return_value={'TITLE_ID':'CUSA03173'}):
            original=decoder.inventory(self.base)
        with self.selection() as proof:
            self.assertEqual({r['path'] for r in proof['files']},
                             {'sce_sys/param.sfo',*(p['path'] for p in original['packages'])})

    def test_added_and_deleted_shader_or_module_are_rediscovered(self):
        with self.selection()as proof:
            original={r['path'] for r in proof['files']}
        addition='dvdroot_ps4/shader/new.shaderbnddebug.dcx'
        self.write(self.base/addition,b'new bundle')
        (self.base/PRX).unlink()
        (self.base/'sce_module').rmdir()
        with self.selection()as proof:
            current={r['path'] for r in proof['files']}
        self.assertEqual(current-original,{addition})
        self.assertEqual(original-current,{PRX})

    def test_added_or_deleted_eligible_member_during_consumer_is_rejected(self):
        for add in (True,False):
            with self.subTest(add=add),self.assertRaisesRegex(ValueError,'membership or pins changed'):
                with self.selection():
                    if add:
                        self.write(self.base/'dvdroot_ps4/shader/late.shaderbnd.dcx',b'late shader')
                    else:
                        (self.base/PRX).unlink()

    def test_irrelevant_addition_inside_discovery_directory_leaves_roles_unchanged(self):
        with self.selection():
            self.write(self.base/'dvdroot_ps4/shader/unrelated.txt',b'new file outside role')
            self.write(self.base/'dvdroot_ps4/sound/other.bin',b'new sound')

    def test_scope_rejects_new_or_replaced_physical_ancestor(self):
        location=self.base/'dvdroot_ps4/shader'
        with self.assertRaisesRegex(ValueError,'membership or pins changed'):
            with self.selection():
                old=location.with_name('old')
                location.rename(old)
                location.mkdir()
                (old/Path(SHADER).name).rename(location/Path(SHADER).name)

    def test_rejects_physical_symlink_hidden_behind_original_overlay_link(self):
        contents=self.base/'dvdroot_ps4/shader'
        original=contents.with_name('shader-original')
        contents.rename(original);contents.symlink_to(original,target_is_directory=True)
        mod=self.mods/'a';self.write(mod/'dvdroot_ps4/msg/menu.msg',b'unrelated valid Mod')
        with self.assertRaisesRegex(ValueError,'invalid catalogue input directory|linked catalogue input ancestor'):
            with self.selection(self.actual([('a',mod)])):
                self.fail('physical directory symlink escaped scoped admission')

    def test_rejects_forged_actual_role_even_if_bytes_match(self):
        mod=self.mods/'a';self.write(mod/SHADER,b'layer A')
        actual=self.actual([('a',mod)])
        alternate=self.write(self.base/'other',b'layer A')
        (actual/SHADER).unlink();(actual/SHADER).symlink_to(alternate)
        with self.assertRaisesRegex(ValueError,'differs from original selected mod view'):
            with self.selection(actual):
                self.fail('forged winner')

    def test_scoped_proof_stages_real_readonly_clones(self):
        selected=self.root/'projected';selected.mkdir()
        with self.selection() as proof:
            for row in proof['files']:
                dest=selected/row['path'];dest.parent.mkdir(parents=True,exist_ok=True)
                result=view.verified_clone(Path(row['source']),dest,row)
                self.assertEqual(result['sha256'],hashlib.sha256(dest.read_bytes()).hexdigest())
                self.assertEqual(dest.stat().st_mode&0o777,0o400)
        self.assertEqual({str(p.relative_to(selected)) for p in selected.rglob('*') if p.is_file()},
                         {r['path'] for r in proof['files']})

    def test_rejects_oversized_fixed_role_before_hashing_it(self):
        path=self.base/'sce_sys/param.sfo';path.write_bytes(b'X'*65537)
        with patch.object(view,'_catalogue_hash',wraps=view._catalogue_hash) as hashed:
            with self.assertRaisesRegex(ValueError,'file byte budget'):
                with self.selection():
                    self.fail('oversized SFO admitted')
        self.assertNotIn(path,{call.args[0] for call in hashed.call_args_list})

    def test_hash_rejects_same_size_replaced_inode(self):
        path=self.base/SHADER
        stamp=tuple(view.stat_stamp(path.lstat()))
        replacement=self.write(path.with_name('replacement'),path.read_bytes())
        replacement.replace(path)
        with self.assertRaisesRegex(ValueError,'replaced before hashing'):
            view._catalogue_hash(path,stamp,lambda:None)

    def test_detects_restored_mtime_rewrite_before_consumer_publishes(self):
        path=self.base/SHADER
        before=path.stat()
        with self.assertRaisesRegex(ValueError,'membership or pins changed'):
            with self.selection():
                path.write_bytes(b'X'*before.st_size)
                os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))

    def test_rejects_unregistered_link_and_config_change(self):
        with self.assertRaisesRegex(ValueError,'selection changed'):
            with self.selection():
                self.config.write_text('{"disabled":["newly-disabled"]}')
        path=self.base/PRX
        sibling=self.write(self.root/'unregistered.prx',b'external')
        path.unlink();path.symlink_to(sibling)
        with self.assertRaisesRegex(ValueError,'unsafe catalogue overlay link'):
            with self.selection():
                self.fail('external physical leaf')
