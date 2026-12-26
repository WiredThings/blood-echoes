"""Startup role handoff across actual scoped source and catalogue controllers."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import launcher_game_catalog as catalogue
import launcher_source_view as source_view
import quick_restart_preparation as restart
import test_launcher_game_catalog as catalogue_fixture
import test_persistent_catalogue_projection as projection_fixture
import test_quick_restart_preparation as restart_fixture


class CatalogueStartupAuthority(unittest.TestCase):
    def setUp(self):
        self.source=projection_fixture.PersistentProjection();self.source.setUp()
        self.addCleanup(self.source.doCleanups)
        self.f3=restart_fixture.Restart();self.f3.setUp();self.addCleanup(self.f3.tearDown)
        self.requests=[]

    def runner(self,path,check):
        check()
        request=json.loads(path.read_text());self.requests.append(request)
        catalogue_fixture.authored_capture_ready(Path(request['output']),request['identity'],
                                                 game_root=request['game_root'])

    def prepare(self,selected):
        with patch.object(catalogue,'scanner_identity',return_value='d'*64):
            return catalogue.prepare(project=self.source.project,gpu_root=self.source.gpu,
                game_root=selected['game_root'],source_root=self.f3.stage,cohort=self.f3.cohort,
                runner=self.runner,source_projection=selected)

    def test_scoped_cold_catalogue_and_f3_preserve_the_exact_ready_identity(self):
        selected=self.source.prepare()
        with patch.object(catalogue,'plain_files',side_effect=AssertionError('whole source registration')):
            prepared=self.prepare(selected)
            again=self.prepare(selected)
        self.assertEqual(prepared['identity'],again['identity'])
        self.assertEqual(again['report']['status'],'reused')
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.requests[0]['source_files'],selected['inputs'])
        self.assertFalse(self.requests[0]['resource_audit'])
        self.f3.gpu=self.source.gpu
        self.f3.env['BB_GPU_USER_DIR']=str(self.source.gpu)
        (self.source.gpu/'automatic-game-inputs'/('runtime-'+self.f3.cohort)).mkdir(mode=0o700)
        self.f3.component['catalogue_scoped_source_schema']=1
        self.f3.context=restart.pending(prepared)
        self.assertTrue(self.f3.publish())
        self.assertEqual(self.f3.context['source_identity'],selected['source_identity'])
        self.assertEqual(self.f3.context['source_kind'],source_view.CATALOGUE_SOURCE_KIND)
        result=self.f3.resume()
        self.assertEqual(result['status'],'same-supervisor-f3-schedule-reused')
        self.assertEqual(self.f3.calls[-1]['game_root'],selected['game_root'])
        self.f3.component.pop('catalogue_scoped_source_schema')
        self.assertIsNone(self.f3.resume())

    def test_projection_kind_or_content_cannot_be_substituted_on_resume(self):
        selected=self.source.prepare()
        prepared=self.prepare(selected);context=restart.pending(prepared)
        full={k:v for k,v in context.items()if k not in ('source_kind','source_identity')}
        with self.assertRaisesRegex(ValueError,'full source context'):
            restart._context(full,self.source.gpu,lambda:None)
        with self.assertRaisesRegex(ValueError,'generation identity'):
            restart._context(dict(context,source_identity='0'*64),self.source.gpu,lambda:None)
        ready=selected['game_root'].parent/'READY.json'
        ready.write_text('{}')
        with self.assertRaisesRegex(ValueError,'catalogue projection READY changed'):
            restart._context(context,self.source.gpu,lambda:None)

    def test_projection_publication_does_not_change_the_legacy_current_pointer(self):
        selected=self.source.prepare();cache=self.source.gpu/'automatic-game-inputs'
        full_pointer=cache/'current.json'
        full_pointer.write_bytes(b'legacy pointer kept for full readers')
        self.prepare(selected)
        self.assertEqual(full_pointer.read_bytes(),b'legacy pointer kept for full readers')
        self.assertTrue((cache/'current-catalogue-scoped-v1.json').is_file())

    def test_projection_refusal_keeps_the_original_source_path(self):
        with patch.object(source_view,'prepare_catalogue_projection',side_effect=ValueError('scope unavailable')), \
             patch.object(source_view,'prepare',return_value={'report':{}})as original:
            result=source_view.prepare_automatic_source(catalogue_scoped=True)
        original.assert_called_once_with()
        self.assertEqual(result['report']['catalogue_projection_fallback'],'scope unavailable')

    def test_projection_interruption_does_not_dispatch_full_source(self):
        with patch.object(source_view,'prepare_catalogue_projection',side_effect=InterruptedError('worker stopped')), \
             patch.object(source_view,'prepare')as original:
            with self.assertRaisesRegex(InterruptedError,'worker stopped'):
                source_view.prepare_automatic_source(catalogue_scoped=True)
        original.assert_not_called()


if __name__=='__main__':unittest.main()
