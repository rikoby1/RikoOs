"""Translate bounded Linux AMD64 fault snapshots for Win64 handler dispatch."""
from dataclasses import dataclass, replace
import struct

from .amd64_unwind import (Caller, EXCEPTION_HANDLER, TERMINATION_HANDLER,
                           unwind_guest_function, walk_guest_stack)

ACCESS_VIOLATION = 0xc0000005
NONCONTINUABLE = 1
UNWINDING = 2
EXIT_UNWIND = 4
TARGET_UNWIND = 0x20
STATUS_ILLEGAL_INSTRUCTION = 0xc000001d
MAX_ADDRESS = (1 << 64) - 1
CONTEXT_POINTER_BYTES = 32 * 8
FPE_STATUS = {
    1: 0xc0000094, 2: 0xc0000095, 3: 0xc000008e, 4: 0xc0000091,
    5: 0xc0000093, 6: 0xc000008f, 7: 0xc0000090,
}


@dataclass(frozen=True)
class ExceptionSnapshot:
    code: int
    address: int
    flags: int = 0
    arguments: tuple[int, ...] = ()


def pack_amd64_context(snapshot, *, eflags, cs, ss):
    """Encode the available control, GPR and XMM fields for a Win64 handler."""
    raw = bytearray(1232)
    has_integer = all(register in snapshot.registers for register in range(16) if register != 4)
    # Partial registers are useful to the walker but cannot be advertised as complete.
    mask = 0x100001 | (2 if has_integer else 0)
    struct.pack_into("<I", raw, 48, mask)
    struct.pack_into("<H", raw, 56, cs)
    struct.pack_into("<HI", raw, 66, ss, eflags)
    struct.pack_into("<Q", raw, 248, snapshot.rip)
    struct.pack_into("<Q", raw, 152, snapshot.rsp)
    for register, value in snapshot.registers.items():
        if type(register) is not int or not 0 <= register < 16:
            raise ValueError("Invalid AMD64 context register index")
        if register != 4:
            struct.pack_into("<Q", raw, 120 + register * 8, value)
    for register, value in snapshot.xmm.items():
        if type(register) is not int or not 0 <= register < 16 or len(value) != 16:
            raise ValueError("Invalid XMM context field")
        offset = 416 + register * 16
        raw[offset:offset + 16] = value
    return bytes(raw)


def virtual_unwind_snapshot(raw, site, *, handler_type, stack_base, stack, context_pointers=None):
    """Unwind an owned Win64 CONTEXT and stack snapshot. Return new bytes and handler output."""
    if len(raw) != 1232 or handler_type not in (0, EXCEPTION_HANDLER, TERMINATION_HANDLER):
        raise ValueError("Unsupported AMD64 virtual unwind request")
    if context_pointers is not None and (type(context_pointers) is not bytearray
                                         or len(context_pointers) != CONTEXT_POINTER_BYTES):
        raise ValueError("Invalid nonvolatile context pointer table")
    flags, = struct.unpack_from("<I", raw, 48)
    if flags & 0x100003 != 0x100003:
        raise ValueError("Virtual unwind needs AMD64 control and integer state")
    registers = dict(enumerate(struct.unpack_from("<16Q", raw, 120)))
    rip, = struct.unpack_from("<Q", raw, 248)
    xmm = {reg: bytes(raw[416 + 16 * reg:432 + 16 * reg]) for reg in range(6, 16)}
    current = Caller(rip, registers[4], registers, xmm)
    caller, handler, frame = unwind_guest_function(current, site, stack_base=stack_base, stack=stack)
    if not current.rsp < caller.rsp <= stack_base + len(stack):
        raise ValueError("Caller context is outside the owned stack snapshot")
    if not flags & 8 and caller.xmm_slots:
        raise ValueError("Virtual unwind needs AMD64 floating-point state")
    result = bytearray(raw)
    for reg, value in caller.registers.items():
        struct.pack_into("<Q", result, 120 + 8 * reg, value)
    for reg, value in caller.xmm.items():
        result[416 + 16 * reg:432 + 16 * reg] = value
    struct.pack_into("<Q", result, 152, caller.rsp)
    struct.pack_into("<Q", result, 248, caller.rip)
    if context_pointers is not None:
        for register, address in caller.xmm_slots.items():
            struct.pack_into("<Q", context_pointers, 8 * register, address)
        for register, address in caller.integer_slots.items():
            struct.pack_into("<Q", context_pointers, 8 * (16 + register), address)
    if handler and handler.handler_flags & handler_type:
        return result, site.image_base + handler.handler_rva, site.image_base + handler.handler_data_rva, frame
    return result, 0, 0, frame


def linux_fault(signo, si_code, pc, *, address=None, trap=None, page_error=0):
    """Convert known synchronous Linux AMD64 faults from a controlled snapshot."""
    if not 0 < pc <= MAX_ADDRESS or si_code <= 0:
        raise ValueError("Expected a synchronous guest CPU fault")
    if signo == 11 and si_code in (1, 2) and trap == 14:
        if address is None or not 0 <= address <= MAX_ADDRESS or not 0 <= page_error <= MAX_ADDRESS:
            raise ValueError("Invalid AMD64 page fault data")
        access = 8 if page_error & 16 else 1 if page_error & 2 else 0
        return ExceptionSnapshot(ACCESS_VIOLATION, pc, arguments=(access, address))
    if signo == 4 and si_code in (1, 2, 3):
        return ExceptionSnapshot(STATUS_ILLEGAL_INSTRUCTION, pc)
    if signo == 8 and si_code in FPE_STATUS:
        return ExceptionSnapshot(FPE_STATUS[si_code], pc)
    raise ValueError("Unsupported synchronous Linux fault")


def search_fault(record, current, locate, invoke, *, stack_base, stack):
    """Walk owned frames in order and ask each exception handler for its disposition."""
    if current.rip != record.address:
        raise ValueError("Fault PC differs from its guest context")
    frames = walk_guest_stack(current, locate, stack_base=stack_base, stack=stack)
    for frame in frames:
        if not frame.handler or not frame.handler.handler_flags & EXCEPTION_HANDLER:
            continue
        disposition = invoke(frame, record)
        if disposition == 0 and not record.flags & NONCONTINUABLE:
            return frame
        if disposition != 1:
            raise ValueError("Invalid or unsupported Win64 search disposition")
    return None


def unwind_to(record, frames, target, invoke, *, target_pc=0):
    """Notify owned termination frames. A None target represents exit unwind."""
    if (target is None and target_pc) or (target is not None and (
            not 0 <= target < len(frames) or not 0 < target_pc <= MAX_ADDRESS)):
        raise ValueError("Invalid handler unwind target")
    if record.flags & ~NONCONTINUABLE:
        raise ValueError("Expected a search-phase exception record")
    end = len(frames) if target is None else target + 1
    for index, frame in enumerate(frames[:end]):
        if frame.handler and frame.handler.handler_flags & TERMINATION_HANDLER:
            phase = EXIT_UNWIND if target is None else TARGET_UNWIND if index == target else 0
            unwind = replace(record, flags=record.flags | UNWINDING | phase)
            if invoke(frame, unwind, target_pc) != 1:
                raise ValueError("Invalid or unsupported Win64 unwind disposition")
