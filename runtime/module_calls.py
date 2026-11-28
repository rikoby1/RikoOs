"""Module handles and exports for explicitly mapped guest PE images."""
from dataclasses import dataclass


ERROR_INVALID_HANDLE = 6
ERROR_NOACCESS = 998
ERROR_MOD_NOT_FOUND = 126
ERROR_PROC_NOT_FOUND = 127
MAX_NAME = 512


@dataclass(frozen=True)
class LoadedModule:
    name: str
    base: int
    image: object


class ModuleCalls:
    def __init__(self, main, libraries, readable, set_error):
        self.main = main
        self.by_name = {module.name.casefold(): module for module in (main, *libraries)}
        self.by_handle = {module.base: module for module in self.by_name.values()}
        if len(self.by_name) != len(libraries) + 1 or len(self.by_handle) != len(self.by_name):
            raise ValueError("Duplicate guest module")
        self.readable = tuple((base, memoryview(buffer).cast("B")) for base, buffer in readable)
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
        try:
            name = self._read_name(name, wide).casefold()
        except ValueError:
            return self._fail(ERROR_NOACCESS)
        module = self.by_name.get(name)
        if module is None and name and "." not in name:
            module = self.by_name.get(name + ".dll")
        return module.base if module else self._fail(ERROR_MOD_NOT_FOUND)

    def proc_address(self, handle, name_or_ordinal):
        module = self.by_handle.get(handle)
        if module is None:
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
