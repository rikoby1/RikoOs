# Restore and build RikoOS Native

## Source checkout

```sh
git clone https://github.com/rikoby1/RikoOs.git RikoOS-Native
cd RikoOS-Native
```

The public checkout contains the MIT project source and original synthetic fixtures. A source-only restore needs no game data or console binaries. To restore the same public tree offline, replace the GitHub URL in the clone command with the absolute path to the public Git bundle.

## Debian 13 x86-64

In a Debian 13 shell, install the OS-packaged toolchain and graphics dependencies.

```sh
sudo apt-get update
sudo apt-get install git python3 python3-tk rustc cargo build-essential cmake ninja-build pkg-config \
  libvulkan-dev mesa-vulkan-drivers vulkan-validationlayers glslc spirv-tools libx11-dev \
  g++-mingw-w64-x86-64 binutils-mingw-w64-x86-64
python3 -m unittest discover -s tests -v
python3 -m runtime.check_native_gateway -v
cmake -S graphics -B graphics/build/compiled-linux -DCMAKE_BUILD_TYPE=Release
cmake --build graphics/build/compiled-linux --parallel 2
python3 -m graphics.check_integration
python3 -m unittest discover -s probe -v
```

Use the distribution's Vulkan ICD for the target GPU. An active X11 or Xwayland session is required for presentation. With it, run `python3 -m runtime.launch verify --gpu 0`. Adjust the GPU index to match enumeration. For the independent Scarlett test, put a native Linux `dxc` on PATH and run `python3 -m runtime.check_scarlett_application --gpu 0`. The optional GUI tests use Tk. The ISO recipe lives in [os/README.md](os/README.md).

## Windows x64 development host

Install Git, x64 Python 3.10+, Rust MSVC x64 (1.85+), Visual Studio Build Tools with Desktop Development with C++ and Windows SDK, and a Vulkan SDK with `glslc`, `spirv-val` and validation layers. Use a current driver for the GPU. Open a Developer PowerShell configured for x64. A full Vulkan SDK install also provides `dxc.exe`. This host is for development verification of synthetic applications.

```powershell
$env:RIKO_NATIVE_BUILD_DIR = Join-Path $PWD 'build/restore-windows/native'
$env:RIKO_GPU_BUILD_DIR = Join-Path $PWD 'build/restore-windows/graphics'
python -m unittest discover -s tests -v
python -m runtime.check_native_gateway -v
python -m graphics.check_integration
python -m unittest discover -s probe -v
```

Run the commands sequentially. The integration command configures and builds the CMake renderer and native backend. Keep Linux and Windows build paths distinct. The standalone Scarlett test uses `python -m runtime.check_scarlett_application --compiler cl.exe --gpu 0` from the same shell with `dxc` available. The recovery baseline was built with Python 3.14.7, Rust 1.100.0, MSVC 19.51 and Vulkan SDK 1.4.363.0, whose DXC identifies as 1.9.0.5512 (`01b62ad47`).

## Optional source revisions

These dependencies are acquired separately. The base fixture commands above build without them. Preserve upstream notices when building or redistributing optional components. [License and provenance](LICENSES.md)

