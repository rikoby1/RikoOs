# RikoGPU referans testi

Derleme `spirv-val` ile Vulkan 1.1 shader doğrulaması çalıştırır. Yükleme sırasında SPIR-V başlığı sürücüye geçilmeden kontrol edilir. Image ve buffer ayırmaları, seçilen fiziksel GPU ve bellek yığını için kapasiteyi ve sürücü destekliyorsa güncel VK_EXT_memory_budget tahminini kontrol eder. Bu denetim sürücünün ayırma sonucuna ek olarak çalışır.

`python graphics/check.py` proje kökünden CMake ile C++17 programını ve üç GLSL modülünü artımlı derler. Vulkan 1.1, glslc, CMake 3.20+, bir C++ derleyicisi ve varsayılan modda Khronos validation katmanı gerekir. Windows'ta kurulu Visual Studio Build Tools, SDK ve Ninja otomatik aranır. Çıktı `graphics/build/compiled-windows/results.json` (Windows) / `graphics/build/compiled-linux/results.json` (Linux, WSL) dosyasına yazılır. Fiziksel Linux koşusunu donanım raporuyla birlikte etiketlemek gerekir.

`--gpu 1` yalnızca numarası verilen fiziksel aygıtı sınar. Numaralar sürücüye ve oturuma göre değişebilir. `--no-validation` katmanı kapatır. `--output DOSYA` farklı bir sonuç dosyası seçer. Eksik shader, aygıt, katman, bozuk piksel, aktarım uyuşmazlığı veya zaman aşımında komut başarısız olur.

## Ölçüm yöntemi

- 128×96 RGBA8 hedef, mavi arka plan ve tek üçgen. CPU 2×2 dokuyu staging buffer'a yazar. GPU dokuyu optimal tiling ile alır, layout geçişini uygular ve descriptor üzerinden örnekler. Çizim sonrası hedef host belleğine kopyalanır. CPU her pikselin kapsamasını ve beklenen RGBA değerini bağımsız hesaplar.
- Negatif kontrolde farklı bir fragment shader üçgeni eflatun çizer. Testin tam 3.456 hatalı piksel bildirip başarısız olması gerekir.
- Her aygıt çifti için 4 MiB'lik adres ve tur bağımlı veri üretilir. Kaynak aygıt belleği → host readback → CPU memcpy → hedef upload → hedef aygıt belleği yolu ölçülür. İki submit/fence beklemesi ile gerekirse invalidation/flush süreye dahildir. Hedefin ek bir readback ile her sözcüğünün doğrulanması süre dışında kalır. Altı turdan ilk tur ısınmadır. Host okumalarında HOST_CACHED tercih edilir. Birleşik bellekli aygıtta device-local tipi fiziksel sistem RAM'ini kullanabilir.
- Tüm aygıt çiftleri ve aynı aygıt üzerindeki döngüler bağımsız ölçülür. Seri aktarım ölçümü, PRIME sunumu, DMA-BUF paylaşımı, doğrudan peer erişimi, GPU zaman damgası veya oyun kare süresi hakkında sonuç vermez.

## Windows sonuçları

### Xbox shader kapsayıcısı ve scalar lowering

`python -m graphics.check_rdna2`, sentetik DXBC/XDAT/XBCH/FSSM kaydından RDNA2 kodunu çıkarır, desteklenen scalar işlemleri GLSL ve SPIR-V'ye dönüştürür ve Vulkan'da piksel çıktısını doğrular. AMD ve NVIDIA üzerinde 12.288/12.288 doğru piksel ve sıfır doğrulama hatası gözlendi. RDNA2 toplama girdisinin değiştirilmesi Radeon üzerinde 1.872 pikseli değiştirdi.

`python -m graphics.shader_pack <yerel-shaders.rpf> --limit 128`, ilk 8 MiB içinde okunabilir shader kayıtlarını salt okunur inceler. İstatistik döndürür, kayıt veya shader baytlarını dosyaya çıkarmaz. Doğrulanan yerel örnekte 128 kayıttan 130 wave64 aşaması okundu. Ham DEFLATE sonundaki 12 baytlık trailer opak, yalnızca gözlenen kayıt bayraklarında kabul edilir. 130 aşamanın tamamında mevcut scalar kapsamın dışında komut veya kaynak bulundu. Gerçek oyun shader'ı çalıştırılmadı.

