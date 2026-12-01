"""Reconstruct one AMD64 Windows frame from version-1 unwind data and a stack snapshot."""
from collections.abc import Callable
from dataclasses import dataclass, field
from struct import unpack_from


RUNTIME_FUNCTION_BYTES = 12
MAX_CHAIN_RECORDS = 32
EXCEPTION_HANDLER = 1
TERMINATION_HANDLER = 2
CHAINED_INFO = 4

NONVOLATILE = frozenset((3, 5, 6, 7, 12, 13, 14, 15))
MAX_ADDRESS = (1 << 64) - 1


@dataclass(frozen=True)
class UnwindChain:
    records: int
    handler_flags: int
    handler_rva: int | None
    handler_data_rva: int | None


def resolve_unwind_chain(function, read_rva, check_code_span):
    """Resolve a V1 AMD64 unwind chain and handler metadata from a mapped image.

    read_rva bounds reads to file-backed sections. check_code_span validates
    executable instruction ranges. The language handler data remains opaque.
    """
    return _read_unwind_chain(function, read_rva, check_code_span)[0]


def _read_unwind_chain(function, read_rva, check_code_span):
    seen = set()
    frame = None
    records = []
    for _ in range(MAX_CHAIN_RECORDS):
        begin, end, unwind = function
        if begin >= end or not unwind or unwind % 4:
            raise ValueError("Invalid AMD64 runtime function")
        check_code_span(begin, end)
        if unwind in seen:
            raise ValueError("Cyclic AMD64 unwind chain")
        seen.add(unwind)
        version_flags, prologue_size, slots, current_frame = read_rva(unwind, 4)
        flags = version_flags >> 3
        if version_flags & 7 != 1 or flags > CHAINED_INFO:
            raise ValueError("Unsupported AMD64 unwind version or flags")
        if prologue_size > end - begin:
            raise ValueError("AMD64 prologue exceeds the function")
        frame_register, frame_offset = current_frame & 15, current_frame >> 4
        if (frame_register and frame_register not in NONVOLATILE) or (not frame_register and frame_offset):
            raise ValueError("Invalid AMD64 unwind frame register")
        if frame is not None and frame != current_frame:
            raise ValueError("AMD64 chained frame differs from its parent")
        frame = current_frame

        tail_offset = 4 + 2 * (slots + (slots & 1))
        trailer = RUNTIME_FUNCTION_BYTES if flags == CHAINED_INFO else 4 if flags else 0
        raw = bytes(read_rva(unwind, tail_offset + trailer))
        records.append((function, bytes((1,)) + raw[1:tail_offset]))
        if flags == CHAINED_INFO:
            parent = unpack_from("<III", raw, tail_offset)
            if parent[0] > begin:
                raise ValueError("AMD64 chained parent follows its child")
            function = parent
            continue
        if flags & (EXCEPTION_HANDLER | TERMINATION_HANDLER):
            handler_rva, = unpack_from("<I", raw, tail_offset)
            check_code_span(handler_rva, handler_rva + 1)
            return UnwindChain(len(seen), flags, handler_rva, unwind + tail_offset + 4), records
        return UnwindChain(len(seen), 0, None, None), records
    raise ValueError("AMD64 unwind chain exceeds the supported depth")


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
    xmm: dict[int, bytes] = field(default_factory=dict)
    integer_slots: dict[int, int] = field(default_factory=dict)
    xmm_slots: dict[int, int] = field(default_factory=dict)


def decode_unwind_info(data, *, _chained=False):
    """Decode V1 integer and XMM save operations. Reject chained or handler-bearing recipes."""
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
        if kind in (8, 9):
            if not 6 <= info <= 15:
                raise ValueError("Invalid nonvolatile XMM register")
            register = info
        if kind == 2:
            size = (info + 1) * 8
        elif kind == 3 and (info or not frame_register):
            raise ValueError("Invalid AMD64 frame operation")
        elif kind not in (0, 1, 2, 3, 4, 5, 8, 9):
            raise ValueError(f"Unsupported AMD64 unwind operation {kind}")

        if kind == 1 and info not in (0, 1):
            raise ValueError("Invalid AMD64 allocation form")
        if kind in (1, 4, 5, 8, 9):
            wide = kind in (5, 9) or (kind == 1 and info == 1)
            extra_slots = 2 if wide else 1
            if index + extra_slots > slots:
                raise ValueError("Truncated AMD64 unwind operand")
            size, = unpack_from("<I" if wide else "<H", data, 4 + 2 * index)
            alignment = 16 if kind in (8, 9) else 8
            if not wide:
                size *= alignment
            if size % alignment or (kind == 1 and not size):
                raise ValueError("Invalid AMD64 unwind stack size")
            index += extra_slots
        operations.append(Operation(offset, kind, register, size))
    if sum(op.kind == 3 for op in operations) != bool(frame_register and not _chained):
        raise ValueError("Missing or repeated AMD64 frame operation")
    return Recipe(frame_register, frame_offset, tuple(operations))


