"""Reconstruct one AMD64 Windows frame from version-1 unwind data and a stack snapshot."""
from dataclasses import dataclass
from struct import unpack_from


NONVOLATILE = frozenset((3, 5, 6, 7, 12, 13, 14, 15))
MAX_ADDRESS = (1 << 64) - 1


@dataclass(frozen=True)
class Operation:
    offset: int
    kind: int
    register: int
    size: int


@dataclass(frozen=True)
class Recipe:
    frame_register: int
    frame_offset: int
    operations: tuple[Operation, ...]


@dataclass(frozen=True)
class Caller:
    rip: int
    rsp: int
    registers: dict[int, int]


def decode_unwind_info(data):
    """Decode V1 integer operations. Reject chained or handler-bearing recipes."""
    if len(data) < 4:
        raise ValueError("Truncated AMD64 unwind header")
    version_flags, prologue, slots, frame = data[:4]
    if version_flags != 1:
        raise ValueError("Unsupported AMD64 unwind version or flags")
    if len(data) < 4 + 2 * (slots + (slots & 1)):
        raise ValueError("Truncated AMD64 unwind codes")
    frame_register, frame_offset = frame & 15, (frame >> 4) * 16
    if ((frame_register and frame_register not in NONVOLATILE)
            or (not frame_register and frame_offset)):
        raise ValueError("Invalid AMD64 unwind frame register")

    operations = []
    last_offset = prologue
    index = 0
    while index < slots:
        offset, field = data[4 + 2 * index:6 + 2 * index]
        if not 0 < offset <= last_offset:
            raise ValueError("Invalid AMD64 unwind code order")
        last_offset = offset
        index += 1
        kind, info = field & 15, field >> 4
        size = 0
        register = 0
        if kind in (0, 4, 5):
            if info not in NONVOLATILE:
                raise ValueError("Invalid saved AMD64 register")
            register = info
        if kind == 2:
            size = (info + 1) * 8
        elif kind == 3 and (info or not frame_register):
            raise ValueError("Invalid AMD64 frame operation")
        elif kind not in (0, 1, 2, 3, 4, 5):
            raise ValueError(f"Unsupported AMD64 unwind operation {kind}")

        if kind == 1 and info not in (0, 1):
            raise ValueError("Invalid AMD64 allocation form")
        if kind in (1, 4, 5):
            wide = kind == 5 or (kind == 1 and info == 1)
            extra_slots = 2 if wide else 1
            if index + extra_slots > slots:
                raise ValueError("Truncated AMD64 unwind operand")
            size, = unpack_from("<I" if wide else "<H", data, 4 + 2 * index)
            if not wide:
                size *= 8
            if size % 8 or (kind == 1 and not size):
                raise ValueError("Invalid AMD64 unwind stack size")
            index += extra_slots
        operations.append(Operation(offset, kind, register, size))
    if sum(op.kind == 3 for op in operations) != bool(frame_register):
        raise ValueError("Missing or repeated AMD64 frame operation")
    return Recipe(frame_register, frame_offset, tuple(operations))


def unwind_prologue_or_body(recipe, *, pc_offset, rsp, registers, stack_base, stack):
    """Apply completed prologue operations and restore the caller PC from owned bytes.

    pc_offset must identify a prologue or body instruction. Epilogue decoding,
    machine frames, language handlers, and Windows exception delivery are separate.
    """
    if not 0 <= pc_offset <= 0xffffffff or not 0 <= stack_base <= MAX_ADDRESS:
        raise ValueError("Invalid AMD64 unwind input")
    if not stack_base <= rsp <= MAX_ADDRESS or stack_base + len(stack) > MAX_ADDRESS + 1:
        raise ValueError("Invalid AMD64 stack span")

    def read_word(address):
        offset = address - stack_base
        if not 0 <= offset <= len(stack) - 8:
            raise ValueError("Unwind address is outside the stack snapshot")
        return unpack_from("<Q", stack, offset)[0]

    restored = dict(registers)
    active = tuple(op for op in recipe.operations if op.offset <= pc_offset)
    frame = rsp
    if any(op.kind == 3 for op in active):
        if recipe.frame_register not in restored:
            raise ValueError("The frame register is missing")
        frame = restored[recipe.frame_register] - recipe.frame_offset
    for op in active:
        if op.kind == 0:
            restored[op.register] = read_word(rsp)
            rsp += 8
        elif op.kind in (1, 2):
            rsp += op.size
        elif op.kind == 3:
            rsp = frame
        elif op.kind in (4, 5):
            restored[op.register] = read_word(frame + op.size)
    rip = read_word(rsp)
    if rsp > MAX_ADDRESS - 8:
        raise ValueError("Caller stack pointer overflows AMD64")
    return Caller(rip, rsp + 8, restored)
