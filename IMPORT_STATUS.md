# Import durumu

## Ölçüm sınırı

Scarlett EXE ve yanındaki yedi AMD64 DLL salt okunur incelendi. Ölçüm import kayıtlarını sayar. Aynı sembol birden fazla modülde görünüyorsa her kayıt ayrı sayılır. Yerel DLL eşleşmesi, ilgili sembolün export tablosunda bulunduğunu gösterir.

| Durum | Doğrudan EXE | Bağlı DLL zinciri |
| --- | ---: | ---: |
| Toplam import kaydı | 587 | 599 |
| Native prototipte doğrudan ad eşleşmesi | 80 | 143 |
| Açık Kernel32 sağlayıcı eşlemesi | 0 | 17 |
| Bitişik DLL'de doğrulanan export adı veya ordinal | 209 | 106 |
| Yalnız sentetik IID ile DirectStorage | 1 | 0 |
| Eksik sağlayıcı veya işlev | 297 | 333 |
| Gerçek oyun çalışırken doğrulanan uyumluluk | 0 | 0 |

Önceki salt okunur ölçümde 345 doğrudan ve 409 bağlı DLL kaydı sağlayıcısızdı. Önceki tur 336 doğrudan ve 384 bağlı eksikle başlayıp 323 ve 347 ile kapandı. Bu turdaki ölçümler 297 ve 333 eksik kayıt gösterdi. Üç CRT sonlandırma ve 24 matematik işlevi eklendi. Toplamda 26 doğrudan ve 14 bağlı kayıt statik olarak native sağlayıcıya bağlanabilir hale geldi. 80 native isim ve 209 bitişik export toplam 289 aday oluşturur. Bitişik exportların transitif bağımlılıkları açık. 300 gerçek sağlayıcı hedefi henüz karşılanmadı. Gerçek DLL initializer'ları ve oyun entry point'i yürütülmedi.

## Davranış kanıtı

| Kapsam | Doğrulanmış davranış | Açık kalan |
| --- | --- | --- |
| CRT ve süreç hazırlığı | Eşlenmiş sentetik PE üzerinden XMM argüman/sonuçları, yuvarlama, işaretli sıfır, sqrt domain hatası. Açıkça verilen dar command line, argc/argv ve ortam dizisi okundu. Dokuz C locale karakter çağrısında ASCII, EOF ve vertical tab sınandı. | Yerel kod sayfası ve wildcard genişletme. Süreç düzeyinde atexit/_cexit ve SEH filtreleri. |
| Win32 | Sentetik PE üzerinden Sleep süresi ve UTC SYSTEMTIME. Kernel32 üzerinden GetModuleHandleW ve GetProcAddress ad/ordinal çağrısı. Kritik bölge recursion, nonblocking try, bekleme ve sahiplik. Koşul değişkenlerinde wake-one, wake-all, timeout ve kilidin geri alınması. | Eksik handle, dosya, threadpool, SRW bekleme ve gerçek misafir thread yaşam döngüsü. |
| Yukarı akış DLL zinciri | İki ayrı eşlenmiş sentetik DLL, bağımlılık önce olacak şekilde TLS ve DllMain çalıştırdı. İkinci DLL hata verdiğinde EXE başlamadı. Ayrı bir zincirde DllMain, EXE başlamadan aynı misafir argc/argv durumuna ulaştı. | Gerçek DLL transitif IAT bağları, Linux GS çağrısı, exception dispatch ve oyun girişi. |
| Linux | Kullanıcı bir önceki sürümde Debian 13.5 WSL2 üzerinde 18/18 native ve 86 Python testi, bir atlama bildirdi. | Güncel libm/gmtime_r, CRT süreç ve sonlandırma tabloları, DLL attach ve çok modüllü GS/TLS Linux koşusu. |
| CRT sonlandırma | Mapped DLL attach sırasında kayıt yaptı, EXE kendi tablosunu kullandı ve DLL callbacki detach sırasında çalıştı. LIFO, bozuk hedefler ve yeniden başlatma gereksinimi sınandı. | Gerçek CRT sonlandırma ve misafirler arası thread davranışı. |
| Çok modüllü GS/TLS | Ayrı TLS slotlarını, hizalamayı ve yalıtımı denetleyen taşınabilir test geçti. | Linux-only eşlenmiş DLL/EXE GS testi WSL erişim engeli nedeniyle bekliyor. |
| AMD64 unwind | XMM6–XMM15 save kayıtları ve 128 bit geri yükleme sınandı. Yakın kayıt için Windows RtlVirtualUnwind ile eşleşti. | Misafir SEH dispatch, zincirli kayıtlar ve handler çağrıları. |
| DirectStorage | Önceki sentetik IID ve kısıtlı dosya kuyruğu testleri. | Başlığın istediği IID, Xbox arayüzü ve gerçek çağrılar. |

