extern "C" {
volatile unsigned startup_marker;
volatile unsigned* volatile marker = &startup_marker;

int DllMain(void*, unsigned reason, void*) {
    if (reason == 1) {
        *marker = 0x5a;
    }
    return 1;
}

__declspec(dllexport) unsigned riko_score() {
    return *marker;
}
}
