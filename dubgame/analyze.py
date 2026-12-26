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
from concurrent.futures import ThreadPoolExecutor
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

def read_text(ocr, images, wanted):
    """一次讀很多張畫面。wanted(x0, x1, y0, y1, 寬, 高) 說哪些框值得辨識，其他的跳過，省下大半時間。
    每張回傳一串 (文字, 信心, x0, x1, y0, y1)。"""
    from rapidocr.ch_ppocr_rec import TextRecInput
    crops, where, out = [], [], [[] for _ in images]
    for n, img in enumerate(images):
        h, w = img.shape[:2]
        found = ocr(img, use_det=True, use_cls=False, use_rec=False).boxes
        for box in found if found is not None else ():
            x0, x1, y0, y1 = box[:, 0].min(), box[:, 0].max(), box[:, 1].min(), box[:, 1].max()
            if x1 - x0 >= 4 and y1 - y0 >= 4 and wanted(x0, x1, y0, y1, w, h):
                crops.append(img[max(0, int(y0)):int(y1) + 1, max(0, int(x0)):int(x1) + 1])
                where.append((n, x0, x1, y0, y1))
    if crops:
        read = ocr.text_rec(TextRecInput(img=crops))
        for (n, *at), text, score in zip(where, read.txts, read.scores):
            if score >= 0.6 and bare(text):
                out[n].append((tidy(text), float(score), *at))
    return out


def find_subtitle_band(ocr, video, size, duration, start=0.0):
    """字幕的特徵：同一個高度、水平置中、內容一直換。招牌和浮水印不會同時符合這三點。"""
    w, h = size
    step = max(0.8, duration / 28)
    images = [img for _, img in media.frames(video, 1 / step, w, h, start=start, length=duration)]
    centred = lambda x0, x1, y0, y1, w, h: abs((x0 + x1) / 2 / w - 0.5) < 0.09
    hits = [(n, text, y0 / h, y1 / h) for n, rows in enumerate(read_text(ocr, images, centred))
            for text, _, x0, x1, y0, y1 in rows]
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


