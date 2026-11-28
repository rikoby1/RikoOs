"""Live-system console. All filesystem selection stays under the USB media service."""
import os
import json
import platform
import subprocess
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, simpledialog

from devices import Pads, command_output, play_tone
from storage import ROOT, current_data, detect_games, free_bytes, inspect_folder

APP_DIR = Path(__file__).resolve().parent
MENUS = (
    "Oyunu Başlat", "Oyuna Devam Et", "Grafik Ayarları", "Performans",
    "Oyun Kayıtları", "Kontrolcüler", "Ses Ayarları", "Depolama",
    "Sistem Ayarları", "Sistemi Kapat",
)
BG, PANEL, INK, ACCENT = "#121416", "#202428", "#f2f3ee", "#b9f3dc"


def mounted_roots():
    if not ROOT.exists():
        return []
    return sorted(p for p in ROOT.iterdir() if p.is_dir() and p.is_mount())


def temperature_summary():
    sensors = []
    for chip in Path("/sys/class/hwmon").glob("hwmon*"):
        name = (chip / "name").read_text().strip()
        for item in sorted(chip.glob("temp*_input"))[:2]:
            try:
                sensors.append(f"{name} {int(item.read_text()) / 1000:.1f} °C")
            except (ValueError, OSError):
                pass
    return ", ".join(sensors)


