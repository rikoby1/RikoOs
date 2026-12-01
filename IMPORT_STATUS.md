# Import durumu

## Duraklatma özeti

Taşınabilir kurtarma kontrol noktası sağlayıcı kodunu değiştirmiyor. Son kayıtlı sayım ve bağımsız uygulama kanıtı aşağıda. [Başka bir makinede doğrulama](RESTORE.md)

Son kayıtlı salt okunur ölçüm, 587 doğrudan EXE ve yedi bitişik DLL'de 599 kayıt içeriyor. Sağlayıcısız kayıtlar 240 doğrudan ve 246 bağlı. Sınırlı Scarlett grafik davranışları da hesaba katılınca genel açık 242 doğrudan ve 247 bağlı. P0 yükleyici/CRT/TLS/istisna grubu 14 doğrudan ve 51 bağlı kayıt. Aşağıdaki eski ölçümler tarihsel kontrol noktalarıdır.

| Alan | Bağımsız uygulamada doğrulanan kapsam | Açık davranış |
| --- | --- | --- |
| DLL, CRT ve TLS | Kayıtlı DLL bildirimleri, sınırlı `DisableThreadLibraryCalls`, ortak çıkış callback kuyruğu | Linux'ta son çok modüllü GS/TLS yolunun canlı testi, genel iş parçacıkları ve CRT stdio |
| SEH ve FH4 | Sahipli çerçevede sınırlı unwind ve süreç istisna filtresi | Canlı context continuation, genel exception iletimi ve gerçek FH4 |
| Scarlett D3D12.x | Windows RTX 3050 üzerinde base 2.4 aygıt ve v1.0/v1.1 root signature, bağımsız uygulama çıkış kodu 0 | Device11 ve komut ABI'si, GPU adres alanı ve konsol root bayrakları |
| DirectStorage | Sınırlı dosya/kuyruk/durum ve bağımsız sentetik uygulama yolları | Genel Scarlett kuyruk/olay semantiği ve gerçek oyun akışı |

Kapanış testlerinde oyun çalıştırılmadı ve envanter yeniden sayılmadı. Statik ad veya ordinal eşleşmesi, bağımsız davranış testi ve oyun doğrulaması ayrı statülerdir. Oyun davranışı doğrulanmış sağlayıcı sayısı sıfırdır.

