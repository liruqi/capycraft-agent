"""本地语音识别（faster-whisper small，中英混合自动识别）+ 麦克风 VAD 采集。

- 模型目录：models/faster-whisper-small（可用环境变量 WHISPER_DIR 覆盖）
- 设备：优先 CUDA float16，失败回退 CPU int8
- 采集：soundcard 抓默认麦克风 48k → 重采样 16k 单声道
- VAD：自适应底噪 + 能量门限；停顿 0.55s 断句；说话中每 ~1s 出一次中间结果
"""
import os
import queue
import sys
import threading
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.environ.get("WHISPER_DIR", os.path.join(HERE, "models", "faster-whisper-small"))
SR = 16000
PROMPT = "魔兽世界游戏指令：找NPC交任务，杀戮的理由，打怪，回血，走到坐标。"

_model = None
_model_lock = threading.Lock()


CUDA_DLL_DIRS = os.environ.get("WHISPER_CUDA_DIRS", r"D://Programs//Ollama//lib//ollama//cuda_v12;D://Programs//Ollama//lib//ollama").split(";")


def _prepare_cuda_dlls():
    """ctranslate2 需要 cuBLAS/cuDNN：借 Ollama 自带的 CUDA 运行库（不复制文件）。"""
    for d in CUDA_DLL_DIRS:
        if d and os.path.isdir(d):
            try:
                os.add_dll_directory(d)
            except Exception:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def load_model():
    """懒加载 faster-whisper 模型（优先 GPU，失败回退 CPU int8）。"""
    global _model
    with _model_lock:
        if _model is not None:
            return _model
        _prepare_cuda_dlls()
        from faster_whisper import WhisperModel
        if not os.path.isdir(MODEL_DIR):
            raise RuntimeError("找不到语音模型目录: %s" % MODEL_DIR)
        last = None
        if os.environ.get("WHISPER_DEVICE", "auto") != "cpu":
            try:
                m = WhisperModel(MODEL_DIR, device="cuda", compute_type="float16")
                # 触发一次真实加载，GPU 库缺失会在这里报错
                list(m.transcribe(np.zeros(SR, dtype=np.float32), language="zh")[0])
                _model = m
                return _model
            except Exception as e:  # noqa: BLE001
                last = e
                print("[stt] CUDA 不可用，改用 CPU: %s" % str(e)[:120], file=sys.stderr)
        try:
            _model = WhisperModel(MODEL_DIR, device="cpu", compute_type="int8", cpu_threads=max(2, (os.cpu_count() or 4) // 2))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("加载语音模型失败: %s / %s" % (last, e))
        return _model


def transcribe(audio, language=None):
    """numpy float32 16k 单声道 → (text, lang)。language=None 自动判别中/英。"""
    if audio is None or len(audio) < int(SR * 0.2):
        return "", ""
    m = load_model()
    segs, info = m.transcribe(
        np.asarray(audio, dtype=np.float32), language=language or None,
        beam_size=1, best_of=1, temperature=0.0, vad_filter=False,
        without_timestamps=True, condition_on_previous_text=False, initial_prompt=PROMPT,
        no_speech_threshold=0.6, compression_ratio_threshold=2.4,
    )
    text = "".join(s.text for s in segs).strip()
    return text, (info.language or "")


def transcribe_file(path, language=None):
    """读 wav/音频文件 → (text, lang)。只支持 16k 单声道 wav 时最准；其他用 av 解码。"""
    wav = read_wav_16k(path)
    return transcribe(wav, language)


def read_wav_16k(path):
    """把任意 wav 文件读成 16k 单声道 float32。"""
    import wave
    with wave.open(path, "rb") as w:
        ch, sw, fr = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise RuntimeError("只支持 16bit wav: %s" % path)
    a = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    if fr != SR:
        n = int(round(len(a) * SR / fr))
        xo = np.linspace(0, len(a) - 1, n)
        a = np.interp(xo, np.arange(len(a)), a).astype(np.float32)
    return a


def rms_db(a):
    if a is None or len(a) == 0:
        return -120.0
    return float(20 * np.log10(max(1e-6, float(np.sqrt(np.mean(np.square(a, dtype=np.float64)))))))


class MicListener:
    """麦克风监听：VAD 断句 → 识别 → 回调。

    回调：
      on_partial(text)   说话过程中的中间结果（可用来实时填充输入框）
      on_final(text)     一句话结束后的最终文本
      on_level(db)       可选，当前音量
    """

    def __init__(self, on_partial=None, on_final=None, on_level=None, language=None,
                 silence_s=0.55, min_speech_s=0.25, max_seg_s=12.0):
        self.on_partial = on_partial
        self.on_final = on_final
        self.on_level = on_level
        self.language = language
        self.silence_s = silence_s
        self.min_speech_s = min_speech_s
        self.max_seg_s = max_seg_s
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="mic-stt", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def join(self, timeout=None):
        if self._thread:
            self._thread.join(timeout)

    # ---- 音频：48k → 16k 线性插值重采样 ----
    @staticmethod
    def _resample_48k_to_16k(x):
        n = len(x) // 3
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        return x[: n * 3].reshape(n, 3).mean(axis=1).astype(np.float32)

    def _run(self):
        try:
            import soundcard as sc
            mic = sc.default_microphone()
        except Exception as e:  # noqa: BLE001
            print("[stt] 找不到麦克风: %s" % e, file=sys.stderr)
            return
        block = 960  # 48k 下 20ms
        frames = []  # 最近若干帧 rms_db 用于自适应底噪
        floor_db = None
        speech = []  # 当前句子的 16k 采样
        speaking = False
        sil_frames = 0
        last_partial = 0.0
        last_partial_len = 0
        print("[stt] 麦克风: %s（请说话…）" % mic.name, file=sys.stderr, flush=True)
        try:
            with mic.recorder(samplerate=48000, channels=1, blocksize=block) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=block)
                    x = np.asarray(data, dtype=np.float32).reshape(-1)
                    if x.ndim > 1:
                        x = x.mean(axis=1)
                    db = rms_db(x)
                    if self.on_level:
                        try:
                            self.on_level(db)
                        except Exception:
                            pass
                    # 自适应底噪：只在“安静帧”里更新（取最近 80 帧的低分位）
                    if floor_db is None:
                        floor_db = db - 6.0
                    if db < floor_db + 5.0:
                        frames.append(db)
                        if len(frames) > 80:
                            frames.pop(0)
                        floor_db = float(np.percentile(frames, 30)) if frames else db
                    speech_on = db > max(floor_db + 9.0, -48.0)
                    t16 = self._resample_48k_to_16k(x)
                    if speech_on:
                        speaking = True
                        sil_frames = 0
                        speech.append(t16)
                    elif speaking:
                        sil_frames += 1
                        speech.append(t16)  # 尾巴留一点静音
                        if sil_frames * 0.02 >= self.silence_s:
                            audio = np.concatenate(speech) if speech else np.zeros(0, np.float32)
                            speech, speaking, sil_frames = [], False, 0
                            dur = len(audio) / SR
                            if dur >= self.min_speech_s:
                                try:
                                    text, lang = transcribe(audio, self.language)
                                except Exception as e:  # noqa: BLE001
                                    print("[stt] 识别失败: %s" % str(e)[:100], file=sys.stderr)
                                    text, lang = "", ""
                                if text and self.on_final:
                                    self.on_final(text)
                            last_partial = 0.0
                            last_partial_len = 0
                    # 说话中的中间结果：每积累 ~0.8s 新音频或距上次 0.9s 识别一次
                    if speaking and speech:
                        cur_len = sum(len(p) for p in speech)
                        now = time.time()
                        if cur_len / SR >= 0.8 and (cur_len - last_partial_len >= int(0.7 * SR) or now - last_partial >= 0.9):
                            last_partial = now
                            last_partial_len = cur_len
                            audio = np.concatenate(speech)
                            if len(audio) / SR > self.max_seg_s:
                                audio = audio[-int(self.max_seg_s * SR):]
                            try:
                                text, _lang = transcribe(audio, self.language)
                            except Exception:
                                text = ""
                            if text and self.on_partial:
                                self.on_partial(text)
        except Exception as e:  # noqa: BLE001
            print("[stt] 采集线程结束: %s" % str(e)[:160], file=sys.stderr)
        finally:
            self._stop.set()


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="识别 wav 文件并打印文本")
    ap.add_argument("--seconds", type=float, default=8, help="麦克风监听秒数")
    ap.add_argument("--lang", default=None)
    a = ap.parse_args()
    if a.file:
        t0 = time.time()
        txt, lang = transcribe_file(a.file, a.lang)
        print("lang=%s  %.2fs  %s" % (lang, time.time() - t0, txt))
    else:
        li = MicListener(on_partial=lambda s: print("[partial]", s, flush=True),
                         on_final=lambda s: print("[final]", s, flush=True), language=a.lang).start()
        time.sleep(a.seconds)
        li.stop()
