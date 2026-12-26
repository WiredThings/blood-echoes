"""Real sealed snapshots and catalogue reuse across selection/provenance changes."""
from pathlib import Path
import json, sys, unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import launcher_game_catalog as catalog
import launcher_source_view as source
import test_launcher_source_view as fixture
from test_launcher_game_catalog import authored_capture_ready


class RetainedSelection(unittest.TestCase):
    def setUp(self):
        self.authored=fixture.SourceView();self.authored.setUp();self.addCleanup(self.authored.tearDown)
        a=self.authored
        self.config=a.base/'mods.json';a.env['BB_MODS_CONFIG']=str(self.config)
        self.last=a.base/'translation';(self.last/'dvdroot_ps4/msg').mkdir(parents=True)
        (self.last/'dvdroot_ps4/msg/text.bin').write_bytes(b'Chinese last wins')
        for name in ('A','B'):
            folder=a.mods/name/'dvdroot_ps4/msg';folder.mkdir(parents=True)
            (folder/'text.bin').write_bytes(name.encode())
        a.env.update(BB_CHINESE_SOURCE='community',BB_CHINESE_LANGUAGE='11',BB_CHINESE_TRANSLATION_DIR=str(self.last))
        self.calls=0;self.source=a.base/'native-source';self.source.mkdir()
        self.history=a.history();self.history.__enter__();self.addCleanup(self.history.__exit__,None,None,None)
        self.scanner=patch.object(catalog,'scanner_identity',return_value='b'*64);self.scanner.start();self.addCleanup(self.scanner.stop)

    def selected(self,order=(),disabled=()):
        self.config.write_text(json.dumps(dict(order=list(order),disabled=list(disabled))))
        a=self.authored;m=a.module()
        mods=[(name,a.mods/name)for name in m.selected(a.mods,self.config)]
        actual=m.build_overlay(a.game,a.out,[*mods,('Chinese Retranslation',self.last)])
        return a.prepare(actual)

    def catalogue(self,result):
        def runner(path,check):
            self.calls+=1;request=json.loads(path.read_text());output=Path(request['output'])
            authored_capture_ready(output,request['identity'],game_root=request['game_root'])
        a=self.authored
        return catalog.prepare(project=a.project,gpu_root=a.gpu,game_root=result['game_root'],source_root=self.source,cohort='a'*64,runner=runner)

    def pair(self):
        old=self.selected(disabled=('A','B'));catalogue=self.catalogue(old)
        # Simulate an absent optimization hint. Both resulting complete READYs
        # and APFS snapshots are authored by the real source preparer.
        views=old['game_root'].parent.parent
        for path in views.glob('effective-selection-*.json'):path.unlink()
        new=self.selected(order=('A','B'))
        self.assertNotEqual(old['game_root'],new['game_root'])
        self.assertNotEqual((old['game_root'].parent/'READY.json').read_bytes(),(new['game_root'].parent/'READY.json').read_bytes())
        leaves=lambda root:{str(p.relative_to(root)):p.read_bytes()for p in root.rglob('*')if p.is_file()}
        self.assertEqual(leaves(old['game_root']),leaves(new['game_root']))
        current=self.catalogue(new)
        self.assertEqual(current['generation'],catalogue['generation']);self.assertEqual(self.calls,1)
        return old,new,current

    def test_equal_bytes_register_retained_provenance_then_cross_selection_and_disabled_edit_reuse(self):
        old,new,current=self.pair();original_catalog=current['catalog'].read_bytes()
        original_ready=(old['game_root'].parent/'READY.json').read_bytes()
        self.assertTrue(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],old['game_root'])
        import quick_restart_preparation as restart
        value=dict(schema=5,selection=dict(order=['A','B']),actual_compiler='unchanged')
        binding=dict(value=value,identity=catalog.digest(value))
        key=lambda result:restart.compatible_binding(binding,result['game_root'],catalog.file_sha(result['game_root'].parent/'READY.json')[0])
        self.assertEqual(key(new),key(old))
        def no_full(*args,**kwargs):raise AssertionError('full source traversal on registered/effective reuse')
        with patch.object(source,'mapping',side_effect=no_full),patch.object(source,'plain_tree',side_effect=no_full):
            swapped=self.selected(order=('B','A'))
            self.assertEqual(swapped['game_root'],old['game_root'])
            disabled=self.selected(order=('B','A'),disabled=('A',))
            self.assertEqual(disabled['game_root'],old['game_root'])
            (self.authored.mods/'A/dvdroot_ps4/msg/text.bin').write_bytes(b'irrelevant disabled mutation')
            again=self.selected(order=('B','A'),disabled=('A',))
            self.assertEqual(again['game_root'],old['game_root'])
            self.assertTrue(again['_snapshot_history'])
        self.assertEqual(current['catalog'].read_bytes(),original_catalog)
        self.assertEqual((old['game_root'].parent/'READY.json').read_bytes(),original_ready)

    def test_dictionary_or_missing_proof_cannot_publish(self):
        old,new,current=self.pair();root=new['game_root']
        for fake in (None,dict(selected=root,retained=old['game_root']),vars(current['_retained_source'])):
            self.assertFalse(new['_retain_catalogue_source'](fake));self.assertEqual(new['game_root'],root)

    def test_lost_current_selection_history_does_not_register(self):
        old,new,current=self.pair();root=new['game_root']
        with patch('startup_change_journal.unchanged',return_value=False):
            self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],root)

    def test_changed_retained_ready_does_not_register_or_rewrite_provenance(self):
        old,new,current=self.pair();root=new['game_root'];ready=old['game_root'].parent/'READY.json'
        raw=ready.read_bytes()+b'\n';ready.write_bytes(raw)
        self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],root);self.assertEqual(ready.read_bytes(),raw)

    def test_changed_retained_leaf_does_not_register(self):
        old,new,current=self.pair();root=new['game_root'];leaf=old['game_root']/'eboot.bin'
        leaf.chmod(0o600);leaf.write_bytes(b'corrupt retained bytes');leaf.chmod(0o400)
        self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],root)

    def test_retained_membership_change_rejects_even_when_known_leaf_stamps_are_unchanged(self):
        old,new,current=self.pair();root=new['game_root'];view=old['game_root'];view.chmod(0o700)
        added=view/'unexpected.bin';added.write_bytes(b'unlisted member');added.chmod(0o400);view.chmod(0o500)
        self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],root);self.assertTrue(added.exists())

    def test_retained_member_removal_rejects(self):
        old,new,current=self.pair();root=new['game_root'];view=old['game_root'];view.chmod(0o700)
        (view/'eboot.bin').unlink();view.chmod(0o500)
        self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
        self.assertEqual(new['game_root'],root)

    def test_missing_retained_before_history_does_not_create_transfer_authority(self):
        old,new,_=self.pair()
        import startup_change_journal as journal
        original=journal.query
        def query(roots,*args,**kwargs):
            if list(map(Path,roots))==[old['game_root']]:return None
            return original(roots,*args,**kwargs)
        with patch.object(journal,'query',side_effect=query):current=self.catalogue(new)
        self.assertIsNone(current['_retained_source'])
        self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))

    def test_active_source_add_remove_or_change_does_not_register_stale_equality(self):
        for action in ('add','remove','change'):
            with self.subTest(action=action):
                # Each action gets independent real history and snapshot inputs.
                old,new,current=self.pair();root=new['game_root'];a=self.authored
                if action=='add':(a.game/'new.bin').write_bytes(b'new active member')
                elif action=='remove':(a.game/'eboot.bin').unlink()
                else:(a.game/'eboot.bin').write_bytes(b'new active bytes')
                self.assertFalse(new['_retain_catalogue_source'](current['_retained_source']))
                self.assertEqual(new['game_root'],root)
                # Restore the source for the next independent pair.
                (a.game/'eboot.bin').write_bytes(b'authored ELF placeholder; never executed')
                (a.game/'new.bin').unlink(missing_ok=True)


if __name__=='__main__':unittest.main()