`UnhandledExceptionFilter` API-set ve Kernel32 yolları, kayıtlı süreç filtresini doğrulanmış exception record ile çağırabiliyor. Windows AMD64 genel başlatıcı testi geçti. Canlı fault yönlendirmesi ve debugger/default davranışı açık olduğundan bir doğrudan ve altı bağlı kayıt eksik grubunda. Scarlett `d3d12_xs.dll` grubunda üç doğrudan ve bir bağlı kayıt eksik. Toplam 242 doğrudan ve 247 bağlı kayıt. [Microsoft filtre sözleşmesi](https://learn.microsoft.com/en-us/windows/win32/api/errhandlingapi/nf-errhandlingapi-unhandledexceptionfilter)

`_cexit` genel başlatıcıda süreç callback kuyruğunu temizliyor. EXE ve worker kayıtları Windows AMD64 testinde ters sırada ve birer kez çalıştı. Uygulama CRT stdio kaydı açık olduğu için `_cexit` bir doğrudan ve beş bağlı eksik kayıtta kalıyor. [Microsoft CRT sözleşmesi](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/cexit-c-exit)

Yönetilen worker için ayrı EXE/DLL GS şablonları ve EXE TLS callback bildirimleri bağlandı. Yeni Linux yürütme testi bekliyor. Salt okunur tekrar ölçümünde 242 doğrudan ve 247 bağlı eksik kayıt bulundu.

`DisableThreadLibraryCalls` genel başlatıcıdaki yönetilen iş parçacıklarında API-set ve Kernel32 üzerinden doğrulandı. Aynı DLL ilk worker'da attach ve detach aldı. Devre dışı bırakma sonrası ikinci worker çalıştı ve DLL sayaçları değişmedi. Statik TLS kullanan DLL ve geçersiz tanıtıcı ret kontrolleri korunuyor. Salt okunur yeniden ölçümde iki API-set ve bir Kernel32 kaydı aday oldu. Oyun çalışma davranışı doğrulanmadı. [Microsoft sözleşmesi](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-disablethreadlibrarycalls)

Genel başlatıcıda sınırlı canlı `RtlVirtualUnwind` Windows AMD64 üzerinde doğrulandı. Kayıtlı PE işlevi ve doğrulanmış çıktı bölgesi gerektiriyor. Canlı CPU context continuation ve gerçek FH4 davranışı açık. EXE ve yedi komşu DLL salt okunur yeniden ölçüldü. Kapsam sınırlı kaldığından bir doğrudan ve altı bağlı unwind kaydı eksik grubunda kaldı. Ölçüm 242 doğrudan ve 250 bağlı eksik sağlayıcı verdi.

PE load-config `/GS` başlangıcı, genel başlatıcı üzerinden Windows AMD64 üzerindeki özgün EXE ve DLL ile doğrulandı. Bu değişiklik yeni import sağlayıcısı eklemiyor. Linux TLS/FH4 devam davranışı ve Scarlett D3D12.x ABI'si bu testte doğrulanmadı. Aşağıdaki envanter son statik ölçümü gösterir.

## Ölçüm sınırı

Scarlett EXE ve yanındaki yedi AMD64 DLL salt okunur incelendi. Ölçüm import kayıtlarını sayar. Aynı sembol birden fazla modülde görünüyorsa her kayıt ayrı sayılır. Yerel DLL eşleşmesi, ilgili sembolün export tablosunda bulunduğunu gösterir.

| Durum | Doğrudan EXE | Bağlı DLL zinciri |
| --- | ---: | ---: |
| Toplam import kaydı | 587 | 599 |
| Native prototipte doğrudan ad eşleşmesi | 138 | 222 |
| Açık Kernel32 sağlayıcı eşlemesi | 0 | 30 |
| Bitişik DLL'de doğrulanan export adı veya ordinal | 206 | 100 |
| FactoryX2 ve staging doğrulandı, kapsam kısmi | 1 | 0 |
| Scarlett sürümlü root signature serileştiricisi, kapsam kısmi | 1 | 1 |
| Scarlett base 2.4 aygıtı, kapsam kısmi | 1 | 0 |
| Eksik sağlayıcı veya işlev | 242 | 247 |
| Gerçek oyun çalışırken doğrulanan uyumluluk | 0 | 0 |

Sınırlı Scarlett kayıtları eksik sağlayıcı veya işlev satırına dahildir. Salt okunur tekrar ölçümünde sağlayıcısız kayıt sayısı 240 doğrudan ve 246 bağlı. Bağımsız Win64 testte `D3D12XboxCreateDevice` base 2.4 aygıtı oluşturdu ve `D3D12SerializeVersionedRootSignature` v1.0/v1.1 blob'ları mevcut Vulkan aygıtında root nesnesine dönüştü. `D3D12ConfigureVirtualMemoryX` gerçek GPU adres eşlemesini sağlayamadığı için geçerli isteğe `E_NOTIMPL` döndürüyor ve sağlayıcısız grupta. Konsol komut ABI'si, Device11, konsol root bayrakları ve kalan root signature biçimleri açık. [Microsoft serileştirme sözleşmesi](https://learn.microsoft.com/en-us/windows/win32/api/d3d12/nf-d3d12-d3d12serializeversionedrootsignature)

The ten CRT memory and string providers reduce missing records from 284 to 278 directly and 299 to 294 in the DLL chain. Three direct and six transitive records moved from adjacent exports to native candidates. The WinMain command-line provider removes one further direct gap. Native RtlCaptureContext resolves one additional direct and six DLL-chain records, including a Kernel32 alias. The current 120 native and 206 adjacent names give 326 direct static candidates. The first original TLS process-attach branch returned in a Windows child probe. The title EXE entry and adjacent DLL initializers have yet to run. Scoped FLS providers clear eight startup records across the two VC runtime DLLs.

The refreshed read-only inventory found 260 unresolved direct records and 275 unresolved adjacent records. The shared C-locale integer parser provides nine Win64 names. Eight were missing in the EXE and two in adjacent DLLs (strtoull in libhttpclient.gdk and atol in vcruntime140). Mapped fixtures and Windows UCRT agreed on 13 cases. Pending integer conversion work includes wide locale handling and invalid-parameter callbacks. The largest direct groups remain network (40), CRT stdio (29), platform (20), and Win32 file (19). There are no delay imports and one partial storage provider.

The read-only media file contract now provides CreateFile2. The refreshed inventory has 260 unresolved direct and 274 unresolved adjacent records. The Bink module has 23 unresolved imports. A mapped synthetic PE verified the Win64 stack argument, read-only extended options, size, seek, short read and close. This is a bounded file-provider candidate. Bink initialization and decoding remain unverified. [Microsoft CreateFile2](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfile2)

InitializeSListHead provides one EXE and five adjacent records through the interlocked API set and its explicit Kernel32 equivalent. A mapped PE and Windows Kernel32 agree on all 16 header bytes and unchanged adjacent bytes. Unaligned and read-only guest outputs are rejected. The latest inventory has 327 direct static candidates, 259 missing direct and 269 missing adjacent records. Bink has 22 missing records. Interlocked list mutation and real startup remain outside this fixture. [Microsoft InitializeSListHead](https://learn.microsoft.com/en-us/windows/win32/api/interlockedapi/nf-interlockedapi-initializeslisthead)

The C-locale providers _stricmp, _strnicmp and _wcsnicmp cover three direct records and one adjacent libhttpclient.gdk record. The mapped PE and explicitly C-locale Windows UCRT matched on all eight comparisons, including unsigned non-ASCII bytes, UTF-16 code units, terminators and count limits. The current inventory has 330 direct static candidates, 256 missing direct and 268 missing adjacent records. Non-C locale and invalid-parameter CRT callbacks remain open. [Microsoft CRT comparisons](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/strnicmp-wcsnicmp-mbsnicmp-strnicmp-l-wcsnicmp-l-mbsnicmp-l)

The Win64 IAT now provides _itoa, strtok_s and wcstok_s. The mapped PE and Windows UCRT agreed on five integer formatting cases plus interleaved narrow and UTF-16 tokenization, including changing delimiters, pointer positions and the modified buffers. Invalid-parameter callback dispatch remains open. The read-only title inventory has 332 direct static candidates, 254 missing direct records and 267 missing adjacent records. [Microsoft tokenization contracts](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/strtok-s-strtok-s-l-wcstok-s-wcstok-s-l-mbstok-s-mbstok-s-l)

Checked CRT string copy and append now resolve strcpy_s, strcat_s, wcscpy_s and wcscat_s. A mapped PE and independently called Windows UCRT matched nine cases for return value, guest errno and exact destination bytes, including partial writes on ERANGE and rejection of an unterminated destination. Title-level invalid-parameter handler dispatch remains open. Current coverage is 335 direct static candidates, 251 missing direct records and 263 missing adjacent records. [Microsoft checked string copy](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/strcpy-s-wcscpy-s-mbscpy-s)

The Win64 IAT now provides strncpy_s, _wcsdup, wcscoll and _wcsicoll. Mapped PE fixtures and Windows UCRT agreed on bounded writes, _TRUNCATE and errno, UTF-16 copy ownership and C-locale collation. Non-C collation and guest invalid-parameter handler dispatch remain open. The read-only inventory has 338 direct static candidates, 248 unresolved direct records and 261 unresolved adjacent records. [Microsoft bounded copy](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/strncpy-s-strncpy-s-l-wcsncpy-s-wcsncpy-s-l-mbsncpy-s-mbsncpy-s-l)

The refreshed inventory has 340 direct static candidates, 246 unresolved direct records and 259 unresolved adjacent records. GetModuleFileNameA/W now read registered guest paths. The mapped PE fixture and Windows Kernel32 agreed on normal and truncated results, the capacity return and missing module errors. The mapped fixture also rejects read-only output regions. The ANSI path uses the bounded Windows-1252 profile. [Microsoft module filenames](https://learn.microsoft.com/windows/win32/api/libloaderapi/nf-libloaderapi-getmodulefilenamew)

LoadLibraryA/W, LoadLibraryExA/W with zero flags, and FreeLibrary now use the registered mapped-module namespace. These are scoped native provider candidates. The fixture validates DLL notifications, reference lifetime and failed initialization. Discovery of unregistered DLL dependency graphs and final title execution remain open. That checkpoint had 344 direct static candidates, 242 unresolved direct imports and 251 unresolved adjacent records. [Microsoft run-time linking](https://learn.microsoft.com/en-us/windows/desktop/Dlls/run-time-dynamic-linking)

GetModuleHandleExW provides one previously missing msvcp140.dll loader import. The registered-module implementation supports name and in-image address lookup, unchanged reference counts and pinning until teardown. Standalone tests cover reference lifetime and bounded outputs. A mapped synthetic PE looked up the already-loaded DLL by an export address before passing commands, shaders and texture data through DirectStorage to Vulkan. Independent Windows Kernel32 calls confirmed name and address lookup and the error for conflicting flags. Read-only enumeration now reports 344 direct static candidates, 242 unresolved direct imports and 250 unresolved adjacent records. Title behavior remains unverified. [Microsoft GetModuleHandleExW](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-getmodulehandleexw)

## Startup priorities

| Priority and scope | Previous EXE / DLL | Current EXE / DLL |
| --- | ---: | ---: |
| P0. Module loading, CRT bootstrap and SEH/FH4 | 18 / 63 | 14 / 51 |
| P0. Graphics, storage, file I/O and guest memory | 38 / 33 | 38 / 33 |
| P1. Threads, topology and synchronization | 23 / 37 | 23 / 37 |
| P1. Platform services, media, audio, input and presentation | 59 / 19 | 59 / 19 |
| P1. Remaining CRT support and string services | 63 / 81 | 63 / 81 |
| P2 until observed. Network, crypto, diagnostics and named pipes | 45 / 26 | 45 / 26 |
| **Total unresolved** | **246 / 259** | **242 / 247** |

These are priorities for investigation, based on dependency role and the existing startup evidence. The partial DirectStorage factory is tracked beside the unresolved total. The P0 lifecycle and handler queue includes one direct and ten adjacent RTL-support records, plus one direct and 12 adjacent error-handling records. Restoring a live context and running the title's FH4 handler remain open.

The refreshed read-only staging pass preserved all 587 unbound IAT slots, relocated both TLS callback addresses and constructed the 5,248-byte TLS block. The critical group still has 14 direct and 54 adjacent gaps. The CRT runtime accounts for 12 direct and 29 adjacent records, RTL support for 1 and 10, error handling for 1 and 12, and DLL loading for 0 and 3. `RtlVirtualUnwind` accounts for one direct and six adjacent gaps. `_initterm_e` is a native candidate and `__CxxFrameHandler4` is an adjacent export. General live unwind and context continuation remain open. [Microsoft x64 exception handling](https://learn.microsoft.com/en-us/cpp/build/exception-handling-x64)

A sealed owned PE now consumes both EXE TLS callbacks before loading its two DLLs and waits for the DirectStorage status before making fixture graphics calls. Its project-specific graphics thunk is bound only inside the integration fixture. The title inventory still has 242 unresolved direct and 250 unresolved adjacent records.

The same startup fixture now binds the existing CRT candidates `_initterm_e` and `_crt_atexit` through its owned EXE ranges. An initializer failure prevents storage and unwinds DLL lifetime in reverse order. Successful teardown executes the EXE's callback before DLL detach. These are fixture behavior results. The static P0 counts remain 14 direct and 54 adjacent.

The fixture graphics thunk returns the synchronous Vulkan test result before DLL detach. Renderer rejection of bad streamed material now reaches the guest as a failing HRESULT. This thunk stays outside the title provider inventory and gives no additional title import coverage.

The next P0 target is live AMD64 unwind and continuation (`RtlVirtualUnwind` spans 1 direct and 6 adjacent records), followed by DLL binding and CRT/TLS startup, then the remaining error-handling records. Registered DLL shutdown now releases every active mapping even if an earlier detach callback reports an exception. This was verified on an owned dependency graph. The latest census remains 14 direct and 54 adjacent P0 gaps, with 242 and 250 across all groups. [Microsoft RtlVirtualUnwind](https://learn.microsoft.com/en-us/windows/win32/api/winnt/nf-winnt-rtlvirtualunwind)

## Davranış kanıtı

| Kapsam | Doğrulanmış davranış | Açık kalan |
| --- | --- | --- |
| CRT ve süreç hazırlığı | Eşlenmiş sentetik PE üzerinden XMM argüman/sonuçları, yuvarlama, işaretli sıfır, sqrt domain hatası. Açıkça verilen dar command line, argc/argv ve ortam dizisi okundu. Dokuz C locale karakter çağrısında ASCII, EOF ve vertical tab sınandı. | Yerel kod sayfası ve wildcard genişletme. Süreç düzeyinde atexit/_cexit ve SEH filtreleri. |
| CRT memory and strings | Checked unsigned byte comparison, 16-bit wchar_t, code-unit search, bounded lengths and NUL padding in a mapped PE. | Locale and secure CRT variants. |
| Win32 | Sentetik PE üzerinden Sleep süresi ve UTC SYSTEMTIME. Kernel32 üzerinden GetModuleHandleW ve GetProcAddress ad/ordinal çağrısı. Kritik bölge recursion, nonblocking try, bekleme ve sahiplik. Koşul değişkenlerinde wake-one, wake-all, timeout ve kilidin geri alınması. | Eksik handle, dosya, threadpool ve gerçek misafir thread yaşam döngüsü. |
| SRW ve koşullar | Win64 PE üzerinden shared/exclusive acquire, try ve timeout sonrası aynı modda sahiplik doğrulandı. Rust testi iki okuyucuyu ve koşul bildirimini sınadı. | Gerçek oyunun iş parçacığı yaşam döngüsü. |
| Yukarı akış DLL zinciri | İki ayrı eşlenmiş sentetik DLL, bağımlılık önce olacak şekilde TLS ve DllMain çalıştırdı. İkinci DLL hata verdiğinde EXE başlamadı. Ayrı bir zincirde DllMain, EXE başlamadan aynı misafir argc/argv durumuna ulaştı. | Gerçek DLL transitif IAT bağları, Linux GS çağrısı, exception dispatch ve oyun girişi. |
| Linux | The user reports 38 native and 96 Python WSL passes with two skips. | Linux verification of the new CRT string providers. |
| CRT sonlandırma | Mapped DLL attach sırasında kayıt yaptı, EXE kendi tablosunu kullandı ve DLL callbacki detach sırasında çalıştı. LIFO, bozuk hedefler ve yeniden başlatma gereksinimi sınandı. | Gerçek CRT sonlandırma ve misafirler arası thread davranışı. |
| Çok modüllü GS/TLS | Ayrı TLS slotlarını, hizalamayı ve yalıtımı denetleyen taşınabilir test geçti. | Linux-only eşlenmiş DLL/EXE GS testi WSL erişim engeli nedeniyle bekliyor. |
| AMD64 unwind | XMM6–XMM15 save kayıtları ve 128 bit geri yükleme sınandı. Yakın kayıt için Windows RtlVirtualUnwind ile eşleşti. | İlk oyun TLS callback’i bitişik VCRUNTIME140_1 içindeki __CxxFrameHandler4’e gidiyor. Başlık EHs/noexcept gösteriyor, unwind ve try tablosu bayrakları kapalı. Sentetik Win64 handler search ve unwind çağrılarını aldı. Misafir stack snapshot dolaşımı ve Linux fault snapshot ile Win64 handler çağrısı sınandı. Ayrı worker canlı CPU hatası yakalıyor. Windows okuma/yazma testi geçti. Linux derleme ve ucontext doğrulaması, context restore ve gerçek FH4 açık. |
| DirectStorage | Synthetic coverage includes FactoryX2 staging, indexed StatusArrayX results, FileX lifetime, parallel host reads and native QueueX CancelRequestsWithTag before Submit. The integration probe consumed the completed payload in a Vulkan indirect draw. | Title-facing COM coverage, simultaneous native COM queues and event/fence scheduling. |

RtlVirtualUnwind remains unresolved for the title. The opt-in AMD64 V1 path validates the registered function and now produces optional integer and XMM save-slot pointers on a snapshot and a bounded live guest frame. The snapshot's pointer output matched Windows ntdll for RBX and XMM6 and preserved all unrelated slots. The reread inventory still reports seven missing records for this symbol (one direct, six adjacent). General guest stack registration, context continuation and real title FH4 execution remain open. [Microsoft RtlVirtualUnwind](https://learn.microsoft.com/en-us/windows/win32/api/winnt/nf-winnt-rtlvirtualunwind)

The latest read-only census rechecked all startup groups. There are 14 direct and 54 adjacent P0 gaps, and 242 direct and 250 adjacent gaps overall.

| Priority | Remaining direct / adjacent | Next behavioral dependency |
| --- | ---: | --- |
| AMD64 RTL support | 1 / 10 | `RtlVirtualUnwind` (1 / 6) now recognizes `RET imm16` and matches Windows' virtual caller stack adjustment. General guest stack registration and continuation remain open. |
| CRT startup and cleanup | 12 / 29 | Scoped `_cexit` (1 / 5) now flushes and closes registered host-backed streams after its callbacks. Title `FILE` bindings, global cleanup and process shutdown integration remain open. |
| DLL notifications | 0 / 3 | The managed joined worker delivers attach/detach through the same loader that implements scoped `DisableThreadLibraryCalls`. General asynchronous guest thread handles, per-module static GS/TLS and concurrent load/unload remain open. |
| Exception API delivery | 1 / 12 | A joined worker can invoke the parent process's `UnhandledExceptionFilter` (1 / 6) with owned exception data. General signal dispatch, default/debugger policy and live context continuation remain open. |

All four scoped paths remain outside general provider coverage. The new read-only census shows the same 14/54 P0 and 242/250 overall gaps. [Microsoft RtlVirtualUnwind](https://learn.microsoft.com/en-us/windows/win32/api/winnt/nf-winnt-rtlvirtualunwind) [Microsoft CRT cleanup](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/cexit-c-exit) [Microsoft DLL thread notifications](https://learn.microsoft.com/en-us/windows/win32/api/libloaderapi/nf-libloaderapi-disablethreadlibrarycalls) [Microsoft UnhandledExceptionFilter](https://learn.microsoft.com/en-us/windows/win32/api/errhandlingapi/nf-errhandlingapi-unhandledexceptionfilter)

The application runner reports missing imports before mapping, with importer, DLL, symbol or ordinal, IAT RVA, API family and reason. Its application profile binds a subset of native candidates with a live host context. Storage fixture providers and the unmapped Scarlett graphics ABI remain unresolved here. This does not change the title census.

For first-frame work, address the 14/54 bootstrap and exception gaps first, then the 38/33 graphics, storage, file I/O and guest memory group, then the thread/synchronization and platform/media groups. The graphics family itself contributes 5 direct and 1 adjacent unresolved records. Establish the actual initial call sequence before turning the remaining CRT and network gaps into startup requirements.

The general runner now exposes `riko-app.dll!RikoAppCall` when an asset mount or Vulkan device is configured. This project-owned ABI connects exact flat-buffer storage transfers and RGBA presentation to the application loader. Scarlett `DStorageGetFactory` and D3D12.x imports retain their previous classifications.

The runtime application profile now also binds Win32 read-only asset calls and opt-in standard Vulkan startup exports. An independently compiled program verified documented storage and enumeration behavior. These application profiles do not add any providers to the current title inventory. The read-only recount remains 242 direct, 250 adjacent and 14/54 in the critical bootstrap group.

The opt-in desktop profile binds `d3d12.dll!D3D12CreateDevice` for an independently compiled SDK application. Windows verified `ID3D12Device`, DIRECT queue creation, COM ownership and a Vulkan-backed UPLOAD buffer through `ID3D12Resource::Map` and `Unmap`. The renderer presented an image via a project-owned buffer bridge. `ExecuteCommandLists`, fences, texture and descriptor creation, DXGI swapchains and the Scarlett `d3d12_xs.dll` ABI remain unsupported. HRESULT methods with no implementation report `E_NOTIMPL`. Counts remain 242 unresolved direct records and 250 adjacent DLL records. [Microsoft D3D12CreateDevice](https://learn.microsoft.com/en-us/windows/win32/api/d3d12/nf-d3d12-d3d12createdevice) [Microsoft D3D12 queue creation](https://learn.microsoft.com/en-us/windows/win32/api/d3d12/nf-d3d12-id3d12device-createcommandqueue)

Update to the desktop profile. Standard D3D12 API calls now create DIRECT command lists, execute Vulkan copies and full RTV clears, query fences on the synchronous submission path and read back RGBA8 render targets with validated state transitions. The separate C++ SDK client verified buffer data, pixel data, fence values and invalid list handling on Windows. DXGI is diagnosed as unavailable before mapping. The Scarlett graphics inventory is unchanged.

DirectStorage COM is still partial. The native factory fixture matches a fixed IID span and one fixed path and owns one file, queue and status array within its invocation. General application binding needs checked guest request layouts and path ranges, COM lifetimes across calls and multiple queues, concurrent submission, cancellation and fence/event/error completion. Compressed and GPU destinations require separate support. The general runner's positioned read-only backend covers flat host buffers. The title-facing factory remains unresolved. [Microsoft IDStorageQueueX](https://learn.microsoft.com/en-us/gaming/gdk/docs/reference/system/dstorage/interfaces/idstoragequeuex/idstoragequeuex)

The application-only DirectStorage profile now binds the factory behind an explicit read-only asset mount. The independent Windows PE validated the session-owned factory, multiple files and queues, flat reads, status completion, cancellation and invalid-path handling. Its scope excludes asynchronous/automatic submission, GPU and compressed destinations, and event/fence notifications. Startup inventory classification remains partial and counts are unchanged at 242 direct and 250 adjacent. Title execution remains unverified.

Desktop DXGI is available to opted-in applications. An SDK client used `CreateDXGIFactory2`, `CreateSwapChainForHwnd`, `GetBuffer` and `Present` for two rendered and presented back buffers on Windows. Supported presentation is windowed Vulkan WSI with RGBA8 and FIFO. Linux execution of this new profile remains pending, and the title import inventory is unaffected.

Opt-in application DirectStorage now covers RFC 1950 decompression and an owned, actively mapped D3D12 UPLOAD destination. Windows tests verified Vulkan copy/readback and rejection of invalidated mappings. The first Linux verification of this extension is pending. Scarlett physical-page destinations and device-local resources are still outside this provider's scope.

The scoped desktop D3D12 path now includes real graphics PSO creation, a root constant range and RTV binding. The independent SDK client executed translated SM5 shaders, checked the rendered pixels and presented two frames via DXGI. This adds no provider to the Scarlett ABI inventory.

Linux'ta CRT matematiği libm, UTC dönüşümü libc gmtime_r, bekleme Rust std üzerinden yürür. Windows testleri aynı Win64 girişlerini platforma uygun host işlemleriyle sınar. [Microsoft CRT matematik davranışı](https://learn.microsoft.com/en-us/cpp/c-runtime-library/floating-point-support)

VIctory-NVIDIA için yerel origin ile eşleşen d12eb1b revizyonunun Windows yükleyicisi, import sağlayıcı ayrımı, TLS ve DLL attach akışı incelendi. GPL-3.0-or-later kaynak referans olarak kullanıldı. RikoOS'a kaynak kopyalanmadı. Uzak depo ve public API ajan ağından erişilemediği için güncel uzak revizyon teyit edilmedi. [VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA)

## Bağlı DLL eksik kayıtları

| DLL | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `msvcp140.dll` | 149 | 146 | 104 |
| `libhttpclient.gdk.dll` | 131 | 116 | 86 |
| `bink2scarlett.dll` | 41 | 38 | 22 |
| `xboxbvhbuilder.dll` | 31 | 29 | 17 |
| `vcruntime140.dll` | 29 | 29 | 11 |
| `vcruntime140_1.dll` | 19 | 19 | 7 |
| `amd_fidelityfx_loader_xbox.dll` | 9 | 7 | 3 |
| **Toplam** | **409** | **384** | **250** |

| API ailesi | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `crt.runtime` | 54 | 44 | 29 |
| `win32.synch` | 48 | 46 | 6 |
| `crt.stdio` | 42 | 42 | 42 |
| `crt.string` | 27 | 27 | 5 |
| `win32.processthreads` | 23 | 20 | 14 |
| `win32.file` | 21 | 19 | 18 |
| `win32.rtlsupport` | 20 | 19 | 10 |
| `win32.errorhandling` | 19 | 18 | 12 |
| `win32.libraryloader` | 16 | 14 | 3 |
| `network` | 15 | 15 | 15 |
| `win32.threadpool` | 14 | 14 | 14 |
| `crt.locale` | 9 | 9 | 9 |
| `crt.math` | 9 | 8 | 4 |
| `crt.time` | 9 | 9 | 9 |
| `crt.convert` | 8 | 8 | 6 |
| `platform` | 8 | 8 | 8 |
| `win32.fibers` | 8 | 8 | 0 |
| `win32.debug` | 7 | 7 | 7 |
| `win32.interlocked` | 7 | 7 | 2 |
| `crt.filesystem` | 6 | 6 | 6 |
| `win32.localization` | 6 | 6 | 6 |
| `win32.crypto` | 4 | 4 | 4 |
| `win32.string` | 4 | 4 | 4 |
| `win32.util` | 4 | 4 | 0 |
| `crt.heap` | 3 | 3 | 3 |
| `memory` | 3 | 3 | 3 |
| `win32.com` | 3 | 3 | 3 |
| `win32.sysinfo` | 3 | 2 | 1 |
| `audio` | 1 | 1 | 1 |
| `crt.environment` | 1 | 1 | 1 |
| `crt.utility` | 1 | 1 | 1 |
| `graphics` | 1 | 1 | 1 |
| `win32.handle` | 1 | 0 | 0 |
| `win32.heap` | 1 | 1 | 1 |
| `win32.memory` | 1 | 1 | 1 |
| `win32.processtopology-obsolete` | 1 | 1 | 1 |
| `win32.profile` | 1 | 0 | 0 |
| **Toplam** | **409** | **384** | **250** |


Tam sınıflandırmayı tekrar almak için `python -m runtime.startup_check <yerel-PE> --dependencies` çalıştırılır. `--details` yerel kullanım için sağlayıcı, sembol, importer ve karar satırlarını ekler.

Sonraki adım Linux GS zincir testini çalıştırmak, ardından TLS callbackinde gereken SEH arama ve unwind akışını yürütülebilir sentetik bir fixture ile doğrulamak. Salt okunur oyun preflight 598.282 relocation ve iki TLS callback adresini denetledi. 587 IAT slotu korunarak eşlenmiş veride bekletildi.
