"""把玩家匯入的影片變成一份劇本：每句台詞的時間、文字、是誰講的，以及去掉人聲的背景音。

1. 語音辨識：聽出每一句的時間與內容
2. 畫面字幕辨識（OCR）：找出字幕那一條，有字幕的句子以字幕為準
3. 聲紋分群：聲音像的台詞歸給同一個角色
4. 去人聲：最慢，等台詞出來後才在背景一段一段做
"""
import contextlib
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import media
from .models import Models

COLORS = ["#d9a640", "#7fa8dc", "#d4566a", "#68ad97", "#b98ad0", "#dd935f", "#9db0c4", "#d3c7ab"]
MAX_ROLES = 6
PUNCT = "，。！？、；：,.!?;:…~～"
_strip = re.compile(r"[\s\W_]+")


def bare(text):
    return _strip.sub("", text).lower()


def tidy(text):
    """拿掉 OCR 把背景圖案誤認成的表情符號，以及頭尾多餘的符號。"""
    text = "".join(c for c in text if unicodedata.category(c) not in ("So", "Cn", "Co", "Cs", "Cf"))
    return re.sub(r"^[\s，。、,.·|_\-—]+|[\s·|_]+$", "", text)


def similar(a, b):
    a, b = bare(a), bare(b)
    if not a or not b:
        return 0.0
    if len(min(a, b, key=len)) >= 2 and (a in b or b in a):
        return 0.9
    return SequenceMatcher(None, a, b).ratio()


# ---------- 字幕 ----------

def _boxes(result):
    if result.boxes is None:
        return
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        if score < 0.6 or not bare(text):
            continue
        xs, ys = box[:, 0], box[:, 1]
        yield tidy(text), float(score), xs.min(), xs.max(), ys.min(), ys.max()


def find_subtitle_band(ocr, video, size, duration):
    """字幕的特徵：同一個高度、水平置中、內容一直換。招牌和浮水印不會同時符合這三點。"""
    w, h = size
    hits = []
    step = max(0.8, duration / 28)
    total = 0
    for n, (_, img) in enumerate(media.frames(video, 1 / step, w, h)):
        total += 1
        for text, _, x0, x1, y0, y1 in _boxes(ocr(img)):
            if abs((x0 + x1) / 2 / w - 0.5) < 0.09:
                hits.append((n, text, y0 / h, y1 / h))
    best, best_score = None, 0
    for _, _, y0, y1 in hits:
        size_ = y1 - y0
        group = [x for x in hits if abs((x[2] + x[3]) / 2 - (y0 + y1) / 2) < size_ * 0.6 and 0.6 < (x[3] - x[2]) / size_ < 1.6]
        distinct = []
        for g in group:
            if not any(similar(g[1], d) > 0.6 for d in distinct):
                distinct.append(g[1])
        chars = sum(min(len(bare(d)), 12) for d in distinct)
        score = chars * (1.25 if (y0 + y1) / 2 > 0.5 else 1)
        if len(distinct) >= min(3, max(2, duration / 6)) and score > best_score:
            best, best_score = group, score
    if not best:
        return None
    tall = float(np.median([g[3] - g[2] for g in best]))
    top, bottom = float(np.median([g[2] for g in best])), float(np.median([g[3] for g in best]))
    # 多留一行，接住兩行的字幕
    return max(0, top - tall * 1.5), min(1, bottom + tall * 1.5), tall


def best_reading(votes):
    """多張畫面投票。最常見的讀法勝出；字一樣時選標點比較完整的。"""
    top, n = votes.most_common(1)[0]
    return max((t for t, v in votes.items() if bare(t) == bare(top) and v >= n * 0.2), key=len)


