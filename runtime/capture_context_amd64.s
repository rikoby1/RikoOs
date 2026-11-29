// Win64 RtlCaptureContext. RCX points to a writable, 16-byte-aligned CONTEXT.
// Save the calling instruction's view before any compiler-generated prologue.
.text
.globl riko_capture_guest_context
riko_capture_guest_context:
    mov [rcx + 120], rax
    mov [rcx + 128], rcx
    mov [rcx + 136], rdx
    mov [rcx + 144], rbx
    mov [rcx + 160], rbp
    mov [rcx + 168], rsi
    mov [rcx + 176], rdi
    mov [rcx + 184], r8
    mov [rcx + 192], r9
    mov [rcx + 200], r10
    mov [rcx + 208], r11
    mov [rcx + 216], r12
    mov [rcx + 224], r13
    mov [rcx + 232], r14
    mov [rcx + 240], r15

    lea rax, [rsp + 8]
    mov [rcx + 152], rax
    mov rax, [rsp]
    mov [rcx + 248], rax
    pushfq
    pop rax
    mov [rcx + 68], eax
    mov [rcx + 56], cs
    mov [rcx + 66], ss

    // CONTEXT_FULL covers control, integer and floating-point state.
    mov dword ptr [rcx + 48], 0x0010000b
    stmxcsr [rcx + 52]
    fxsave64 [rcx + 256]
    ret
