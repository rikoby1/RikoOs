"""Read-only storage and RGBA presentation for the project-owned application ABI."""
from contextlib import contextmanager
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from .asset_files import AssetFiles
from .graphics_abi import GraphicsSession
from .scarlett_storage import E_INVALIDARG, E_INVALIDDATA, E_NOTIMPL, REQUEST, StorageQueue


APPLICATION_CALL = ("riko-app.dll", "RikoAppCall")
APPLICATION_OPERATION = 231
OPEN_ASSET, READ_ASSET, CLOSE_ASSET, CREATE_RGBA, PRESENT_RGBA, RELEASE_RGBA, PRESENT_D3D12_RGBA = range(1, 8)
MAX_TRANSFER = 16 * 1024 * 1024
TEXTURE_HANDLE = 0x10000000
OPERATIONS = dict(enumerate(("OpenAsset", "ReadAsset", "CloseAsset", "CreateRgba",
                            "PresentRgba", "ReleaseRgba", "PresentD3d12Rgba"), 1))


class ApplicationServices:
    def __init__(self, root, gpu, readable, writable, report, *, d3d12=None):
        self.assets = AssetFiles(root, max_handles=64) if root is not None else None
        self.gpu = gpu
        self.readable, self.writable = readable, writable
        self.report = report
        self.d3d12 = d3d12
        self.sources, self.buffers = {}, {}
        self.queue = StorageQueue(self.sources, self.buffers, capacity=2)
        self.graphics = GraphicsSession(byte_budget=64 * 1024 * 1024)
        self.renderer = None

    def close(self):
        self.sources.clear()
        if self.assets is not None:
            try:
                self.assets.close_all()
            except OSError as error:
                self.report("application_service_error", api="CloseAsset", hresult=E_INVALIDDATA, reason=str(error))

    @staticmethod
    def _span(regions, address, size):
        if not 0 < size <= MAX_TRANSFER:
            raise ValueError("Transfer size exceeds the application limit")
        for base, region in regions:
            offset = address - base
            if 0 <= offset <= len(region) - size:
                return memoryview(region).cast("B")[offset:offset + size]
        raise ValueError("Transfer is outside owned guest spans")

    @contextmanager
    def _destination(self, address, length):
        self.buffers[address] = self._span(self.writable, address, length)
        try:
            yield
        finally:
            del self.buffers[address]

    def _present(self, width, height, pixels):
        if self.renderer is None:
            from graphics.check import build
            self.renderer = build(stdout=sys.stderr)
        with tempfile.TemporaryDirectory() as directory:
            payload = Path(directory) / "application.rgba"
            payload.write_bytes(struct.pack("<II", width, height) + pixels)
            run = subprocess.run([self.renderer, directory, "on", str(self.gpu), "rgba-present"],
                                 capture_output=True, text=True, timeout=60)
        lines = run.stdout.splitlines()
        expected = f"application_image\t{width}\t{height}\t{len(pixels)}"
        if run.returncode or expected not in lines or "validation_errors\t0" not in lines:
            raise RuntimeError(run.stderr.strip()[:2000] or "Application Vulkan presentation failed")
        self.report("application_presented", width=width, height=height, gpu=self.gpu, validation_errors=0)

    def invoke(self, operation, a, b, c, d):
        def fail(status, reason):
            self.report("application_service_error", api=OPERATIONS.get(operation, operation),
                        hresult=status, reason=reason)
            return status

        if operation not in OPERATIONS:
            return fail(E_NOTIMPL, "Unsupported application operation")
        if operation in (OPEN_ASSET, READ_ASSET, CLOSE_ASSET) and self.assets is None:
            return fail(E_NOTIMPL, "No read-only asset mount")
        if operation in (PRESENT_RGBA, PRESENT_D3D12_RGBA) and self.gpu is None:
            return fail(E_NOTIMPL, "No Vulkan presentation device selected")
        if operation == PRESENT_D3D12_RGBA and self.d3d12 is None:
            return fail(E_NOTIMPL, "No D3D12 application profile selected")
        try:
            if operation == OPEN_ASSET and 0 < b <= 1024 and not c and not d:
                path = bytes(self._span(self.readable, a, b)).decode("utf-8")
                handle = self.assets.open(path)
                self.sources[handle] = self.assets.storage_source(handle)
                return handle
            if operation == READ_ASSET and a in self.sources and b < 1 << 63:
                with self._destination(c, d):
                    self.queue.enqueue_request(REQUEST.pack(0, c, 0, d, a, b, d, 0, 0, 0))
                    status = self.queue.enqueue_status()
                    self.queue.submit()
                return fail(status.hresult, status.detail) if status.hresult else 0
            if operation == CLOSE_ASSET and a in self.sources and not (b or c or d):
                self.assets.close(a)
                del self.sources[a]
                return 0
            if operation == CREATE_RGBA and 1 <= b <= 2048 and 1 <= c <= 2048 and not d:
                pixels = bytes(self._span(self.readable, a, b * c * 4))
                return TEXTURE_HANDLE + self.graphics.upload_rgba(b, c, pixels)
            if operation == PRESENT_D3D12_RGBA:
                self._present(b, c, self.d3d12.snapshot_rgba(a, b, c, d))
                return 0
            if operation in (PRESENT_RGBA, RELEASE_RGBA) and a > TEXTURE_HANDLE and not (b or c or d):
                if operation == PRESENT_RGBA:
                    self._present(*self.graphics.rgba(a - TEXTURE_HANDLE))
                else:
                    self.graphics.release(a - TEXTURE_HANDLE)
                return 0
        except FileNotFoundError as error:
            return fail(0x80070002, str(error))
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            return fail(E_INVALIDDATA, str(error))
        except ValueError as error:
            return fail(E_INVALIDARG, str(error))
        return fail(E_INVALIDARG, "Invalid application operation arguments or handle")
