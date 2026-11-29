"""Translate bounded Linux AMD64 fault snapshots for Win64 handler dispatch."""
from dataclasses import dataclass, replace

from .amd64_unwind import EXCEPTION_HANDLER, TERMINATION_HANDLER, walk_guest_stack

ACCESS_VIOLATION = 0xc0000005
NONCONTINUABLE = 1
UNWINDING = 2
STATUS_ILLEGAL_INSTRUCTION = 0xc000001d
MAX_ADDRESS = (1 << 64) - 1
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


def unwind_to(record, frames, target, invoke):
    """Invoke termination handlers above a validated target frame."""
    if not 0 <= target <= len(frames):
        raise ValueError("Invalid handler unwind target")
    unwind = replace(record, flags=record.flags | UNWINDING)
    for frame in frames[:target]:
        if frame.handler and frame.handler.handler_flags & TERMINATION_HANDLER and invoke(frame, unwind) != 1:
            raise ValueError("Invalid or unsupported Win64 unwind disposition")
