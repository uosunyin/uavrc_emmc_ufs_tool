"""生成通知音效（标准库合成，无外部素材）。

三个场景必须一听就分得清：

- ``notify_message.wav``   收到消息：两声上扬「叮咚」，轻、短；
- ``notify_task_done.wav`` 任务完成：三音上行和弦，明亮、收得住；
- ``notify_task_failed.wav`` 任务失败：两声中下行低音，闷、带衰减。

输出到 ``assets/sounds/``，16-bit 单声道 44.1kHz PCM，直接交给
``winsound.PlaySound`` / ``afplay`` 播放（不依赖 QtMultimedia）。

用法：``python tools/make_notify_sounds.py``（可重复运行，输出确定）。
"""

from __future__ import annotations

import math
import os
import struct
import wave

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "sounds")

SAMPLE_RATE = 44100
AMPLITUDE = 0.42


def _envelope(i: int, total: int, attack: float = 0.012, decay: float = 3.6) -> float:
    """快速起音 + 指数衰减，避免爆音，也让尾音自然收干。"""
    t = i / float(total)
    att = min(1.0, (i / SAMPLE_RATE) / attack) if attack > 0 else 1.0
    return att * math.exp(-decay * t)


def _tone(freq: float, dur: float, *, harmonic: float = 0.28, decay: float = 3.6) -> list[float]:
    n = max(1, int(SAMPLE_RATE * dur))
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = _envelope(i, n, decay=decay)
        # 基频 + 一点二次谐波：比纯正弦更像提示音，不至于太「电子」。
        v = math.sin(2 * math.pi * freq * t) + harmonic * math.sin(4 * math.pi * freq * t)
        out.append(v * env)
    return out


def _mix(*tracks: list[float]) -> list[float]:
    length = max((len(t) for t in tracks), default=0)
    out = [0.0] * length
    for tr in tracks:
        for i, v in enumerate(tr):
            out[i] += v
    return out


def _seq(*parts: list[float]) -> list[float]:
    out: list[float] = []
    for p in parts:
        out.extend(p)
    return out


def _pad(dur: float) -> list[float]:
    return [0.0] * max(0, int(SAMPLE_RATE * dur))


def _message() -> list[float]:
    # 两声上扬：A5 -> E6，第二声稍短，像「叮咚」。
    return _seq(
        _tone(880.0, 0.13, harmonic=0.22, decay=4.5),
        _pad(0.045),
        _tone(1318.5, 0.20, harmonic=0.18, decay=4.2),
    )


def _friend_request() -> list[float]:
    # 两声上行 + 一点尾音（G5 -> D6 -> G6）：比消息音更高更长，
    # 是「有人要跟你建立关系」而不是「来了一条消息」。
    return _seq(
        _tone(784.0, 0.12, harmonic=0.20, decay=4.6),
        _pad(0.04),
        _tone(1174.7, 0.14, harmonic=0.18, decay=4.2),
        _pad(0.03),
        _tone(1568.0, 0.26, harmonic=0.14, decay=3.8),
    )


def _task_done() -> list[float]:
    # 三音上行大三和弦（C6-E6-G6）叠在一起，明亮但不刺耳。
    return _mix(
        _tone(1046.5, 0.42, harmonic=0.20, decay=3.0),
        _seq(_pad(0.06), _tone(1318.5, 0.36, harmonic=0.18, decay=3.0)),
        _seq(_pad(0.12), _tone(1568.0, 0.34, harmonic=0.16, decay=3.2)),
    )


def _task_failed() -> list[float]:
    # 两声中下行（A4 -> D4），低音 + 更快衰减，听起来「没成功」。
    return _seq(
        _tone(440.0, 0.18, harmonic=0.35, decay=3.2),
        _pad(0.03),
        _tone(293.7, 0.34, harmonic=0.40, decay=2.6),
    )


def _write(name: str, samples: list[float]) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    peak = max((abs(s) for s in samples), default=0.0) or 1.0
    scale = (AMPLITUDE * 32767.0) / peak
    # 末尾 30ms 淡出，防止截断处「咔」一声。
    fade = max(1, int(SAMPLE_RATE * 0.03))
    total = len(samples)
    frames = bytearray()
    for i, v in enumerate(samples):
        g = 1.0
        if i > total - fade:
            g = max(0.0, (total - i) / float(fade))
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v * scale * g))))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(frames))
    return path


def main() -> int:
    for name, gen in (
        ("notify_message.wav", _message),
        ("notify_friend_request.wav", _friend_request),
        ("notify_task_done.wav", _task_done),
        ("notify_task_failed.wav", _task_failed),
    ):
        path = _write(name, gen())
        print(f"wrote {os.path.relpath(path, ROOT)} ({os.path.getsize(path)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