def read_subtitles(ocr, video, size, band, fps=3):
    w, h = size
    top, bottom, tall = band
    segs, last_img, last_text = [], None, ""
    for t, img in media.frames(video, fps, w, h, (top, bottom)):
        small = img[::4, ::4].astype("i2")
        if last_img is not None and np.abs(small - last_img).mean() < 1.2:
            text, score = last_text
        else:
            rows = [b for b in _boxes(ocr(img, use_cls=False))
                    if abs((b[2] + b[3]) / 2 / w - 0.5) < 0.12 and 0.6 < (b[5] - b[4]) / h / tall < 1.6]
            rows.sort(key=lambda b: (round((b[4] + b[5]) / 2 / (tall * h * 0.7)), b[2]))
            text = " ".join(b[0] for b in rows)
            score = float(np.mean([b[1] for b in rows])) if rows else 0
            last_text = text, score
            last_img = small
        if not bare(text):
            continue
        cur = next((s for s in reversed(segs[-2:]) if t - s["last"] < 2.6 / fps and similar(s["texts"][-1][0], text) > 0.55), None)
        if cur:
            cur["last"] = t
            cur["texts"].append((text, score))
        else:
            segs.append({"first": t, "last": t, "texts": [(text, score)]})
    out = []
    for s in segs:
        if len(s["texts"]) < 2:
            continue
        votes = Counter()
        for text, score in s["texts"]:
            votes[text] += score
        out.append({"start": max(0, s["first"] - 0.5 / fps), "end": s["last"] + 0.5 / fps, "text": best_reading(votes)})
    return out


# ---------- 語音 ----------

def speech_segments(m, voice16, sensitive=False):
    """sensitive：還沒去背景音樂時用，寧可多抓也不要漏。"""
    import sherpa_onnx as so
    vad = so.VoiceActivityDetector(m.vad_sensitive if sensitive else m.vad_config, buffer_size_in_seconds=media.MAX_SECONDS + 10)
    for i in range(0, len(voice16) - 511, 512):
        vad.accept_waveform(voice16[i:i + 512])
    vad.flush()
    out = []
    while not vad.empty():
        s = vad.front
        out.append((s.start / 16000, (s.start + len(s.samples)) / 16000))
        vad.pop()
    return out


def transcribe(m, voice16, start, end):
    a, b = int(max(0, start - 0.1) * 16000), int((end + 0.1) * 16000)
    s = m.asr.create_stream()
    s.accept_waveform(16000, np.pad(voice16[a:b], 1600))
    m.asr.decode_stream(s)
    r = s.result
    offset = a / 16000 - 0.1
    pieces, cur = [], None
    # 依標點切成短句，每句有自己的時間
    for tok, ts in zip(r.tokens, r.timestamps):
        t = min(end, max(start, ts + offset))
        if tok in PUNCT:
            if cur:
                cur["text"] += tok
                cur["end"] = max(cur["end"], t)
                if tok not in "、" and len(bare(cur["text"])) >= 4:
                    pieces.append(cur)
                    cur = None
        elif cur:
            cur["text"] += tok
            cur["end"] = t + 0.2
        else:
            cur = {"start": t, "end": t + 0.2, "text": tok}
    if cur:
        pieces.append(cur)
    if not pieces:
        return []
    pieces[0]["start"], pieces[-1]["end"] = start, end
    for p, q in zip(pieces, pieces[1:]):
        p["end"] = min(max(p["end"], p["start"] + 0.3), q["start"])
        if len(bare(q["text"])) < 2:
            p["text"] += q["text"]
            p["end"] = q["end"]
            q["text"] = ""
    return [{**p, "text": p["text"].replace("▁", " ").strip()} for p in pieces if bare(p["text"])]


def overlap(a0, a1, b0, b1):
    return max(0.0, min(a1, b1) - max(a0, b0))


def build_lines(subs, speech, heard):
    lines = []
    for s in subs:
        inside = [(max(a, s["start"] - 0.25), min(b, s["end"] + 0.25)) for a, b in speech
                  if overlap(a, b, s["start"], s["end"]) > 0.12]
        line = dict(s, source="subtitle")
        if inside:  # 用實際開口的時間修正字幕的時間
            line["start"], line["end"] = min(a for a, _ in inside), max(b for _, b in inside)
        lines.append(line)
    for h in heard:
        covered = sum(overlap(h["start"], h["end"], s["start"] - 0.2, s["end"] + 0.2) for s in subs)
        if covered < 0.4 * (h["end"] - h["start"]):
            lines.append(dict(h, source="speech"))
    lines.sort(key=lambda l: l["start"])
    for a, b in zip(lines, lines[1:]):
        if a["end"] > b["start"] and b["start"] - a["start"] > 0.3:
            a["end"] = b["start"]
    return [l for l in lines if l["end"] - l["start"] > 0.15]


# ---------- 角色 ----------