def fill_readings(count, read, same, step=3):
    """不必每張都讀：先隔幾張讀一次，前後一樣就當中間也一樣，不一樣才往中間找換字幕的那一刻。
    read(一串編號) 回傳各張的內容，same(a, b, 內容a, 內容b) 說中間能不能略過。
    回傳 (讀過的 {編號: 內容}, 每張該看哪一張的結果)。"""
    if not count:
        return {}, []
    todo = sorted({*range(0, count, step), count - 1})
    known = dict(zip(todo, read(todo)))
    pairs = list(zip(todo, todo[1:]))
    source = list(range(count))
    while pairs:
        split = []
        for a, b in pairs:
            if b - a < 2:
                continue
            if same(a, b, known[a], known[b]):
                source[a + 1:b] = [a] * (b - a - 1)
            else:
                split.append((a, (a + b) // 2, b))
        if split:
            mids = [m for _, m, _ in split]
            known.update(zip(mids, read(mids)))
        pairs = [p for a, m, b in split for p in ((a, m), (m, b))]
    return known, source


def best_reading(votes):
    """多張畫面投票。最常見的讀法勝出；字一樣時選標點比較完整的。"""
    top, n = votes.most_common(1)[0]
    return max((t for t, v in votes.items() if bare(t) == bare(top) and v >= n * 0.2), key=len)


def subtitle_rows(boxes, w, h, tall):
    """一張畫面裡的每一行字幕：[(文字, 信心, 高度中心)]，由上到下。不要求置中，搞笑字幕常常放歪。"""
    size = lambda b: (b[5] - b[4]) / h / tall
    mid = lambda b: (b[4] + b[5]) / 2 / h
    rows = []
    for b in sorted((b for b in boxes if 0.6 < size(b) < 1.6), key=mid):
        if rows and mid(b) - mid(rows[-1][0]) < tall * 0.5:
            rows[-1].append(b)
        else:
            rows.append([b])
    for b in boxes:  # 同一行裡特別放大的字
        if 1.6 <= size(b) < 3.4:
            near = [r for r in rows if b[4] / h < mid(r[0]) < b[5] / h]
            if near:
                near[-1].append(b)
    out = []
    for r in rows:
        y = mid(r[0])
        r.sort(key=lambda b: b[2])
        out.append((" ".join(b[0] for b in r), float(np.mean([b[1] for b in r])), y))
    return out


def drop_scenery(readings, w, fps):
    """拿掉畫面裡的招牌、名牌。偏離中央的字要停在原地、而且只出現過一次，才算字幕。readings 是 {第幾張: 框}。"""
    centre = lambda b: (b[2] + b[3]) / 2 / w
    alike = lambda a, b: bare(a) == bare(b) or SequenceMatcher(None, bare(a), bare(b)).ratio() >= 0.5
    side = [(n, b) for n, boxes in readings.items() for b in boxes if abs(centre(b) - 0.5) >= 0.12]
    fake = set()
    for n, b in side:
        seen = sorted((k, centre(o)) for k, o in side if alike(o[0], b[0]))
        moved = max(x for _, x in seen) - min(x for _, x in seen) > 0.05
        again = any(q[0] - p[0] > 1.5 * fps for p, q in zip(seen, seen[1:]))
        if len(seen) < 2 or moved or again:
            fake.add((n, b))
    return {n: [b for b in boxes if (n, b) not in fake] for n, boxes in readings.items()}


def same_rows(x, y):
    return len(x) == len(y) and all(similar(a[0], b[0]) > 0.55 for a, b in zip(x, y))


def track_rows(readings, fps, tall):
    """把每張畫面的字幕行串成一句一句。同時出現又同時消失的兩行是同一句，不同時的就是兩個人在講。"""
    segs = []
    for n, rows in enumerate(readings):
        t = n / fps
        for text, score, y in rows:
            cur = next((s for s in reversed(segs) if 0 < t - s["last"] < 2.6 / fps and abs(s["y"] - y) < tall * 0.5
                        and similar(s["texts"][-1][0], text) > 0.55), None)
            if cur:
                cur["last"] = t
                cur["texts"].append((text, score))
            else:
                segs.append({"first": t, "last": t, "y": y, "texts": [(text, score)]})
    out = []
    for s in segs:
        # 只閃一下的多半是誤認；一直掛在同個地方的是浮水印
        if len(s["texts"]) < 2 or (len(readings) / fps > 12 and s["last"] - s["first"] > 0.4 * len(readings) / fps):
            continue
        votes = Counter()
        for text, score in s["texts"]:
            votes[text] += score
        line = {"start": max(0, s["first"] - 0.5 / fps), "end": s["last"] + 0.5 / fps, "text": best_reading(votes), "y": s["y"]}
        twin = next((o for o in out if abs(o["start"] - line["start"]) < 1.2 / fps and abs(o["end"] - line["end"]) < 1.2 / fps), None)
        if twin:
            twin["text"] = " ".join(x["text"] for x in sorted((dict(twin), line), key=lambda x: x["y"]))
        else:
            out.append(line)
    out.sort(key=lambda s: s["start"])
    return [{k: s[k] for k in ("start", "end", "text")} for s in out]


def read_subtitles(ocr, video, size, band, speech, start=0.0, length=media.MAX_SECONDS, fps=3):
    w, h = size
    top, bottom, tall = band
    images = [img for _, img in media.frames(video, fps, w, h, (top, bottom), start, length)]
    wanted = lambda x0, x1, y0, y1, *_: 0.6 < (y1 - y0) / h / tall < 3.4

    def read(numbers):
        return read_text(ocr, [images[n] for n in numbers], wanted)

    def same(a, b, x, y):
        x, y = subtitle_rows(x, w, h, tall), subtitle_rows(y, w, h, tall)
        # 兩頭都沒字幕，中間又有人說話，就可能藏著一句很短的字幕
        return same_rows(x, y) if x or y else not any(overlap(p, q, a / fps, b / fps) for p, q in speech)

    known, source = fill_readings(len(images), read, same)
    rows = {n: subtitle_rows(boxes, w, h, tall) for n, boxes in drop_scenery(known, w, fps).items()}
    return track_rows([rows[n] for n in source], fps, tall)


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
        length = h["end"] - h["start"]
        # 有字幕的影片裡，很長卻只聽出幾個字的，多半是音效或配樂
        if covered < 0.3 * length and not (subs and length > 3 and len(bare(h["text"])) < 1.5 * length):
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
    parts = []
    for model in m.voice_ids:  # 兩個模型各有看走眼的時候，合起來比任何一個都準
        s = model.create_stream()
        s.accept_waveform(16000, x)
        s.input_finished()
        v = np.array(model.compute(s))
        parts.append(v / np.linalg.norm(v) / len(m.voice_ids) ** 0.5)
    return np.concatenate(parts)


def find_cuts(video, start=0.0, length=media.MAX_SECONDS, fps=10):
    """鏡頭切換的時間點。"""
    small = [img.astype("i2") for _, img in media.frames(video, fps, 48, 36, start=start, length=length)]
    return [(i + 1) / fps for i, (a, b) in enumerate(zip(small, small[1:])) if np.abs(a - b).mean() > 18]


SAME_SHOT = 0.2


def add_shots(vectors, lines, cuts):
    """同一個鏡頭裡的台詞比較可能是同一個人講的，給一點加分。
    作法是在聲紋後面多接幾格，同鏡頭的句子在同一格有值，算相似度時自然會加上去。
    一個鏡頭佔的句數越多，加分越少：整支影片一鏡到底時就完全不看鏡頭。"""
    shots = [sum(c <= (l["start"] + l["end"]) / 2 for c in cuts) for l in lines]
    count = Counter(shots)
    shared = [s for s in count if count[s] > 1]
    out = []
    for v, shot in zip(vectors, shots):
        extra = np.zeros(len(shared))
        if shot in shared:
            extra[shared.index(shot)] = (SAME_SHOT * (1 - count[shot] / len(lines))) ** 0.5
        out.append(None if v is None else np.concatenate([v, extra]))
    return out


# 這些門檻是用真人情緒語音（ESD，20 人 x 5 種情緒，切成 0.6 到 3 秒再疊上配樂）量出來的。
# 同一個人換個語氣，相似度常掉到 0.3 以下，所以門檻不能高，否則一個人會被拆成好幾個角色。
# AI 配音的聲線很穩定，不同聲線卻可能很像，另外處理。
SAME_PERSON = 0.21
STEADY_VOICE, STEADY_SPLIT = 0.6, 0.5


def _merge(sim, items, threshold=None, count=None, weight=None):
    """平均連結的階層分群。長的句子聲紋比較可靠，weight 讓它說話更有份量。"""
    w = np.ones(len(sim)) if weight is None else weight
    near = lambda a, b: float(w[a] @ sim[np.ix_(a, b)] @ w[b] / (w[a].sum() * w[b].sum()))
    groups = [[i] for i in items]
    while len(groups) > 1:
        s, i, j = max((near(groups[i], groups[j]), i, j)
                      for i in range(len(groups)) for j in range(i + 1, len(groups)))
        if len(groups) <= (count or MAX_ROLES) and (count or s < threshold):
            break
        groups[i] += groups.pop(j)
    return groups


def _split_steady(sim, group):
    """一群裡其實是幾條各自非常穩定的聲線（AI 配音）時才拆開。只出現一次的聲線不算數。"""
    parts = _merge(sim, group, STEADY_SPLIT)
    inner = lambda g: (sim[np.ix_(g, g)].sum() - sim[g, g].sum()) / (len(g) * (len(g) - 1))
    if len(parts) > 1 and all(len(g) > 1 and inner(g) >= STEADY_VOICE for g in parts):
        return parts
    return [group]


def cluster(vectors, count=None, seconds=None):
    """聲音像的歸同一群。count 有給就硬分成那麼多群，seconds 是每句的長度。"""
    known = [i for i, v in enumerate(vectors) if v is not None]
    if not known:
        return [0] * len(vectors)
    V = np.array([v if v is not None else np.zeros_like(vectors[known[0]]) for v in vectors])
    sim = V @ V.T
    weight = np.clip(np.ones(len(V)) if seconds is None else np.array(seconds, float), 0.3, 2.5) ** 0.5
    if count:
        groups = _merge(sim, known, count=count, weight=weight)
    else:
        whole = _merge(sim, known, SAME_PERSON, weight=weight)
        groups = [p for g in whole for p in _split_steady(sim, g)]
        if len(groups) > MAX_ROLES:
            groups = whole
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
    labels = cluster(vecs, count, [l["end"] - l["start"] for l in lines])
    for l, g in zip(lines, labels):
        l["role"] = f"r{g + 1}"
    return [{"id": f"r{i + 1}", "name": f"角色{'一二三四五六七八'[i]}", "color": COLORS[i]} for i in range(max(labels, default=0) + 1)]


# ---------- 主流程 ----------

CHUNK, FADE = 5.42, 0.25  # 加上兩頭的淡化，剛好是模型一次看的 5.92 秒


def voice_windows(total):
    """去人聲時每一段的取樣範圍，相鄰兩段重疊 2 x FADE 秒做交叉淡化。"""
    step, pad = int(CHUNK * media.SR), int(FADE * media.SR)
    out = []
    for a in range(0, total, step):
        out.append((max(0, a - pad), min(total, a + step + pad)))
        if out[-1][1] == total:
            break
    return out


def isolate_window(separator, pcm, window, speech):
    """拿出一段裡的人聲，已乘上淡入淡出。附近沒人說話就直接當作沒有人聲。"""
    sr, (a, b) = media.SR, window
    piece, voice = pcm[:, a:b], np.zeros((2, b - a), "f4")
    if np.abs(piece).max() > 1e-4 and any(overlap(x - 0.5, y + 0.5, a / sr, b / sr) for x, y in speech):
        voice[:] = separator.voice(piece)
    ramp = np.linspace(0, 1, int(2 * FADE * sr), dtype="f4")[:b - a]
    if a > 0:
        voice[:, :len(ramp)] *= ramp
    if b < pcm.shape[1]:
        voice[:, -len(ramp):] *= ramp[::-1]
    return voice


# 去人聲做兩遍：先用快的模型，幾秒就能開錄；再用慢的模型重做一份更乾淨的，趕得上首映就換上去。
# 拆成一段一段的小工作，中間可以插進別人匯入的影片。

def backing_step(folder: Path, i, fine=False):
    """處理第 i 段，回傳總段數。最後一段做完就寫出 backing.mp3。"""
    m = Models.get()
    pcm = np.load(folder / "original.npy", mmap_mode="r")
    windows = voice_windows(pcm.shape[1])
    voice = np.lib.format.open_memmap(folder / "voice.npy", "w+" if i == 0 else "r+", "float32", pcm.shape)
    a, b = windows[i]
    voice[:, a:b] += isolate_window(m.fine_separator if fine else m.quick_separator, pcm, windows[i], np.load(folder / "speech.npy"))
    if i == len(windows) - 1:
        media.write_mp3(pcm - voice, folder / "backing-new.mp3")
        media.swap_in(folder / "backing-new.mp3", folder / "backing.mp3")
        del pcm, voice
        if fine:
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


def subtitles(m, video, w, h, duration, speech, start=0.0):
    def size(long_side):
        k = long_side / max(w, h)
        return int(w * k) // 2 * 2, int(h * k) // 2 * 2
    band = find_subtitle_band(m.ocr, video, size(640), duration, start)
    return read_subtitles(m.ocr, video, size(960), band, speech, start, duration) if band else []


def analyze(src: Path, out: Path, progress=lambda text, ratio: None, start=0.0, length=None, people=None):
    info = media.describe(src)
    start, length = media.pick_range(media.probe(src), start, length)
    progress("聽每一句台詞", 0.1)
    m = Models.get()
    with ThreadPoolExecutor(4) as pool:
        # 轉檔、聽台詞、讀字幕互不相干，同時進行。字幕直接讀原檔，不等轉檔
        video = pool.submit(media.normalize, src, out / "video.mp4", start, length)
        pcm = media.read_audio(src, length, start)
        extras = [pool.submit(media.write_mp3, pcm, out / "original.mp3"),  # 校對台詞時要聽得到原本是誰在講
                  pool.submit(np.save, out / "original.npy", pcm)]
        voice16 = media.resample_mono_16k(pcm)
        speech = speech_segments(m, voice16)
        cuts = pool.submit(find_cuts, src, start, length)
        subs = pool.submit(subtitles, m, src, *media.output_size(info["size"]), length, speech, start)
        # 直接聽原音：實測配樂蓋過人聲時也比先去背景再聽更準，還不用等
        heard = [p for a, b in speech for p in transcribe(m, voice16, a, b)]
        np.save(out / "speech.npy", np.array(speech_segments(m, voice16, sensitive=True), "f4").reshape(-1, 2))
        progress("讀取字幕", 0.5)
        subs = subs.result()
        progress("轉檔", 0.8)
        w, h, duration = video.result()
        media.poster(out / "video.mp4", out / "poster.jpg", duration)
        for e in extras:
            e.result()

    progress("分配角色", 0.95)
    lines = build_lines(subs, speech, heard)
    for l in lines:
        l["text"] = m.to_taiwanese(l["text"], heard=l["source"] == "speech")
        l["start"], l["end"] = round(l["start"], 2), round(min(l["end"], duration), 2)
    for l, v in zip(lines, add_shots([embed(m, voice16, l) for l in lines], lines, cuts.result())):
        l["voice"] = None if v is None else [round(float(x), 4) for x in v]
    roles = assign_roles(lines, people)
    return {"duration": duration, "width": w, "height": h, "lines": lines, "roles": roles,
            "subtitles": bool(subs)}
