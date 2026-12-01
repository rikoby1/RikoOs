"""RDNA2 scalar and forward conditional lowering for a synthetic Vulkan reference shader.

Encodings follow AMD's RDNA 2 ISA manual, SOP1/SOP2/SOPC/SOPP.
"""
import struct


# SOP2 bitwise instructions write SCC from the nonzero result.
BITWISE_SOP2 = {
    0x87000000: "{lhs} & {rhs}",  # S_AND_B32
    0x88000000: "{lhs} | {rhs}",  # S_OR_B32
    0x89000000: "{lhs} ^ {rhs}",  # S_XOR_B32
    0x8a000000: "{lhs} & ~({rhs})",  # S_ANDN2_B32
    0x8b000000: "{lhs} | ~({rhs})",  # S_ORN2_B32
    0x8c000000: "~({lhs} & {rhs})",  # S_NAND_B32
    0x8d000000: "~({lhs} | {rhs})",  # S_NOR_B32
    0x8e000000: "~({lhs} ^ {rhs})",  # S_XNOR_B32
    0x8f000000: "{lhs} << ({rhs} & 31u)",  # S_LSHL_B32
    0x90000000: "{lhs} >> ({rhs} & 31u)",  # S_LSHR_B32
    0x91000000: "uint(int({lhs}) >> ({rhs} & 31u))",  # S_ASHR_I32
}
# SCC is set when the first operand wins a strict comparison. A tie clears it.
MINMAX_SOP2 = {
    0x83000000: ("<", True),   # S_MIN_I32
    0x83800000: ("<", False),  # S_MIN_U32
    0x84000000: (">", True),   # S_MAX_I32
    0x84800000: (">", False),  # S_MAX_U32
}
SCALAR_SOP2 = {*BITWISE_SOP2, *MINMAX_SOP2, 0x80000000, 0x80800000, 0x81000000, 0x81800000, 0x82000000, 0x82800000, 0x85000000, 0x92000000, 0x93000000, 0x93800000, 0x94000000}

COMPARE_SOPC = ("==", "!=", ">", ">=", "<", "<=")


class UnsupportedInstruction(ValueError):
    pass