def _stack_reader(stack_base, stack, rsp):
    if not 0 <= stack_base <= rsp <= MAX_ADDRESS or stack_base + len(stack) > MAX_ADDRESS + 1:
        raise ValueError("Invalid AMD64 stack span")

    def read(address, size):
        offset = address - stack_base
        if not 0 <= offset <= len(stack) - size:
            raise ValueError("Unwind address is outside the stack snapshot")
        return bytes(stack[offset:offset + size])

    return read


def _restore_return(read, rsp, registers, xmm, *, integer_slots=None, xmm_slots=None):
    rip = int.from_bytes(read(rsp, 8), "little")
    if rsp > MAX_ADDRESS - 8:
        raise ValueError("Caller stack pointer overflows AMD64")
    return Caller(rip, rsp + 8, registers, xmm, integer_slots or {}, xmm_slots or {})


def _stack_lea(code):
    return (len(code) >= 3 and code[:2] in (b"\x48\x8d", b"\x49\x8d")
            and code[2] & 0x38 == 0x20)


def _epilogue_steps(code, frame_register=0):
    index = adjustment = 0
    base_register = None
    if code[:3] in (b"\x48\x83\xc4", b"\x48\x81\xc4"):
        index = 4 if code[1] == 0x83 else 7
        if len(code) < index:
            return None
        adjustment = int.from_bytes(code[3:index], "little", signed=True)
        if adjustment < 0 or adjustment % 8:
            return None
    elif _stack_lea(code):
        mod, base = code[2] >> 6, code[2] & 7
        base_register = base + (8 if code[0] & 1 else 0)
        if mod not in (1, 2) or base_register not in NONVOLATILE or base_register != frame_register:
            return None
        index = 3
        if base == 4:
            if code[index:index + 1] != b"\x24":
                return None
            index += 1
        end = index + (1 if mod == 1 else 4)
        if end > len(code):
            return None
        adjustment = int.from_bytes(code[index:end], "little", signed=True)
        index = end

    pops = []
    for _ in range(len(NONVOLATILE) + 1):
        if index >= len(code):
            break
        opcode = code[index]
        index += 1
        # Windows virtual unwinding removes the return address even for RET imm16.
        if (opcode == 0xc3 or (opcode == 0xf3 and code[index:index + 1] == b"\xc3")
                or (opcode == 0xc2 and len(code) - index >= 2)):
            return base_register, adjustment, pops
        extended = opcode == 0x41
        if extended and index < len(code):
            opcode = code[index]
            index += 1
        register = opcode - 0x58 + (8 if extended else 0)
        if not 0x58 <= opcode <= 0x5f or register not in NONVOLATILE:
            break
        pops.append(register)
    return None


def unwind_epilogue(code, *, rsp, registers, stack_base, stack, xmm=None, frame_register=0):
    """Advance from the current instruction through the supported AMD64 epilogue."""
    steps = _epilogue_steps(code, frame_register)
    if steps is None:
        raise ValueError("Unsupported or truncated AMD64 epilogue")
    return _apply_epilogue(steps, _stack_reader(stack_base, stack, rsp), rsp, registers, xmm)


def _apply_epilogue(steps, read, rsp, registers, xmm):
    base_register, adjustment, pops = steps
    if base_register is not None and base_register not in registers:
        raise ValueError("The epilogue frame register is missing")
    start = rsp if base_register is None else registers[base_register]
    if not rsp <= start + adjustment <= MAX_ADDRESS:
        raise ValueError("Epilogue stack pointer does not advance within AMD64")
    rsp = start + adjustment
    restored = dict(registers)
    slots = {}
    for register in pops:
        restored[register] = int.from_bytes(read(rsp, 8), "little")
        slots[register] = rsp
        rsp += 8
    return _restore_return(read, rsp, restored, dict(xmm or {}), integer_slots=slots)


def unwind_prologue_or_body(recipe, *, pc_offset, rsp, registers, stack_base, stack, xmm=None):
    """Apply completed prologue operations and restore the caller PC from owned bytes.

    pc_offset must identify a prologue or body instruction. Epilogue decoding,
    machine frames, language handlers, and Windows exception delivery are separate.
    """
    if not 0 <= pc_offset <= 0xffffffff:
        raise ValueError("Invalid AMD64 unwind input")
    read = _stack_reader(stack_base, stack, rsp)

    restored = dict(registers)
    restored_xmm = dict(xmm or {})
    integer_slots, xmm_slots = {}, {}
    active = tuple(op for op in recipe.operations if op.offset <= pc_offset)
    frame = rsp
    if any(op.kind == 3 for op in active):
        if recipe.frame_register not in restored:
            raise ValueError("The frame register is missing")
        frame = restored[recipe.frame_register] - recipe.frame_offset
    for op in active:
        if op.kind == 0:
            restored[op.register] = int.from_bytes(read(rsp, 8), "little")
            integer_slots[op.register] = rsp
            rsp += 8
        elif op.kind in (1, 2):
            rsp += op.size
        elif op.kind == 3:
            rsp = frame
        elif op.kind in (4, 5):
            address = frame + op.size
            restored[op.register] = int.from_bytes(read(address, 8), "little")
            integer_slots[op.register] = address
        elif op.kind in (8, 9):
            address = frame + op.size
            restored_xmm[op.register] = read(address, 16)
            xmm_slots[op.register] = address
    return _restore_return(read, rsp, restored, restored_xmm, integer_slots=integer_slots, xmm_slots=xmm_slots)



