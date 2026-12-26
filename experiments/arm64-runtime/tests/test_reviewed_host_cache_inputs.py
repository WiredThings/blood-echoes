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
   'game-frontend','frontend-header-fex_launcher_paths.h'})
  old={name:builder.REVIEWED_BRIDGE_ALIASES.get((name,value),value)for name,value in current.items()}
  self.assertEqual(builder.combine('BE-common-bridge-build-v1',result),builder.combine('BE-common-bridge-build-v1',old))
  self.assertTrue(all(review[name]['actual']==current[name]and review[name]['compatibility']==old[name]for name in review))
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
