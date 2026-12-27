"""Tests for portable build paths and observable, bounded shader work."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from build_pso_compilation_contract import dependency_location, staged_prefix, digest
from game_companion_modules import progress_items


class Paths(unittest.TestCase):
    def proof(self, base, flag='-O2', content='a', macro='-DVERSION=1'):
        prefix = base/'deps/prefix'
        chosen = staged_prefix(base/'build', {'CMAKE_PREFIX_PATH':str(prefix)+';/opt/homebrew'})
        header = str(prefix/'include/spirv_cross/spirv.h')
        args = [flag, '-I'+str(prefix/'include'),'-isystem',str(prefix/'include'),
                '-L'+str(prefix/'lib'),str(prefix/'lib/libspirv-cross-msl.a'),macro]
        return digest(dict(commands=[dependency_location(x,chosen) for x in args],
                           files={dependency_location(header,chosen):content}))

    def test_only_staging_location_is_ignored(self):
        a, b = Path('/private/tmp/one'), Path('/private/tmp/two')
        self.assertEqual(self.proof(a), self.proof(b))
        self.assertNotEqual(self.proof(a),self.proof(b,'-O3'))
        self.assertNotEqual(self.proof(a),self.proof(b,content='b'))
        self.assertNotEqual(self.proof(a,macro='-DROOT='+str(a/'deps/prefix/include')),
                            self.proof(b,macro='-DROOT='+str(b/'deps/prefix/include')))

    def test_similar_or_undeclared_roots_not_aliased(self):
        root=Path('/private/tmp/demo')
        prefix=root/'deps/prefix'
        self.assertIsNone(staged_prefix(root/'build',{'CMAKE_PREFIX_PATH':str(prefix)+'-other'}))
        for token in [str(prefix)+'-other/lib','/opt/homebrew/include','-DNAME='+str(prefix/'file')]:
            self.assertEqual(dependency_location(token,prefix),token)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp).resolve()
            (path/'deps').symlink_to(path)
            self.assertIsNone(staged_prefix(path/'build',{'CMAKE_PREFIX_PATH':str(path/'deps/prefix')}))


class ShaderWork(unittest.TestCase):
    def messages(self, stream):
        return [json.loads(line.removeprefix('Metal preparation work: ')) for line in stream.getvalue().splitlines()]

    def test_emits_after_work_and_preserves_order(self):
        stream=io.StringIO()
        with redirect_stdout(stream), patch('game_companion_modules.time.monotonic',side_effect=[0,.1,.9,1,1.1]):
            steps=progress_items('shader-history',range(4))
            self.assertEqual(next(steps),0)
            self.assertEqual(self.messages(stream),[dict(kind='shader-history',done=0,total=4)])
            self.assertEqual(list(steps),[1,2,3])
        self.assertEqual([msg['done'] for msg in self.messages(stream)],[0,2,4])

    def test_streaming_manifest_without_rescan_or_false_completion(self):
        stream=io.StringIO()
        with redirect_stdout(stream):
            steps=progress_items('shader-modules',iter(range(1663)),1663)
            next(steps)
            steps.close()
        self.assertEqual(self.messages(stream),[dict(kind='shader-modules',done=0,total=1663)])

    def test_invalid_output_pipe_does_not_abort_work(self):
        with patch('builtins.print',side_effect=BrokenPipeError):
            self.assertEqual(list(progress_items('shader-products',[1,2])),[1,2])
