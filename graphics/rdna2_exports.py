"""Decode the GFX10 EXP format and lower a bounded position export."""
from dataclasses import dataclass
import struct

from .rdna2_scalar import UnsupportedInstruction

EXP_TAG = 0xf8000000
EXP_TAG_MASK = 0xfc000000
POSITION0 = 12
PRIMITIVE = 20
PARAMETER0 = 32


@dataclass(frozen=True)
class Export:
    target: int
    enable: int
    registers: tuple[int, int, int, int]
    compressed: bool
    done: bool
    valid_mask: bool


def decode_export(word, operands):
    if word & EXP_TAG_MASK != EXP_TAG or word & 0x03ffe000:
        raise UnsupportedInstruction("Unknown GFX10 export encoding")
    return Export((word >> 4) & 63, word & 15, tuple((operands >> shift) & 255 for shift in range(0, 32, 8)),
                  bool(word & 0x400), bool(word & 0x800), bool(word & 0x1000))


def position_expression(stage, available_vgprs):
    """Build an expression for one uncompressed POS0 with explicit VGPR inputs."""
    if stage.shader_kind not in (1, 13) or len(stage.code) != 12:
        raise UnsupportedInstruction("Expected a vertex or mesh position export probe")
    first, second, end = struct.unpack("<3I", stage.code)
    if end != 0xbf810000:
        raise UnsupportedInstruction("Expected S_ENDPGM after position export")
    return lower_position(decode_export(first, second), available_vgprs)


def lower_position(exp, available_vgprs):
    if (exp.target != POSITION0 or exp.enable != 15 or not exp.done or exp.compressed
            or exp.valid_mask or any(reg not in available_vgprs for reg in exp.registers)):
        raise UnsupportedInstruction("Unsupported position export or input register")
    values = ", ".join(available_vgprs[reg] for reg in exp.registers)
    return f"uintBitsToFloat(uvec4({values}))"


def candidate_exports(code):
    """Inspect possible EXP words near the last ENDPGM marker.

    Native spans can include literal and metadata words. This is a triage pass
    and does not establish instruction boundaries or program eligibility.
    """
    endpgm = b"\x00\x00\x81\xbf"
    end = code.rfind(endpgm)
    while end >= 0 and end % 4:
        end = code.rfind(endpgm, 0, end)
    if end < 0:
        return ()
    result = []
    for index in range(max(0, end - 256), end - 4, 4):
        word, operands = struct.unpack_from("<II", code, index)
        if word & EXP_TAG_MASK == EXP_TAG and not word & 0x03ffe000:
            result.append(decode_export(word, operands))
    return tuple(result)
