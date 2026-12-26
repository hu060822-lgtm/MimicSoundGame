"""房間規則。不碰網路也不碰檔案，方便測試；要做的外部工作透過 hooks 交給 server。"""
import math
import random
import secrets
import time

MAX_PLAYERS = 10
COUNTDOWN = 3.5
DUEL_SECONDS = 5
GRACE = 15  # 斷線多久後不再等他
TAPS_PER_SECOND = 16
EMOJI = ["😂", "💀", "🔥", "👏", "😱", "🤡", "❤️", "💩"]


class Reject(Exception):
    """訊息會直接顯示給玩家。"""


class Player:
    def __init__(self, token, name):
        self.id = secrets.token_hex(4)
        self.token, self.name = token, name
        self.connected = True
        self.score = 0
        self.reacts = []


class Room:
    """hooks 需要：broadcast(room, msg)、later(秒數, 函式)、mix(room)、recluster(clip, 人數)"""

    def __init__(self, code, hooks, now=time.time):
        self.code, self.hooks, self.now = code, hooks, now
        self.players, self.clips, self.gallery = {}, {}, []
        self.host = None
        self.clip_id, self.mode = None, "blind"
        self.round, self.token = 0, 0
        self.empty_since = now()
        self.to_lobby()

    # ---------- 共用 ----------

    def to_lobby(self):
        self.phase = "lobby"
        self.token += 1  # 讓前一階段排好的計時器失效
        self.claims, self.locked, self.duel = {}, set(), None
        self.rec, self.takes, self.show, self.votes, self.mvp = None, {}, None, {}, []

    def changed(self):
        self.hooks.broadcast(self, self.state())

    def timer(self, delay, fn):
        token = self.token

        def fire():
            if token == self.token:
                fn()
        self.hooks.later(delay, fire)

    @property
    def clip(self):
        return self.clips.get(self.clip_id)

    @property
    def online(self):
        return [p for p in self.players.values() if p.connected]

    def need_host(self, p):
        if p.id != self.host:
            raise Reject("只有房主可以按這個。")

    def need_phase(self, *phases):
        if self.phase not in phases:
            raise Reject("現在的階段不能這樣做。")

    def state(self):
        return {
            "type": "state", "code": self.code, "phase": self.phase, "host": self.host, "mode": self.mode,
            "round": self.round, "now": self.now(), "emoji": EMOJI,
            "players": [{"id": p.id, "name": p.name, "connected": p.connected, "score": p.score}
                        for p in self.players.values()],
            "clips": [c.public() for c in self.clips.values()], "clip": self.clip_id,
            "claims": self.claims, "locked": sorted(self.locked), "duel": self.duel,
            "rec": self.rec, "show": self.show, "voted": list(self.votes), "mvp": self.mvp,
            "tally": self.tally() if self.phase == "result" else None, "gallery": self.gallery,
        }

    # ---------- 進出 ----------

    def join(self, token, name):
        name = " ".join(str(name).split())[:12] or "無名氏"
        p = next((p for p in self.players.values() if p.token == token), None)
        if p:
            p.connected, p.name = True, name
        else:
            if len(self.players) >= MAX_PLAYERS:
                raise Reject(f"這個房間滿了（最多 {MAX_PLAYERS} 人）。")
            names = {q.name for q in self.players.values()}
            base, n = name, 2
            while name in names:
                name, n = f"{base}{n}", n + 1
            p = Player(token, name)
            self.players[p.id] = p
        if self.host is None or not self.players[self.host].connected:
            self.host = p.id
        self.empty_since = None
        self.changed()
        return p

    def leave(self, p):
        p.connected = False
        if not self.online:
            self.empty_since = self.now()
        if self.duel and not self.duel["winner"] and p.id in (self.duel["a"], self.duel["b"]):
            self.finish_duel(self.duel["b"] if p.id == self.duel["a"] else self.duel["a"])
        self.changed()
        self.hooks.later(GRACE, lambda: self.gone(p))

    def gone(self, p):
        if p.connected or p.id not in self.players:
            return
        if self.host == p.id and self.online:
            self.host = self.online[0].id
        if self.phase in ("lobby", "casting"):
            for r in [r for r, who in self.claims.items() if who == p.id]:
                self.unclaim(r)
            if p.score == 0 and len(self.players) > 1:
                del self.players[p.id]
        elif self.phase == "recording" and p.id in self.pending():
            self.skip(p.id)
        elif self.phase == "voting":
            self.check_votes()
        self.changed()

    # ---------- 大廳 ----------

    def set_mode(self, p, mode):
        self.need_host(p)
        self.need_phase("lobby")
        if mode in ("blind", "turns"):
            self.mode = mode

    def pick_clip(self, p, clip):
        self.need_host(p)
        self.need_phase("lobby")
        if clip in self.clips and self.clips[clip].status == "ready":
            self.clip_id = clip

    def clip_ready(self, clip):
        if self.phase == "lobby" and not (self.clip and self.clip.status == "ready"):
            self.clip_id = clip.id

    def _editable(self, p, clip_id):
        c = self.clips.get(clip_id)
        if not c or c.status != "ready":
            raise Reject("這段影片還沒準備好。")
        if p.id not in (c.owner, self.host):
            raise Reject("只有匯入的人和房主可以改台詞。")
        if self.phase != "lobby" and clip_id == self.clip_id:
            raise Reject("這段影片正在使用，回大廳再改。")
        return c

    def edit_clip(self, p, clip_id, roles, lines, title=None):
        c = self._editable(p, clip_id)
        c.edit(roles, lines, title)

    def recount(self, p, clip_id, count):
        c = self._editable(p, clip_id)
        self.hooks.recluster(c, max(1, min(6, int(count))))

    def drop_clip(self, p, clip_id):
        c = self.clips.get(clip_id)
        if not c:
            return
        if p.id not in (c.owner, self.host):
            raise Reject("只有匯入的人和房主可以刪除。")
        if self.phase != "lobby" and clip_id == self.clip_id:
            raise Reject("這段影片正在使用。")
        if c.status == "analyzing":
            raise Reject("還在分析，等它結束再刪。")
        del self.clips[clip_id]
        self.hooks.discard(self, c)
        if self.clip_id == clip_id:
            self.clip_id = next((c.id for c in self.clips.values() if c.status == "ready"), None)

    # ---------- 選角與對決 ----------

    def start_casting(self, p):
        self.need_host(p)
        self.need_phase("lobby")
        if not self.clip or self.clip.status != "ready":
            raise Reject("先匯入一段影片。")
        self.to_lobby()
        self.phase = "casting"

    def role_ids(self):
        return [r["id"] for r in self.clip.roles]

    def cap(self):
        return max(1, math.ceil(len(self.clip.roles) / max(1, len(self.online))))

    def unclaim(self, role):
        self.claims.pop(role, None)
        self.locked.discard(role)

    def give(self, role, pid):
        mine = [r for r, who in self.claims.items() if who == pid and r != role]
        while len(mine) >= self.cap():
            self.unclaim(mine.pop(0))
        self.claims.pop(role, None)
        self.claims[role] = pid

    def claim(self, p, role):
        self.need_phase("casting")
        if role not in self.role_ids():
            return
        if self.duel:
            raise Reject("等這場對決結束。")
        holder = self.claims.get(role)
        if holder is None:
            self.give(role, p.id)
        elif holder == p.id:
            if role not in self.locked:
                self.unclaim(role)
        elif role in self.locked:
            raise Reject("這個角色已經決鬥過，不能再搶。")
        elif not self.players[holder].connected:
            self.give(role, p.id)
        else:
            t = self.now() + COUNTDOWN
            self.duel = {"role": role, "a": holder, "b": p.id, "start": t, "end": t + DUEL_SECONDS,
                         "taps": {holder: 0, p.id: 0}, "winner": None, "coin": False}
            self.timer(COUNTDOWN + DUEL_SECONDS + 0.25, self.judge_duel)

    def tap(self, p, n=1):
        d = self.duel
        if not d or d["winner"] or p.id not in d["taps"]:
            return
        elapsed = self.now() - d["start"]
        if not 0 <= elapsed <= DUEL_SECONDS + 0.25:
            return
        limit = int(elapsed * TAPS_PER_SECOND) + 3
        d["taps"][p.id] = min(limit, d["taps"][p.id] + max(1, min(10, int(n))))
        self.hooks.broadcast(self, {"type": "taps", "taps": d["taps"]})

    def judge_duel(self):
        d = self.duel
        if not d or d["winner"]:
            return
        a, b = d["taps"][d["a"]], d["taps"][d["b"]]
        d["coin"] = a == b
        self.finish_duel(random.choice([d["a"], d["b"]]) if a == b else d["a"] if a > b else d["b"])

    def finish_duel(self, winner):
        d = self.duel
        d["winner"] = winner
        self.give(d["role"], winner)
        self.locked.add(d["role"])
        self.changed()

        def close():
            if self.duel is d:
                self.duel = None
                self.changed()
        self.timer(3, close)

    # ---------- 錄音 ----------

    def start_recording(self, p):
        self.need_host(p)
        self.need_phase("casting")
        if self.duel:
            raise Reject("等這場對決結束。")
        if self.clip.backing < 1:
            raise Reject("還在拿掉原片的人聲，好了就能開錄。")
        for r in self.role_ids():  # 沒人選的角色，分給手上角色最少的人
            if r not in self.claims:
                count = {q.id: 0 for q in self.online}
                for who in self.claims.values():
                    if who in count:
                        count[who] += 1
                self.claims[r] = min(count, key=count.get)
        first = {}
        for l in self.clip.lines:
            first.setdefault(self.claims[l["role"]], l["start"])
        for who in self.claims.values():
            first.setdefault(who, 1e9)
        self.round += 1
        self.phase = "recording"
        self.rec = {"order": sorted(first, key=first.get), "ready": [], "done": [], "skipped": [],
                    "turn": 0, "roll": None}

    def pending(self):
        r = self.rec
        return [x for x in r["order"] if x not in r["done"] and x not in r["skipped"]]

    def current(self):
        """現在可以錄音的人。"""
        left = self.pending()
        return left if self.mode == "blind" else left[:1]

    def ready(self, p):
        self.need_phase("recording")
        r = self.rec
        if p.id not in self.current():
            raise Reject("還沒輪到你。")
        if self.mode == "blind":
            if r["roll"]:
                raise Reject("已經開始錄了。")
            if p.id not in r["ready"]:
                r["ready"].append(p.id)
            self.maybe_roll()
        else:
            r["roll"] = self.now() + COUNTDOWN

    def maybe_roll(self):
        r = self.rec
        if self.mode == "blind" and not r["roll"] and r["ready"] and set(self.pending()) <= set(r["ready"]):
            r["roll"] = self.now() + COUNTDOWN
            self.timer(COUNTDOWN + self.clip.duration + 25, self.give_up_waiting)

    def give_up_waiting(self):
        for x in self.pending():
            self.rec["skipped"].append(x)
        self.check_recording()
        self.changed()

    def accepts_take(self, p):
        return self.phase == "recording" and p.id in self.current() and self.rec["roll"] is not None

    def take_done(self, p, path):
        self.takes[p.id] = path
        self.rec["done"].append(p.id)
        if self.mode == "turns":
            self.rec["roll"] = None
        self.check_recording()

    def skip(self, pid):
        if pid in self.pending():
            if self.mode == "turns" and pid == self.current()[0]:
                self.rec["roll"] = None
            self.rec["skipped"].append(pid)
            self.maybe_roll()
            self.check_recording()

    def skip_request(self, p, target):
        self.need_phase("recording")
        if p.id != target:
            self.need_host(p)
        self.skip(target)

    def check_recording(self):
        if self.pending():
            return
        if not self.takes:
            self.to_lobby()
            self.hooks.broadcast(self, {"type": "error", "text": "這回合沒有人錄到聲音，回到大廳。"})
            return
        self.phase = "mixing"
        self.token += 1
        self.hooks.mix(self)

    # ---------- 首映與投票 ----------

    def mixed(self, audio, video):
        self.phase = "screening"
        self.show = {"audio": audio, "video": video, "start": None, "loaded": []}
        self.gallery.append({"round": self.round, "title": self.clip.title, "video": video,
                             "cast": [{"role": r["name"], "player": self.players[self.claims[r["id"]]].name}
                                      for r in self.clip.roles if self.claims.get(r["id"]) in self.players]})
        self.timer(10, self.premiere)  # 有人網路慢也不無限等
        self.changed()

    def mix_failed(self, text):
        self.to_lobby()
        self.hooks.broadcast(self, {"type": "error", "text": text})
        self.changed()

    def loaded(self, p):
        if self.phase != "screening" or self.show["start"]:
            return
        if p.id not in self.show["loaded"]:
            self.show["loaded"].append(p.id)
        if {q.id for q in self.online} <= set(self.show["loaded"]):
            self.premiere()

    def premiere(self):
        if self.show["start"]:
            return
        self.show["start"] = self.now() + COUNTDOWN
        self.timer(COUNTDOWN + self.clip.duration + 1, self.open_votes)
        self.changed()

    def replay(self, p):
        self.need_host(p)
        self.need_phase("voting", "result")
        self.show["start"] = self.now() + 1.5

    def open_votes(self):
        self.phase = "voting"
        self.votes = {}
        if len(self.takes) < 2:  # 只有一個人配音，沒什麼好投的
            self.finish_votes()
        self.changed()

    def react(self, p, emoji):
        if self.phase not in ("screening", "voting", "result") or emoji not in EMOJI:
            return
        t = self.now()
        p.reacts = [x for x in p.reacts if t - x < 1]
        if len(p.reacts) >= 12:
            return
        p.reacts.append(t)
        self.hooks.broadcast(self, {"type": "react", "emoji": emoji, "who": p.id})

    def voters(self):
        return [p for p in self.online if any(t != p.id for t in self.takes)]

    def vote(self, p, target):
        self.need_phase("voting")
        if target == p.id:
            raise Reject("不能投給自己。")
        if target in self.takes:
            self.votes[p.id] = target
            self.check_votes()

    def check_votes(self):
        if all(p.id in self.votes for p in self.voters()):
            self.finish_votes()

    def close_votes(self, p):
        self.need_host(p)
        self.need_phase("voting")
        self.finish_votes()

    def tally(self):
        out = {t: 0 for t in self.takes}
        for v in self.votes.values():
            out[v] = out.get(v, 0) + 1
        return out

    def finish_votes(self):
        t = self.tally()
        top = max(t.values(), default=0)
        self.mvp = [x for x, n in t.items() if n == top and n > 0]
        for x in self.mvp:
            if x in self.players:
                self.players[x].score += 1
        self.phase = "result"

    def next_round(self, p):
        self.need_host(p)
        self.need_phase("result", "casting", "recording")
        self.to_lobby()
