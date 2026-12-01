"""Strict decoder for the initial SM5 vertex/fragment and root-constants profile."""
import os
from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile


class ShaderUnsupported(ValueError):
    pass


@dataclass
class DrawBindings:
    pipeline: int = 0
    root: int = 0
    target: int = 0
    topology: int = 0
    viewport: tuple = ()
    scissor: tuple = ()
    constants: list = field(default_factory=list)
    heaps: tuple = ()
    tables: dict = field(default_factory=dict)


def pipeline_inputs(data):
    """Accept only the implemented fixed-function state and return the three inputs."""
    u32 = lambda offset: struct.unpack_from("<I", data, offset)[0]
    if len(data) != 656:
        raise ValueError("Invalid D3D12 graphics PSO size")
    if (any(data[40:120]) or any(data[120:136]) or data[164] != 15 or u32(448) != 0xffffffff
            or struct.unpack_from("<11I", data, 452) != (3, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0)
            or u32(496) or u32(508) or any(data[552:572])
            or struct.unpack_from("<4I", data, 572)[:3] != (3, 1, 28)
            or any(data[584:616]) or struct.unpack_from("<III", data, 616) != (1, 0, 0)
            or any(data[632:652])):
        raise ShaderUnsupported("Graphics PSO requires triangle-list RGBA8, no input layout, blending or depth")
    return struct.unpack_from("<5Q", data)


def _words(data):
    if len(data) % 4:
        raise ValueError("DXBC word stream is misaligned")
    return tuple(word for word, in struct.iter_unpack("<I", data))


def _chunks(data):
    if len(data) < 36 or data[:4] != b"DXBC":
        raise ValueError("Expected a DXBC container")
    version, length, count = struct.unpack_from("<III", data, 20)
    table_end = 32 + count * 4
    if version != 1 or length != len(data) or not 1 <= count <= 32 or table_end > length:
        raise ValueError("Invalid DXBC header")
    result, spans = {}, []
    for offset, in struct.iter_unpack("<I", data[32:table_end]):
        if offset % 4 or not table_end <= offset <= length - 8:
            raise ValueError("Invalid DXBC chunk offset")
        tag, size = struct.unpack_from("<4sI", data, offset)
        end = offset + 8 + size
        if end > length or tag in result or any(offset < limit and start < end for start, limit in spans):
            raise ValueError("Overlapping, duplicate or truncated DXBC chunk")
        spans.append((offset, end))
        result[tag] = data[offset + 8:end]
    return result


def root_constants(data):
    chunks = _chunks(data)
    if set(chunks) != {b"RTS0"}:
        raise ShaderUnsupported("Expected a standalone serialized root signature")
    words = _words(chunks[b"RTS0"])
    if len(words) < 6:
        raise ValueError("Truncated root signature")
    version, count, offset, samplers, sampler_offset, flags = words[:6]
    if version not in (1, 2) or (count, offset, samplers, sampler_offset, flags) != (1, 24, 0, len(words) * 4, 0):
        raise ShaderUnsupported("Expected a v1.0 or v1.1 root signature with one root constant range")
    if len(words) != 12 or words[6:11] != (1, 0, 36, 0, 0):
        raise ShaderUnsupported("The root constants must occupy b0, space0, visible to both stages")
    dwords = words[11]
    if not 4 <= dwords <= 32 or dwords % 4:
        raise ShaderUnsupported("Expected 4 to 32 root constants in vec4 groups")
    return dwords


def root_layout(data):
    chunks = _chunks(data)
    words = _words(chunks[b"RTS0"]) if set(chunks) == {b"RTS0"} else ()
    if len(words) == 12:
        return root_constants(data), ()
    # Serialized v1.0 profile: b0 constants, then t0 and s0 pixel tables in space 0.
    v10 = len(words) == 32 and words[:1] == (1,)
    v11 = len(words) == 34 and words[:1] == (2,)
    flags = (0,) if v11 else ()
    if (not (v10 or v11)
            or words[1:17] != (3, 24, 0, len(words) * 4, 0, 1, 0, 60, 0, 5, 72, 0, 5,
                               104 if v11 else 100, 0, 0)
            or words[18:] != (1, 80, 0, 1, 0, 0, *flags, 0xffffffff,
                              1, 112 if v11 else 108, 3, 1, 0, 0, *flags, 0xffffffff)
            or not 4 <= words[17] <= 32 or words[17] % 4):
        raise ShaderUnsupported("Unsupported root constants or pixel descriptor tables")
    return words[17], (0, 1)


