extern "C" {
__declspec(dllimport) unsigned riko_score();
__declspec(dllimport) unsigned long GetCurrentProcessId();

volatile unsigned expected = 0x5a;
volatile unsigned* volatile anchored_expected = &expected;

unsigned riko_entry() {
    if (GetCurrentProcessId() == 0) {
        return 11;
    }
    return riko_score() == *anchored_expected ? 0 : 12;
}
}
