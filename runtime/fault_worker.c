/* Disposable AMD64 CPU fault probe. Emits one fixed binary snapshot. */
#define _GNU_SOURCE
#include <stdint.h>
#include <stddef.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <signal.h>
#include <sys/mman.h>
#include <ucontext.h>
#include <unistd.h>
#endif

struct fault_record {
    uint32_t magic;
    int32_t number;
    int32_t detail;
    uint32_t source;
    uint64_t pc, sp, address, flags, trap, page_error;
    uint64_t gpr[16]; /* AMD64 operand-code order. */
};

#define MAGIC 0x52464b31u
_Static_assert(sizeof(struct fault_record) == 192, "fault record wire size");
static struct fault_record packet;

#ifdef _WIN32
static HANDLE output;

static LONG CALLBACK capture(EXCEPTION_POINTERS *info)
{
    const EXCEPTION_RECORD *fault = info->ExceptionRecord;
    const CONTEXT *ctx = info->ContextRecord;
    DWORD written = 0;
    if (fault->ExceptionCode != EXCEPTION_ACCESS_VIOLATION || fault->NumberParameters != 2)
        return EXCEPTION_CONTINUE_SEARCH;
    packet.number = (int32_t)fault->ExceptionCode;
    packet.detail = (int32_t)fault->ExceptionInformation[0];
    packet.address = fault->ExceptionInformation[1];
    packet.pc = ctx->Rip;
    packet.sp = ctx->Rsp;
    packet.flags = ctx->EFlags;
    packet.gpr[0] = ctx->Rax; packet.gpr[1] = ctx->Rcx;
    packet.gpr[2] = ctx->Rdx; packet.gpr[3] = ctx->Rbx;
    packet.gpr[4] = ctx->Rsp; packet.gpr[5] = ctx->Rbp;
    packet.gpr[6] = ctx->Rsi; packet.gpr[7] = ctx->Rdi;
    packet.gpr[8] = ctx->R8;  packet.gpr[9] = ctx->R9;
    packet.gpr[10] = ctx->R10; packet.gpr[11] = ctx->R11;
    packet.gpr[12] = ctx->R12; packet.gpr[13] = ctx->R13;
    packet.gpr[14] = ctx->R14; packet.gpr[15] = ctx->R15;
    const DWORD size = (DWORD)sizeof(packet);
    ExitProcess(WriteFile(output, &packet, size, &written, NULL) && written == size ? 0 : 3);
}

static void *install(void)
{
    packet.source = 2;
    output = GetStdHandle(STD_OUTPUT_HANDLE);
    if (output == NULL || output == INVALID_HANDLE_VALUE || !AddVectoredExceptionHandler(1, capture))
        return NULL;
    return VirtualAlloc(NULL, 4096, MEM_RESERVE | MEM_COMMIT, PAGE_NOACCESS);
}
#else
#if !defined(__linux__) || !defined(__x86_64__)
#error The POSIX collector requires Linux AMD64 ucontext
#endif

static void capture(int number, siginfo_t *fault, void *context)
{
    const greg_t *regs = ((const ucontext_t *)context)->uc_mcontext.gregs;
    const int indices[16] = { REG_RAX, REG_RCX, REG_RDX, REG_RBX, REG_RSP, REG_RBP, REG_RSI, REG_RDI,
                              REG_R8, REG_R9, REG_R10, REG_R11, REG_R12, REG_R13, REG_R14, REG_R15 };
    packet.number = number;
    packet.detail = fault->si_code;
    packet.address = (uintptr_t)fault->si_addr;
    packet.pc = (uint64_t)regs[REG_RIP];
    packet.sp = (uint64_t)regs[REG_RSP];
    packet.flags = (uint64_t)regs[REG_EFL];
    packet.trap = (uint64_t)regs[REG_TRAPNO];
    packet.page_error = (uint64_t)regs[REG_ERR];
    for (int i = 0; i < 16; ++i)
        packet.gpr[i] = (uint64_t)regs[indices[i]];
    /* The inherited pipe has exactly one writer and this record fits in PIPE_BUF. */
    ssize_t n = write(STDOUT_FILENO, &packet, sizeof(packet));
    _exit(n == (ssize_t)sizeof(packet) ? 0 : 3);
}

static void *install(void)
{
    packet.source = 1;
    int signals[] = { SIGSEGV, SIGBUS, SIGILL, SIGFPE };
    stack_t stack = {0};
    stack.ss_size = 65536;
    stack.ss_sp = mmap(NULL, stack.ss_size, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (stack.ss_sp == MAP_FAILED || sigaltstack(&stack, NULL) != 0)
        return NULL;
    struct sigaction action = {0};
    action.sa_sigaction = capture;
    action.sa_flags = SA_SIGINFO | SA_ONSTACK;
    if (sigfillset(&action.sa_mask) != 0)
        return NULL;
    for (size_t i = 0; i < sizeof(signals) / sizeof(signals[0]); ++i)
        if (sigaction(signals[i], &action, NULL) != 0)
            return NULL;
    void *page = mmap(NULL, 4096, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    return page == MAP_FAILED ? NULL : page;
}
#endif

int main(int argc, char **argv)
{
    if (argc != 2 || (strcmp(argv[1], "read") != 0 && strcmp(argv[1], "write") != 0))
        return 2;
    packet.magic = MAGIC;
    volatile unsigned char *page = install();
    if (page == NULL)
        return 3;
    if (strcmp(argv[1], "write") == 0)
        *page = 17;
    else
        (void)*page;
    return 4; /* Expected fault was not raised. */
}
