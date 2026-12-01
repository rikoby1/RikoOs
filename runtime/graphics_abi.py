"""Owned resource and indexed submission contract for a synchronous renderer."""
from dataclasses import dataclass


@dataclass(frozen=True, eq=False)
class _Resource:
    kind: str
    data: bytes = b""
    source: "_Resource | None" = None
    index_width: int = 0
    extent: tuple[int, int] | None = None


@dataclass(frozen=True)
class IndexedDraw:
    count: int
    first: int
    base_vertex: int
    pipeline: _Resource
    descriptor: _Resource
    index_buffer: _Resource


class GraphicsSession:
    """Session-local handles. The backend borrows each immutable submission until it returns."""

    def __init__(self, *, byte_budget, handle_limit=64, draw_limit=64):
        if min(byte_budget, handle_limit, draw_limit) <= 0:
            raise ValueError("Graphics limits must be positive")
        self.byte_budget = byte_budget
        self.handle_limit = handle_limit
        self.draw_limit = draw_limit
        self._resources = {}
        self._next = 1
        self._draws = []
        self._submitting = False

    def _require_idle(self):
        if self._submitting:
            raise RuntimeError("Graphics submission is in progress")

    def _resolve(self, handle, kind):
        resource = self._resources.get(handle)
        if resource is None or resource.kind != kind:
            raise ValueError(f"Invalid {kind} handle")
        return resource

    def _owned_bytes(self):
        roots = set(self._resources.values())
        for draw in self._draws:
            roots.update((draw.pipeline, draw.descriptor, draw.index_buffer))
        roots.update(resource.source for resource in tuple(roots) if resource.source is not None)
        return sum(len(resource.data) for resource in roots)

    def _add(self, resource):
        self._require_idle()
        if len(self._resources) >= self.handle_limit or self._next > 0xffffffff:
            raise ValueError("Graphics handle limit reached")
        handle = self._next
        self._resources[handle] = resource
        self._next += 1
        return handle

    def upload(self, kind, data, *, index_width=0):
        self._require_idle()
        if type(data) is not bytes or not data or len(data) > self.byte_budget - self._owned_bytes():
            raise ValueError("Invalid resource bytes or graphics budget exhausted")
        if kind == "index":
            if index_width not in (2, 4) or len(data) % index_width:
                raise ValueError("Invalid index buffer width or length")
        elif kind not in ("shader", "texture") or index_width:
            raise ValueError("Invalid graphics resource kind")
        return self._add(_Resource(kind, data=data, index_width=index_width))

    def upload_rgba(self, width, height, data):
        self._require_idle()
        if not 1 <= width <= 2048 or not 1 <= height <= 2048 or type(data) is not bytes:
            raise ValueError("Invalid RGBA texture extent or data")
        if len(data) != width * height * 4 or len(data) > self.byte_budget - self._owned_bytes():
            raise ValueError("Invalid RGBA byte length or graphics budget exhausted")
        return self._add(_Resource("texture", data=data, extent=(width, height)))

    def rgba(self, handle):
        image = self._resolve(handle, "texture")
        if image.extent is None:
            raise ValueError("Texture has no RGBA extent")
        return (*image.extent, image.data)

    def create_pipeline(self, shader):
        return self._add(_Resource("pipeline", source=self._resolve(shader, "shader")))

    def create_descriptor(self, texture):
        return self._add(_Resource("descriptor", source=self._resolve(texture, "texture")))

    def release(self, handle):
        self._require_idle()
        if handle not in self._resources:
            raise ValueError("Invalid resource handle")
        del self._resources[handle]

    def draw_indexed(self, pipeline, descriptor, indices, *, count, first, base_vertex):
        self._require_idle()
        index_buffer = self._resolve(indices, "index")
        if not (0 < count <= 0xffffffff and 0 <= first <= 0xffffffff
                and -(1 << 31) <= base_vertex < 1 << 31
                and first + count <= len(index_buffer.data) // index_buffer.index_width):
            raise ValueError("Invalid indexed draw range")
        if len(self._draws) >= self.draw_limit:
            raise ValueError("Graphics draw limit reached")
        self._draws.append(IndexedDraw(count, first, base_vertex, self._resolve(pipeline, "pipeline"),
                                       self._resolve(descriptor, "descriptor"), index_buffer))

    def present(self, submit):
        self._require_idle()
        if not self._draws:
            raise ValueError("No recorded draws")
        self._submitting = True
        try:
            return submit(tuple(self._draws))
        finally:
            self._draws.clear()
            self._submitting = False
