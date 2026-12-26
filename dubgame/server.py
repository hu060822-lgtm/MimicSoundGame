"""網頁伺服器：WebSocket 房間、匯入、收錄音、送檔案。啟動：python -m dubgame"""
import asyncio
import contextlib
import json
import multiprocessing
import os
import secrets
import shutil
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from aiohttp import WSMsgType, web

from . import media, youtube
from .clip import Clip
from .room import Reject, Room

WEB = Path(__file__).resolve().parent.parent / "web"
MAX_UPLOAD = 300 * 1024 * 1024
MAX_TAKE = 12 * 1024 * 1024
MAX_CLIPS = 12
MAX_ROOMS = 200
EMPTY_ROOM_SECONDS = 30 * 60
LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ"


# ---------- 在另一個行程裡跑的重活 ----------

def job_warm():
    from .models import Models
    Models.get()


def job_analyze(src, out, vid, start, length, people):
    from .analyze import analyze
    src, out = Path(src), Path(out)
    title = None

    def progress(text, ratio):
        with contextlib.suppress(OSError):  # Windows 上檔案正被讀取時會換不掉，漏一次進度沒關係
            tmp = out / "progress.tmp"
            tmp.write_text(json.dumps([text, ratio]))
            tmp.replace(out / "progress.json")
    try:
        if vid:
            progress("從 YouTube 下載", 0.01)
            title = youtube.fetch(vid, src)
        return title, analyze(src, out, progress, start, length, people)
    finally:
        src.unlink(missing_ok=True)


def job_backing(folder, i, fine):
    from .analyze import backing_step
    return backing_step(Path(folder), i, fine)


def job_backing_fallback(folder):
    from .analyze import backing_fallback
    backing_fallback(Path(folder))