Linux'ta CRT matematiği libm, UTC dönüşümü libc gmtime_r, bekleme Rust std üzerinden yürür. Windows testleri aynı Win64 girişlerini platforma uygun host işlemleriyle sınar. [Microsoft CRT matematik davranışı](https://learn.microsoft.com/en-us/cpp/c-runtime-library/floating-point-support)

VIctory-NVIDIA için yerel origin ile eşleşen d12eb1b revizyonunun Windows yükleyicisi, import sağlayıcı ayrımı, TLS ve DLL attach akışı incelendi. GPL-3.0-or-later kaynak referans olarak kullanıldı. RikoOS'a kaynak kopyalanmadı. Uzak depo ve public API ajan ağından erişilemediği için güncel uzak revizyon teyit edilmedi. [VIctory-NVIDIA](https://github.com/trustno1-coder/VIctory-NVIDIA)

## Bağlı DLL eksik kayıtları

| DLL | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `msvcp140.dll` | 149 | 146 | 125 |
| `libhttpclient.gdk.dll` | 131 | 116 | 107 |
| `bink2scarlett.dll` | 41 | 38 | 28 |
| `xboxbvhbuilder.dll` | 31 | 29 | 26 |
| `vcruntime140.dll` | 29 | 29 | 25 |
| `vcruntime140_1.dll` | 19 | 19 | 17 |
| `amd_fidelityfx_loader_xbox.dll` | 9 | 7 | 5 |
| **Toplam** | **409** | **384** | **333** |

| API ailesi | İlk ölçüm | Tur başlangıcı | Güncel |
| --- | ---: | ---: | ---: |
| `crt.runtime` | 54 | 44 | 32 |
| `win32.synch` | 48 | 46 | 17 |
| `crt.stdio` | 42 | 42 | 42 |
| `crt.string` | 27 | 27 | 19 |
| `win32.processthreads` | 23 | 20 | 20 |
| `win32.file` | 21 | 19 | 19 |
| `win32.rtlsupport` | 20 | 19 | 19 |
| `win32.errorhandling` | 19 | 18 | 18 |
| `win32.libraryloader` | 16 | 14 | 14 |
| `network` | 15 | 15 | 15 |
| `win32.threadpool` | 14 | 14 | 14 |
| `crt.locale` | 9 | 9 | 9 |
| `crt.math` | 9 | 8 | 6 |
| `crt.time` | 9 | 9 | 9 |
| `crt.convert` | 8 | 8 | 8 |
| `platform` | 8 | 8 | 8 |
| `win32.fibers` | 8 | 8 | 8 |
| `win32.debug` | 7 | 7 | 7 |
| `win32.interlocked` | 7 | 7 | 7 |
| `crt.filesystem` | 6 | 6 | 6 |
| `win32.localization` | 6 | 6 | 6 |
| `win32.crypto` | 4 | 4 | 4 |
| `win32.string` | 4 | 4 | 4 |
| `win32.util` | 4 | 4 | 4 |
| `crt.heap` | 3 | 3 | 3 |
| `memory` | 3 | 3 | 3 |
| `win32.com` | 3 | 3 | 3 |
| `win32.sysinfo` | 3 | 2 | 2 |
| `audio` | 1 | 1 | 1 |
| `crt.environment` | 1 | 1 | 1 |
| `crt.utility` | 1 | 1 | 1 |
| `graphics` | 1 | 1 | 1 |
| `win32.handle` | 1 | 0 | 0 |
| `win32.heap` | 1 | 1 | 1 |
| `win32.memory` | 1 | 1 | 1 |
| `win32.processtopology-obsolete` | 1 | 1 | 1 |
| `win32.profile` | 1 | 0 | 0 |
| **Toplam** | **409** | **384** | **333** |


Tam sınıflandırmayı tekrar almak için `python -m runtime.startup_check <yerel-PE> --dependencies` çalıştırılır. `--details` yerel kullanım için sağlayıcı, sembol, importer ve karar satırlarını ekler.

Sonraki adım Linux GS zincir testini çalıştırmak, ardından SRW kilitlerini ve SEH dispatch için zincirli/handler içeren unwind kayıtlarını geliştirmek. Salt okunur oyun preflight 598.282 relocation ve iki TLS callback adresini denetledi. 587 IAT slotu korunarak eşlenmiş veride bekletildi.
