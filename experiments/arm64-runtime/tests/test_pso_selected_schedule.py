"""Authored native proofs and explicit journal events, not GPU execution."""
from pathlib import Path
import copy,json,os,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pso_selected_schedule as batch
from pso_startup_schedule import Schedule
from prepare_game_psos import rows
from game_pso_queue import fingerprint,digest
import test_recipe_preparation_schedule as fixture

class Journal:
    """Deterministic full-history source; real FSEvents is a separate control."""
    def __init__(self):self.events=[];self.number=1;self.unavailable=False
    def change(self,path):
        self.number+=1;self.events.append([Path(path).stat().st_dev if Path(path).exists()else self.device,self.number,0,str(path)])
    def query(self,roots,previous=None):
        if self.unavailable:return None
        try:
            pins={}
            for root in roots:
                p=Path(root);s=p.lstat()
                if p!=p.resolve(strict=True):return None
                pins[str(p)]=[s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,'authored-volume','/'];self.device=s.st_dev
            if previous is not None and pins!=previous['pins']:return None
            events=[e for e in self.events if any(Path(e[3])==Path(p)or Path(e[3]).is_relative_to(p)for p in roots)]
            known=previous['events']if previous is not None else []
            return dict(schema=1,complete=True,pins=pins,cursor=previous['cursor']if previous else self.number,
                events=events,unchanged=previous is not None and all(e in known for e in events),code_roots=False,next_cursor=self.number)
        except OSError:return None
    def unchanged(self,token,roots):
        value=self.query(roots,token);return value is not None and value['unchanged']is True

