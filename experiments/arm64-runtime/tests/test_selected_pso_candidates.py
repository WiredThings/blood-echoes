"""Exact-key manifests use the original PSO candidate and read-set contract."""
from pathlib import Path
import copy
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

import game_pso_candidates as candidates
from test_pipeline_input_completion import fixture, layout
from launcher_game_pso import _extend_required_manifest, _selected_static_variants


class SelectedPSO(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.cache = self.root / 'cache' / 'CUSA03173-metal-authored'
        self.cache.parent.mkdir()
        fixture(self.cache)
        self.key, = self.cache.glob('*.key')
        self.layout = layout()

    def build(self, *keys):
        output = self.root / 'selected.jsonl'
        report = candidates.build(gpu_root=self.root, title_id='CUSA03173',
                                  layout=self.layout, output=output, selected_keys=keys)
        return report, [json.loads(row) for row in output.read_text().splitlines()]

    def test_matches_full_candidate_without_reading_unrelated_payloads(self):
        expected = list(candidates.cache_records(self.cache, self.layout))
        self.assertEqual(len(expected), 1)
        unrelated = self.cache / 'other.key'
        unrelated.write_bytes(b'never read')
        with patch.object(candidates, 'checked_bytes', wraps=candidates.checked_bytes) as read:
            report, rows = self.build(self.key)
        self.assertTrue(report['complete'])
        self.assertEqual((report['records'], report['eligible']), (1, 1))
        self.assertEqual(rows, expected)
        names = {call.args[0].name for call in read.call_args_list}
        self.assertEqual(len(names), 4)
        self.assertNotIn(unrelated.name, names)

    def test_matching_spirv_filename_collision_refuses_the_selected_batch(self):
        original, = self.cache.glob('*.spv')
        name, permutation = original.stem.split('_')
        (self.cache / f'{name}_0{permutation}.spv').write_bytes(original.read_bytes())
        report, rows = self.build(self.key)
        self.assertFalse(report['complete'])
        self.assertEqual(rows, [])

    def test_mutation_after_a_referenced_file_was_read_refuses_publication(self):
        read = candidates.checked_bytes
        meta, = self.cache.glob('*.meta')
        spv, = self.cache.glob('*.spv')

        def mutate(path, **kwargs):
            result = read(path, **kwargs)
            if path == spv:
                meta.write_bytes(meta.read_bytes() + b'changed')
            return result

        with patch.object(candidates, 'checked_bytes', side_effect=mutate):
            report, rows = self.build(self.key)
        self.assertFalse(report['complete'])
        self.assertEqual(rows, [])

    def test_wrong_namespace_or_duplicate_key_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'outside title cache'):
            self.build(self.cache.parent / 'CUSA00000-metal-other' / self.key.name)
        report, rows = self.build(self.key, self.key)
        self.assertFalse(report['complete'])
        self.assertEqual(rows, [])

    def test_merged_manifest_keeps_old_bytes_and_rejects_unknown_stage(self):
        old, = candidates.cache_records(self.cache, self.layout)
        folder = self.root / 'game-pso-launch-1'
        folder.mkdir()
        manifest = folder / 'candidates.jsonl'
        original = (json.dumps(old) + '\n').encode()
        manifest.write_bytes(original)
        ref = dict(schema=1, path=str(manifest), sha256=hashlib.sha256(original).hexdigest(), required=1)
        selected = copy.deepcopy(old)
        selected['key']['reference'].update(sha256='1'*64, name='new.key', path=str(self.cache/'new.key'))
        payload = folder / 'selected.jsonl'
        new = (json.dumps(selected) + '\n').encode()
        payload.write_bytes(new)
        combined = folder / 'combined.jsonl'
        merged, _, _ = _extend_required_manifest(ref,payload,combined,work=self.root,check=lambda:None)
        self.assertEqual(merged['required'],2)
        self.assertEqual(combined.read_bytes(),original+new)
        selected['stages'][0]['spirv']['sha256']='2'*64
        payload.write_text(json.dumps(selected)+'\n')
        with self.assertRaisesRegex(ValueError,'previously prepared stages'):
            _extend_required_manifest(ref,payload,folder/'bad.jsonl',work=self.root,check=lambda:None)
        self.assertEqual(manifest.read_bytes(),original)

    def test_delta_appends_only_new_derived_recipes_to_the_original_prefix(self):
        old, = candidates.cache_records(self.cache, self.layout)
        folder = self.root/'game-pso-launch-1'
        folder.mkdir()
        def encode(row):
            return (json.dumps(row)+'\n').encode()
        manifest = folder/'candidates.jsonl'
        original = encode(old)
        manifest.write_bytes(original)
        ref = dict(schema=1,path=str(manifest),sha256=hashlib.sha256(original).hexdigest(),required=1)
        new = copy.deepcopy(old)
        new['recipe_blob_identity'] = '1'*64
        new['key']['reference'].update(sha256='2'*64,path=str(self.cache/'new.key'))
        selected = folder/'selected.jsonl'
        selected.write_bytes(encode(new))
        variant = dict(new,recipe_blob_identity='3'*64)
        extra = folder/'derived.jsonl'
        extra.write_bytes(original+encode(variant)+encode(variant))
        combined, dispatch = folder/'combined.jsonl',folder/'dispatch.jsonl'
        merged, rows, sha = _extend_required_manifest(ref,selected,combined,work=self.root,check=lambda:None,
            derived=dict(path=str(extra),sha256=hashlib.sha256(extra.read_bytes()).hexdigest()),dispatch=dispatch)
        self.assertEqual(rows,[new,variant])
        self.assertEqual(merged['required'],3)
        self.assertEqual(sha,hashlib.sha256(dispatch.read_bytes()).hexdigest())
        self.assertEqual(combined.read_bytes(),original+encode(new)+encode(variant))

    def test_selected_route_proves_the_catalogue_before_planning_static_derivations(self):
        from test_static_variant_inputs import Inputs
        fixture = Inputs()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        generation = self.root/'automatic-game-inputs'/'generation'
        generation.mkdir(parents=True)
        index = generation/'static-program-index.jsonl'
        raw = ''.join(json.dumps(row)+'\n' for row in (fixture.source, fixture.target)).encode()
        index.write_bytes(raw)
        catalog = generation/'catalog.json'
        catalog.write_text(json.dumps(dict(game_root=str(self.root))))
        receipt = generation/'READY.json'
        receipt.write_text(json.dumps(dict(identity='selected',files=[dict(
            path=p.name,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size)
            for p in (index,catalog)])))
        context=dict(generation=str(generation),identity='selected',game_root=str(self.root),
                     ready_sha256=hashlib.sha256(receipt.read_bytes()).hexdigest())
        _, choices, _ = _selected_static_variants(context,[fixture.unit],self.root,lambda:None)
        self.assertEqual(len(choices),1)
        index.write_bytes(raw+b'\n')
        with self.assertRaises(ValueError):
            _selected_static_variants(context,[fixture.unit],self.root,lambda:None)
