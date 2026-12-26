"""下載並載入辨識模型。第一次啟動會下載約 360MB，之後重複使用。"""
import os
import shutil
import tarfile
import tempfile
import threading
import urllib.request
from functools import cached_property
from pathlib import Path

import numpy as np

from .separate import Separator, openvino

MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parent.parent / "models"))
BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
SENSE = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
VOICE_IDS = ["3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx", "wespeaker_en_voxceleb_resnet34_LM.onnx"]
QUICK_SEPARATOR, FINE_SEPARATOR = "UVR_MDXNET_9482.onnx", "UVR-MDX-NET-Voc_FT.onnx"
# 核心多的電腦只用實體核心，超執行緒對這些模型沒有幫助
_CORES = os.cpu_count() or 4
THREADS = int(os.environ.get("MODEL_THREADS", _CORES if _CORES < 8 else min(8, _CORES // 2)))

FILES = [
    (f"asr-models/{SENSE}.tar.bz2", f"{SENSE}/model.int8.onnx"),
    ("asr-models/silero_vad.onnx", "silero_vad.onnx"),
    # 上游的 release 名稱就是拼成 recongition
    *((f"speaker-recongition-models/{v}", v) for v in VOICE_IDS),
    (f"source-separation-models/{QUICK_SEPARATOR}", QUICK_SEPARATOR),
    (f"source-separation-models/{FINE_SEPARATOR}", FINE_SEPARATOR),
]


def download():
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    for remote, local in FILES:
        if (MODEL_DIR / local).exists():
            continue
        print(f"下載模型 {remote} …", flush=True)
        with tempfile.TemporaryDirectory(dir=MODEL_DIR) as tmp:
            part = Path(tmp) / Path(remote).name
            with urllib.request.urlopen(BASE + remote, timeout=60) as r, open(part, "wb") as f:
                total, done, shown = int(r.headers.get("Content-Length") or 0), 0, 0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if total and done * 10 // total > shown:
                        shown = done * 10 // total
                        print(f"  {shown * 10}%（{done >> 20} / {total >> 20} MB）", flush=True)
            if part.name.endswith(".tar.bz2"):
                with tarfile.open(part) as t:
                    t.extractall(tmp, filter="data")
                shutil.move(str(Path(tmp) / SENSE), MODEL_DIR / SENSE)
            else:
                shutil.move(str(part), MODEL_DIR / local)


class Models:
    """延遲載入：第一次分析時才把模型放進記憶體。"""

    _lock = threading.Lock()
    _instance = None

    @classmethod
    def get(cls):
        with cls._lock:
            if cls._instance is None:
                download()
                cls._instance = cls()
            return cls._instance

    def __init__(self):
        import opencc
        import sherpa_onnx as so
        openvino()  # 要在 rapidocr 之前，才擋得住 OpenVINO 的使用統計
        from rapidocr import EngineType, RapidOCR

        path = lambda name: str(MODEL_DIR / name)
        self.asr = so.OfflineRecognizer.from_sense_voice(
            model=path(f"{SENSE}/model.int8.onnx"), tokens=path(f"{SENSE}/tokens.txt"),
            num_threads=THREADS, use_itn=True, language="auto")
        self.vad_config, self.vad_sensitive = self._vad(so, path, 0.4), self._vad(so, path, 0.1)
        self.voice_ids = [so.SpeakerEmbeddingExtractor(so.SpeakerEmbeddingExtractorConfig(model=path(v), num_threads=THREADS))
                          for v in VOICE_IDS]
        self.quick_separator = Separator(path(QUICK_SEPARATOR), 2048, 6144, THREADS)
        self._fine_path = path(FINE_SEPARATOR)
        engine = EngineType.OPENVINO if openvino() else EngineType.ONNXRUNTIME
        self.ocr = RapidOCR(params={
            "Global.log_level": "error", "Det.limit_type": "max", "Det.limit_side_len": 960,
            "Det.engine_type": engine, "Rec.engine_type": engine,
            "EngineConfig.onnxruntime.intra_op_num_threads": THREADS})
        self.ocr(np.zeros((48, 320, 3), "u1"), use_det=False, use_cls=False, use_rec=True)  # 先跑一次，第一位玩家才不用等
        self._s2tw, self._s2t, self._t2s = (opencc.OpenCC(x).convert for x in ("s2twp", "s2t", "t2s"))

    @cached_property
    def fine_separator(self):
        return Separator(self._fine_path, 3072, 7680, THREADS)

    @staticmethod
    def _vad(so, path, threshold):
        vad = so.VadModelConfig()
        vad.silero_vad.model = path("silero_vad.onnx")
        vad.silero_vad.threshold = threshold
        vad.silero_vad.min_silence_duration = 0.2
        vad.silero_vad.min_speech_duration = 0.15
        vad.silero_vad.max_speech_duration = 12
        vad.sample_rate = 16000
        return vad

    def to_taiwanese(self, text, heard):
        """語音辨識一律輸出簡體，要轉；字幕則只轉整句都是簡體的，免得改壞原本就是繁體的字。"""
        simplified = heard or (self._t2s(text) == text and self._s2t(text) != text)
        return self._s2tw(text) if simplified else text


if __name__ == "__main__":
    download()
    Models.get()  # 順便讓 OCR 模型就位
    print("模型就緒")