class Selected(unittest.TestCase):
    def setUp(self):
        self.f=fixture.RecipeProof();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.static_cache();self.j=Journal()
        self.patch_query=patch.object(batch,'query',side_effect=self.j.query);self.patch_query.start();self.addCleanup(self.patch_query.stop)
        self.patch_unchanged=patch.object(batch,'unchanged',side_effect=self.j.unchanged);self.patch_unchanged.start();self.addCleanup(self.patch_unchanged.stop)
        self.manifest=self.f.root/'required.jsonl';self.write()

    def write(self,units=None):self.manifest.write_text(''.join(json.dumps(u)+'\n'for u in(units or[self.f.u])))
    def schedule(self,**changes):
        values=dict(context=self.f.context,environment=self.f.env,gpu=self.f.gpu,artifact=self.f.artifact,progress=self.f.progress,
            code_identity=self.f.code,rows=rows,fingerprint=fingerprint,check=lambda:None,selective=True);values.update(changes)
        s=Schedule(self.manifest,**values);self.addCleanup(s.close);return s
    def result(self):return dict(status='completed',required_preparation_complete=True,manifest_sha256=fingerprint(self.manifest,lambda:None))
    def seed(self,geometry=False):
        if geometry:self.f.geometry_packet();self.write()
        s=self.schedule();self.assertIsNotNone(s.selected);self.f.r.proof_sink=s.accept_recipe
        self.f.seed();self.assertTrue(s.publish_verified_recipes(self.result(),1));return s

    def test_static_and_GS_all_read_sets_aggregate_without_native_authority(self):
        for geometry in (False,True):
            if geometry:self.f.geometry_packet();self.write()
            s=self.seed();fresh=self.schedule();hit=fresh.reuse();self.assertIsNotNone(hit)
            self.assertFalse(hit['native_verification_invoked_this_call']);self.assertFalse(hit['runtime_cache_import_allowed'])
            self.assertFalse(hit['full_manifest_preparation_verified']);self.assertEqual(fresh.selected.stats['manifest_rows'],0)

    def test_no_event_new_object_does_not_read_index_or_each_unit(self):
        self.seed()
        with patch.object(batch.Reader,'__init__',side_effect=AssertionError('whole inventory read')),patch.object(batch,'file_sha',side_effect=AssertionError('all files rehashed')):
            s=self.schedule(rows=lambda p:(_ for _ in ()).throw(AssertionError('manifest units revisited')))
            self.assertIsNotNone(s.reuse());self.assertEqual(s.selected.stats['row_lookups'],0);self.assertEqual(s.selected.stats['index_full_checks'],0)

    def test_reviewed_transport_reader_reuses_old_batch_unknown_reader_does_not(self):
        import quick_restart_preparation as quick,hashlib
        sha=hashlib.sha256(Path(batch.__file__).read_bytes()).hexdigest();old=quick.REVIEWED_EVENT_READER_ALIASES[('pso_selected_schedule.py',sha)]
        with patch.object(quick,'_gpu_tool_identity',side_effect=lambda name,value:old if name=='pso_selected_schedule.py' else value):self.seed()
        with patch.object(batch.Reader,'__init__',side_effect=AssertionError('unchanged old index read')):
            self.assertIsNotNone(self.schedule().reuse())
        with patch.object(quick,'_gpu_tool_identity',return_value='0'*64):self.assertIsNone(self.schedule().reuse())

    def test_report_or_unselected_sibling_change_uses_cover_but_not_inventory(self):
        s=self.seed();generation=Path(s.selected.scope['generation']);p=generation/'report.json';p.write_text('new report');self.j.change(p)
        with patch.object(batch.Reader,'__init__',side_effect=AssertionError('unrelated index read')):
            fresh=self.schedule();self.assertIsNotNone(fresh.reuse());self.assertEqual(fresh.selected.stats['unselected_events'],1)
        self.assertIsNotNone(self.schedule().reuse())

    def test_same_bytes_replacement_checks_only_reported_leaf(self):
        self.seed();p=self.f.cache/self.f.u['key']['reference']['name'];raw=p.read_bytes();p.unlink();p.write_bytes(raw);self.j.change(p)
        actual=batch.file_sha
        with patch.object(batch,'file_sha',wraps=actual)as hashed:
            s=self.schedule();self.assertIsNotNone(s.reuse());self.assertEqual(hashed.call_count,1)
        self.assertEqual(s.selected.stats['row_lookups'],1);self.assertEqual(s.selected.stats['index_full_checks'],1)
        with patch.object(batch.Reader,'__init__',side_effect=AssertionError('validated overlap re-read')):self.assertIsNotNone(self.schedule().reuse())

    def test_every_indexed_required_file_corruption_or_missing_refuses(self):
        self.seed();files=[self.f.archive,self.f.cache/self.f.u['key']['reference']['name'],self.f.libs/(self.f.key+'.metallib')]
        for p in files:
            with self.subTest(path=p.name):
                raw=p.read_bytes();p.write_bytes(b'X'*len(raw));self.j.change(p);self.assertIsNone(self.schedule().reuse())
                p.write_bytes(raw);self.j.change(p);self.assertIsNotNone(self.schedule().reuse())
        p=self.f.archive;raw=p.read_bytes();p.unlink();self.j.change(p);self.assertIsNone(self.schedule().reuse());p.write_bytes(raw)

    def test_missing_or_corrupt_index_falls_back_and_can_republish_locally(self):
        s=self.seed();descriptor=s.selected.previous['inventory'];index=Path(descriptor['path']);original=index.read_bytes()
        index.write_bytes(b'X'*len(original));self.assertIsNone(self.schedule().reuse())
        recovery=self.schedule();r=self.f.make(proof_sink=recovery.accept_recipe);self.addCleanup(r.close)
        self.assertIsNotNone(r.reuse(self.f.u));self.assertTrue(recovery.publish_verified_recipes(self.result(),1))
        self.assertEqual(index.read_bytes(),original);retained=list(index.parent.glob('retained-corrupt-*.sqlite'))
        self.assertEqual(len(retained),1);self.assertEqual(retained[0].read_bytes(),b'X'*len(original))
        index.unlink();self.assertIsNone(self.schedule().reuse())

    def test_source_security_or_directory_replacement_refuses(self):
        self.seed();p=self.f.cache/self.f.u['key']['reference']['name'];p.chmod(0o666);self.j.change(p);self.assertIsNone(self.schedule().reuse())
        p.chmod(0o600);self.j.change(p);self.assertIsNotNone(self.schedule().reuse())
        source=self.f.cache;renamed=source.with_name('previous-pipeline-cache');source.rename(renamed);source.mkdir();self.j.change(source)
        self.assertIsNone(self.schedule().reuse())

    def test_context_code_toolchain_or_full_manifest_change_cannot_reuse(self):
        self.seed()
        self.assertIsNone(self.schedule(context={**self.f.context,'compile_options':'0'*64}).reuse())
        self.assertIsNone(self.schedule(code_identity=dict(protocol='0'*64)).reuse())
        env={**self.f.env,'BB_MTL_LOCAL_AOT_ENVIRONMENT_ID':'0'*64};self.assertIsNone(self.schedule(environment=env).reuse())
        self.f.u['classification']['family']='changed';self.write();self.assertIsNone(self.schedule().reuse())

    def test_changed_actual_GS_reader_invalidates_whole_batch(self):
        self.seed();actual=batch.checked_bytes
        def changed(path,*a,**kw):
            return(b'changed real index reader',{})if Path(path).name=='pso_selected_schedule.py'else actual(path,*a,**kw)
        with patch.object(batch,'checked_bytes',side_effect=changed):self.assertIsNone(self.schedule().reuse())

    def test_queue_only_change_reuses_batch_without_revisiting_units(self):
        from compilation_domains import current_pso_schedule_identity
        full=current_pso_schedule_identity(Path(batch.__file__).parent)
        s=self.schedule(code_identity=full);self.f.r.proof_sink=s.accept_recipe;self.f.seed();self.assertTrue(s.publish_verified_recipes(self.result(),1))
        changed=copy.deepcopy(full);changed['files']['game_pso_queue.py']='0'*64
        fresh=self.schedule(code_identity=changed,rows=lambda p:(_ for _ in ()).throw(AssertionError('scheduler-only whole queue replay')))
        self.assertIsNotNone(fresh.reuse());self.assertEqual(fresh.selected.stats['manifest_rows'],0)

    def test_unknown_auto_roles_and_unavailable_history_remain_misses(self):
        self.seed();self.j.unavailable=True;self.assertIsNone(self.schedule().reuse());self.j.unavailable=False
        unit=copy.deepcopy(self.f.u);unit['namespace']['cache']=str(self.f.gpu/'automatic-game-inputs/unknown/pipeline-cache');self.write([unit]);self.assertIsNone(self.schedule().path)

    def test_count_only_pending_or_wrong_manifest_cannot_publish(self):
        s=self.schedule();self.assertFalse(s.publish_verified_recipes(self.result(),1));self.f.r.proof_sink=s.accept_recipe
        self.f.r.observe(self.f.u,self.f.row,[self.f.key]);self.assertFalse(s.publish_verified_recipes(self.result(),1))
        self.assertTrue(self.f.r.commit(self.f.u));self.assertFalse(s.publish_verified_recipes({**self.result(),'manifest_sha256':'0'*64},1))

    def test_manifest_or_index_change_after_initial_read_refuses(self):
        self.seed();s=self.schedule();self.manifest.write_text(self.manifest.read_text()+'\n');self.assertIsNone(s.reuse())
        self.write();s=self.schedule();index=Path(s.selected.previous['inventory']['path']);index.write_bytes(b'bad');self.assertIsNone(s.reuse())

    def test_interrupted_collection_closes_only_own_unpublished_scratch(self):
        s=self.schedule();self.f.r.proof_sink=s.accept_recipe;self.f.seed();scratch=s.selected.writer.path;self.assertTrue(scratch.exists())
        s.close();self.assertFalse(scratch.exists());self.assertTrue(self.f.archive.exists())

if __name__=='__main__':unittest.main()
