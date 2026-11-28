"""Straight-line RDNA2 scalar lowering for a synthetic Vulkan reference shader.

Encodings follow AMD's RDNA 2 ISA manual, SOP1/SOP2/SOPP.
"""
import struct


class UnsupportedInstruction(ValueError):
    pass


def lower(code):
    """Lower initialized SGPR operations and return GLSL statements."""
    if not code or len(code) % 4 or len(code) > 65536:
        raise ValueError("Invalid RDNA2 scalar program size")
    words = iter(enumerate(v for (v,) in struct.iter_unpack("<I", code)))
    initialized = set()
    statements = []
    carry_written = False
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
            if 0 not in initialized or next(words, None) is not None:
                raise UnsupportedInstruction("Expected s0 output and a final S_ENDPGM")
            return statements

        destination = (word >> 16) & 127
        if destination > 105:
            raise UnsupportedInstruction(f"Unsupported scalar destination at dword {index}")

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

        declaration = "" if destination in initialized else "uint "
        if word & 0xff80ff00 == 0xbe800300:  # S_MOV_B32
            statements.append(f"{declaration}s{destination} = {source(word & 255)};")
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


def probe_fragment(code):
    """Expose synthetic s0 as a texture indexing parameter in the reference scene."""
    body = "\n".join("    " + line for line in lower(code))
    return (
        "#version 450\n"
        "layout(location=0) out vec4 color;\n"
        "layout(set=0, binding=3) uniform texture2D referenceTexture;\n"
        "layout(set=0, binding=7) uniform sampler referenceSampler;\n"
        "void main() {\n"
        f"{body}\n"
        "    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;\n"
        "    ivec2 texel = tile % int(max(s0, 1u));\n"
        "    color = texture(sampler2D(referenceTexture, referenceSampler), (vec2(texel) + 0.5) / 2.0);\n"
        "}\n"
    )
