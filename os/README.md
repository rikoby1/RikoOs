# RikoOS canlı sistem prototipi

Debian 13 amd64, live-build, GRUB EFI ve SquashFS. Oturum katmanı RAM'dedir. Xorg doğrudan tam ekran Türkçe konsolu başlatır. Klavye, fare ve Linux joystick olayları menüye bağlanır. Ses ekranı varsayılan ALSA çıkışında önce sola, ardından sağa birer yarım saniyelik 440 Hz ton gönderir. PipeWire ve WirePlumber çıkışları listeler.

## Derleme

Derlemeye ayrılmış bir Debian 13 amd64 ortamında depo kökünden bağımlılıkları `sh os/prepare-builder.sh --check` ile denetle. Eksik paketler varsa root olarak `sh os/prepare-builder.sh --install` çalıştır. Kurulum Debian aynasına erişim gerektirir. Ardından root olarak `sh os/build.sh` çalıştır. Her deneme os altında ayrı build dizininde ISO ve SHA-256 üretir. Debian paket güncellemeleri ve araç sürümleri çıktıyı değiştirebilir. Fiziksel diske yazma adımı yoktur.

İmaj üretiminden önce aynı Linux derleme ortamı Rust fixture'ını derler ve Win64/SysV, sentetik PE/TLS ve DirectStorage testlerini çalıştırır. Geçit testi başarısızsa live-build başlamaz. Fixture kitaplığı yalnızca derleme dizininde kalır.

Windows'ta Debian WSL2 terminalinden depo köküne geçip `bash os/wsl-build.sh --check` ile native ABI ve açılış betiği testlerini çalıştır. `bash os/wsl-build.sh --iso` aynı testleri imajdan önce çalıştırır ve gerektiğinde terminalde `sudo` ister. Betik kaynakları WSL'nin ext4 dosya sistemine kopyalar. Root derleme dizinini özel tutar. Tamamlanan ISO ve checksum, çağıran kullanıcıya ait ext4 ara dizinine bırakılır. Ardından Windows tarafından görülen `.build/linux/run-*/` dizinine kopyalanıp doğrulanır.

The first physical USB test reached Debian Live and tty1. The first image lacked user-setup, which prevented automatic login. In a later physical USB test automatic login worked, but Xorg kept restarting on tty1. The operator started the graphical console manually on tty2. The current recipe limits automatic Xorg to one attempt per boot. The initial Xorg exit cause and a physical retest of the guard remain open.

Grafik menüsündeki doğrulama düğmesi imajla gelen Linux RikoGPU ikilisini çalıştırır ve gerçek piksel denetimini gösterir. Sistem menüsünde RikoProbe kullanıcının RAM tabanlı oturum dizinine hardware-report.json yazar.

## Depolama sınırı

Açılış parametreleri USB taşınabilir canlı ortamı seçer. Hedef dizüstünde NVMe ve AHCI modülleri, otomatik GPT bağlama, hibernation resume ve persistence kapatılır. USB–SATA köprüleri USB depolama sürücüsünü kullanır. BIOS'un USB'yi removable olarak bildirmesi ve Debian çekirdeğinin iç denetleyici sürücülerini modül olarak sunması fiziksel testte doğrulanmalıdır.

Depolama servisi canlı ortamın ana diski ile sysfs USB yolunu doğrular, aynı diskteki bütün bölümleri dışarıda bırakır. Diğer USB oyun birimleri için yalnızca NTFS, exFAT ve ext4 kabul edilir. Bu birimler salt okunur bağlanır, NTFS recovery ve ext4 journal replay kapalıdır. Otomatik seçim kökü ve bir alt dizini inceler. Daha derin oyun klasörü menüden göreli yol ile seçilebilir. Biçim ve erişim hataları `journalctl -u riko-storage` içinde izlenebilir. Aygıt çıkarıldığında bağlama kaldırılır.

Yazılabilir kayıt alanı için servis, algılanan oyun bölümüyle aynı fiziksel USB diskte önceden var olan ayrı bir `RIKO_DATA` etiketli ext4 bölümü arar. Kök içeriğini ve boş alanını doğrular. Sistem bölüm oluşturmaz veya biçimlendirmez. Bu yol fiziksel Linux açılışında ve gerçek oyun kayıtlarıyla henüz sınanmadı.

## Doğrulama

Run `python -m unittest discover -s os -v` for USB selection, mount policy, session guards, controller events, stereo PCM and the Tk menu. The physical USB test detected the external SSD and local game directory automatically. AMD RADV and RTX 3050 NVK ran the synthetic Vulkan test with zero validation errors. Secure Boot, internal disk isolation and physical audio and controller checks remain open. The game launch action reports the missing Scarlett runtime.

Açılış araması ve persistence davranışı Debian tarafından belgelenmiştir. [live-boot](https://manpages.debian.org/trixie/live-boot-doc/live-boot.7.en.html)

28 Kasım 2026 Windows geliştirme koşusunda yedi test geçti. Derlenmiş backend ile gerçek Tk menü eylemi Vega ve RTX 3050 üzerinde raster testini tamamladı. İki aygıtta da hatalı piksel sayısı ve Vulkan validation hata sayısı sıfırdı. Git Bash `-n` imaj betiğini ve chroot hook sözdizimini doğruladı. Kullanılabilir Debian/WSL build ortamı bulunmadığından bu koşuda ISO üretilmedi.

İmaj seçimi ve imzalı EFI yapılandırmasının kaynağı Debian live-build'dir. [lb config](https://manpages.debian.org/trixie/live-build/lb_config.1.en.html)
