# RikoProbe

Proje kökünde aşağıdaki komutlar çalışır. Python 3.10+, GPU sorguları için `vulkaninfo` ve NVIDIA sürücüsünün `nvidia-smi` aracı gerekir. İsteğe bağlı `pefile` kuruluysa statik PE import tablosu okunur. Özet ve bütün örnekler kökteki `hardware-report.json` dosyasındadır.

```powershell
python probe/rikoprobe.py --output hardware-report.json --game-root 'D:\Games\LocalTitle' --read-benchmark
python -m unittest discover -s probe -v
```

Linux'ta aynı komutta bağlanmış oyun klasörünün Linux yolu verilir. Aygıt sorguları `lscpu`, `lsblk`, `findmnt`, `systemd-detect-virt` ve sysfs üzerinden yapılır. WSL, algılanan VM ve sanallaştırması belirsiz Linux için ayrı ortam etiketleri kullanılır. Linux donanım sorguları bu oturumda fiziksel makinede sınanmadı. `--game-root` verilmezse yalnızca donanım sorgulanır. Eksik araçlar JSON'a hata olarak yazılır. Üst düzey bir sağlayıcı başarısızsa işlem kodu 1 olur.

## Windows ölçümü

- BIOS, G513IC modelini bildirdi. 4800H üzerinde sekiz SMT çifti ve dörder çekirdeğe bağlı iki ayrı 4 MiB L3 önbellek görüldü. AVX2 işletim sistemi üzerinden kullanılabilir. Takılı bellek 16 GiB.
- Panelin PnP ebeveyni AMD `1002:1636`. AMD sürücüsü Vulkan 1.2.182 ve NVIDIA `10de:25a2` Vulkan 1.4.351 bildiriyor. RTX 3050 üzerinde 4096 MiB fiziksel bellek, örnek anında 3,29 GiB cihaz-yerel Vulkan bütçesi ve PCIe 3 ×8 bağlantı ölçüldü. GPU'ların `heaps`, `memory_types`, uzantı ve shader özellikleri raporda ayrı listelenir. NVIDIA güç tavanı ölçüm anında 85 W, sıcaklık 48 °C idi.
- Oyun biriminin salt okunur depolama tanımlayıcısı USB ve “WD USB Elements Device” bildirdi. Fiziksel ortam teknolojisi tanımlayıcıdan doğrulanamıyor. USB hub port sorgusunda aynı köprü (`04e8:6031`) High-Speed sınıfında çalışıyordu. Bu USB 2.0 için nominal 480 Mbit/s sinyal hızıdır. Diğer görünen disk dahili NVMe idi. Ayrı USB sistem diskiyle eşzamanlı çekişme ölçümü bekliyor.
- QD1'de `levels.rpf` içinden 64 × 1 MiB ardışık okumanın ortalaması **37,64 MiB/s**. Dosyaya yayılmış 64 × 4 KiB okumada p50 **0,291 ms**, p95 **0,344 ms**. `FILE_FLAG_NO_BUFFERING` işletim sistemi sayfa önbelleğini atlar. Aynı ofsetler daha önce de okundu, köprü ve disk önbellekleri etkin olabilir. Uzun süreli akış, eşzamanlı trafik ve oyun içi kare süresi ayrı ölçümler gerektirir.
- 112 normal dosyanın toplamı 224.016.088.449 bayt (208,631 GiB). 22 RPF, 57 TTPF, düzen XML'inde 25 `Chunk` ve 104 `FileGroup` bulundu. Manifest sürümü 1.0.2.1, yürütülebilir hedefi Scarlett, SMT açık, Lockhart ve Anaconda bellek profilleri Advanced. PE AMD64 statik import tablosunda 68 DLL yer alıyor. `d3d12_xs.dll`, `xg_xs.dll`, `xapu.dll`, `GameInput.dll` ve `xmem.dll` çalışma ortamı araştırmasına somut giriş noktalarıdır. Arşiv içeriği, save akışı, belirli bir GPU komutunun çalışma sıklığı veya render doğruluğu bu envanterden çıkarılamaz.

İlk WMI/CIM denemeleri erişim hatası verdi. Tekrarlanabilir Windows yolu Win32 topoloji ve bellek API'lerini, kayıt defterini, PnP ebeveyn zincirlerini ve salt okunur aygıt sorgularını kullanır. CPU sıcaklığı ve güç sınırı ile entegre GPU sıcaklığı ve güç tüketimi için ölçüm eksik. USB disk testi doğrulanmış USB biriminde normal bir dosya tanıtıcısı kullanır. Paket içine rapor yazma reddi, eksik paket durumunda raporun korunması ve örnek paket envanteri otomatik testlerle doğrulandı.
