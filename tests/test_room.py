import pytest

from dubgame.clip import Clip
from dubgame.room import COUNTDOWN, DUEL_SECONDS, GRACE, Reject, Room


class Hooks:
    def __init__(self):
        self.t, self.timers, self.sent, self.mixes = 1000.0, [], [], 0

    def now(self): return self.t
    def broadcast(self, room, msg): self.sent.append(msg)
    def later(self, d, fn): self.timers.append((self.t + d, fn))
    def mix(self, room): self.mixes += 1
    def recluster(self, clip, n): clip.recluster(n)
    def discard(self, room, clip): pass

    def advance(self, dt):
        end = self.t + dt
        while due := sorted((x for x in self.timers if x[0] <= end), key=lambda x: x[0]):
            self.timers.remove(due[0])
            self.t = max(self.t, due[0][0])
            due[0][1]()
        self.t = end


def setup(tmp_path, players=2, roles=2):
    h = Hooks()
    r = Room("ABCD", h, h.now)
    ps = [r.join(f"token-{i}", f"P{i}") for i in range(players)]
    c = Clip(ps[0].id, "測試", tmp_path)
    c.load({"duration": 10, "width": 1280, "height": 720, "subtitles": True,
            "roles": [{"id": f"r{i+1}", "name": f"R{i+1}", "color": "#fff"} for i in range(roles)],
            "lines": [{"role": f"r{i % roles + 1}", "start": i, "end": i + 0.8, "text": f"第{i}句", "voice": None} for i in range(6)]})
    c.backing = 1.0
    r.clips[c.id] = c
    r.clip_ready(c)
    return h, r, ps, c


def to_recording(r, ps):
    r.start_casting(ps[0])
    for p, role in zip(ps, r.role_ids()):
        r.claim(p, role)
    r.start_recording(ps[0])


def test_same_role_triggers_duel_and_more_taps_wins(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    r.start_casting(a)
    r.claim(a, "r1")
    r.claim(b, "r1")
    assert r.duel["a"] == a.id and r.duel["b"] == b.id
    r.tap(b)
    assert r.duel["taps"][b.id] == 0, "倒數時偷跑不算"
    h.advance(COUNTDOWN + 2)
    for _ in range(5): r.tap(b)
    r.tap(a)
    h.advance(DUEL_SECONDS)
    assert r.claims == {"r1": b.id} and "r1" in r.locked
    h.advance(3)
    assert r.duel is None
    with pytest.raises(Reject):
        r.claim(a, "r1")


def test_tap_rate_is_limited(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    r.start_casting(a); r.claim(a, "r1"); r.claim(b, "r1")
    h.advance(COUNTDOWN + 1)
    for _ in range(500): r.tap(b, 10)
    assert r.duel["taps"][b.id] <= 20


def test_disconnect_forfeits_duel(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    r.start_casting(a); r.claim(a, "r1"); r.claim(b, "r1")
    r.leave(a)
    assert r.claims["r1"] == b.id


def test_unclaimed_roles_are_shared_out(tmp_path):
    _, r, (a, b), _ = setup(tmp_path, roles=4)
    r.start_casting(a)
    r.claim(a, "r1"); r.claim(a, "r2"); r.claim(a, "r3")
    assert sorted(r.claims) == ["r2", "r3"], "兩人四角色，每人最多先占兩個"
    r.start_recording(a)
    assert sorted(r.claims.values()) == sorted([a.id, a.id, b.id, b.id])


def test_blind_waits_for_everyone_then_votes(tmp_path):
    h, r, (a, b, c), _ = setup(tmp_path, players=3)
    to_recording(r, [a, b])
    assert r.rec["order"] == [a.id, b.id]
    r.ready(a)
    assert r.rec["roll"] is None and not r.accepts_take(a)
    r.ready(b)
    assert r.rec["roll"]
    r.take_done(a, "a.wav")
    assert h.mixes == 0
    r.take_done(b, "b.wav")
    assert h.mixes == 1 and r.phase == "mixing"
    r.mixed("x.mp3", "x.mp4")
    for p in (a, b, c): r.loaded(p)
    assert r.show["start"]
    h.advance(COUNTDOWN + 10 + 1.1)
    assert r.phase == "voting"
    with pytest.raises(Reject):
        r.vote(a, a.id)
    r.vote(a, b.id); r.vote(b, a.id)
    assert r.phase == "voting" and r.state()["tally"] is None, "還沒開票不能洩漏票數"
    r.vote(c, b.id)
    assert r.phase == "result" and r.mvp == [b.id] and b.score == 1


def test_turns_one_at_a_time(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    r.set_mode(a, "turns")
    to_recording(r, [a, b])
    with pytest.raises(Reject):
        r.ready(b)
    r.ready(a); r.ready(a)  # 重錄
    r.take_done(a, "a.wav")
    assert not r.accepts_take(a) and not r.accepts_take(b)
    r.ready(b)
    assert r.accepts_take(b)
    r.take_done(b, "b.wav")
    assert h.mixes == 1


def test_missing_performer_does_not_block(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    to_recording(r, [a, b])
    r.ready(a)
    r.leave(b)
    h.advance(GRACE + 1)
    assert r.rec["roll"], "斷線的人被跳過後要自動開錄"
    h.advance(COUNTDOWN + 10 + 26)
    assert r.phase == "lobby", "沒人交出錄音就回大廳"


def test_host_moves_when_host_leaves(tmp_path):
    h, r, (a, b), _ = setup(tmp_path)
    r.leave(a)
    h.advance(GRACE + 1)
    assert r.host == b.id
    with pytest.raises(Reject):
        r.start_casting(a)


def test_rejoin_keeps_identity(tmp_path):
    _, r, (a, b), _ = setup(tmp_path)
    r.leave(b)
    assert r.join("token-1", "P1").id == b.id


def test_edit_is_sanitised(tmp_path):
    _, r, (a, b), c = setup(tmp_path)
    with pytest.raises(Reject):
        r.edit_clip(b, c.id, [], [])
    r.edit_clip(a, c.id, [{"id": "r1", "name": "貓"}], [
        {"id": "l1", "role": "nope", "start": 5, "end": 99, "text": "後"},
        {"id": "l0", "role": "r1", "start": -3, "end": 1, "text": "前"},
        {"id": "l2", "role": "r1", "start": 1, "end": 2, "text": "  "}])
    assert [(l["text"], l["role"], l["start"], l["end"]) for l in c.lines] == [("前", "r1", 0, 1), ("後", "r1", 5, 10)]


def test_cannot_record_before_voice_is_removed(tmp_path):
    _, r, (a, b), c = setup(tmp_path)
    c.backing = 0.5
    r.start_casting(a)
    with pytest.raises(Reject):
        r.start_recording(a)
    c.backing = 1.0
    r.start_recording(a)
    assert r.phase == "recording"
