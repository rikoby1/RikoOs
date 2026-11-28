# Debian 13 imaj derleme ortamı

Tercih, ağ erişimi olan ayrı bir Debian 13 amd64 VM veya mevcut Linux derleme makinesi. Uygun bir Linux makinesi zaten varsa derleme orada yapılabilir. İmajın ilk testi disk geçişi kapalı bir UEFI VM'de yapılır. Çalışma dizini Linux dosya sistemi üzerinde olmalı. Debian Live, root ve dev/exec erişimi olan bir bağlama noktası gerektirir. [Debian Live Manual](https://live-team.pages.debian.net/live-manual/html/live-manual.en.html)

| Ortam | Uygun kullanım | Bu oturumdaki durum |
|---|---|---|
| Ayrı Debian 13 VM | Kendi sanal diski üzerinde paket kurulumu ve derleme. ISO boş bir UEFI VM'de açılabilir. | Yerel QEMU, VirtualBox, VMware, Hyper-V komutları veya konteyner çalıştırıcısı bulunamadı. |
| WSL2 + Debian 13 | Debian terminalinden `bash os/wsl-build.sh --iso` ile Linux dosya sistemi üzerinde üretim. UEFI ISO açılışı ayrı VM gerektirir. | Proje sahibi Debian 13.5 kurulumunu tamamladı. Ajan hesabı WSL hizmetinde E_ACCESSDENIED alıyor. [Microsoft WSL dosya sistemi belgesi](https://learn.microsoft.com/windows/wsl/filesystems) |
| Mevcut fiziksel Linux veya ayrılmış Linux derleme sunucusu | İmajı Debian araçlarıyla üretir. Hedef G513IC sürücü ve çevre birimi testleri fiziksel Live USB aşamasında gerçekleşir. | Erişilebilir derleme makinesi tanımlı değil. Windows terminalinden Debian aynasına bağlantı kurulamadı. |

Derleme makinesine yerel RikoOS kaynak deposu yeterli. Oyun paketi ve kişisel diskler VM'ye aktarılmaz. Debian ortamında root olarak çalıştır:

```sh
sh os/prepare-builder.sh --install
sh os/build.sh
```

Çıktının SHA-256 kaydı imajın yanındadır. UEFI VM testinde konsolun açılması ve oyun aygıtı yokken gösterilen durum doğrulanır. VM'de görülen görüntü ve aygıt sonuçları fiziksel dizüstü kanıtı sayılmaz.

WSL terminalinden imaj derlemesi chroot veya mount yeteneklerinde durursa aynı tarif ayrı bir Debian 13 VM'nin Linux dosya sistemi üzerinde yeniden çalıştırılır. VM disk geçişi kapalı tutulur. QEMU kullanılıyorsa ISO sanal optik ortam olarak takılır ve UEFI firmware ile açılır. [Debian Live VM testi](https://live-team.pages.debian.net/live-manual/html/live-manual.en.html#testing-iso-with-qemu)
