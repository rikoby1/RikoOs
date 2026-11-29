"""64 KiB guest pages and checked storage scatter writes."""
from threading import Lock

PAGE_SIZE = 64 * 1024
ZERO_PAGE = bytes(PAGE_SIZE)


class _Page:
    def __init__(self, buffer=None):
        self.buffer = buffer


class PageMemory:
    def __init__(self, max_reserved=131072, max_resident=8192):
        if not 0 < max_resident <= max_reserved:
            raise ValueError("Invalid physical page budget")
        self.max_reserved = max_reserved
        self.max_resident = max_resident
        self._pages = {}
        self._lists = {}
        self._resident = 0
        self._next_page = 1
        self._lock = Lock()

    def allocate(self, count):
        """Reserve zero-filled pages without allocating 64 KiB per page until first write."""
        with self._lock:
            if not 0 < count <= self.max_reserved - len(self._pages):
                raise MemoryError("Physical page reservation limit exceeded")
            # IDs increase monotonically. Explicit debug mappings can occupy future IDs.
            ids = []
            cursor = self._next_page
            for _ in range(count):
                while cursor in self._pages:
                    cursor += 1
                ids.append(cursor)
                cursor += 1
            output = tuple(ids)
            new_pages = {page: _Page() for page in output}
            try:
                self._pages.update(new_pages)
            except MemoryError:
                for page in output:
                    self._pages.pop(page, None)
                raise
            self._next_page = cursor
            return output

    def free(self, pages):
        with self._lock:
            if not pages or len(set(pages)) != len(pages) or any(page not in self._pages for page in pages):
                raise ValueError("Invalid physical free request")
            for page in pages:
                self._resident -= self._pages.pop(page).buffer is not None

    def usage(self):
        with self._lock:
            return len(self._pages), self._resident

    def map_page(self, page, fill=0):
        """Allocate or replace a host-owned page."""
        with self._lock:
            previous = self._pages.get(page)
            if previous is None and len(self._pages) >= self.max_reserved:
                raise MemoryError("Physical page reservation limit exceeded")
            resident = self._resident - (previous is not None and previous.buffer is not None) + bool(fill)
            if resident > self.max_resident:
                raise MemoryError("Physical resident page limit exceeded")
            self._pages[page] = _Page(bytearray([fill]) * PAGE_SIZE if fill else None)
            self._resident = resident

    def unmap_page(self, page):
        with self._lock:
            previous = self._pages.pop(page, None)
            if previous is not None:
                self._resident -= previous.buffer is not None

    def map_list(self, address, pages):
        with self._lock:
            self._lists[address] = [*pages]

    def read_page(self, page):
        with self._lock:
            buffer = self._pages[page].buffer
            return ZERO_PAGE if buffer is None else bytes(buffer)

    def bind_write(self, address, offset, size):
        if not 0 <= offset < PAGE_SIZE or size < 0:
            raise ValueError("Invalid physical page range")
        with self._lock:
            listing = self._lists.get(address)
            if listing is None:
                raise ValueError("Unknown physical page list")
            count = (offset + size + PAGE_SIZE - 1) // PAGE_SIZE if size else 0
            nodes = listing[:count]
            if len(nodes) != count or len(set(nodes)) != count:
                raise ValueError("Incomplete or aliased physical page list")
            pages = [self._pages.get(page) for page in nodes]
            if any(page is None for page in pages):
                raise ValueError("Unmapped physical page")

        def write(data):
            if len(data) != size:
                raise ValueError("Physical write size differs from the request")
            with self._lock:
                if self._lists.get(address) is not listing or any(
                    self._pages.get(node) is not page for node, page in zip(nodes, pages)
                ):
                    raise ValueError("Physical destination changed before completion")
                missing = [page for page in pages if page.buffer is None]
                if self._resident + len(missing) > self.max_resident:
                    raise MemoryError("Physical resident page limit exceeded")
                new_buffers = [bytearray(PAGE_SIZE) for _ in missing]
                for page, buffer in zip(missing, new_buffers):
                    page.buffer = buffer
                self._resident += len(missing)
                payload = memoryview(data)
                remaining = size
                for page in pages:
                    start = offset if remaining == size else 0
                    count = min(remaining, PAGE_SIZE - start)
                    page.buffer[start:start + count] = payload[size - remaining:size - remaining + count]
                    remaining -= count

        return write
