"""Straight-line RDNA2 scalar lowering for a synthetic Vulkan reference shader.

Encodings follow AMD's RDNA 2 ISA manual, SOP1/SOP2/SOPP.
"""
import struct


class UnsupportedInstruction(ValueError):
    pass


def lower(code, *, output="s0"):
    """Lower initialized SGPR operations and return GLSL statements."""
    if not code or len(code) % 4 or len(code) > 65536:
        raise ValueError("Invalid RDNA2 scalar program size")
    words = iter(enumerate(v for (v,) in struct.iter_unpack("<I", code)))
    initialized = set()
    vectors = set()
    statements = []
    carry_written = False
    scratch_written = False
    if output not in ("s0", "v0"):
        raise ValueError("Unsupported probe output")
    for index, word in words:
        if word & 0xffff0000 == 0xd5800000:  # V_NOP, VOP3 encoding
            extension = next(words, None)
            if extension is None:
                raise UnsupportedInstruction("Truncated VOP3 NOP")
            literal = any((extension[1] >> shift) & 511 == 255 for shift in (0, 9, 18))
            if literal and next(words, None) is None:
                raise UnsupportedInstruction("Truncated VOP3 NOP literal")
            continue
        if word & 0xfffffffc == 0xbfa00000:  # S_INST_PREFETCH
            # The source GPU's instruction-cache mode has no shader-visible result.
            continue
        if word == 0xbf810000:  # S_ENDPGM
            if 0 not in (initialized if output == "s0" else vectors) or next(words, None) is not None:
                raise UnsupportedInstruction(f"Expected {output} output and a final S_ENDPGM")
            return statements

        def source(selector):
            if selector in initialized:
                return f"s{selector}"
            if 128 <= selector <= 192:
                return f"{selector - 128}u"
            if 193 <= selector <= 208:
                return f"0x{(192 - selector) & 0xffffffff:08x}u"
            if selector == 253 and carry_written:
                return "scc"
            if selector == 255:
                value = next(words, None)
                if value is None:
                    raise UnsupportedInstruction("Truncated RDNA2 literal")
                return f"0x{value[1]:08x}u"
            raise UnsupportedInstruction(f"Unsupported or uninitialized scalar source at dword {index}")

        if word == 0xba80f814:  # S_SETREG_IMM32_B32 flat scratch low, offset 0, width 32
            literal = source(255)
            declaration = "" if scratch_written else "uint "
            statements.append(f"{declaration}flat_scratch_low = {literal};")
            scratch_written = True
            continue

        opcode = word & 0xfe000000
        if word & 0xfe01fe00 == 0x7e000200 or opcode in (0x34000000, 0x36000000):
            # V_MOV_B32, V_LSHLREV_B32, V_AND_B32. This subset leaves EXEC unchanged.
            destination = (word >> 17) & 255
            selector = word & 511
            if selector >= 256:
                register = selector - 256
                if register not in vectors:
                    raise UnsupportedInstruction(f"Uninitialized vector source at dword {index}")
                value = f"v{register}"
            else:
                value = source(selector)
            if opcode in (0x34000000, 0x36000000):
                operand = (word >> 9) & 255
                if operand not in vectors:
                    raise UnsupportedInstruction(f"Uninitialized vector source at dword {index}")
                value = (f"(v{operand} << ({value} & 31u))" if opcode == 0x34000000
                         else f"(v{operand} & {value})")
            declaration = "" if destination in vectors else "uint "
            statements.append(f"{declaration}v{destination} = {value};")
            vectors.add(destination)
            continue

        destination = (word >> 16) & 127
        if destination > 105:
            raise UnsupportedInstruction(f"Unsupported scalar destination at dword {index}")
        declaration = "" if destination in initialized else "uint "
        if word & 0xff80ff00 == 0xbe800300:  # S_MOV_B32
            statements.append(f"{declaration}s{destination} = {source(word & 255)};")
        elif word & 0xff80ffff == 0xb900f814 and scratch_written:  # S_GETREG_B32, flat scratch low
            statements.append(f"{declaration}s{destination} = flat_scratch_low;")
        elif word & 0xff800000 == 0xb0000000:  # S_MOVK_I32
            value = ((word & 0xffff) ^ 0x8000) - 0x8000
            statements.append(f"{declaration}s{destination} = 0x{value & 0xffffffff:08x}u;")
        elif word & 0xff800000 == 0x80000000:  # S_ADD_U32
            lhs, rhs = word & 255, (word >> 8) & 255
            lhs_text = source(lhs)
            rhs_text = lhs_text if lhs == rhs == 255 else source(rhs)
            temporary = f"sum{index}"
            statements.append(f"uint {temporary} = {lhs_text} + {rhs_text};")
            carry_decl = "" if carry_written else "uint "
            statements.append(f"{carry_decl}scc = uint({temporary} < {lhs_text});")
            statements.append(f"{declaration}s{destination} = {temporary};")
            carry_written = True
        else:
            raise UnsupportedInstruction(f"Unsupported RDNA2 opcode 0x{word:08x} at dword {index}")
        initialized.add(destination)
    raise UnsupportedInstruction("Missing S_ENDPGM")


def probe_fragment(code, output="s0", texture_element=1):
    """Expose a synthetic register as a texture indexing parameter."""
    body = "\n".join("    " + line for line in lower(code, output=output))
    if texture_element not in (0, 1):
        raise ValueError("Unsupported probe texture element")
    return (
        "#version 450\n"
        "layout(location=0) out vec4 color;\n"
        "layout(set=0, binding=2) uniform texture2D referenceTextures[2];\n"
        "layout(set=1, binding=0) uniform sampler referenceSampler;\n"
        "void main() {\n"
        f"{body}\n"
        "    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;\n"
        f"    ivec2 texel = tile % int(max({output}, 1u));\n"
        f"    color = texture(sampler2D(referenceTextures[{texture_element}], referenceSampler), (vec2(texel) + 0.5) / 2.0);\n"
        "}\n"
    )
