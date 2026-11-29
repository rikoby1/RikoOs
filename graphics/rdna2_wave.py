"""Strict RDNA2 V_READLANE decode for the initial uniform Wave64 compute path."""
from dataclasses import dataclass
from struct import unpack

from .rdna2_scalar import UnsupportedInstruction

COMPUTE_SHADER = 5
READLANE = 0xd7600000    # RDNA2 VOP3 with opcode 864 and no modifiers.
ENDPGM = 0xbf810000


@dataclass(frozen=True)
class ReadLane:
    destination: int
    source: int
    lane: int


def _decode_program(stage, *, local_size, available_vgprs, counts):
    if stage.shader_kind != COMPUTE_SHADER or stage.wave_size != 64 or local_size != (64, 1, 1):
        raise UnsupportedInstruction("Wave64 fallback requires a 64x1x1 compute workgroup")
    if len(stage.code) not in tuple(8 * count + 4 for count in counts):
        raise UnsupportedInstruction("Wave64 path does not lower arbitrary shader bodies")
    words = unpack(f"<{len(stage.code) // 4}I", stage.code)
    if words[-1] != ENDPGM:
        raise UnsupportedInstruction("Wave64 program must end with S_ENDPGM")
    return tuple(_decode_readlane(opcode, operands, available_vgprs)
                 for opcode, operands in zip(words[0:-1:2], words[1:-1:2]))


def decode_readlane(stage, *, local_size, available_vgprs):
    """Decode the uniform one-operation program accepted by the compute probe."""
    instruction, = _decode_program(stage, local_size=local_size, available_vgprs=available_vgprs, counts=(1,))
    return instruction


def _decode_readlane(opcode, operands, available_vgprs):
    if opcode & 0xffffff00 != READLANE or operands >> 18:
        raise UnsupportedInstruction("Unsupported Wave64 instruction or modifier")
    destination = opcode & 255
    source = (operands & 511) - 256
    lane = (operands >> 9) - 128
    if not 0 <= destination <= 105 or source < 0 or source not in available_vgprs or not 0 <= lane < 64:
        raise UnsupportedInstruction("Unsupported Wave64 register or nonconstant lane")
    return ReadLane(destination, source, lane)


def lower_indirect_gate(stage):
    """Adapt the supported XDAT readlane program to a storage-backed draw buffer."""
    operations = _decode_program(stage, local_size=(64, 1, 1), available_vgprs={0, 1}, counts=(1, 2))
    if len({op.destination for op in operations}) != len(operations):
        raise UnsupportedInstruction("The indirect gate requires distinct scalar outputs")
    reads = "\n".join(f"    uint s{op.destination} = wave64_readlane(v{op.source}, {op.lane}u);"
                      for op in operations)
    mask = " & ".join(f"s{op.destination}" for op in operations)
    return f"""#version 450
#extension GL_GOOGLE_include_directive : require
#include "wave64.glsl"
layout(local_size_x = 64) in;
layout(set = 0, binding = 0, std430) buffer Commands {{
    uvec4 draws[];
}} commands;

void main() {{
    uint v0 = uint(gl_LocalInvocationIndex == 47u);
    uint v1 = uint(gl_LocalInvocationIndex == 15u);
{reads}
    if (gl_LocalInvocationIndex == 0u) {{
        for (int draw = 0; draw < commands.draws.length(); ++draw)
            commands.draws[draw].x *= ({mask});
    }}
}}
"""