def _parse_stage(chunks, stage, vectors):
    code = chunks.get(b"SHEX") or chunks.get(b"SHDR")
    if code is None or b"DXIL" in chunks or (b"SHEX" in chunks and b"SHDR" in chunks):
        raise ShaderUnsupported("Expected one tokenized DXBC shader")
    words = _words(code)
    version = 0x10050 if stage == "vert" else 0x50
    if len(words) < 3 or words[:2] != (version, len(words)) or len(words) > 128:
        raise ShaderUnsupported("Expected a bounded Shader Model 5.0 program")
    instructions = []
    offset = 2
    while offset < len(words):
        token = words[offset]
        length = (token >> 24) & 0x7f
        if not length or token & 0x80000000 or length > len(words) - offset:
            raise ValueError("Invalid DXBC instruction length or extension")
        instructions.append((token & 0xffffff, words[offset + 1:offset + length]))
        offset += length
    if instructions[-1] != (0x3e, ()):
        raise ShaderUnsupported("Shader must end with a single RET")

    cb_modes = {0x59, 0x859}
    modes = set()
    output = None
    uses_vertex_id = False
    input_declared = False
    output_declared = False
    temporary_declared = False
    temporary_written = False
    for opcode, args in instructions[:-1]:
        if opcode == 0x86a and not args and output is None:
            continue  # refactoringAllowed
        if opcode in cb_modes and args == (0x208e46, 0, vectors) and not modes and output is None:
            modes.add(opcode)
            continue
        if stage == "vert" and opcode == 0x60 and args == (0x101012, 0, 6) and not input_declared:
            input_declared = True  # v0.x is SV_VertexID
            continue
        if (opcode, args) == ((0x67, (0x1020f2, 0, 1)) if stage == "vert" else (0x65, (0x1020f2, 0))) \
                and not output_declared:
            output_declared = True
            continue
        if stage == "vert" and (opcode, args) == (0x68, (1,)) and not temporary_declared:
            temporary_declared = True
            continue
        if (opcode, args) == (0x36, (0x100012, 0, 0x10100a, 0)) and input_declared and temporary_declared \
                and not temporary_written:
            temporary_written = True  # r0.x = v0.x
            continue
        if opcode == 0x36 and args[:2] == (0x1020f2, 0) and output_declared and output is None:
            source = args[2:]
            if 0x59 in modes and len(source) == 3 and source[:2] == (0x208e46, 0) and source[2] < vectors:
                output = f"root.values[{source[2]}]"
                continue
            if stage == "vert" and 0x859 in modes and temporary_written and source == (0x04208e46, 0, 0x10000a, 0):
                output = "root.values[gl_VertexIndex]"
                uses_vertex_id = True
                continue
        raise ShaderUnsupported(f"Unsupported {stage} opcode or operands ({opcode:#x})")
    if output is None:
        raise ShaderUnsupported("Shader does not write the declared output")
    declarations = f"layout(push_constant) uniform Root {{ vec4 values[{vectors}]; }} root;"
    if stage == "vert":
        body = f"void main() {{ gl_Position = {output}; gl_Position.y = -gl_Position.y; }}"
    else:
        body = f"layout(location=0) out vec4 target; void main() {{ target = {output}; }}"
    return f"#version 450\n{declarations}\n{body}\n", uses_vertex_id


def _tool(name):
    if tool := shutil.which(name):
        return tool
    if sdk := os.environ.get("VULKAN_SDK"):
        for folder in ("Bin", "bin"):
            candidate = Path(sdk) / folder / (name if os.name != "nt" else f"{name}.exe")
            if candidate.is_file():
                return str(candidate)
    raise RuntimeError(f"{name} is required for shader translation")


