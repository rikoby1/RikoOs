"""Linux joystick events and a bounded, two-channel output test."""
import math
import os
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

EVENT = struct.Struct("=IhBB")


def command_for_event(data):
    _, value, kind, number = EVENT.unpack(data)
    if kind == 1 and value == 1:
        return {0: "select", 1: "back"}.get(number)
    if kind == 2 and number in (1, 7) and abs(value) >= 24000:
        return "down" if value > 0 else "up"
    return None


class Pads:
    def __init__(self):
        self.opened = {}

    def refresh(self):
        for path in Path("/dev/input").glob("js[0-9]*"):
            if path not in self.opened:
                try:
                    self.opened[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
                except OSError:
                    continue

    def read(self):
        commands = []
        for path, fd in list(self.opened.items()):
            try:
                for _ in range(64):
                    data = os.read(fd, EVENT.size)
                    if len(data) != EVENT.size:
                        raise OSError("Kontrolcü ayrıldı")
                    action = command_for_event(data)
                    if action:
                        commands.append(action)
            except BlockingIOError:
                pass
            except OSError:
                os.close(fd)
                del self.opened[path]
        return commands

    def close(self):
        for fd in self.opened.values():
            os.close(fd)
        self.opened.clear()


def write_tone(path):
    rate = 48000
    frames = bytearray()
    for i in range(rate):
        phase = i % (rate // 2)
        envelope = min(1, phase / 240, (rate // 2 - phase) / 240)
        tone = round(1500 * envelope * math.sin(math.tau * 440 * phase / rate))
        frames.extend(struct.pack("<hh", *( (tone, 0) if i < rate // 2 else (0, tone) )))
    with wave.open(str(path), "wb") as out:
        out.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(frames)


def command_output(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=4)
        return (result.stdout or result.stderr or f"Çıkış kodu {result.returncode}").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return str(exc)


def play_tone():
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "channels.wav"
        write_tone(path)
        return command_output("aplay", "-D", "default", str(path))