class Server:
    def __init__(self, data):
        self.data = data
        self.rooms, self.sockets, self.tasks = {}, {}, set()
        self.pool = None

    # ---------- 行程池 ----------

    async def heavy(self, fn, *args):
        for attempt in (0, 1):
            if self.pool is None:
                self.pool = ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn"))
            pool = self.pool
            try:
                return await asyncio.wrap_future(pool.submit(fn, *args))
            except BrokenProcessPool:  # 多半是記憶體不足被系統砍掉
                if self.pool is pool:
                    self.pool = None
        raise media.MediaError("分析時記憶體不夠，換一段短一點的試試。")

    def spawn(self, coro):
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    # ---------- Room 的 hooks ----------

    def broadcast(self, room, msg):
        text = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.sockets.get(room.code, {}).values()):
            if not ws.closed:
                self.spawn(self.send(ws, text))

    async def send(self, ws, text):
        with contextlib.suppress(ConnectionError, RuntimeError, asyncio.TimeoutError):
            await asyncio.wait_for(ws.send_str(text), 10)

    def later(self, delay, fn):
        asyncio.get_running_loop().call_later(delay, fn)

    def recluster(self, clip, count):
        clip.recluster(count)

    def discard(self, room, clip):
        shutil.rmtree(clip.folder, ignore_errors=True)

    def mix(self, room):
        async def run():
            token, clip = room.token, room.clip
            out = self.data / room.code / f"round-{room.round}-{secrets.token_hex(6)}"
            out.mkdir(parents=True)
            try:
                await asyncio.to_thread(media.mix, clip.folder / "backing.mp3", list(room.takes.values()),
                                        clip.folder / "video.mp4", out / "final.mp3", out / "final.mp4")
            except Exception as e:
                print("mix failed", repr(e), flush=True)
                if room.token == token:
                    room.mix_failed("合成失敗，請再錄一次。")
                return
            if room.token == token:
                base = f"/media/{room.code}/{out.name}/"
                room.mixed(base + "final.mp3", base + "final.mp4")
        self.spawn(run())

    # ---------- HTTP ----------

    def room(self, request):
        r = self.rooms.get(request.match_info["code"].upper())
        if not r:
            raise web.HTTPNotFound(text="找不到這個房間，可能已經關閉了。")
        return r

    def player(self, request):
        r = self.room(request)
        token = request.headers.get("X-Token", "")
        p = next((p for p in r.players.values() if secrets.compare_digest(p.token.encode(), token.encode())), None)
        if not p:
            raise web.HTTPForbidden(text="你不在這個房間裡，重新整理再加入一次。")
        return r, p

    async def create(self, request):
        if len(self.rooms) >= MAX_ROOMS:
            raise web.HTTPServiceUnavailable(text="房間都滿了，晚點再試。")
        while (code := "".join(secrets.choice(LETTERS) for _ in range(4))) in self.rooms:
            pass
        self.rooms[code] = Room(code, self)
        return web.json_response({"code": code})

    async def exists(self, request):
        r = self.room(request)
        return web.json_response({"code": r.code, "players": len(r.online)})

    def new_clip(self, room, player, title):
        if len(room.clips) >= MAX_CLIPS:
            raise web.HTTPConflict(text=f"一個房間最多 {MAX_CLIPS} 段影片，先刪掉幾段。")
        if sum(c.status == "analyzing" and c.owner == player.id for c in room.clips.values()) >= 2:
            raise web.HTTPConflict(text="你有兩段影片還在分析，等一下再匯入。")
        clip = Clip(player.id, title, self.data / room.code)
        clip.folder.mkdir(parents=True)
        return clip

    @staticmethod
    def range(q):
        try:
            start, length = float(q.get("start") or 0), float(q.get("length") or media.MAX_SECONDS)
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text="開始時間看不懂。")
        if not (0 <= start < 1e6 and 1 <= length < 1e6):
            raise web.HTTPBadRequest(text="開始時間或長度不對。")
        people = str(q.get("people") or "")
        return start, length, int(people) if people in ("1", "2", "3", "4", "5", "6") else None

    async def receive(self, request, dst, limit):
        size = 0
        try:
            with open(dst, "wb") as f:
                async for chunk in request.content.iter_chunked(1 << 18):
                    size += len(chunk)
                    if size > limit:
                        raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=size, text=f"檔案太大，上限 {limit >> 20} MB。")
                    f.write(chunk)
        except BaseException:
            Path(dst).unlink(missing_ok=True)
            raise
        return size

    async def import_file(self, request):
        room, p = self.player(request)
        start, length, people = self.range(request.query)
        clip = self.new_clip(room, p, Path(request.query.get("name", "")).stem or "沒有名字的影片")
        src = clip.folder / "source"
        try:
            await self.receive(request, src, MAX_UPLOAD)
        except BaseException:
            shutil.rmtree(clip.folder, ignore_errors=True)
            raise
        self.begin(room, clip, src, None, start, length, people)
        return web.json_response({"id": clip.id})

    async def import_link(self, request):
        room, p = self.player(request)
        body = await request.json()
        try:
            vid, at = youtube.parse(str(body.get("url", ""))[:500])
        except media.MediaError as e:
            raise web.HTTPBadRequest(text=str(e))
        start, length, people = self.range(body)
        clip = self.new_clip(room, p, "YouTube 影片")
        self.begin(room, clip, clip.folder / "source.mkv", vid, start or at, length, people)
        return web.json_response({"id": clip.id})

    def begin(self, room, clip, src, vid, start, length, people):
        room.clips[clip.id] = clip
        room.changed()

        async def watch():
            while clip.status == "analyzing":
                await asyncio.sleep(0.7)
                with contextlib.suppress(OSError, ValueError):
                    text, ratio = json.loads((clip.folder / "progress.json").read_text())
                    if text != clip.progress and clip.status == "analyzing":
                        clip.progress, clip.ratio = text, ratio
                        room.changed()

        async def run():
            self.spawn(watch())
            try:
                title, data = await self.heavy(job_analyze, str(src), str(clip.folder), vid, start, length, people)
                if title:
                    clip.title = title[:40]
                clip.load(data)
                room.clip_ready(clip)
                self.spawn(self.backing(room, clip))
            except media.MediaError as e:
                clip.status, clip.error = "failed", str(e)
            except Exception as e:
                print("analyze failed", repr(e), flush=True)
                clip.status, clip.error = "failed", "分析失敗，換一段影片試試。"
            room.changed()
        self.spawn(run())

    async def backing(self, room, clip):
        """台詞出來後，在背景把人聲拿掉。"""
        alive = lambda: self.rooms.get(room.code) is room and clip.id in room.clips

        async def run(fine):
            i, total = 0, 1
            while i < total and alive():
                total = await self.heavy(job_backing, str(clip.folder), i, fine)
                i += 1
                if not fine:
                    clip.backing = i / total
                    room.changed()
        try:
            await run(fine=False)
        except Exception as e:
            if not alive():
                return
            print("backing failed", repr(e), flush=True)
            try:
                await self.heavy(job_backing_fallback, str(clip.folder))
                clip.backing = 1.0
            except Exception as e:
                print("backing fallback failed", repr(e), flush=True)
                clip.status, clip.error = "failed", "拿不掉人聲，換一段影片試試。"
                if room.clip_id == clip.id and room.phase == "casting":
                    room.to_lobby()
            room.changed()
            return
        try:
            await run(fine=True)
        except Exception as e:  # 沒換成更乾淨的也能玩
            if alive():
                print("fine backing failed", repr(e), flush=True)

    async def take(self, request):
        room, p = self.player(request)
        if not room.accepts_take(p):
            raise web.HTTPConflict(text="這一輪已經結束，錄音沒有送出。")
        dst = self.data / room.code / f"take-{room.round}-{secrets.token_hex(8)}.wav"
        dst.parent.mkdir(parents=True, exist_ok=True)
        await self.receive(request, dst, MAX_TAKE)
        with open(dst, "rb") as f:
            valid = f.read(4) == b"RIFF"
        if not valid or not room.accepts_take(p):
            dst.unlink()
            raise web.HTTPConflict(text="錄音沒有送出，請再試一次。")
        room.take_done(p, dst)
        room.changed()
        return web.json_response({})

    async def previous_take(self, request):
        """輪流模式：聽前面的人錄了什麼。盲錄模式不給聽。"""
        room, _ = self.player(request)
        path = room.takes.get(request.match_info["pid"])
        if not path or room.mode != "turns":
            raise web.HTTPForbidden(text="首映前不能偷聽。")
        return web.FileResponse(path)

    async def media_file(self, request):
        i = request.match_info
        path = (self.data / i["code"] / i["folder"] / i["name"])
        if not path.resolve().is_relative_to(self.data) or not path.is_file():
            raise web.HTTPNotFound()
        headers = {"Cache-Control": "private, max-age=86400"}
        if "download" in request.query:
            headers["Content-Disposition"] = "attachment; filename=dub.mp4"
        return web.FileResponse(path, headers=headers)

    # ---------- WebSocket ----------

    ACTIONS = {
        "mode": lambda r, p, m: r.set_mode(p, m["mode"]),
        "pick": lambda r, p, m: r.pick_clip(p, m["clip"]),
        "edit": lambda r, p, m: r.edit_clip(p, m["clip"], m["roles"], m["lines"], m.get("title")),
        "recount": lambda r, p, m: r.recount(p, m["clip"], m["count"]),
        "drop": lambda r, p, m: r.drop_clip(p, m["clip"]),
        "cast": lambda r, p, m: r.start_casting(p),
        "claim": lambda r, p, m: r.claim(p, m["role"]),
        "record": lambda r, p, m: r.start_recording(p),
        "ready": lambda r, p, m: r.ready(p),
        "skip": lambda r, p, m: r.skip_request(p, m["player"]),
        "loaded": lambda r, p, m: r.loaded(p),
        "replay": lambda r, p, m: r.replay(p),
        "vote": lambda r, p, m: r.vote(p, m["player"]),
        "close_votes": lambda r, p, m: r.close_votes(p),
        "next": lambda r, p, m: r.next_round(p),
    }

    async def ws(self, request):
        room = self.room(request)
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=256 * 1024)
        await ws.prepare(request)
        token = request.query.get("token", "")
        if len(token) < 16:
            await ws.close()
            return ws
        try:
            hello = await ws.receive_json(timeout=10)
            p = room.join(token, hello.get("name", ""))
        except Reject as e:
            await ws.send_json({"type": "fatal", "text": str(e)})
            await ws.close()
            return ws
        except (TypeError, ValueError, AttributeError, asyncio.TimeoutError):
            await ws.close()
            return ws
        mine = self.sockets.setdefault(room.code, {})
        old = mine.pop(p.id, None)
        mine[p.id] = ws
        if old and not old.closed:
            await self.send(old, json.dumps({"type": "fatal", "text": "你在另一個分頁加入了這個房間。"}))
            await old.close()
        await ws.send_json({"type": "you", "id": p.id})
        await ws.send_json(room.state())
        try:
            async for raw in ws:
                if raw.type != WSMsgType.TEXT:
                    break
                try:
                    m = json.loads(raw.data)
                    kind = m["type"]
                    if kind == "ping":
                        await ws.send_json({"type": "pong", "t": m["t"], "now": time.time()})
                    elif kind == "tap":
                        room.tap(p, m.get("n", 1))
                    elif kind == "react":
                        room.react(p, m["emoji"])
                    elif kind in self.ACTIONS:
                        self.ACTIONS[kind](room, p, m)
                        room.changed()
                except Reject as e:
                    await ws.send_json({"type": "error", "text": str(e)})
                except (KeyError, TypeError, ValueError, AttributeError):
                    await ws.send_json({"type": "error", "text": "這個動作沒有成功，請再試一次。"})
        finally:
            if mine.get(p.id) is ws:
                del mine[p.id]
                room.leave(p)
        return ws

    # ---------- 生命週期 ----------

    async def sweep(self):
        while True:
            await asyncio.sleep(60)
            for code, r in list(self.rooms.items()):
                if r.empty_since and time.time() - r.empty_since > EMPTY_ROOM_SECONDS:
                    r.token += 1
                    del self.rooms[code]
                    self.sockets.pop(code, None)
                    shutil.rmtree(self.data / code, ignore_errors=True)

    async def lifespan(self, app):
        self.spawn(self.sweep())
        self.spawn(self.warm())
        yield
        for t in list(self.tasks):
            t.cancel()
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)

    async def warm(self):
        try:
            await self.heavy(job_warm)
            print("辨識模型就緒", flush=True)
        except Exception as e:
            print("模型載入失敗，匯入時會再試一次：", repr(e), flush=True)


