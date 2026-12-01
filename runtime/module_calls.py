"""Module handles and exports for explicitly mapped guest PE images."""
from contextlib import contextmanager
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import PureWindowsPath
import struct


ERROR_INVALID_HANDLE = 6
ERROR_NOACCESS = 998
ERROR_MOD_NOT_FOUND = 126
ERROR_PROC_NOT_FOUND = 127
ERROR_INSUFFICIENT_BUFFER = 122
ERROR_DLL_INIT_FAILED = 1114
ERROR_NOT_SUPPORTED = 50
ERROR_INVALID_PARAMETER = 87
MAX_NAME = 512
MAX_DYNAMIC_MODULES = 64
LOAD_LIBRARY_A, LOAD_LIBRARY_W, LOAD_LIBRARY_EX_A, LOAD_LIBRARY_EX_W, FREE_LIBRARY = range(215, 220)
BEGIN_DYNAMIC, END_DYNAMIC = 220, 221
GET_MODULE_HANDLE_EX_W = 222
DISABLE_THREAD_LIBRARY_CALLS = 225
THREAD_ATTACH, THREAD_DETACH = 2, 3
BEGIN_WORKER, END_WORKER = 228, 229
PIN, UNCHANGED_REFCOUNT, FROM_ADDRESS = 1, 2, 4


def _finish_releases(handles, release):
    first_error = None
    for handle in handles:
        try:
            release(handle)
        except Exception as error:
            if first_error is None:
                first_error = error
    if first_error is not None:
        raise first_error


@dataclass(frozen=True)
class LoadedModule:
    name: str
    base: int
    image: object
    guest_path: str | None = None
    dependencies: tuple[str, ...] = ()


