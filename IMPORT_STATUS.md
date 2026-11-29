# Import durumu

## Ölçüm sınırı

Scarlett EXE ve yanındaki yedi AMD64 DLL salt okunur incelendi. Ölçüm import kayıtlarını sayar. Aynı sembol birden fazla modülde görünüyorsa her kayıt ayrı sayılır. Yerel DLL eşleşmesi, ilgili sembolün export tablosunda bulunduğunu gösterir.

| Durum | Doğrudan EXE | Bağlı DLL zinciri |
| --- | ---: | ---: |
| Toplam import kaydı | 587 | 599 |
| Native prototipte doğrudan ad eşleşmesi | 120 | 201 |
| Açık Kernel32 sağlayıcı eşlemesi | 0 | 23 |
| Bitişik DLL'de doğrulanan export adı veya ordinal | 206 | 100 |
| FactoryX2 ve staging doğrulandı, kapsam kısmi | 1 | 0 |
| Eksik sağlayıcı veya işlev | 260 | 275 |
| Gerçek oyun çalışırken doğrulanan uyumluluk | 0 | 0 |

The ten CRT memory and string providers reduce missing records from 284 to 278 directly and 299 to 294 in the DLL chain. Three direct and six transitive records moved from adjacent exports to native candidates. The WinMain command-line provider removes one further direct gap. Native RtlCaptureContext resolves one additional direct and six DLL-chain records, including a Kernel32 alias. The current 120 native and 206 adjacent names give 326 direct static candidates. The first original TLS process-attach branch returned in a Windows child probe. The title EXE entry and adjacent DLL initializers have yet to run. Scoped FLS providers clear eight startup records across the two VC runtime DLLs.

The refreshed read-only inventory found 260 unresolved direct records and 275 unresolved adjacent records. The shared C-locale integer parser provides nine Win64 names. Eight were missing in the EXE and two in adjacent DLLs (strtoull in libhttpclient.gdk and atol in vcruntime140). Mapped fixtures and Windows UCRT agreed on 13 cases. Pending integer conversion work includes wide locale handling and invalid-parameter callbacks. The largest direct groups remain network (40), CRT stdio (29), platform (20), and Win32 file (19). There are no delay imports and one partial storage provider.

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

RtlVirtualUnwind remains unresolved for the title. The opt-in sealed fixture validates the registered function and uses the owned AMD64 V1 decoder with either a snapshot or a bounded live guest stack. General context-pointer output and real title FH4 execution remain open.

Linux'ta CRT matematiği libm, UTC dönüşümü libc gmtime_r, bekleme Rust std üzerinden yürür. Windows testleri aynı Win64 girişlerini platforma uygun host işlemleriyle sınar. [Microsoft CRT matematik davranışı](https://learn.microsoft.com/en-us/cpp/c-runtime-library/floating-point-support)

VIctory-NVIDIA için yerel origin ile eşleşen d12eb1b revizyonunun Windows yükleyicisi, import sağlayıcı ayrımı, TLS ve DLL attach akışı incelendi. GPL-3.0-or-later kaynak referans olarak kullanıldı. RikoOS'a kaynak kopyalanmadı. Uzak depo ve public API ajan ağından erişilemediği için güncel uzak revizyon teyit edilmedi. [VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA)

## Bağlı DLL eksik kayıtları

| DLL | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `msvcp140.dll` | 149 | 146 | 110 |
| `libhttpclient.gdk.dll` | 131 | 116 | 95 |
| `bink2scarlett.dll` | 41 | 38 | 24 |
| `xboxbvhbuilder.dll` | 31 | 29 | 19 |
| `vcruntime140.dll` | 29 | 29 | 14 |
| `vcruntime140_1.dll` | 19 | 19 | 8 |
| `amd_fidelityfx_loader_xbox.dll` | 9 | 7 | 5 |
| **Toplam** | **409** | **384** | **275** |

| API ailesi | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `crt.runtime` | 54 | 44 | 29 |
| `win32.synch` | 48 | 46 | 6 |
| `crt.stdio` | 42 | 42 | 42 |
| `crt.string` | 27 | 27 | 13 |
| `win32.processthreads` | 23 | 20 | 14 |
| `win32.file` | 21 | 19 | 19 |
| `win32.rtlsupport` | 20 | 19 | 10 |
| `win32.errorhandling` | 19 | 18 | 12 |
| `win32.libraryloader` | 16 | 14 | 14 |
| `network` | 15 | 15 | 15 |
| `win32.threadpool` | 14 | 14 | 14 |
| `crt.locale` | 9 | 9 | 9 |
| `crt.math` | 9 | 8 | 4 |
| `crt.time` | 9 | 9 | 9 |
| `crt.convert` | 8 | 8 | 6 |
| `platform` | 8 | 8 | 8 |
| `win32.fibers` | 8 | 8 | 0 |
| `win32.debug` | 7 | 7 | 7 |
| `win32.interlocked` | 7 | 7 | 7 |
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
| **Toplam** | **409** | **384** | **275** |


Tam sınıflandırmayı tekrar almak için `python -m runtime.startup_check <yerel-PE> --dependencies` çalıştırılır. `--details` yerel kullanım için sağlayıcı, sembol, importer ve karar satırlarını ekler.

Sonraki adım Linux GS zincir testini çalıştırmak, ardından TLS callbackinde gereken SEH arama ve unwind akışını yürütülebilir sentetik bir fixture ile doğrulamak. Salt okunur oyun preflight 598.282 relocation ve iki TLS callback adresini denetledi. 587 IAT slotu korunarak eşlenmiş veride bekletildi.
