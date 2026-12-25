"""系统音频（WASAPI loopback）监听：给魔兽自动化增加“听觉”反馈通道。

原理：用 soundcard 抓默认扬声器的回环（loopback），即“电脑正在播放的所有声音”
（游戏音效 + 系统提示音 + 音乐）。按 20ms 帧计算响度(dBFS)与分频带能量，
自适应底噪做起点检测（onset），保存事件片段为 WAV 便于回放/做模板。

用法:
  python audio.py --probe                 # 列出设备并测 2 秒底噪
  python audio.py --seconds 30 --clips    # 监听 30 秒，打印事件并保存片段
  python audio.py --wav out.wav --seconds 10   # 连续录 10 秒存 WAV

在代码里用:
  from audio import LoopbackMonitor
  mon = LoopbackMonitor(clips_dir="audio_clips"); mon.start()
  ...
  for ev in mon.drain_events():     # 新事件：{"t","peak_db","dur_ms","bands",...}
      ...
  mon.stop()
"""
import argparse
import collections
import os
import threading
import time
import warnings
import wave

import numpy as np

warnings.filterwarnings("ignore", message="data discontinuity in recording")

HERE = os.path.dirname(os.path.abspath(__file__))
SR = 48000
BLOCK_MS = 20
BLOCK = SR * BLOCK_MS // 1000
RING_SECONDS = 12
# 频带边界(Hz)：很低/低/中/中高/高
BAND_EDGES = [0, 120, 400, 1600, 5000, 12000]


def _dbfs(x):
    return 20.0 * np.log10(max(float(x), 1e-9))


def list_loopbacks():
    """返回所有可用的回环设备 [(speaker_name, microphone_obj)]"""
    import soundcard as sc
    out = []
    for spk in sc.all_speakers():
        try:
            mic = sc.get_microphone(id=str(spk.name), include_loopback=True)
            out.append((spk.name, mic))
        except Exception:
            pass
    return out


def _open_default_loopback():
    import soundcard as sc
    spk = sc.default_speaker()
    return spk.name, sc.get_microphone(id=str(spk.name), include_loopback=True)


class LoopbackMonitor(threading.Thread):
    """后台线程：持续抓回环音频，做响度/频带特征与事件检测。"""

    def __init__(self, clips_dir=None, onset_db=9.0, abs_floor_db=-36.0,
                 baseline_frames=100, max_event_ms=2500, preroll_ms=300, postroll_ms=450,
                 band_edges=None):
        super().__init__(daemon=True)
        self.clips_dir = clips_dir
        self.onset_db = onset_db
        self.abs_floor_db = abs_floor_db
        self.baseline_frames = baseline_frames
        self.max_event_ms = max_event_ms
        self.preroll = preroll_ms * SR // 1000
        self.postroll = postroll_ms * SR // 1000
        self.band_edges = band_edges or BAND_EDGES
        self.stop_evt = threading.Event()
        self.lock = threading.Lock()
        self.ring = np.zeros(SR * RING_SECONDS, dtype=np.float32)
        self.ring_pos = 0
        self.ring_filled = 0
        self.recent_db = collections.deque(maxlen=baseline_frames)
        self.events = []            # 已完成事件
        self.unread = collections.deque()
        self.levels = collections.deque(maxlen=250)   # 最近 5s 每帧 dB，供外部查询
        self.error = None
        self.device_name = None
        self._ev = None             # 当前进行中的事件
        self._quiet = 0
        self._last_evt_end_t = 0.0
        self.total_frames = 0

    # ---------- 线程主循环 ----------
    def run(self):
        try:
            name, mic = _open_default_loopback()
            self.device_name = name
            with mic.recorder(samplerate=SR, channels=2) as rec:
                while not self.stop_evt.is_set():
                    data = rec.record(numframes=BLOCK)
                    if data is None or len(data) == 0:
                        continue
                    x = data.mean(axis=1).astype(np.float32)
                    self._process(x)
        except Exception as e:  # 设备被拔/独占等
            self.error = repr(e)

    def stop(self):
        self.stop_evt.set()

    # ---------- 核心处理 ----------
    def _process(self, x):
        now = time.time()
        n = len(x)
        # 环形缓冲
        with self.lock:
            end = self.ring_pos + n
            if end <= len(self.ring):
                self.ring[self.ring_pos:end] = x
            else:
                k = len(self.ring) - self.ring_pos
                self.ring[self.ring_pos:] = x[:k]
                self.ring[:n - k] = x[k:]
            self.ring_pos = end % len(self.ring)
            self.ring_filled = min(self.ring_filled + n, len(self.ring))
        rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
        db = _dbfs(rms)
        self.levels.append(db)
        baseline = float(np.median(self.recent_db)) if len(self.recent_db) >= 10 else db
        self.recent_db.append(db)
        self.total_frames += n

        # 频带能量
        def bands_of(seg):
            seg = seg[:BLOCK] if len(seg) >= BLOCK else seg
            if len(seg) < 64:
                return [0.0] * (len(self.band_edges) - 1)
            w = np.hanning(len(seg))
            sp = np.abs(np.fft.rfft(seg * w)) ** 2
            f = np.fft.rfftfreq(len(seg), 1.0 / SR)
            tot = float(sp.sum()) + 1e-12
            out = []
            for a, b in zip(self.band_edges[:-1], self.band_edges[1:]):
                out.append(round(float(sp[(f >= a) & (f < b)].sum()) / tot, 3))
            return out

        if self._ev is None:
            # 起点检测
            if db > baseline + self.onset_db and db > self.abs_floor_db and (now - self._last_evt_end_t) > 0.12:
                pre = self._ring_tail(self.preroll)
                self._ev = {"t": now, "t0": now, "baseline_db": round(baseline, 1),
                            "peak_db": db, "peak_bands": bands_of(x), "pre": pre,
                            "post": [], "post_need": self.postroll, "frames": 1}
                self._quiet = 0
            return

        ev = self._ev
        ev["frames"] += 1
        if db > ev["peak_db"]:
            ev["peak_db"] = db
            ev["peak_bands"] = bands_of(x)
        ev["post"].append(x.copy())
        ev["post_need"] -= n
        if db < ev["peak_db"] - 9.0:
            self._quiet += 1
        else:
            self._quiet = 0
        dur_ms = ev["frames"] * BLOCK_MS
        finished = (self._quiet >= 6 and ev["post_need"] <= 0) or dur_ms >= self.max_event_ms
        if finished:
            self._finish_event(ev, now)

    def _ring_tail(self, n):
        n = min(n, self.ring_filled)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        with self.lock:
            idx = (self.ring_pos - n) % len(self.ring)
            if idx + n <= len(self.ring):
                return self.ring[idx:idx + n].copy()
            return np.concatenate([self.ring[idx:], self.ring[:idx + n - len(self.ring)]]).copy()

    def _finish_event(self, ev, now):
        self._ev = None
        self._last_evt_end_t = now
        dur_ms = ev["frames"] * BLOCK_MS
        e = {"t": ev["t0"], "time": time.strftime("%H:%M:%S", time.localtime(ev["t0"])),
             "peak_db": round(ev["peak_db"], 1), "baseline_db": ev["baseline_db"],
             "rise_db": round(ev["peak_db"] - ev["baseline_db"], 1),
             "dur_ms": dur_ms, "bands": ev["peak_bands"],
             "sustained": dur_ms >= 900}
        if self.clips_dir:
            try:
                os.makedirs(self.clips_dir, exist_ok=True)
                audio = np.concatenate([ev["pre"]] + ev["post"]) if ev["post"] else ev["pre"]
                fn = time.strftime("evt_%Y%m%d_%H%M%S", time.localtime(ev["t0"])) + "_%03d" % int((ev["t0"] % 1) * 1000)
                path = os.path.join(self.clips_dir, fn + ".wav")
                write_wav(path, audio, SR)
                e["clip"] = path
            except Exception as ex:
                e["clip_error"] = repr(ex)
        self.events.append(e)
        self.unread.append(e)

    # ---------- 外部接口 ----------
    def drain_events(self):
        out = []
        while self.unread:
            out.append(self.unread.popleft())
        return out

    def recent_events(self, seconds=3.0):
        cutoff = time.time() - seconds
        with self.lock:
            return [e for e in self.events if e["t"] >= cutoff]

    def current_db(self):
        return float(self.levels[-1]) if self.levels else None

    def baseline_db(self):
        return float(np.median(self.recent_db)) if self.recent_db else None

    def snapshot(self, seconds=3.0):
        return self._ring_tail(int(seconds * SR))