class ModuleCalls:
    def __init__(self, main, libraries, readable, set_error, *, writable=(), dynamic=(), notify=None,
                 thread_events=False, main_tls_events=False):
        self.main = main
        self.by_name = {module.name.casefold(): module for module in (main, *libraries, *dynamic)}
        self.by_handle = {module.base: module for module in self.by_name.values()}
        if len(self.by_name) != len(libraries) + len(dynamic) + 1 or len(self.by_handle) != len(self.by_name):
            raise ValueError("Duplicate guest module")
        if (dynamic or thread_events) and notify is None:
            raise ValueError("Module lifecycle requires a notifier")
        if main_tls_events and not thread_events:
            raise ValueError("EXE TLS worker events require an active notifier")
        if len(dynamic) > MAX_DYNAMIC_MODULES:
            raise ValueError("Dynamic module limit exceeded")
        self.dynamic = {module.base for module in dynamic}
        self.references = {module.base: 1 for module in libraries}
        self.explicit = {}
        self.pinned = set()
        self.dependencies = {}
        for module in dynamic:
            handles = []
            for name in module.dependencies:
                dependency = self.by_name.get(name.casefold())
                if dependency is None or dependency is main:
                    raise ValueError("Unregistered dynamic dependency")
                handles.append(dependency.base)
            if len(set(handles)) != len(handles):
                raise ValueError("Duplicate dynamic dependency")
            self.dependencies[module.base] = tuple(handles)
        try:
            TopologicalSorter(self.dependencies).prepare()
        except CycleError as error:
            raise ValueError("Cyclic dynamic dependencies") from error
        self.notify = notify
        self.thread_events = thread_events
        self.main_tls_events = main_tls_events
        self.thread_notifications_disabled = set()
        self.worker_active = False
        self._dispatch_worker = None
        self.enabled = self.notifying = False
        self.readable = tuple((base, memoryview(buffer).cast("B")) for base, buffer in readable)
        self.writable = tuple((base, memoryview(buffer).cast("B")) for base, buffer in writable)
        if any(buffer.readonly for _, buffer in self.writable):
            raise ValueError("Read-only guest module output region")
        if any(module.guest_path is not None and (
                   "\0" in module.guest_path or not PureWindowsPath(module.guest_path).is_absolute())
               for module in self.by_handle.values()):
            raise ValueError("Invalid guest module path")
        self.set_error = set_error

    def _fail(self, code):
        self.set_error(code)
        return 0

    def _read_name(self, pointer, wide):
        unit = 2 if wide else 1
        for base, buffer in self.readable:
            start = pointer - base
            if 0 <= start < len(buffer):
                limit = min(len(buffer), start + MAX_NAME * unit)
                for end in range(start, limit - unit + 1, unit):
                    if all(value == 0 for value in buffer[end:end + unit]):
                        encoding = "utf-16-le" if wide else "ascii"
                        return bytes(buffer[start:end]).decode(encoding)
                break
        raise ValueError("Invalid guest string")

    def module_handle(self, name, *, wide):
        if name == 0:
            return self.main.base
        module = self._named_module(name, wide)
        if module is None:
            return 0
        return module.base if self._visible(module.base) else self._fail(ERROR_MOD_NOT_FOUND)

    def _named_module(self, pointer, wide):
        try:
            name = self._read_name(pointer, wide).casefold()
        except ValueError:
            self._fail(ERROR_NOACCESS)
            return None
        module = self.by_name.get(name)
        if module is None and name and "." not in name:
            module = self.by_name.get(name + ".dll")
        if module is None:
            self._fail(ERROR_MOD_NOT_FOUND)
        return module

    def _visible(self, handle):
        return handle not in self.dynamic or handle in self.references

    def proc_address(self, handle, name_or_ordinal):
        module = self.by_handle.get(handle)
        if module is None or not self._visible(handle):
            return self._fail(ERROR_INVALID_HANDLE)
        if 0 <= name_or_ordinal <= 0xffff:
            name = name_or_ordinal
        else:
            try:
                name = self._read_name(name_or_ordinal, False)
            except ValueError:
                return self._fail(ERROR_NOACCESS)
        target = (module.image.exports or {}).get(name)
        if target is None or target.rva is None:
            return self._fail(ERROR_PROC_NOT_FOUND)
        return module.base + target.rva

    def module_filename(self, handle, output, capacity, *, wide):
        module = self.main if handle == 0 else self.by_handle.get(handle)
        if module is None or not self._visible(handle) or module.guest_path is None:
            return self._fail(ERROR_MOD_NOT_FOUND)
        if not capacity:
            return self._fail(ERROR_INSUFFICIENT_BUFFER)
        unit = 2 if wide else 1
        # The guest's current ANSI profile is single-byte Windows-1252.
        path = module.guest_path.encode("utf-16-le", "surrogatepass") if wide else module.guest_path.encode("cp1252", "replace")
        units = len(path) // unit
        truncated = units >= capacity
        copied = min(units, capacity - 1)
        data = path[:copied * unit] + bytes(unit)
        span = self._output_span(output, len(data))
        if span is None:
            return self._fail(ERROR_NOACCESS)
        span[:] = data
        self.set_error(ERROR_INSUFFICIENT_BUFFER if truncated else 0)
        return capacity if truncated else copied

    def _output_span(self, output, size):
        for base, region in self.writable:
            offset = output - base
            if output and 0 <= offset <= len(region) - size:
                return region[offset:offset + size]
        return None

    def module_handle_ex(self, flags, name_or_address, output):
        span = self._output_span(output, 8)
        if span is None:
            return self._fail(ERROR_NOACCESS if output else ERROR_INVALID_PARAMETER)
        struct.pack_into("<Q", span, 0, 0)
        if flags & ~(PIN | UNCHANGED_REFCOUNT | FROM_ADDRESS) or flags & (PIN | UNCHANGED_REFCOUNT) == 3:
            return self._fail(ERROR_INVALID_PARAMETER)
        if flags & FROM_ADDRESS:
            matches = [base for base, module in self.by_handle.items()
                       if self._visible(base) and base <= name_or_address < base + module.image.size]
            if len(matches) != 1:
                return self._fail(ERROR_MOD_NOT_FOUND)
            handle = matches[0]
        else:
            handle = self.module_handle(name_or_address, wide=True)
            if not handle:
                return 0
        if handle != self.main.base and not flags & UNCHANGED_REFCOUNT:
            if not self.enabled or self.notifying:
                return self._fail(ERROR_NOT_SUPPORTED)
            self.references[handle] += 1
            self.explicit[handle] = self.explicit.get(handle, 0) + 1
            if flags & PIN and handle not in self.pinned:
                self.references[handle] += 1
                self.pinned.add(handle)
        struct.pack_into("<Q", span, 0, handle)
        return 1

    def _notification(self, module, reason, terminating):
        self.notifying = True
        try:
            return self.notify(module, reason, terminating)
        finally:
            self.notifying = False

    def disable_thread_library_calls(self, handle):
        if not self.enabled or not self.thread_events:
            return self._fail(ERROR_NOT_SUPPORTED)
        if handle not in self.references:
            return self._fail(ERROR_MOD_NOT_FOUND)
        if self.by_handle[handle].image.tls is not None:
            return self._fail(ERROR_INVALID_PARAMETER)
        self.thread_notifications_disabled.add(handle)
        return 1

    @contextmanager
    def guest_thread(self):
        """Deliver events for a serialized worker with an initialized guest TLS scope."""
        if not self.enabled or not self.thread_events or self.notifying or self.worker_active:
            raise RuntimeError("Thread notifications require an active guest session")
        attached = []
        self.worker_active = True
        try:
            for handle in tuple(self.references):
                if handle not in self.thread_notifications_disabled:
                    self._notification(self.by_handle[handle], THREAD_ATTACH, False)
                    attached.append(handle)
            if self.main_tls_events:
                self._notification(self.main, THREAD_ATTACH, False)
                attached.append(self.main.base)
            yield
        finally:
            try:
                eligible = (handle for handle in reversed(attached) if handle not in self.thread_notifications_disabled)
                _finish_releases(eligible, lambda handle: self._notification(self.by_handle[handle], THREAD_DETACH, False))
            finally:
                self.worker_active = False

    def load_library(self, name, *, wide, file=0, flags=0):
        if not self.enabled or self.notifying or self.worker_active or flags:
            return self._fail(ERROR_NOT_SUPPORTED)
        if not name or file:
            return self._fail(ERROR_INVALID_PARAMETER)
        module = self._named_module(name, wide)
        if module is None:
            return 0
        handle = module.base
        if handle == self.main.base:
            return self._fail(ERROR_NOT_SUPPORTED)
        if not self._acquire(handle):
            return self._fail(ERROR_DLL_INIT_FAILED)
        self.explicit[handle] = self.explicit.get(handle, 0) + 1
        return handle

    def _acquire(self, handle):
        acquired = self.references.get(handle, 0)
        if acquired:
            self.references[handle] = acquired + 1
            return True
        dependencies = []
        attached = False
        try:
            for dependency in self.dependencies[handle]:
                if not self._acquire(dependency):
                    return False
                dependencies.append(dependency)
            module = self.by_handle[handle]
            self.references[handle] = 1  # DllMain may query its own module.
            attached = bool(self._notification(module, 1, False))
            if not attached:
                self._notification(module, 0, False)
            return attached
        finally:
            if not attached:
                self.references.pop(handle, None)
                self.thread_notifications_disabled.discard(handle)
                _finish_releases(reversed(dependencies), self._release)

    def free_library(self, handle):
        if not self.enabled or self.notifying or self.worker_active:
            return self._fail(ERROR_NOT_SUPPORTED)
        acquired = self.explicit.get(handle, 0)
        if not acquired:
            return self._fail(ERROR_INVALID_HANDLE)
        if acquired == 1:
            del self.explicit[handle]
        else:
            self.explicit[handle] = acquired - 1
        self._release(handle)
        return 1

    def _release(self, handle):
        if self.references[handle] > 1:
            self.references[handle] -= 1
            return
        try:
            self._detach(handle, False)
        finally:
            _finish_releases(reversed(self.dependencies[handle]), self._release)

    def _detach(self, handle, terminating):
        try:
            self._notification(self.by_handle[handle], 0, terminating)
        finally:
            del self.references[handle]
            self.thread_notifications_disabled.discard(handle)

    def invoke(self, operation, args):
        if operation == BEGIN_WORKER:
            if args or not self.enabled or not self.thread_events or self.notifying or self.worker_active:
                return self._fail(ERROR_NOT_SUPPORTED)
            worker = self.guest_thread()
            worker.__enter__()
            self._dispatch_worker = worker
            return 1
        if operation == END_WORKER:
            if args or self._dispatch_worker is None:
                return self._fail(ERROR_NOT_SUPPORTED)
            worker, self._dispatch_worker = self._dispatch_worker, None
            worker.__exit__(None, None, None)
            return 1
        if operation == BEGIN_DYNAMIC:
            self.enabled = True
            return 1
        if operation == END_DYNAMIC:
            if self.worker_active:
                return self._fail(ERROR_NOT_SUPPORTED)
            self.enabled = False
            self.explicit.clear()
            self.pinned.clear()
            active = tuple(self.references)
            for handle in active:
                if handle not in self.dynamic:
                    self.references[handle] = 1
            try:
                _finish_releases((handle for handle in reversed(active) if handle in self.dynamic),
                                 lambda handle: self._detach(handle, True))
            finally:
                self.thread_notifications_disabled.clear()
            return 1
        if operation in (38, 39):
            return self.module_handle(*args, wide=operation == 39)
        if operation == 40:
            return self.proc_address(*args)
        if operation in (213, 214):
            return self.module_filename(*args, wide=operation == 214)
        if operation in (LOAD_LIBRARY_A, LOAD_LIBRARY_W):
            return self.load_library(*args, wide=operation == LOAD_LIBRARY_W)
        if operation in (LOAD_LIBRARY_EX_A, LOAD_LIBRARY_EX_W):
            name, file, flags = args
            return self.load_library(name, wide=operation == LOAD_LIBRARY_EX_W, file=file, flags=flags)
        if operation == FREE_LIBRARY:
            return self.free_library(*args)
        if operation == GET_MODULE_HANDLE_EX_W:
            return self.module_handle_ex(*args)
        if operation == DISABLE_THREAD_LIBRARY_CALLS:
            return self.disable_thread_library_calls(*args)
        return self._fail(ERROR_NOT_SUPPORTED)