def embed(m, voice16, line):
    a, b = int(line["start"] * 16000), int(line["end"] * 16000)
    x = voice16[a:b]
    if len(x) < 4000 or np.sqrt(np.mean(x ** 2)) < 0.003:
        return None
    x = np.tile(x, int(np.ceil(16000 * 1.5 / len(x))))  # 太短的句子聲紋不穩，重複到 1.5 秒
    s = m.voice_id.create_stream()
    s.accept_waveform(16000, x)
    s.input_finished()
    v = np.array(m.voice_id.compute(s))
    return v / np.linalg.norm(v)


# 這些門檻是用真人情緒語音（ESD，20 人 x 5 種情緒）量出來的。同一個人換個語氣，相似度常掉到 0.3 上下，
# 不同人則多半低於 0.3，所以門檻不能高。AI 配音的聲線很穩定，同聲線 0.7 以上、不同聲線卻可能到 0.5，另外處理。
SAME_PERSON = 0.25
STEADY_VOICE, STEADY_SPLIT = 0.68, 0.6


def _merge(sim, items, threshold=None, count=None):
    """平均連結的階層分群。"""
    groups = [[i] for i in items]
    while len(groups) > 1:
        s, i, j = max((float(np.mean(sim[np.ix_(groups[i], groups[j])])), i, j)
                      for i in range(len(groups)) for j in range(i + 1, len(groups)))
        if len(groups) <= (count or MAX_ROLES) and (count or s < threshold):
            break
        groups[i] += groups.pop(j)
    return groups


def _split_steady(sim, group):
    """一群裡其實是幾條各自非常穩定的聲線（AI 配音）時才拆開。只出現一次的聲線不算數。"""
    parts = _merge(sim, group, STEADY_SPLIT)
    inner = lambda g: (sim[np.ix_(g, g)].sum() - len(g)) / (len(g) * (len(g) - 1))
    if len(parts) > 1 and all(len(g) > 1 and inner(g) >= STEADY_VOICE for g in parts):
        return parts
    return [group]


def cluster(vectors, count=None):
    """聲音像的歸同一群。count 有給就硬分成那麼多群。"""
    known = [i for i, v in enumerate(vectors) if v is not None]
    if not known:
        return [0] * len(vectors)
    V = np.array([v if v is not None else np.zeros_like(vectors[known[0]]) for v in vectors])
    sim = V @ V.T
    if count:
        groups = _merge(sim, known, count=count)
    else:
        groups = [p for g in _merge(sim, known, SAME_PERSON) for p in _split_steady(sim, g)]
        if len(groups) > MAX_ROLES:
            groups = _merge(sim, known, SAME_PERSON)
    groups.sort(key=min)
    label = {i: g for g, items in enumerate(groups) for i in items}
    out, prev = [], 0
    for i in range(len(vectors)):  # 沒有聲紋的句子跟著前一句
        prev = label.get(i, prev)
        out.append(prev)
    return out


def assign_roles(lines, count=None):
    """依聲紋把台詞分給角色，直接改寫 lines，回傳角色清單。"""
    vecs = [np.array(l["voice"]) if l.get("voice") is not None else None for l in lines]
    labels = cluster(vecs, count)
    for l, g in zip(lines, labels):
        l["role"] = f"r{g + 1}"
    return [{"id": f"r{i + 1}", "name": f"角色{'一二三四五六七八'[i]}", "color": COLORS[i]} for i in range(max(labels, default=0) + 1)]


# ---------- 主流程 ----------

CHUNK, FADE = 5.2, 0.25  # 模型一次固定處理 5.7 秒，切成剛好的長度最省時間


def voice_windows(total):
    """去人聲時每一段的取樣範圍，相鄰兩段重疊 2 x FADE 秒做交叉淡化。"""
    step, pad = int(CHUNK * media.SR), int(FADE * media.SR)
    out = []
    for a in range(0, total, step):
        out.append((max(0, a - pad), min(total, a + step + pad)))
        if out[-1][1] == total:
            break
    return out


