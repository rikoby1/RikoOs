from types import SimpleNamespace
import struct
import unittest

from runtime.module_calls import (BEGIN_DYNAMIC, END_DYNAMIC, FROM_ADDRESS, PIN, UNCHANGED_REFCOUNT,
                                  LoadedModule, ModuleCalls)


class DynamicModuleTests(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.events = []
        self.main = LoadedModule("main.exe", 0x1000, SimpleNamespace(size=0x1000))
        self.paths = b"first.dll\0second.dll\0bad.dll\0"
        self.first, self.second = 0x8000, 0x800a
        self.output = bytearray(8)

    def backend(self, modules):
        def notify(module, reason, terminating):
            self.events.append((module.name, reason, terminating))
            return module.name != "bad.dll" or reason == 0

        wide_name = "first.dll\0".encode("utf-16-le")
        loader = ModuleCalls(self.main, (), ((self.first, self.paths), (0x8100, wide_name)),
                             self.errors.append, dynamic=modules, notify=notify,
                             writable=((0x8200, self.output),))
        loader.invoke(BEGIN_DYNAMIC, ())
        return loader

    def test_shared_dependency_stays_attached_until_its_last_owner(self):
        loader = self.backend((
            LoadedModule("first.dll", 0x2000, None, dependencies=("shared.dll",)),
            LoadedModule("second.dll", 0x3000, None, dependencies=("shared.dll",)),
            LoadedModule("shared.dll", 0x4000, None),
        ))
        self.assertEqual(loader.load_library(self.first, wide=False), 0x2000)
        self.assertEqual(loader.load_library(self.second, wide=False), 0x3000)
        self.assertEqual(loader.references[0x4000], 2)
        self.assertEqual(loader.free_library(0x4000), 0)  # Only the dependency edges hold this handle.
        self.assertEqual(loader.free_library(0x2000), 1)
        self.assertEqual(loader.references[0x4000], 1)
        self.assertEqual(loader.free_library(0x3000), 1)
        self.assertEqual(self.events, [
            ("shared.dll", 1, False), ("first.dll", 1, False), ("second.dll", 1, False),
            ("first.dll", 0, False), ("second.dll", 0, False), ("shared.dll", 0, False),
        ])
        self.assertEqual(loader.references, {})

    def test_failed_dependency_releases_only_acquired_edges(self):
        loader = self.backend((
            LoadedModule("first.dll", 0x2000, None, dependencies=("shared.dll",)),
            LoadedModule("second.dll", 0x3000, None, dependencies=("shared.dll", "bad.dll")),
            LoadedModule("shared.dll", 0x4000, None),
            LoadedModule("bad.dll", 0x5000, None, dependencies=("temporary.dll",)),
            LoadedModule("temporary.dll", 0x6000, None),
        ))
        self.assertEqual(loader.load_library(self.first, wide=False), 0x2000)
        self.assertEqual(loader.load_library(self.second, wide=False), 0)
        self.assertEqual(self.errors, [1114])
        self.assertEqual(loader.references, {0x4000: 1, 0x2000: 1})
        loader.invoke(END_DYNAMIC, ())
        self.assertEqual(self.events, [
            ("shared.dll", 1, False), ("first.dll", 1, False),
            ("temporary.dll", 1, False), ("bad.dll", 1, False), ("bad.dll", 0, False),
            ("temporary.dll", 0, False), ("first.dll", 0, True), ("shared.dll", 0, True),
        ])
        self.assertEqual(loader.references, {})

    def test_registration_rejects_missing_edges_and_cycles(self):
        first = LoadedModule("first.dll", 0x2000, None, dependencies=("second.dll",))
        second = LoadedModule("second.dll", 0x3000, None, dependencies=("first.dll",))
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            self.backend((first,))
        with self.assertRaisesRegex(ValueError, "Cyclic"):
            self.backend((first, second))
        self.assertEqual(self.events, [])

    def test_shutdown_releases_every_mapping_even_if_a_detach_callback_errors(self):
        loader = self.backend((
            LoadedModule("first.dll", 0x2000, None, dependencies=("shared.dll",)),
            LoadedModule("second.dll", 0x3000, None, dependencies=("shared.dll",)),
            LoadedModule("shared.dll", 0x4000, None),
        ))
        original_notify = loader.notify

        def notify(module, reason, terminating):
            result = original_notify(module, reason, terminating)
            if module.name == "second.dll" and reason == 0:
                raise RuntimeError("detach failed")
            return result

        loader.notify = notify
        loader.load_library(self.first, wide=False)
        loader.load_library(self.second, wide=False)
        with self.assertRaisesRegex(RuntimeError, "detach failed"):
            loader.invoke(END_DYNAMIC, ())
        self.assertEqual(self.events[-3:], [
            ("second.dll", 0, True), ("first.dll", 0, True), ("shared.dll", 0, True),
        ])
        self.assertEqual(loader.references, {})
        self.assertFalse(loader.enabled)

    def test_module_handle_ex_observes_owned_spans_and_pin_lifetime(self):
        image = SimpleNamespace(size=0x1000)
        loader = self.backend((LoadedModule("first.dll", 0x2000, image),))

        def query(flags, value, result):
            self.output[:] = b"\xff" * 8
            self.assertEqual(loader.module_handle_ex(flags, value, 0x8200), bool(result))
            self.assertEqual(struct.unpack("<Q", self.output)[0], result)

        query(FROM_ADDRESS | UNCHANGED_REFCOUNT, 0x2008, 0)
        self.assertEqual(loader.load_library(self.first, wide=False), 0x2000)
        query(FROM_ADDRESS | UNCHANGED_REFCOUNT, 0x2fff, 0x2000)
        self.assertEqual(loader.references[0x2000], 1)
        query(FROM_ADDRESS, 0x3000, 0)
        query(PIN | UNCHANGED_REFCOUNT, 0x8100, 0)
        self.assertEqual(loader.module_handle_ex(0, 0x8100, 0x8100), 0)
        self.assertEqual(self.errors, [126, 126, 87, 998])
        query(0, 0x8100, 0x2000)
        query(PIN | FROM_ADDRESS, 0x2100, 0x2000)
        for _ in range(3):
            self.assertEqual(loader.free_library(0x2000), 1)
        query(FROM_ADDRESS | UNCHANGED_REFCOUNT, 0x2100, 0x2000)
        self.assertEqual(loader.references[0x2000], 1)
        self.assertEqual(self.events, [("first.dll", 1, False)])
        loader.invoke(END_DYNAMIC, ())
        self.assertFalse(loader.references)
        self.assertEqual(self.events[-1], ("first.dll", 0, True))

    def test_worker_delivers_exe_tls_callbacks_and_filters_only_opted_out_dlls(self):
        tls = LoadedModule("tls.dll", 0x2000, SimpleNamespace(tls=object()))
        optional = LoadedModule("optional.dll", 0x3000, SimpleNamespace(tls=None))

        def notify(module, reason, _terminating):
            self.events.append((module.name, reason))

        loader = ModuleCalls(self.main, (tls, optional), (), self.errors.append,
                             thread_events=True, main_tls_events=True, notify=notify)
        loader.invoke(BEGIN_DYNAMIC, ())
        self.assertFalse(loader.disable_thread_library_calls(tls.base))
        self.assertTrue(loader.disable_thread_library_calls(optional.base))
        with loader.guest_thread():
            self.events.append(("worker", 0))
        self.assertEqual(self.events, [("tls.dll", 2), ("main.exe", 2), ("worker", 0),
                                       ("main.exe", 3), ("tls.dll", 3)])