class Console:
    def __init__(self, root):
        self.root = root
        root.title("RIKO OS")
        root.configure(bg=BG)
        root.geometry("980x660")
        self.index = 0
        self.pads = Pads()
        self.game = None
        self.drive_id = None
        self.drive_state = ()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.gpu_task = None
        self.gpu_report = ""
        self.probe_task = None
        self.probe_report = ""
        shell = tk.Frame(root, bg=BG, padx=30, pady=24)
        shell.pack(expand=True, fill="both")
        tk.Label(shell, text="RIKO OS", font=("DejaVu Sans", 30, "bold"),
                 bg=BG, fg=ACCENT).pack(anchor="w")
        body = tk.Frame(shell, bg=BG)
        body.pack(fill="both", expand=True, pady=(18, 0))
        self.nav = tk.Listbox(body, height=10, width=23, font=("DejaVu Sans", 14),
                              activestyle="none", relief="flat", bg=PANEL, fg=INK,
                              selectbackground=ACCENT, selectforeground=BG,
                              highlightthickness=0, exportselection=False)
        self.nav.pack(side="left", fill="y", padx=(0, 18))
        for label in MENUS:
            self.nav.insert("end", label)
        self.panel = tk.Frame(body, bg=PANEL, padx=22, pady=20)
        self.panel.pack(side="left", fill="both", expand=True)
        self.title = tk.Label(self.panel, bg=PANEL, fg=INK, font=("DejaVu Sans", 22, "bold"))
        self.title.pack(anchor="w")
        self.notes = tk.Text(self.panel, bg=PANEL, fg=INK, font=("DejaVu Sans", 12),
                             wrap="word", relief="flat", highlightthickness=0, height=10)
        self.notes.pack(fill="both", expand=True, pady=12)
        self.actions = tk.Frame(self.panel, bg=PANEL)
        self.actions.pack(fill="x")
        self.nav.bind("<<ListboxSelect>>", self.selection)
        self.nav.bind("<Return>", lambda _: self.activate())
        self.nav.bind("<Double-Button-1>", lambda _: self.activate())
        root.bind("<Escape>", lambda _: self.nav.focus_set())
        self.select(0)
        self.nav.focus_set()
        self.poll_counter = 0
        self.root.after(40, self.poll)

    def select(self, i):
        self.index = i % len(MENUS)
        self.nav.selection_clear(0, "end")
        self.nav.selection_set(self.index)
        self.nav.activate(self.index)
        self.nav.see(self.index)
        self.show()

    def selection(self, _):
        selected = self.nav.curselection()
        if selected:
            self.index = selected[0]
            self.show()

    def display(self, text):
        self.notes.config(state="normal")
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", text)
        self.notes.config(state="disabled")

    def action(self, label, callback):
        tk.Button(self.actions, text=label, command=callback, bg=ACCENT, fg=BG,
                  padx=8, pady=4).pack(anchor="w", pady=2)

    def locate(self):
        roots = mounted_roots()
        if self.game and self.drive_id:
            mount, relative, number = self.drive_id
            if mount in roots and mount.stat().st_dev == number:
                try:
                    self.game = inspect_folder(mount, relative)
                    return self.game
                except (OSError, ValueError):
                    pass
        self.game = self.drive_id = None
        if not roots:
            raise ValueError("Harici oyun SSD'si bağlı veya okunabilir değil.")
        choices = [(mnt, game) for mnt in roots for game in detect_games(mnt)]
        if len(choices) != 1:
            raise ValueError("Otomatik seçim için tek paket bulunmalı. Depolama ekranından klasörü seçin.")
        mount, game = choices[0]
        self.drive_id = (mount, game.relative_to(mount), mount.stat().st_dev)
        self.game = game
        return game

    def choose(self):
        roots = mounted_roots()
        if not roots:
            self.display("Harici oyun SSD'si bağlı veya okunabilir değil.")
            return
        example = roots[0].name + "/oyun"
        value = simpledialog.askstring("Oyun klasörü", "Birimler: " + ", ".join(p.name for p in roots)
                                       + f"\nBirim ve göreli klasör (örnek {example})", parent=self.root)
        if value is None:
            return
        name, _, relative = value.partition("/")
        try:
            mount = next(mnt for mnt in roots if mnt.name == name)
            self.game = inspect_folder(mount, relative)
            self.drive_id = (mount, relative, mount.stat().st_dev)
            if os.environ.get("XDG_RUNTIME_DIR"):
                request = Path(os.environ["XDG_RUNTIME_DIR"]) / "riko-game.json"
                tmp = request.with_suffix(".new")
                tmp.write_text(json.dumps({"folder": relative, "volume": name}), encoding="utf-8")
                tmp.replace(request)
            self.display(str(self.game))
        except (StopIteration, OSError, ValueError) as exc:
            self.display(str(exc) or "Birim bulunamadı.")

    def show(self):
        for widget in self.actions.winfo_children():
            widget.destroy()
        self.title.config(text=MENUS[self.index])
        try:
            self.display(self.content())
        except (OSError, ValueError) as exc:
            self.display(str(exc))

    def content(self):
        if self.index in (0, 1):
            game = self.locate()
            return f"{game.name}\n\nScarlett sistem ve grafik çağrılarını uygulayan başlık runtime'ı eksik."
        if self.index == 2:
            self.action("Vulkan referans sahnesini çiz ve doğrula", self.test_gpu)
            return self.gpu_report or "Oyun runtime'ından desteklenen grafik ayarı bildirilmedi."
        if self.index == 3:
            mem = Path("/proc/meminfo").read_text().splitlines()[:3]
            return "\n".join(mem) + "\n\n" + temperature_summary() + "\n\nOyun kare zamanlaması bekleniyor."
        if self.index == 4:
            self.locate()
            data = current_data(self.drive_id[0])
            self.action("Yerel kayıtları listele", self.list_saves)
            return f"{data}\n{free_bytes(data) / 2**30:.2f} GiB kullanılabilir.\n\nGTA VI kayıt API bağlantısı bekleniyor."
        if self.index == 5:
            return "\n".join(str(p) for p in self.pads.opened) or "Bağlı joystick bulunamadı."
        if self.index == 6:
            self.action("Sol ve sağ kanal testi", lambda: self.display(play_tone()))
            return command_output("wpctl", "status")
        if self.index == 7:
            self.action("Klasör seç", self.choose)
            return str(self.locate())
        if self.index == 8:
            self.action("Donanım raporu oluştur", self.test_hardware)
            return platform.platform() + "\n\n" + self.probe_report
        self.action("Kapat", self.shutdown)
        return "Canlı oturumu kapatır."

    def list_saves(self):
        try:
            self.locate()
            mount = self.drive_id[0]
            directory = current_data(mount)
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                if not os.path.samestat(os.fstat(fd), current_data(mount).stat()):
                    raise ValueError("Veri klasörü değişti.")
                # An open directory pins this mount until the transaction exits.
                result = subprocess.run(
                    [sys.executable, str(APP_DIR / "runtime" / "saves.py"), f"/proc/self/fd/{fd}", "list"],
                    pass_fds=(fd,), capture_output=True, text=True, errors="replace", timeout=8)
                if result.returncode:
                    raise ValueError(result.stderr.strip() or f"Çıkış kodu {result.returncode}")
                self.display(result.stdout.strip() or "Yerel kayıt yok.")
            finally:
                os.close(fd)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.display(str(exc))

    def test_gpu(self):
        if self.gpu_task:
            return
        folder = APP_DIR / "gpu"
        if not folder.is_dir():
            folder = APP_DIR.parents[1] / "graphics" / "build" / "compiled"
        self.gpu_report = "GPU sonuçları bekleniyor."
        self.display(self.gpu_report)
        self.gpu_task = self.worker.submit(subprocess.run,
            [str(folder / "rikogpu"), str(folder), "on"], capture_output=True,
            text=True, errors="replace", timeout=120)

    def test_hardware(self):
        if self.probe_task:
            return
        if not os.environ.get("XDG_RUNTIME_DIR"):
            self.display("Canlı kullanıcı oturumu gerekli.")
            return
        self.probe_output = Path(os.environ["XDG_RUNTIME_DIR"]) / "hardware-report.json"
        program = APP_DIR / "probe" / "rikoprobe.py"
        command = [sys.executable, str(program), "--output", str(self.probe_output)]
        try:
            command.extend(["--game-root", str(self.locate())])
        except (OSError, ValueError):
            pass
        self.probe_report = "Donanım ölçülüyor."
        self.display(self.probe_report)
        self.probe_task = self.worker.submit(subprocess.run, command, capture_output=True,
                                             text=True, errors="replace", timeout=120)

    def shutdown(self):
        if messagebox.askyesno("Sistemi Kapat", "RIKO OS kapatılsın mı?", parent=self.root):
            self.display(command_output("systemctl", "poweroff"))

    def activate(self):
        if self.index == 2:
            self.test_gpu()
        elif self.index == 4:
            self.list_saves()
        elif self.index == 6:
            self.display(play_tone())
        elif self.index == 7:
            self.choose()
        elif self.index == 8:
            self.test_hardware()
        elif self.index == 9:
            self.shutdown()
        else:
            self.show()

    def poll(self):
        if self.probe_task and self.probe_task.done():
            try:
                result = self.probe_task.result()
                self.probe_report = (str(self.probe_output) if result.returncode == 0
                                     else result.stderr[-1000:] or f"Çıkış kodu {result.returncode}")
            except (OSError, subprocess.SubprocessError) as exc:
                self.probe_report = str(exc)
            self.probe_task = None
            if self.index == 8:
                self.show()
        if self.gpu_task and self.gpu_task.done():
            try:
                result = self.gpu_task.result()
                lines = [s for s in result.stdout.splitlines() if s.startswith(("raster", "validation_errors"))]
                self.gpu_report = "\n".join([f"RikoGPU çıkış kodu {result.returncode}", *lines, result.stderr[-2000:]])
            except (OSError, subprocess.SubprocessError) as exc:
                self.gpu_report = str(exc)
            self.gpu_task = None
            if self.index == 2:
                self.show()
        if self.poll_counter % 50 == 0:
            self.pads.refresh()
            try:
                drives = tuple((m, m.stat().st_dev) for m in mounted_roots())
            except OSError:
                drives = ()
            changed = drives != self.drive_state
            self.drive_state = drives
            if self.index in (3, 5) or (changed and self.index in (0, 1, 4, 7)):
                self.show()
        self.poll_counter += 1
        for action in self.pads.read():
            if action in ("up", "down"):
                self.select(self.index + (1 if action == "down" else -1))
            elif action == "select":
                self.activate()
            elif action == "back":
                self.select(0)
        self.root.after(40, self.poll)


if __name__ == "__main__":
    window = tk.Tk()
    window.attributes("-fullscreen", True)
    ui = Console(window)
    try:
        window.mainloop()
    finally:
        ui.pads.close()
        ui.worker.shutdown(wait=False, cancel_futures=True)