def serialize_root(read, address):
    """Translate the supported Win64 root description into DXC's versioned format."""
    version, count, parameters, samplers, _, flags = struct.unpack("<I4xI4xQI4xQI4x", read(address, 48))
    if version not in (1, 2) or count not in (1, 3) or samplers or flags:
        raise ShaderUnsupported("Root version, count, static samplers or flags are unsupported")
    params = bytes(read(parameters, count * 32))
    kind, register, space, dwords, visibility = struct.unpack_from("<I4x3I4xI", params)
    if (kind, register, space, visibility) != (1, 0, 0, 0) or not 4 <= dwords <= 32 or dwords % 4:
        raise ShaderUnsupported("Expected b0 constants in space0 with all-stage visibility")
    clauses = [f"RootConstants(num32BitConstants={dwords},b0)"]
    for index, expected, declaration in ((1, 0, "SRV(t0)"), (2, 3, "Sampler(s0)"))[:count - 1]:
        kind, ranges, pointer, visibility = struct.unpack_from("<I4xI4xQI", params, index * 32)
        if (kind, ranges, visibility) != (0, 1, 5):
            raise ShaderUnsupported("Expected one range per pixel descriptor table")
        words = _words(read(pointer, 24 if version == 2 else 20))
        if words[:-1] != (expected, 1, 0, 0, *((0,) if version == 2 else ())) or words[-1] != 0xffffffff:
            raise ShaderUnsupported("Descriptor range, flags or table offset are unsupported")
        clauses.append(f"DescriptorTable({declaration},visibility=SHADER_VISIBILITY_PIXEL)")
    with tempfile.TemporaryDirectory(prefix="riko-dx-root-") as directory:
        source = Path(directory) / "signature.hlsl"
        target = source.with_suffix(".dxbc")
        source.write_text('#define Root "' + ",".join(clauses) + '"\n', encoding="ascii")
        _shader_tool([_tool("dxc"), "-T", f"rootsig_1_{version - 1}", "-E", "Root", "-Fo", target, source])
        result = target.read_bytes()
    if root_layout(result) != (dwords, (0, 1) if count == 3 else ()):
        raise RuntimeError("DXC returned a different root layout")
    return result


def _shader_tool(command, source=None):
    result = subprocess.run(command, input=source, encoding="utf-8", errors="replace",
                            capture_output=True, timeout=15)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip()[:1000] or "Shader tool failed")


def validate_root_module(code, stage, path, *, fixed_io=False, sampled=False):
    if not 20 <= len(code) <= 1 << 20 or len(code) % 4 or code[:4] != b"\x03\x02\x23\x07":
        raise ShaderUnsupported("Invalid Vulkan module size or magic")
    path.write_bytes(code)
    _shader_tool([_tool("spirv-val"), "--target-env", "vulkan1.0", path])
    words = _words(code)
    offset, entries, resources, locations, capabilities = 5, [], [], [], []
    decorations, pointers, kinds = {}, {}, {}
    descriptors = {}
    while offset < len(words):
        opcode, length = words[offset] & 0xffff, words[offset] >> 16
        operands = words[offset + 1:offset + length]
        if opcode == 15:  # OpEntryPoint
            name = struct.pack(f"<{length - 3}I", *operands[2:]).split(b"\0", 1)[0]
            entries.append((operands[0], name))
        if opcode == 17:  # OpCapability
            capabilities.append(operands[0])
        if opcode == 59 and operands[2] in (0, 2, 9, 12):
            resources.append(operands[2])
            if operands[2] == 0:
                descriptors[operands[1]] = operands[0]
        if opcode == 26 or (opcode == 25 and operands[2:] == (1, 0, 0, 0, 1, 0)):
            kinds[operands[0]] = opcode
        if opcode == 32:  # OpTypePointer
            pointers[operands[0]] = operands[2]
        if opcode == 71 and operands[1] in (33, 34):
            decorations.setdefault(operands[0], {})[operands[1]] = operands[2]
        if opcode == 71 and operands[1] == 30:
            locations.append(operands[2])
        offset += length
    if entries != [(stage, b"main")]:
        raise ShaderUnsupported("Expected one main entry point for the requested stage")
    if sampled:
        bindings = sorted((values.get(34, -1), values.get(33, -1),
                           kinds.get(pointers.get(descriptors.get(identifier)), -1))
                          for identifier, values in decorations.items())
        if stage != 4 or sorted(resources) != [0, 0, 9] or bindings != [(0, 0, 25), (1, 0, 26)]:
            raise ShaderUnsupported("Expected one sampled image and one sampler in the fixed t0/s0 layout")
    elif resources != [9] or decorations:
        raise ShaderUnsupported("Expected one push-constant block without descriptor sets")
    if fixed_io and (capabilities != [1] or locations != ([0] if stage == 4 else [])):
        raise ShaderUnsupported("Expected core shaders with no vertex attributes and one fragment output at location zero")


