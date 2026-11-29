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


def decode_readlane(stage, *, local_size, available_vgprs):
    """Decode the uniform one-operation program accepted by the compute probe."""
    if stage.shader_kind != COMPUTE_SHADER or stage.wave_size != 64 or local_size != (64, 1, 1):
        raise UnsupportedInstruction("Wave64 fallback requires a 64x1x1 compute workgroup")
    if len(stage.code) != 12:
        raise UnsupportedInstruction("Wave64 path does not lower arbitrary shader bodies")
    opcode, operands, end = unpack("<3I", stage.code)
    if opcode & 0xffffff00 != READLANE or operands >> 18 or end != ENDPGM:
        raise UnsupportedInstruction("Unsupported Wave64 instruction or modifier")
    destination = opcode & 255
    source = (operands & 511) - 256
    lane = (operands >> 9) - 128
    if not 0 <= destination <= 105 or source < 0 or source not in available_vgprs or not 0 <= lane < 64:
        raise UnsupportedInstruction("Unsupported Wave64 register or nonconstant lane")
    return ReadLane(destination, source, lane)