def lower(code, *, output="s0", input_sgprs=()):
    """Lower initialized SGPR operations and return GLSL statements."""
    if not code or len(code) % 4 or len(code) > 65536:
        raise ValueError("Invalid RDNA2 scalar program size")
    words = iter(enumerate(v for (v,) in struct.iter_unpack("<I", code)))
    if (len(input_sgprs) > 4 or any(type(reg) is not int or not 0 <= reg <= 105 for reg in input_sgprs)
            or len(set(input_sgprs)) != len(input_sgprs)):
        raise ValueError("Invalid guest SGPR input map")
    initialized = set(input_sgprs)
    vectors = set()
    statements = [f"uint s{reg} = rdna_input.sgpr[{slot}];" for slot, reg in enumerate(input_sgprs)]
    carry_written = False
    scratch_written = False
    branches = []
    if output not in ("s0", "v0"):
        raise ValueError("Unsupported probe output")
    for index, word in words:
        while branches and index == branches[-1][0]:
            # Only pre-branch values are definitely initialized on both paths.
            _, initialized, vectors, scratch_written = branches.pop()
            statements.append("}")
        if branches and index > branches[-1][0]:
            raise UnsupportedInstruction(f"SCC branch targets an instruction operand before dword {index}")

        branch = word & 0xffff0000
        if branch in (0xbf840000, 0xbf850000):
            if not carry_written:
                raise UnsupportedInstruction(f"Uninitialized SCC at dword {index}")
            displacement = ((word & 0xffff) ^ 0x8000) - 0x8000
            target = index + 1 + displacement
            if displacement < 0 or target >= len(code) // 4 or (branches and target > branches[-1][0]):
                raise UnsupportedInstruction(f"Unsupported SCC branch target at dword {index}")
            if displacement:
                if len(branches) == 32:
                    raise UnsupportedInstruction("SCC branch nesting exceeds 32 levels")
                branches.append((target, initialized.copy(), vectors.copy(), scratch_written))
                # Execute the fallthrough block when the guest jump is not taken.
                comparison = "!=" if branch == 0xbf840000 else "=="
                statements.append(f"if (scc {comparison} 0u) {{")
            continue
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
            if branches or 0 not in (initialized if output == "s0" else vectors) or next(words, None) is not None:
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

        if word & 0xff800000 == 0xbf000000:  # SOPC comparisons
            opcode = (word >> 16) & 127
            if opcode > 13:
                raise UnsupportedInstruction(f"Unsupported SOPC opcode {opcode:#x} at dword {index}")
            lhs, rhs = word & 255, (word >> 8) & 255
            lhs_text = source(lhs)
            rhs_text = lhs_text if lhs == rhs == 255 else source(rhs)
            if opcode in (12, 13):  # S_BITCMP0_B32 / S_BITCMP1_B32
                condition = f"(({lhs_text} >> ({rhs_text} & 31u)) & 1u) == {opcode - 12}u"
            else:
                if 2 <= opcode < 6:
                    lhs_text, rhs_text = f"int({lhs_text})", f"int({rhs_text})"
                operation = COMPARE_SOPC[opcode % len(COMPARE_SOPC)]
                condition = f"{lhs_text} {operation} {rhs_text}"
            decl = "" if carry_written else "uint "
            statements.append(f"{decl}scc = uint({condition});")
            carry_written = True
            continue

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
        scalar_op = word & 0xff800000
        if word & 0xff80ff00 == 0xbe800300:  # S_MOV_B32
            statements.append(f"{declaration}s{destination} = {source(word & 255)};")
        elif word & 0xff80ffff == 0xb900f814 and scratch_written:  # S_GETREG_B32, flat scratch low
            statements.append(f"{declaration}s{destination} = flat_scratch_low;")
        elif word & 0xff800000 == 0xb0000000:  # S_MOVK_I32
            value = ((word & 0xffff) ^ 0x8000) - 0x8000
            statements.append(f"{declaration}s{destination} = 0x{value & 0xffffffff:08x}u;")
        elif scalar_op in SCALAR_SOP2:
            lhs, rhs = word & 255, (word >> 8) & 255
            lhs_text = source(lhs)
            rhs_text = lhs_text if lhs == rhs == 255 else source(rhs)
            if scalar_op == 0x93000000:  # S_MUL_I32 keeps the low word and preserves SCC.
                statements.append(f"{declaration}s{destination} = {lhs_text} * {rhs_text};")
                initialized.add(destination)
                continue
            if scalar_op == 0x92000000:  # S_BFM_B32 preserves SCC.
                mask = f"((1u << ({lhs_text} & 31u)) - 1u) << ({rhs_text} & 31u)"
                statements.append(f"{declaration}s{destination} = {mask};")
                initialized.add(destination)
                continue
            if scalar_op == 0x85000000:  # S_CSELECT_B32 preserves SCC
                if not carry_written:
                    raise UnsupportedInstruction(f"Uninitialized SCC at dword {index}")
                statements.append(f"{declaration}s{destination} = scc != 0u ? {lhs_text} : {rhs_text};")
                initialized.add(destination)
                continue
            if scalar_op == 0x80000000:  # S_ADD_U32
                temporary = f"sum{index}"
                statements.append(f"uint {temporary} = {lhs_text} + {rhs_text};")
                condition = f"{temporary} < {lhs_text}"
            elif scalar_op == 0x80800000:  # S_SUB_U32
                temporary = f"diff{index}"
                statements.append(f"uint {temporary} = {lhs_text} - {rhs_text};")
                condition = f"{lhs_text} < {rhs_text}"
            elif scalar_op in (0x81000000, 0x81800000):  # S_ADD_I32 / S_SUB_I32
                # Unsigned GLSL arithmetic preserves the wrapped RDNA result.
                subtract = scalar_op == 0x81800000
                operator = "-" if subtract else "+"
                temporary = f"signed_result{index}"
                statements.append(f"uint {temporary} = {lhs_text} {operator} {rhs_text};")
                other_delta = f"({lhs_text} ^ {rhs_text})" if subtract else f"({rhs_text} ^ {temporary})"
                condition = f"((({lhs_text} ^ {temporary}) & {other_delta}) & 0x80000000u) != 0u"
            elif scalar_op in (0x82000000, 0x82800000):  # S_ADDC_U32 / S_SUBB_U32
                if not carry_written:
                    raise UnsupportedInstruction(f"Uninitialized SCC at dword {index}")
                intermediate = f"base{index}"
                temporary = f"with_carry{index}"
                if scalar_op == 0x82000000:
                    statements.append(f"uint {intermediate} = {lhs_text} + {rhs_text};")
                    statements.append(f"uint {temporary} = {intermediate} + scc;")
                    condition = f"{intermediate} < {lhs_text} || {temporary} < {intermediate}"
                else:
                    statements.append(f"uint {intermediate} = {lhs_text} - {rhs_text};")
                    statements.append(f"uint {temporary} = {intermediate} - scc;")
                    condition = f"{lhs_text} < {rhs_text} || {intermediate} < scc"
            elif scalar_op in MINMAX_SOP2:
                comparison, signed = MINMAX_SOP2[scalar_op]
                lhs_cmp, rhs_cmp = (f"int({lhs_text})", f"int({rhs_text})") if signed else (lhs_text, rhs_text)
                condition = f"{lhs_cmp} {comparison} {rhs_cmp}"
                temporary = f"choice{index}"
                statements.append(f"uint {temporary} = ({condition}) ? {lhs_text} : {rhs_text};")
            elif scalar_op in BITWISE_SOP2:
                temporary = f"bits{index}"
                result = BITWISE_SOP2[scalar_op].format(lhs=lhs_text, rhs=rhs_text)
                statements.append(f"uint {temporary} = {result};")
                condition = f"{temporary} != 0u"
            else:  # S_BFE_U32 / S_BFE_I32
                temporary = f"field{index}"
                offset, width = f"lo{index}", f"width{index}"
                statements.append(f"int {offset} = int({rhs_text} & 31u);")
                # GLSL requires offset + width <= 32. RDNA shifts beyond the
                # remaining bits contribute zero or sign padding respectively.
                statements.append(f"int {width} = min(int(({rhs_text} >> 16u) & 127u), 32 - {offset});")
                value = f"int({lhs_text})" if scalar_op == 0x94000000 else lhs_text
                statements.append(f"uint {temporary} = uint(bitfieldExtract({value}, {offset}, {width}));")
                condition = f"{temporary} != 0u"
            carry_decl = "" if carry_written else "uint "
            statements.append(f"{carry_decl}scc = uint({condition});")
            statements.append(f"{declaration}s{destination} = {temporary};")
            carry_written = True
        else:
            raise UnsupportedInstruction(f"Unsupported RDNA2 opcode 0x{word:08x} at dword {index}")
        initialized.add(destination)
    raise UnsupportedInstruction("Missing S_ENDPGM")


def probe_fragment(code, output="s0", texture_element=1, input_sgprs=()):
    """Expose a synthetic register as a texture indexing parameter."""
    body = "\n".join("    " + line for line in lower(code, output=output, input_sgprs=input_sgprs))
    if texture_element not in (0, 1):
        raise ValueError("Unsupported probe texture element")
    inputs = "layout(push_constant) uniform RdnaInputs { uint sgpr[4]; } rdna_input;\n" if input_sgprs else ""
    return (
        "#version 450\n"
        "layout(location=0) out vec4 color;\n"
        "layout(set=0, binding=2) uniform texture2D referenceTextures[2];\n"
        "layout(set=1, binding=0) uniform sampler referenceSampler;\n"
        f"{inputs}"
        "void main() {\n"
        f"{body}\n"
        "    ivec2 tile = ivec2(gl_FragCoord.xy) / 8;\n"
        f"    ivec2 texel = tile % int(max({output}, 1u));\n"
        f"    color = texture(sampler2D(referenceTextures[{texture_element}], referenceSampler), (vec2(texel) + 0.5) / 2.0);\n"
        "}\n"
    )