DXContainer alanları LLVM belgesinden, RDNA2 talimat alanları AMD ISA belgesinden ve Xbox katmanlarının alan konumları yerel XCL teknik notlarından araştırıldı. XCL kodu veya veri dosyası dağıtılmıyor. [LLVM DXContainer](https://llvm.org/docs/DirectX/DXContainer.html) · [AMD RDNA 2 ISA](https://www.amd.com/content/dam/amd/en/documents/radeon-tech-docs/instruction-set-architectures/rdna2-shader-instruction-set-architecture.pdf)

### Descriptor tabloları

`python -m graphics.check_descriptors` yerel `dxc` ile özgün D3D12 1.0 ve 1.1 root signature nesneleri üretir. SRV, CBV ve sampler kayıtlarının register space, açık heap offset ve APPEND konumları doğrulanır. Ayrıştırıcı taşan aralıkları, çakışmaları, statik sampler'ları ve desteklenmeyen root parametrelerini reddeder. Vulkan descriptor nesnesine otomatik eşleme sonraki aşamadır.

DXC testinin Vulkan planı kaynak görünümünü, descriptor dizisi uzunluğunu ve shader aşaması görünürlüğünü korur. Referans sahnesi iki sampled image içeren set 0/binding 2 ve ayrı sampler için set 1/binding 0 kullanır. Doğru dizi elemanı iki GPU'da 12.288/12.288 eşleşti. Yanlış dizi elemanı Radeon'da 3.456 pikseli değiştirdi. [Windows v3 raporu](windows-descriptor-array-reference.json)

Vulkan bellek denetimi her GPU ve yığın için canlı ve tepe ayırma baytlarını izler. Fiziksel kapasite ile varsa sürücü bütçesi ayrı denetlenir. Referans ve aktarım testleri bittikten sonra tüm izlenen ayırmaların serbest bırakılması gerekir. [Windows bellek raporu](windows-heap-accounting.json)

RDNA2 fixture artık s2 girişini Vulkan push constant ile alıyor. İşaretli ve işaretsiz scalar bitfield işlemleri, sınır genişliği, SCC güncellemesi ve negatif descriptor kontrolü sentetik sahnede doğrulandı. Başlangıç SGPR eşlemesi bu fixture'a ait. Gerçek başlığın kaynak verisi ve wave durumu henüz bağlanmadı.

[windows-descriptor-reference.json](windows-descriptor-reference.json), sentetik sahnenin ikinci sürümünü kaydeder. GLSL örnekleme, ayrı sampled-image ve sampler descriptor'larını sırasıyla binding 3 ve 7 üzerinden kullanır. Windows'ta her GPU 12.288 pikselin tamamını doğru çizdi. Synchronization validation sıfır hata verdi. Hatalı shader kontrolü 3.456 farkı yakaladı. Dosya Xbox shader dönüşümü veya oyun sahnesi için sonuç içermez.

[windows-reference.json](windows-reference.json) senkronizasyon doğrulaması açıkken AMD 1002:1636 ve NVIDIA 10de:25a2 üzerinde ayrı ayrı 12.288 doğru piksel ve sıfır Vulkan hatası kaydetti. Negatif kontrol öngörülen 3.456 pikseli yakaladı. Her aygıt çiftinde 5 ölçümlü aktarım doğrulandı.

[windows-transfer.json](windows-transfer.json) doğrulama katmanı kapalı koşuda 4 MiB için AMD → NVIDIA medyan 2,473 ms, NVIDIA → AMD medyan 2,191 ms kaydetti. Örnek sayısı ve tek yük boyutu kullanım alanını sınırlar. Hedef makinada native Linux üzerinde karşılaştırmalı test ve gerçek bir render/present yükü planlanıyor. Aynı sahnede oyun CPU/GPU süreleri ölçülene kadar otomatik hibrit profil seçimi ertelendi.

İlk Windows yapılandırmasında Visual Studio jeneratörü derleyiciyi bulamadı. Başlangıç betiği kurulu vcvars64 ortamını yükleyip Ninja ile derlemeyi doğruladı.

## Wave64 compute verification

Run the existing CMake build, then run the renderer with the built shader directory and arguments `on -1 wave64`. Pass a GPU index in place of `-1` to test one device. The shader maps a guest wave to a uniform 64-invocation compute workgroup and preserves both halves of the ballot, the prefix count and cross-half lane reads. Barriers protect scratch reuse. Windows verification checked 2,560 output words each on Radeon at subgroup size 64 and RTX 3050 Laptop at subgroup size 32 with zero Vulkan validation errors. The helper covers the synthetic compute path. RDNA2 instruction decoding, divergent barriers, fragment/helper lanes and guest dispatch layout still require integration. [Vulkan subgroup properties](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceSubgroupProperties.html)

Run `python -m graphics.check_wave64` to decode an original XDAT compute variant containing an RDNA2 V_READLANE_B32 instruction and feed its upper-half lane index into the validated Vulkan program. The current decode accepts a constant lane, an explicitly bound VGPR, a 64x1x1 compute group and an instruction followed by S_ENDPGM. Other bodies and dispatch layouts return an unsupported result. The read-only archive report now groups stages by their DXIL program kind. [AMD RDNA2 ISA](https://www.amd.com/content/dam/amd/en/documents/radeon-tech-docs/instruction-set-architectures/rdna2-shader-instruction-set-architecture.pdf) · [LLVM DXContainer](https://llvm.org/docs/DirectX/DXContainer.html)

## Vertex and mesh export verification

Run `python -m graphics.check_exports` for the original RDNA2 POS0 fixture. Append `--archive <local-shaders.rpf>` to feed an export candidate from each title stage kind through the same Vulkan geometry paths. The archive mode uses synthetic VGPR values and scans only a bounded prefix. It exercises the selected position export semantics and does not establish instruction boundaries or validate the full title shader. RTX 3050 runs the mesh branch through VK_EXT_mesh_shader. GPUs without the feature are reported explicitly; the Radeon in the test supports the vertex branch. [Vulkan mesh shader feature](https://docs.vulkan.org/features/latest/features/proposals/VK_EXT_mesh_shader.html)

## Local title vertex execution

Run `python -m graphics.check_title_vertex <local-shaders.rpf>` to translate an eligible title vertex entry from its initial VGPR through both position and parameter exports. The bounded reader checks the first 128 records. This probe binds VertexIndex, compiles GLSL to SPIR-V and runs an analytic pixel comparison with a reference fragment shader. It covers resource-free straight-line GFX10 entries with this particular binding. Shader assets and generated shader files stay local to the temporary test directory.

### Sparse Vulkan buffer upload

Run `python -c "from graphics.check import build; import subprocess; subprocess.run([build(), '.', 'on', '-1', 'dirty-upload'], check=True)"` from the root. This checks coalesced 4 KiB regions, a final partial page and an empty resubmit against a full-buffer oracle. The staging buffer has an exclusive CPU writer and can be reused after its fence. Arbitrary guest CPU writes and GPU-to-CPU ownership transitions are outside the probe.

### Graphics pipeline libraries with an original vertex entry

Use `python -m graphics.check_title_vertex <local-shaders.rpf> --pipeline-library`. On a supporting device the test builds four libraries and links the executable Vulkan pipeline. Other devices print their monolithic fallback. The overall library test requires at least one linked pipeline. The original vertex program runs with a reference fragment shader and analytic pixel verification. Guest register-packet reconstruction and persistent cache measurements are open.

## Integrated DirectStorage, RDNA2 and Vulkan test

Run `python -m graphics.check_integration` from the repository root. The test stages a synthetic compressed payload through the native DirectStorage queue, checks cancellation of a decoy request, and reads the draw records and DXBC/XDAT shader stages. A translated Wave64 compute stage reads lanes 47 and 15 and writes two indirect draw counts. An explicit Vulkan buffer barrier orders the compute writes before the indirect reads. The two graphics pipelines bind distinct material descriptors.

On Windows AMD64, Radeon and RTX 3050 Laptop each matched 12,288 reference pixels with zero Vulkan validation errors. Both wrong-lane pairs suppressed the intended draws on NVIDIA and changed 3,456 pixels each. Physical Linux has passed the basic Vulkan probe. This integrated test still needs a Linux run.
