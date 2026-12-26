"""Exercise the actual producer path with authored inputs and controlled workers."""
from argparse import Namespace
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import bbcpu_static_library as bbcpu


class PortableReady(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir='/private/tmp')
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.work = self.root / 'products'
        self.work.mkdir()
        self.effective = self.root / 'effective' / ('a' * 32)
        self.elf = self.effective / 'effective.elf'
        self.stub = self.root / 'sdk/usr/lib/libSystem.tbd'
        self.old = self.root / 'Before.app/Contents/Resources/bbport'
        self.new = self.root / 'After.app/Contents/Resources/bbport'
        self.code = self.old
        self.put(self.elf, b'authored effective ELF')
        self.put(self.effective / 'pointers.txt', b'authored pointers')
        bbcpu.write_json(self.effective / 'effective-input.json',
                         dict(schema=1, effective_identity='1' * 64,
                              effective_elf_sha256=bbcpu.digest(self.elf)))
        self.vendor_role = 'bbcpu-producer/experiments/arm64-runtime/vendor/bbcpu'
        self.header_role = 'bbcpu-headers/Zydis/Internal/selection.h'
        for name in ('bbcpu-scan', 'bbrecomp'):
            self.put(self.old / 'bin/bbcpu-tools' / name, b'native tools ' + name.encode())
        self.put(self.old / self.header_role, b'actual preprocessor input')
        self.put(self.old / 'bbcpu-deps/lib/decoder.dylib', b'actual native dependency')
        self.put(self.old / 'bbcpu-deps/lib/libbbgpu.dylib', b'unused renderer v1')
        self.put(self.old / self.vendor_role / 'annotations/functions.tsv', b'annotations')
        (self.old / self.vendor_role / 'src/Zydis/Internal').mkdir(parents=True)
        (self.old / self.vendor_role / 'tools/recomp/sdkless').mkdir(parents=True)
        bbcpu.write_json(self.old / 'bin/bbcpu-tools/abi.json',
                         dict(abi=5, architecture='arm64', native_tsc=True,
                              header_contract_sha256='3' * 64, headers={},
                              dependency_headers={'Zydis/Internal/selection.h':
                                                  bbcpu.digest(self.old / self.header_role)}))
        self.put(self.root / 'clang', b'actual compiler')
        self.put(self.root / 'ld', b'actual linker')
        self.put(self.stub, b'actual SDK stub')
        self.put(self.root / 'resource/include/detail/test.h', b'external search namespace')
        self.start(patch.object(bbcpu, 'safe_env', return_value={}))
        self.start(patch.object(bbcpu.Producer, 'closure', autospec=True, side_effect=self.closure))
        self.run = self.start(patch.object(bbcpu.Producer, 'run', autospec=True, side_effect=self.worker))
        self.emit = self.start(patch.object(bbcpu, 'emit'))
        self.start(patch.object(bbcpu, 'CompileMemory'))
        self.start(patch.object(bbcpu, 'compile_schedule',
                                side_effect=lambda sources, worker, **kw: [worker(p) for p in sources]))
        self.start(patch.object(bbcpu, 'compilation_catalog', return_value=('authored', ['10'], 0)))

    def start(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def put(self, path, contents):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)

    def closure(self, producer, binary, roots):
        paths = [binary]
        if binary.name in ('bbcpu-scan', 'bbrecomp'):
            paths.append(self.code / 'bbcpu-deps/lib/decoder.dylib')
        return {producer.pin(path)['path']: bbcpu.digest(path) for path in paths}

    def worker(self, producer, argv, name, **kw):
        if name == 'api':
            return '5'
        if name == 'compiled-cpu-contract':
            return '3' * 64
        if name == 'resource':
            return str(self.root / 'resource')
        if name == 'generate':
            argv[3].write_bytes(b'authored generated C')
            return '1 functions, 1 instructions:'
        if name.startswith('preprocess-'):
            argv[argv.index('-o') + 1].write_bytes(b'same preprocessed bytes')
            argv[argv.index('-MF') + 1].write_text(f'bbcpu: {self.code / self.header_role}\n')
        if name.startswith('compile-'):
            argv[-1].write_bytes(b'authored object')
        if name == 'link':
            argv[-1].write_bytes(b'authored signed library')
            flag = next(x for x in argv if isinstance(x, str) and x.startswith('-Wl,-dependency_info,'))
            Path(flag.split(',', 2)[2]).write_bytes(b'\x10' + bytes(self.stub) + b'\0')
        return ''

    def produce(self, code):
        self.code = code
        frozen = {str(p.relative_to(code)): bbcpu.digest(p) for p in code.rglob('*') if p.is_file()}
        args = Namespace(effective=self.effective, work=self.work, tools=code / 'bin/bbcpu-tools',
                         abi=code / 'bin/bbcpu-tools/abi.json', compiler=self.root / 'clang',
                         linker=self.root / 'ld', sdk=self.root / 'sdk', include=[code / 'bbcpu-headers'],
                         dependency_root=[code / 'bbcpu-deps/lib'], jobs='auto',
                         portable_scope=(code, frozen))
        self.emit.reset_mock()
        self.run.reset_mock()
        with patch.object(bbcpu, 'VENDOR', code / self.vendor_role):
            return bbcpu.Producer(args).prepare()

    def move(self):
        cold = self.produce(self.old)
        self.assertEqual(len(list(self.work.glob('portable-ready-*.json'))), 1)
        shutil.copytree(self.old, self.new)
        shutil.rmtree(self.old)
        return cold

    def test_move_adopts_existing_library_and_second_launch_skips_worker_checks(self):
        cold = self.move()
        (self.new / 'bbcpu-deps/lib/libbbgpu.dylib').write_bytes(b'unused renderer v2')
        self.assertEqual(self.produce(self.new), cold)
        self.run.assert_not_called()
        self.assertTrue(self.emit.call_args.kwargs['portable_ready_reused'])
        with patch.object(bbcpu.Producer, 'resolve_build_tools', side_effect=AssertionError('warm path re-probed')):
            self.assertEqual(self.produce(self.new), cold)
        self.run.assert_not_called()
        self.assertNotIn('portable_ready_reused', self.emit.call_args.kwargs)

    def test_new_nested_shadow_header_refuses_previous_ready(self):
        cold = self.move()
        self.put(self.new / self.vendor_role / 'src/Zydis/Internal/selection.h', b'shadow')
        self.assertNotEqual(self.produce(self.new)['artifact'], cold['artifact'])
        self.assertGreater(self.emit.call_args.kwargs['counters']['preprocessor_processes'], 0)

    def test_changed_resolved_native_dependency_refuses_previous_ready(self):
        cold = self.move()
        self.put(self.new / 'bbcpu-deps/lib/decoder.dylib', b'new decoder')
        self.assertNotEqual(self.produce(self.new)['artifact'], cold['artifact'])
        self.assertFalse(self.emit.call_args.kwargs['reused_ready'])

    def test_external_sdk_stub_change_refuses_previous_ready(self):
        cold = self.move()
        self.stub.write_bytes(b'new SDK bytes')
        self.assertNotEqual(self.produce(self.new)['artifact'], cold['artifact'])
        self.assertFalse(self.emit.call_args.kwargs['reused_ready'])

    def test_damaged_library_relinks_from_verified_objects_after_move(self):
        cold = self.move()
        (Path(cold['artifact']) / 'librecomp.dylib').write_bytes(b'damaged')
        repaired = self.produce(self.new)
        self.assertNotEqual(repaired['artifact'], cold['artifact'])
        self.assertEqual(self.emit.call_args.kwargs['counters'],
                         dict(generator_processes=0, preprocessor_processes=0, object_compiles=0,
                              object_reuses=1, link_processes=1))


if __name__ == '__main__':
    unittest.main()