@web.middleware
async def headers(request, handler):
    resp = await handler(request)
    if not resp.prepared:
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


def make_app(data):
    s = Server(Path(data).resolve())
    app = web.Application(middlewares=[headers], client_max_size=MAX_UPLOAD)
    app["server"] = s

    async def index(_):
        return web.FileResponse(WEB / "index.html")
    app.add_routes([
        web.get("/", index), web.get("/r/{code}", index),
        web.get("/healthz", lambda _: asyncio.sleep(0, web.Response(text="ok"))),
        web.post("/api/rooms", s.create), web.get("/api/rooms/{code}", s.exists),
        web.post("/api/rooms/{code}/import", s.import_file), web.post("/api/rooms/{code}/import-link", s.import_link),
        web.post("/api/rooms/{code}/take", s.take), web.get("/api/rooms/{code}/take/{pid}", s.previous_take),
        web.get("/media/{code}/{folder}/{name:(?:video|final)\\.mp4|(?:backing|original|final)\\.mp3|poster\\.jpg}", s.media_file),
        web.get("/ws/{code}", s.ws), web.static("/static", WEB),
    ])
    app.cleanup_ctx.append(s.lifespan)
    return app


def main():
    media.ensure_ffmpeg()
    port = int(os.environ.get("PORT", 8000))
    if "--share" in sys.argv:
        from .share import open_tunnel
        open_tunnel(port)
    data = os.environ.get("DATA_DIR") or tempfile.mkdtemp(prefix="dubgame-")
    web.run_app(make_app(data), port=port, print=lambda *_: print(f"遊戲在 http://localhost:{port}", flush=True))