| Component | Upstream Git | Recorded revision |
| --- | --- | --- |
| dxil-spirv | [HansKristian-Work/dxil-spirv](https://github.com/HansKristian-Work/dxil-spirv.git) | `4096eb8d2872922951ec7bf6ceca7a8e74032e19` |
| dxbc-spirv CLI | [doitsujin/dxbc-spirv](https://github.com/doitsujin/dxbc-spirv.git) | `ffb2ce3d07acbeebcc0599a6de97c6972a5cea4e` |
| AMD IsaDecoder | [GPUOpen-Tools/isa_spec_manager](https://github.com/GPUOpen-Tools/isa_spec_manager.git) | `720736542c7177de7e7970dec53d6a4a72cfef52` |
| Mesa AMD addrlib | [Mesa](https://gitlab.freedesktop.org/mesa/mesa.git) | `fe06c784531ec3c4eef39465c43953215a8bf769` |
| Microsoft DirectStorage GDeflate | [Microsoft/DirectStorage](https://github.com/microsoft/DirectStorage.git) | `9352da00f98764ac9f2768e424dacc2cac7cd66d` |
| libdeflate, GDeflate branch | [NVIDIA/libdeflate](https://github.com/NVIDIA/libdeflate.git) | `8ba9502fb30d2bf728592d121f0d402e40c8cb05` |
| Vulkan Memory Allocator | [GPUOpen VulkanMemoryAllocator](https://github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator.git) | `0f1a757da579831283413295cc7f3b47eb521c77` |
| bcpack-rs | [Ahmet-Dedeler/bcpack-rs](https://github.com/Ahmet-Dedeler/bcpack-rs.git) | `c23cf5cef7e4aa94f505734a76ebb25c42dc5621` |
| Strata, standalone evaluation | [HyperExtendedReality/strata](https://github.com/HyperExtendedReality/strata.git) | `380c23b460748361e67225f0619d8719dea0c00b` |
| DXC, separately installed host tool | [Microsoft/DirectXShaderCompiler](https://github.com/microsoft/DirectXShaderCompiler.git) | Installed SDK build 1.9.0.5512, `01b62ad47` |

Clone each needed repository into a sibling folder, check out the listed revision, and initialize submodules **after** checkout. In the DirectStorage checkout initialize only `GDeflate/3rdparty/libdeflate` for this project. An optional sparse Mesa checkout needs `src/amd/addrlib`. The DXIL tree's locked DXBC/ SPIRV-Cross/ SPIRV-Tools/ SPIRV-Headers submodule hashes are recorded in the approved [reuse notes](REUSE_PLAN.md#yerel-upstream-derleme-ve-runtime-doğrulaması). The exact external AMD ISA ZIP used previously had SHA-256 `82404f1126761b7877595b622afa7e1f311f2f41e89a3abe9aaf8ad045c082e2`. Record the version and checksum when using another vendor download.

```sh
# From the RikoOS checkout and after checking out the listed dependencies.
git -C ../dxil-spirv submodule update --init --recursive
git -C ../DirectStorage submodule update --init --recursive GDeflate/3rdparty/libdeflate
cmake -S ../dxil-spirv -B build/dxil -DCMAKE_BUILD_TYPE=Release \
  -DDXIL_SPIRV_CLI=ON -DDXIL_SPIRV_NATIVE_LLVM=OFF
cmake --build build/dxil --parallel 2 --target dxil-spirv dxil-spirv-c-shared
cmake -S graphics -B graphics/build/optional -DCMAKE_BUILD_TYPE=Release \
  -DRIKO_VMA_INCLUDE_DIR="$PWD/../VulkanMemoryAllocator/include" \
  -DRIKO_AMD_ISA_SOURCE="$PWD/../isa_spec_manager" \
  -DRIKO_MESA_ADDRLIB_SOURCE="$PWD/../mesa-addrlib/src/amd/addrlib" \
  -DRIKO_DIRECTSTORAGE_SOURCE="$PWD/../DirectStorage"
cmake --build graphics/build/optional --parallel 2
python3 -m graphics.build_bcpack --source ../bcpack-rs
python3 -m graphics.check_gdeflate --source ../DirectStorage
```

For the separate DXBC CLI, initialize its submodules and build with `meson setup build/dxbc ../dxbc-spirv -Dbuildtype=release -Denable_tools=true -Denable_sm3=false`, then `meson compile -C build/dxbc dxbc_compiler`. For the DXIL descriptor fixture use `python3 -m graphics.check_dxil_descriptors --dxil-source ../dxil-spirv --dxil-library PATH_TO_BUILT_C_API_LIBRARY`. For AMD validation use `python3 -m graphics.check_rdna2 --amd-isa-source ../isa_spec_manager --amd-isa-archive PATH_TO_AMD_ISA_ZIP`. The BCPack and Strata commands may fetch their Rust dependencies. Strata's standalone GPL output is a separate evaluation artifact. [Upstream terms](LICENSES.md)