@dataclass(frozen=True)
class FrameSite:
    image_base: int
    function: tuple[int, int, int] | None
    read_rva: Callable[[int, int], bytes]
    check_code_span: Callable[[int, int], None]


@dataclass(frozen=True)
class GuestFrame:
    context: Caller
    image_base: int
    handler: UnwindChain | None
    establisher: int


def walk_guest_stack(initial, locate, *, stack_base, stack, max_frames=64):
    """Walk an owned AMD64 stack snapshot with a caller-supplied executable image index.

    locate(pc) identifies an executable address, including mapped leaf
    functions. Unrecognized modules and unsupported metadata stop the walk.
    This is an explicit snapshot API and never dispatches a native signal.
    """
    if not 1 <= max_frames <= 256:
        raise ValueError("Invalid AMD64 stack walk depth")
    frames = []
    current = initial
    while current.rip:
        if len(frames) == max_frames:
            raise ValueError("AMD64 stack walk depth exceeded")
        site = locate(current.rip)
        if site is None:
            raise ValueError("AMD64 stack contains a PC outside owned executable images")
        if site.function is None:
            read_stack = _stack_reader(stack_base, stack, current.rsp)
            caller = _restore_return(read_stack, current.rsp, dict(current.registers), dict(current.xmm))
            frames.append(GuestFrame(current, site.image_base, None, current.rsp))
        else:
            caller, handler, establisher = unwind_guest_function(current, site, stack_base=stack_base, stack=stack)
            frames.append(GuestFrame(current, site.image_base, handler, establisher))
        if not current.rsp < caller.rsp <= stack_base + len(stack):
            raise ValueError("AMD64 stack walk failed to advance within the snapshot")
        current = caller
    return tuple(frames)


def unwind_guest_function(current, site, *, stack_base, stack):
    read_stack = _stack_reader(stack_base, stack, current.rsp)
    begin, end, _ = site.function
    rva = current.rip - site.image_base
    if not begin <= rva < end:
        raise ValueError("AMD64 runtime function does not contain the control PC")
    handler, records = _read_unwind_chain(site.function, site.read_rva, site.check_code_span)
    offset = rva - begin
    _, own = records[0]
    _, primary = records[-1]
    if offset >= own[1]:
        code = bytes(site.read_rva(rva, min(end - rva, 24)))
        steps = _epilogue_steps(code, primary[3] & 15)
        if steps is not None:
            caller = _apply_epilogue(steps, read_stack, current.rsp, current.registers, current.xmm)
            frame_register = steps[0]
            establisher = (current.rsp if frame_register is None else
                           current.registers[frame_register] - 16 * (primary[3] >> 4))
            if not stack_base <= establisher <= stack_base + len(stack):
                raise ValueError("Establisher frame is outside the stack snapshot")
            return caller, None, establisher
        # Avoid treating a skipped cleanup/tail jump as a function body.
        tail_jump = (code[:1] in (b"\xe9", b"\xeb") or
                     len(code) >= 2 and code[0] == 0xff and code[1] & 0x38 == 0x20)
        if _stack_lea(code) or tail_jump:
            raise ValueError("Unsupported AMD64 epilogue or control-transfer prefix")

    recipe = decode_unwind_info(primary)
    establisher = current.rsp
    primary_operations = recipe.operations if len(records) > 1 else tuple(
        op for op in recipe.operations if op.offset <= offset
    )
    if any(op.kind == 3 for op in primary_operations):
        value = current.registers.get(recipe.frame_register)
        if value is None:
            raise ValueError("The frame register is missing")
        establisher = value - recipe.frame_offset
        if not stack_base <= establisher <= stack_base + len(stack):
            raise ValueError("Establisher frame is outside the stack snapshot")

    restores = []
    for index, (_, raw) in enumerate(records[:-1]):
        secondary = decode_unwind_info(raw, _chained=True)
        if any(op.kind not in (4, 5, 8, 9) for op in secondary.operations):
            raise ValueError("Unsupported AMD64 chained stack adjustment")
        # All predecessor prologues have completed in a chained region.
        restores.extend(op for op in secondary.operations if index or op.offset <= offset)
    plan = Recipe(recipe.frame_register, recipe.frame_offset,
                  tuple(restores) + primary_operations)
    caller = unwind_prologue_or_body(plan, pc_offset=0xffffffff, rsp=current.rsp, registers=current.registers,
                                     stack_base=stack_base, stack=stack, xmm=current.xmm)
    return caller, handler if offset >= own[1] and handler.handler_flags else None, establisher
