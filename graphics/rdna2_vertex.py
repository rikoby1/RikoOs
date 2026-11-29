"""Translate a straight-line RDNA2 vertex program with explicit input bindings."""
import struct

from .rdna2_exports import EXP_TAG, EXP_TAG_MASK, PARAMETER0, POSITION0, decode_export
from .rdna2_scalar import UnsupportedInstruction

FLOAT_CONSTANTS = (0.5, -0.5, 1.0, -1.0, 2.0, -2.0, 4.0, -4.0)


def lower_vertex(stage):
    """Bind VGPR0 to VertexIndex and translate a resource-free program's entry."""
    if stage.shader_kind != 1 or not 0 < len(stage.code) <= 65536 or len(stage.code) % 4:
        raise UnsupportedInstruction("Expected an aligned vertex program")
    words = iter(word for (word,) in struct.iter_unpack("<I", stage.code))
    registers = {0}
    exports = set()
    lines = ["uint v0 = uint(gl_VertexIndex);"]

    def operand():
        word = next(words, None)
        if word is None:
            raise UnsupportedInstruction("Truncated RDNA2 shader instruction")
        return word

    def vgpr(reg):
        if reg not in registers:
            raise UnsupportedInstruction("Unbound vertex input VGPR")
        return f"v{reg}"

    def source(selector):
        if selector >= 256:
            return vgpr(selector - 256)
        if 128 <= selector <= 192:
            return f"{selector - 128}u"
        if 193 <= selector <= 208:
            return f"uint({192 - selector})"
        if 240 <= selector < 248:
            return f"floatBitsToUint({FLOAT_CONSTANTS[selector - 240]})"
        if selector == 255:
            return f"{operand():#010x}u"
        raise UnsupportedInstruction("Unsupported vertex input or scalar selector")

    def assign(dst, expression):
        declaration = "" if dst in registers else "uint "
        lines.append(f"{declaration}v{dst} = {expression};")
        registers.add(dst)

    for word in words:
        if word == 0xbf810000:  # First reachable ENDPGM in this branch-free subset.
            if exports != {POSITION0, PARAMETER0}:
                raise UnsupportedInstruction("Expected complete position and parameter exports")
            return "#version 450\nlayout(location=0) out vec4 parameter0;\nvoid main() {\n    " + (
                "\n    ".join(lines) + "\n}\n"
            )
        if word & 0xffff0000 == 0xd5800000:  # V_NOP, with its optional literal.
            extra = operand()
            if any((extra >> shift) & 511 == 255 for shift in (0, 9, 18)):
                operand()
            continue
        if word & 0xfffffffc == 0xbfa00000 or word == 0xbf8cff0f:
            # Instruction prefetch and export wait. All outputs are published at exit.
            continue
        op2 = word & 0xfe000000
        if op2 in (0x34000000, 0x36000000):
            lhs = source(word & 511)
            rhs = vgpr((word >> 9) & 255)
            result = f"{rhs} << ({lhs} & 31u)" if op2 == 0x34000000 else f"{lhs} & {rhs}"
            assign((word >> 17) & 255, result)
        elif word & 0xfe01fe00 in (0x7e000200, 0x7e002200):
            value = source(word & 511)
            if word & 0xfe01fe00 == 0x7e002200:  # V_CVT_F32_UBYTE0.
                value = f"floatBitsToUint(float({value} & 255u))"
            assign((word >> 17) & 255, value)
        elif word & 0xffffff00 == 0xd54b0000:  # V_FMA_F32 with no modifiers.
            extra = operand()
            if extra >> 27 or any((extra >> shift) & 511 == 255 for shift in (0, 9, 18)):
                raise UnsupportedInstruction("Unsupported FMA modifier or literal")
            args = ", ".join(f"uintBitsToFloat({source((extra >> n) & 511)})" for n in (0, 9, 18))
            assign(word & 255, f"floatBitsToUint(fma({args}))")
        elif word & EXP_TAG_MASK == EXP_TAG:
            item = decode_export(word, operand())
            target = item.target
            if (target not in (POSITION0, PARAMETER0) or target in exports or item.enable != 15
                    or item.compressed or item.valid_mask or item.done != (target == POSITION0)):
                raise UnsupportedInstruction("Unsupported vertex export target or mask")
            exports.add(target)
            name = "gl_Position" if target == POSITION0 else "parameter0"
            values = ", ".join(vgpr(reg) for reg in item.registers)
            lines.append(f"{name} = uintBitsToFloat(uvec4({values}));")
        else:
            raise UnsupportedInstruction(f"Unsupported vertex encoding {word:#010x}")
    raise UnsupportedInstruction("Vertex program ended without ENDPGM")