def isolate_window(m, pcm, window, speech):
    """拿出一段裡的人聲，已乘上淡入淡出。附近沒人說話就直接當作沒有人聲。"""
    sr, (a, b) = media.SR, window
    piece, voice = pcm[:, a:b], np.zeros((2, b - a), "f4")
    if np.abs(piece).max() > 1e-4 and any(overlap(x - 0.5, y + 0.5, a / sr, b / sr) for x, y in speech):
        raw = np.asarray(m.separator.process(sample_rate=sr, samples=np.ascontiguousarray(piece)).stems[0].data, "f4")
        n = min(raw.shape[1], b - a)
        voice[:, :n] = raw[:, :n]
    ramp = np.linspace(0, 1, int(2 * FADE * sr), dtype="f4")[:b - a]
    if a > 0:
        voice[:, :len(ramp)] *= ramp
    if b < pcm.shape[1]:
        voice[:, -len(ramp):] *= ramp[::-1]
    return voice


# 去人聲很慢，所以拆成一段一段的小工作在背景做，中間可以插進別人匯入的影片。

def backing_step(folder: Path, i):
    """處理第 i 段，回傳總段數。最後一段做完就寫出 backing.mp3。"""
    pcm = np.load(folder / "original.npy", mmap_mode="r")
    windows = voice_windows(pcm.shape[1])
    voice = np.lib.format.open_memmap(folder / "voice.npy", "w+" if i == 0 else "r+", "float32", pcm.shape)
    a, b = windows[i]
    voice[:, a:b] += isolate_window(Models.get(), pcm, windows[i], np.load(folder / "speech.npy"))
    voice.flush()
    if i == len(windows) - 1:
        media.write_mp3(np.asarray(pcm) - np.asarray(voice), folder / "backing.mp3")
        del pcm, voice
        clean_up(folder)
    return len(windows)


def backing_fallback(folder: Path):
    """模型跑不動時的退路：有人說話的地方整段靜音。"""
    pcm = np.load(folder / "original.npy")
    for x, y in np.load(folder / "speech.npy"):
        pcm[:, int(max(0, x - 0.1) * media.SR):int((y + 0.1) * media.SR)] = 0
    media.write_mp3(pcm, folder / "backing.mp3")
    clean_up(folder)


def clean_up(folder):
    for name in ("original.npy", "voice.npy", "speech.npy"):
        with contextlib.suppress(OSError):
            (folder / name).unlink(missing_ok=True)


def subtitles(m, video, w, h, duration):
    def size(long_side):
        k = long_side / max(w, h)
        return int(w * k) // 2 * 2, int(h * k) // 2 * 2
    band = find_subtitle_band(m.ocr, video, size(640), duration)
    return read_subtitles(m.ocr, video, size(960), band) if band else []


def analyze(src: Path, out: Path, progress=lambda text, ratio: None, start=0.0, length=None):
    start, length = media.pick_range(media.probe(src), start, length)
    progress("轉檔", 0.03)
    w, h, duration = media.normalize(src, out / "video.mp4", start, length)
    media.poster(out / "video.mp4", out / "poster.jpg", duration)
    pcm = media.read_audio(src, duration, start)
    media.write_mp3(pcm, out / "original.mp3")  # 校對台詞時要聽得到原本是誰在講
    progress("載入辨識模型", 0.15)
    m = Models.get()

    voice16 = media.resample_mono_16k(pcm)
    np.save(out / "original.npy", pcm)
    np.save(out / "speech.npy", np.array(speech_segments(m, voice16, sensitive=True), "f4").reshape(-1, 2))

    # 直接聽原音：實測配樂蓋過人聲時也比先去背景再聽更準，還不用等
    progress("聽每一句台詞", 0.2)
    speech = speech_segments(m, voice16)
    heard = [p for a, b in speech for p in transcribe(m, voice16, a, b)]
    progress("讀取字幕", 0.4)
    subs = subtitles(m, out / "video.mp4", w, h, duration)

    progress("分配角色", 0.95)
    lines = build_lines(subs, speech, heard)
    for l in lines:
        l["text"] = m.to_taiwanese(l["text"], heard=l["source"] == "speech")
        l["start"], l["end"] = round(l["start"], 2), round(min(l["end"], duration), 2)
        v = embed(m, voice16, l)
        l["voice"] = None if v is None else [round(float(x), 4) for x in v]
    roles = assign_roles(lines)
    return {"duration": duration, "width": w, "height": h, "lines": lines, "roles": roles,
            "subtitles": bool(subs)}
