"""Resumed real-lookup scheduling controls; tiny CPU authors, no native worker."""
from pathlib import Path
import sys, unittest
sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_pso_queue as q
import test_game_pso_queue as authored
from test_game_pso_queue import unit


class Controls(unittest.TestCase):
    setUp = authored.Controls.setUp
    tearDown = authored.Controls.tearDown
    write = authored.Controls.write
    run_queue = authored.Controls.run_queue

    def interrupted_hits(self):
        self.write(unit(i) for i in range(20))
        self.native.artifacts.update(unit(i)['recipe_blob_identity'] for i in range(20))
        first = self.run_queue(max_recipes=7)
        self.assertEqual((first['status'], first['cycle_collected']), ('partial', 7))
        self.native.elapsed = 0
        self.calls = []
        original = self.native.execute

        def execute(u, phase, allow, ordinal):
            self.calls.append((u['recipe_blob_identity'], phase, allow))
            return original(u, phase, allow, ordinal)

        self.native.execute = execute
        return first

    def test_current_lookups_once_prior_process_lookups_rechecked(self):
        first = self.interrupted_hits()
        result = self.run_queue()
        self.assertEqual(result['cycle_id'], first['cycle_id'])
        self.assertEqual((result['status'], result['completed'], result['verified_artifact_hits']),
                         ('completed', 20, 20))
        self.assertEqual(result['resumed_strict_lookup_reuses'], 13)
        self.assertEqual(result['final_local_calls'], 0)
        self.assertEqual(len(self.calls), 20)
        self.assertEqual({rid for rid, _, allow in self.calls if allow},
                         {unit(i)['recipe_blob_identity'] for i in range(7)})
        self.assertTrue(q.verified_completion_schedule(result))
        self.assertFalse(result['warm_fast_path'])

    def test_changed_initial_interval_repeats_full_original_final_pass(self):
        self.interrupted_hits()
        original = self.native.local
        verifications = 0

        def local(phase, guard):
            nonlocal verifications
            if phase == 'verify':
                verifications += 1
                if verifications == 1:
                    self.native.environment_epoch += 1
            return original(phase, guard)

        self.native.local = local
        result = self.run_queue()
        self.assertEqual((result['status'], result['completed'], result['resumed_strict_lookup_reuses']),
                         ('completed', 20, 0))
        self.assertEqual(sum(allow for _, _, allow in self.calls), 20)
        self.assertEqual(result['final_local_calls'], 1)
        self.assertTrue(q.verified_completion_schedule(result))

    def test_recipe_publication_waits_for_final_proof_and_covers_each_unit_once(self):
        self.interrupted_hits()
        committed = []
        result = self.run_queue(commit_unit=lambda u: committed.append(u['recipe_blob_identity']))
        self.assertEqual(result['completed'], 20)
        self.assertEqual(len(committed), len(set(committed)))
        self.assertEqual(set(committed), {unit(i)['recipe_blob_identity'] for i in range(20)})

    def test_changed_final_interval_cannot_publish_either_group(self):
        self.interrupted_hits()
        original = self.native.local
        verifications = 0

        def local(phase, guard):
            nonlocal verifications
            if phase == 'verify':
                verifications += 1
                if verifications == 2:
                    self.native.environment_epoch += 1
            return original(phase, guard)

        self.native.local = local
        committed = []
        result = self.run_queue(commit_unit=lambda u: committed.append(u['recipe_blob_identity']))
        self.assertEqual((result['status'], result['completed']), ('partial', 0))
        self.assertEqual(result['provisional_native'], 20)
        self.assertNotIn('completion_coverage', result)
        self.assertEqual(committed, [])
        self.assertFalse(q.verified_completion_schedule(result))
        # A later process cannot adopt even these current-run marked outcomes.
        self.native.local = original
        self.native.elapsed = 0
        self.calls.clear()
        recovered = self.run_queue()
        self.assertEqual((recovered['status'], recovered['completed']), ('completed', 20))
        self.assertEqual(sum(allow for _, _, allow in self.calls), 20)

    def test_second_interruption_does_not_make_provisional_tags_authority(self):
        self.interrupted_hits()
        second = self.run_queue(max_recipes=5)
        self.assertEqual((second['status'], second['cycle_collected'], second['completed']),
                         ('partial', 12, 0))
        self.assertNotIn('completion_coverage', second)
        self.native.elapsed = 0
        self.calls.clear()
        result = self.run_queue()
        self.assertEqual((result['status'], result['completed'], result['resumed_strict_lookup_reuses']),
                         ('completed', 20, 8))
        self.assertEqual(sum(allow for _, _, allow in self.calls), 12)
        self.assertEqual(len(self.calls), 20)
        self.assertTrue(q.verified_completion_schedule(result))

    def test_recorded_new_input_invalidates_current_lookup_interval(self):
        self.interrupted_hits()
        missing = unit(18)['recipe_blob_identity']
        self.native.artifacts.remove(missing)
        result = self.run_queue()
        self.assertEqual((result['status'], result['completed'], result['resumed_strict_lookup_reuses']),
                         ('completed', 20, 0))
        self.assertEqual(result['recorded'], 1)
        self.assertEqual(sum(phase == 'prepare' and allow for _, phase, allow in self.calls), 20)
        self.assertTrue(q.verified_completion_schedule(result))

    def test_deleted_old_input_still_runs_native_gate(self):
        self.interrupted_hits()
        missing = unit(2)['recipe_blob_identity']
        self.native.artifacts.remove(missing)
        result = self.run_queue()
        self.assertIn((missing, 'prepare', True), self.calls)
        self.assertGreater(result['source_late_deferred'], 0)
        self.assertFalse(result['required_preparation_complete'])
        self.assertFalse(q.verified_completion_schedule(result))


if __name__ == '__main__':
    unittest.main(verbosity=2)
