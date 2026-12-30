"""Only reviewed non-compiler transitions; actual bytes stay independently bound."""
from pathlib import Path
import copy,sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import make_cpu_cache_build as builder

class ReviewedHostInputs(unittest.TestCase):
 def test_exact_reviewed_inputs_keep_old_bridge_key_without_retagging_provenance(self):
  current={name:value for name,value in builder.REVIEWED_BRIDGE_ALIASES}
  current['actual-ABI-archive']='1'*64;before=copy.deepcopy(current)
  result,review=builder.reviewed_bridge_inputs(current)
  self.assertEqual(current,before);self.assertEqual(set(review),{'frontend-header-launcher_bundled_paths.h','gpu-library',
   'game-frontend','frontend-header-fex_launcher_paths.h','frontend-header-preparation_runtime_paths.h'})
  old={name:builder.REVIEWED_BRIDGE_ALIASES.get((name,value),value)for name,value in current.items()}
  self.assertEqual(builder.combine('BE-common-bridge-build-v1',result),builder.combine('BE-common-bridge-build-v1',old))
  self.assertTrue(all(review[name]['actual']==current[name]and review[name]['compatibility']==old[name]for name in review))
 def test_exact_submission_transition_and_unmodified_original(self):
  old='6eb8bc5e1aa28328fd67d93a80024e26faeec463c246b7d5d9b790dc43c75b66'
  new='9128966644f4b37e75b21ac9604622b2385ab93f2122e298ebc4248ea31ba209'
  metal='96bcb886240ebb12a094337d81a6f16a4025e597d7715ff6a9875458227fec49'
  for value in (old,new,metal,'d94bdee7d8287fdc6e663f809074ac9af5be7423b804434aed7479f7564ef7e4'):
   result,review=builder.reviewed_bridge_inputs({'gpu-library':value})
   if value==old:self.assertEqual(review,{})
   else:self.assertEqual(review['gpu-library']['actual'],value)
   self.assertEqual(result['gpu-library'],old if value in (old,new,metal) else
    'd6cf72750b6e0bf153b9e5b0ee04191a419edea4e3388f53ae1156784f2065e1')
  near=new[:-1]+('5' if new[-1]!='5' else '4')
  self.assertEqual(builder.reviewed_bridge_inputs({'gpu-library':near}),({'gpu-library':near},{}))
 def test_unknown_library_header_and_changed_compiler_ABI_stay_distinct(self):
  current={name:value for name,value in builder.REVIEWED_BRIDGE_ALIASES};current['actual-ABI-archive']='1'*64
  baseline=builder.combine('BE-common-bridge-build-v1',builder.reviewed_bridge_inputs(current)[0])
  for name in current:
   changed={**current,name:'0'*64};result,review=builder.reviewed_bridge_inputs(changed)
   self.assertNotEqual(builder.combine('BE-common-bridge-build-v1',result),baseline)
   if name!='actual-ABI-archive':self.assertNotIn(name,review)
  name,value=next(iter(builder.REVIEWED_BRIDGE_ALIASES));result,review=builder.reviewed_bridge_inputs({'different-role':value})
  self.assertEqual(result,{'different-role':value});self.assertEqual(review,{})

if __name__=='__main__':unittest.main()
