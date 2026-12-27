"""Selected batches exercise the production planner and disk queue with authored workers."""
from pathlib import Path
import hashlib,json,tempfile,unittest
from unittest.mock import patch

import launcher_game_pso as launcher
import quick_restart_preparation as quick
from game_pso_queue import run_manifest,verified_completion_schedule
from prepare_game_psos import preparation_ready
from test_game_pso_queue import NativeAuthor,unit


class SelectedBatches(unittest.TestCase):
 def setUp(self):
  temp=tempfile.TemporaryDirectory()
  self.addCleanup(temp.cleanup)
  self.root=Path(temp.name).resolve()
  self.cache=self.root/'cache/CUSA03173-metal-test'
  self.cache.mkdir(parents=True,mode=0o700)
  self.scope=dict(roots=[str(self.cache.parent)])
  stamp=self.cache.stat()
  self.directory=['directory',stamp.st_dev,stamp.st_ino,stamp.st_mode,stamp.st_uid,stamp.st_gid]

 def plan(self,n,extra=()):
  keys=[self.cache/f'g_0x{i:016x}.key' for i in range(n)]
  return quick._plan_pso_delta(self.scope,keys+list(extra),lambda p:self.directory,{})

 def test_membership_is_independent_of_page_size(self):
  self.assertIsNone(self.plan(0))
  self.assertIsNone(self.plan(1,[self.cache/'unrelated.file']))
  self.assertIsNone(self.plan(1,[self.cache/'g_0x0000000000000000.key']))
  self.assertIsNone(self.plan(quick.MAX_LOCAL_ADDITIONS+1))
  stages=[self.cache/f'0x{i:016x}.meta' for i in range(280)]
  self.assertEqual(len(self.plan(100,stages)['captures']),380)
  self.directory[2]+=1
  self.assertIsNone(self.plan(24))

 def scan(self,n):
  manifest=self.root/'selected.jsonl'
  self.assertEqual(len(self.plan(n)['keys']),n)
  keys=tuple(unit(i)['key']['reference']['path'] for i in range(n))
  pages=[]
  def build(*,output,selected_keys,**kwargs):
   pages.append(len(selected_keys))
   offset=sum(pages[:-1])
   with output.open('xb') as stream:
    for i,path in enumerate(selected_keys,offset):
     row=unit(i)
     self.assertEqual(row['key']['reference']['path'],path)
     stream.write(json.dumps(row).encode()+b'\n')
   return dict(eligible=len(selected_keys),complete=True,manifest_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
  with patch.object(launcher,'build',side_effect=build):
   rows,sha=launcher._selected_pages(self.root,{},keys,manifest,lambda:None)
  self.assertEqual(hashlib.sha256(manifest.read_bytes()).hexdigest(),sha)
  self.assertEqual(len(rows),n)
  self.assertEqual(pages,[min(64,n-k) for k in range(0,n,64)])
  return manifest,rows

 def dispatch(self,manifest,rows,native,attempt):
  progress=self.root/'progress'
  progress.mkdir(exist_ok=True)
  job=self.root/f'game-pso-worker-{attempt}'
  job.mkdir(mode=0o700)
  outcomes=job/'outcomes.jsonl';preview=[]
  def execute(u,phase,allow,ordinal):
   row=dict(native.execute(u,phase,allow,ordinal),recipe=u['recipe_blob_identity'])
   with outcomes.open('a')as f:f.write(json.dumps(row)+'\n')
   if len(preview)<64:preview.append(row)
   return row
  native.libraries.update(u['recipe_blob_identity'] for u in rows)
  r=run_manifest(manifest,progress_root=progress,context={'worker':'e'*64},execute=execute,
      prepare_phase=native.local,check=native.check,ready=preparation_ready,clock=native.clock,
      phase='prepare',page_size=16,seconds=999)
  self.assertTrue(outcomes.exists(),r)
  r.update(outcomes_preview=preview,outcomes_jsonl=str(outcomes),outcome_count=len(outcomes.read_bytes().splitlines()))
  return r

 def test_pages_coverage_and_tamper_after_preview(self):
  for n in (1,16,17,24,64,65,100):
   with self.subTest(n=n),tempfile.TemporaryDirectory(dir=self.root)as scratch:
    parent=self.root
    self.root=Path(scratch)
    try:
     manifest,rows=self.scan(n)
     r=self.dispatch(manifest,rows,NativeAuthor(),1)
     self.assertTrue(verified_completion_schedule(r),r.get('error'))
     self.assertEqual((r['prepare_pages'],r['max_page_items']),((n+15)//16,min(n,16)))
     def read():return list(launcher._selected_outcomes(r,n,self.root,lambda:None))
     self.assertEqual(len(read()),n)
     if n>64:
      path=Path(r['outcomes_jsonl'])
      lines=path.read_bytes().splitlines(keepends=True)
      lines[-1]=lines[0]
      path.write_bytes(b''.join(lines))
      with self.assertRaises(ValueError):read()
    finally:self.root=parent

 def test_interrupted_second_page_rechecks_prior_outputs_without_recompiling(self):
  manifest,rows=self.scan(24)
  native=NativeAuthor()
  native.stop=rows[16]['recipe_blob_identity']
  first=self.dispatch(manifest,rows,native,1)
  self.assertEqual(first['status'],'stopped')
  self.assertFalse(verified_completion_schedule(first))
  self.assertEqual(len(native.artifacts),16)
  native.stop=None
  second=self.dispatch(manifest,rows,native,2)
  self.assertTrue(second['resumed_collection'])
  self.assertTrue(verified_completion_schedule(second))
  body=second['completion_coverage']['body']
  self.assertEqual((body['native_hits'],body['native_built']),(16,8))
  self.assertEqual(sum(native.compile_calls.values()),24)

 def test_no_partial_selection_on_byte_limit(self):
  with patch.object(quick,'MAX_PSO_DELTA_BYTES',1):
   with self.assertRaises(launcher._DeltaBudget):self.scan(17)


 def test_shared_stages_across_original_keys_keep_exact_vertex_projection(self):
  import copy
  folder=self.root/'game-pso-launch-1'
  folder.mkdir()
  first=unit(0);second=unit(1)
  for row in (first,second):
   row['key']['decoded']={'vertex_formats':[12],'vertex_attributes':[1]}
   row['namespace']=first['namespace'];row['profile']=first['profile']
  second['stages'][0]['logical_stage']='fragment'
  manifest=folder/'candidates.jsonl'
  manifest.write_text(''.join(json.dumps(row)+'\n'for row in (first,second)))
  ref=dict(schema=1,path=str(manifest),sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),required=2)
  row=copy.deepcopy(first)
  row['key']['reference']=unit(2)['key']['reference']
  row['stages'].extend(second['stages'])
  row['recipe_blob_identity']=unit(2)['recipe_blob_identity']
  payload=folder/'selected.jsonl'
  def merge(name):
   payload.write_text(json.dumps(row)+'\n')
   return launcher._extend_required_manifest(ref,payload,folder/name,work=self.root,check=lambda:None)
  result,_,_=merge('ok')
  self.assertEqual(result['required'],3)
  row['key']['decoded']['vertex_attributes']=[2]
  with self.assertRaisesRegex(ValueError,'previously prepared stages'):merge('changed')

 def test_library_pages_preserve_all_pairs_and_reject_partial_success(self):
  keys=tuple(f'{i:064x}' for i in range(130))
  pages=[]
  def build(local,page):
   pages.append(len(page))
   return dict(status='passed',requests=len(page),built=len(page),
       added_rows={k+suffix:[] for k in page for suffix in ('a','b','c','d')})
  result=quick._build_library_pages(build,{},keys,lambda:None)
  self.assertEqual(pages,[64,64,2])
  self.assertEqual((result['requests'],result['built'],len(result['added_rows'])),(130,130,520))
  def partial(local,page):
   if page[0]==keys[64]:return dict(status='stopped')
   return build(local,page)
  self.assertEqual(quick._build_library_pages(partial,{},keys,lambda:None),dict(status='stopped'))

 def test_repair_index_does_not_expand_with_selected_pages(self):
  old={'required_native_recipes':{'previous':[[1,1,'a'*64]]}}
  observed={'overflow':[[i,1,'b'*64] for i in range(17)]}
  self.assertEqual(launcher._merge_recipe_locators(old,observed,append=True),old['required_native_recipes'])

 def test_request_only_derived_and_late_subset_is_bound_to_original_bytes(self):
  manifest,rows=self.scan(25)
  raw=manifest.read_bytes();sha=hashlib.sha256(raw).hexdigest()
  derived=[rows[-1]['recipe_blob_identity']]
  dest=self.root/'derived.jsonl'
  expected=launcher._record_selection(manifest,sha,derived,dest,lambda:None)
  self.assertEqual(dest.read_bytes(),raw.splitlines(keepends=True)[-1])
  self.assertEqual(expected,hashlib.sha256(dest.read_bytes()).hexdigest())
  result=dict(cycle_stage='done',index_complete=True,manifest_sha256=expected,not_visited=0,
              rejected=0,index_rejected=0,recorded=1,unique_units=1)
  self.assertTrue(launcher._record_complete(result,expected,1))
  for bad in (dict(manifest_sha256=sha),dict(recorded=25),dict(index_rejected=1),dict(not_visited=1)):
   self.assertFalse(launcher._record_complete({**result,**bad},expected,1))
  for subset in ([],derived*2,['b'*64]):
   with self.assertRaises(ValueError):
    launcher._record_selection(manifest,sha,subset,self.root/'invalid',lambda:None)
  manifest.write_bytes(raw+b'\n')
  with self.assertRaises(ValueError):
   launcher._record_selection(manifest,sha,derived,self.root/'changed',lambda:None)

 def test_late_request_is_selected_by_native_recipe_across_pages(self):
  manifest,rows=self.scan(25)
  native=NativeAuthor();original=native.execute
  missing=[rows[i]['recipe_blob_identity'] for i in (0,17)]
  def miss(u,*args):
   value=original(u,*args)
   if u['recipe_blob_identity'] in missing:
    value['worker']['source_fallback']=True
   return value
  native.execute=miss
  first=self.dispatch(manifest,rows,native,1)
  self.assertEqual((first['status'],first['source_late_deferred']),('partial',2))
  self.assertFalse(verified_completion_schedule(first))
  self.assertEqual(first['source_late_recipes'],missing)
  output=self.root/'late.jsonl'
  launcher._record_selection(manifest,first['manifest_sha256'],first['source_late_recipes'],output,lambda:None)
  self.assertEqual(list(map(json.loads,output.read_bytes().splitlines())),[rows[0],rows[17]])
  native.execute=original
  again=self.dispatch(manifest,rows,native,2)
  self.assertTrue(verified_completion_schedule(again))
  self.assertEqual(again['unique_units'],25)

class BatchResponseWait(unittest.TestCase):
 def test_partial_frame_backoff_and_cancellation(self):
  import game_pso_batch as batch
  from unittest.mock import Mock
  with tempfile.TemporaryDirectory() as temp:
   root=Path(temp).resolve()
   proc=Mock(pid=17);proc.poll.return_value=None
   with patch.object(batch.subprocess,'Popen',return_value=proc):
    w=batch.Worker(executable=root/'fake',phase='record',allow_compile=False,environment={},root=root,
                   check=lambda:None,clock=lambda:0,start=0,seconds=1,wait=None)
   self.addCleanup(w.stream.close)
   def submit():return w.request(packet=root/'packet',packet_sha256='1'*64,scratch=root,ordinal=1)
   waits=[]
   def respond(delay):
    waits.append(delay)
    frame=json.loads(proc.stdin.write.call_args.args[0])
    fields={k:frame[k]for k in ('schema','sequence','request_id','packet_sha256')}
    if len(waits)==1:
     w.stream.write('GAME_PSO_BATCH_BEGIN '+json.dumps(fields)+'\nGAME_PSO_RESULT {}\nGAME_PSO_BATCH_END '+json.dumps(dict(fields,exit=0)))
    if len(waits)==7:w.stream.write('\n')
    w.stream.flush()
   with patch.object(batch.time,'sleep',respond):
    self.assertEqual(submit()['exit'],0)
   self.assertEqual(waits,[.002,.004,.008,.016,.032,.05,.05])
   w.clock=lambda:1
   with self.assertRaises(batch.Deferred):submit()
   self.assertEqual(w.count,1)