def _dxil_glsl(source, stage, dwords):
    # The current PSO maps a single b0 root range and has no descriptor set layouts.
    block = re.search(r"layout\(push_constant,\s*std430\)\s+uniform\s+\w+\s*\{([^{}]*)\}", source)
    if not block or not source.startswith("#version 460\n") or "_riko_dxil_entry" in source:
        raise ShaderUnsupported("Unexpected dxil-spirv GLSL interface")
    members = block[1].split(";")
    declarations = [member.strip() for member in members[:-1]]
    array = re.fullmatch(r"uint\s+\w+\[(\d+)\]", declarations[0]) if len(declarations) == 1 else None
    if members[-1].strip() or not (
        (array and int(array[1]) == dwords)
        or (len(declarations) == dwords and all(re.fullmatch(r"uint\s+\w+", decl) for decl in declarations))
    ):
        raise ShaderUnsupported("DXIL root-constant block does not match the D3D12 range")
    if stage == "vert":
        # This profile rejects nonzero firstVertex, so Vulkan's BaseVertex is zero.
        source = re.sub(r"\bgl_BaseVertex\b", "0", source)
        source = source.replace("#version 460\n", "#version 460\n#define main _riko_dxil_entry\n", 1)
        source += "\n#undef main\nvoid main() { _riko_dxil_entry(); gl_Position.y = -gl_Position.y; }\n"
    return source


def _compile_dxil(converter, data, stage, dwords, sampled):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        bytecode, glsl, output = (folder / name for name in ("shader.dxil", "shader.glsl", "shader.spv"))
        bytecode.write_bytes(data)
        _shader_tool([converter, bytecode, "--root-constant", "0", "0", "0", str(dwords),
                      "--no-bda", "--validate", "--glsl", "--output", glsl])
        if not glsl.is_file() or not 1 <= glsl.stat().st_size <= 1 << 20:
            raise ShaderUnsupported("Invalid dxil-spirv GLSL output size")
        source = _dxil_glsl(glsl.read_text(encoding="utf-8"), stage, dwords)
        if sampled:
            source, count = re.subn(r"(layout\(set\s*=\s*)0(,\s*binding\s*=\s*0\)\s*uniform\s+sampler\s+\w+\s*;)",
                                   r"\g<1>1\2", source)
            if count != 1:
                raise ShaderUnsupported("DXIL requires exactly one s0 sampler")
        _shader_tool([_tool("glslc"), "--target-env=vulkan1.0", f"-fshader-stage={stage}", "-o", output, "-"], source)
        code = output.read_bytes()
        validate_root_module(code, 0 if stage == "vert" else 4, output, fixed_io=True, sampled=sampled)
    return code


def compile_stage(data, stage, dwords, *, dxil_spirv=None, sampled=False):
    if stage not in ("vert", "frag") or not 4 <= dwords <= 32 or dwords % 4 or len(data) > 8192:
        raise ShaderUnsupported("Shader stage, root constants or bytecode size exceed the D3D12 profile")
    chunks = _chunks(data)
    if b"DXIL" in chunks:
        if not dxil_spirv or b"SHEX" in chunks or b"SHDR" in chunks:
            raise ShaderUnsupported("DXIL requires the optional dxil-spirv host tool and one bytecode format")
        program = chunks[b"DXIL"]
        expected_kind = 1 if stage == "vert" else 0
        if (len(program) < 24 or program[8:12] != b"DXIL"
                or int.from_bytes(program[2:4], "little") != expected_kind):
            raise ShaderUnsupported("DXIL program kind does not match the pipeline stage")
        return _compile_dxil(dxil_spirv, data, stage, dwords, sampled), False, "dxil"
    if sampled:
        raise ShaderUnsupported("The sampled pixel profile requires DXIL")
    source, uses_vertex_id = _parse_stage(chunks, stage, dwords // 4)
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "shader.spv"
        for command, payload in (
            ([_tool("glslc"), "--target-env=vulkan1.0", f"-fshader-stage={stage}", "-o", output, "-"], source),
            ([_tool("spirv-val"), "--target-env", "vulkan1.0", output], None),
        ):
            _shader_tool(command, payload)
        return output.read_bytes(), uses_vertex_id, "dxbc-sm5"