def write_wav(path, mono_f32, sr=SR):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    pcm = np.clip(mono_f32, -1.0, 1.0)
    pcm = (pcm * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def format_event(e):
    b = e["bands"]
    return "音频事件 %s  峰值%.1fdB(底噪%.1f, +%.1f) 时长%dms 频带[很低%.2f 低%.2f 中%.2f 中高%.2f 高%.2f]%s%s" % (
        e["time"], e["peak_db"], e["baseline_db"], e["rise_db"], e["dur_ms"],
        b[0], b[1], b[2], b[3], b[4], " 持续" if e["sustained"] else "",
        (" 片段=" + e["clip"]) if e.get("clip") else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--clips", action="store_true", help="保存事件片段到 audio_clips/")
    ap.add_argument("--wav", default=None, help="连续录音保存到该 WAV 文件")
    ap.add_argument("--onset-db", type=float, default=9.0)
    ap.add_argument("--abs-floor-db", type=float, default=-36.0)
    args = ap.parse_args()

    if args.probe:
        for name, mic in list_loopbacks():
            print("回环设备:", name)
        name, mic = _open_default_loopback()
        print("默认:", name)
        with mic.recorder(samplerate=SR, channels=2) as rec:
            x = rec.record(numframes=SR * 2).mean(axis=1)
        print("2秒底噪 RMS %.1f dBFS，峰值 %.1f dBFS" % (_dbfs(np.sqrt(np.mean(x ** 2))), _dbfs(np.max(np.abs(x)))))
        return

    if args.wav:
        name, mic = _open_default_loopback()
        chunks = []
        t0 = time.time()
        with mic.recorder(samplerate=SR, channels=2) as rec:
            while time.time() - t0 < args.seconds:
                chunks.append(rec.record(numframes=BLOCK).mean(axis=1))
        write_wav(args.wav, np.concatenate(chunks), SR)
        print("已录音 %.1fs -> %s" % (args.seconds, args.wav))
        return

    mon = LoopbackMonitor(clips_dir=os.path.join(HERE, "audio_clips") if args.clips else None,
                          onset_db=args.onset_db, abs_floor_db=args.abs_floor_db)
    mon.start()
    print("监听 %.0f 秒（设备: %s）..." % (args.seconds, mon.device_name or "默认回环"))
    t0 = time.time()
    n = 0
    while time.time() - t0 < args.seconds:
        time.sleep(0.2)
        for e in mon.drain_events():
            n += 1
            print("%s | 当前 %.1fdB 底噪 %.1fdB" % (format_event(e), mon.current_db() or 0, mon.baseline_db() or 0), flush=True)
    mon.stop()
    print("结束：共 %d 个事件" % n, flush=True)
    if mon.error:
        print("错误:", mon.error)


if __name__ == "__main__":
    main()
