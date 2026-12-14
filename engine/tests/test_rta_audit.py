"""B14c：验收统计（`rta audit`）能在合成快照 + 假模型上算出来（不看数值好坏，只看各项都在、范围对）。"""

import numpy as np
import pytest

from e7helper.core.rta import audit, search
from rta_fakes import FakeModel, fake_priors, synthetic_dataset


def _setup():
    ds = synthetic_dataset(n=400, heroes=30)
    strength = {f"c{i}": (1.0 if i < 3 else 0.1 * (i % 5)) for i in range(30)}
    model = FakeModel(strength, {c: 0.0 for c in strength})
    pre = {"F": [["c3", "c4", 10], ["c5", "c6", 5]], "S": [["c7", "c8", 10], ["c9", "c10", 5]]}
    adv = search.Advisor(model, fake_priors({c: 5000 for c in strength} | {"c29": 10}, preban=pre))
    rows = audit.test_rows(ds, 2, np.random.default_rng(0))
    return ds, adv, rows


def test_turn_starts_and_actual_move():
    assert audit.TURN_STARTS == [0, 1, 3, 5, 7, 9]
    ds, _, rows = _setup()
    r = int(rows[0])
    assert len(audit.actual_move(ds, r, 1)) == 2 and len(audit.actual_move(ds, r, 9)) == 1
    assert audit.actual_move(ds, r, 0) == [ds.codes[int(ds.tokens[r, 5])]]


def test_rare_check():
    ds, adv, rows = _setup()
    r = audit.rare_check(adv, ds, rows, budget=1.0)
    assert r["states"] == 12 and r["matches"] == 2
    for k in ("top1_rare", "top8_rare", "real_rare", "truncated", "depth3", "top1_uncertain"):
        assert 0 <= r[k] <= 1
    assert r["seconds"]["p95"] >= r["seconds"]["p50"] > 0 and set(r["seconds"]["by_n"]) == set(audit.TURN_STARTS)
    assert set(r["preban_seconds"]) == {"known", "unknown"}


def test_selfplay_and_greedy():
    ds, adv, rows = _setup()
    sp = audit.selfplay(adv, ds, rows, seed=0)
    for label in ("advise", "greedy"):
        v = sp[label]
        assert v["games"] == 2 and 0 <= v["min"] <= v["median"] <= v["max"] <= 1
    lu = sp["advise"]["lineups"]
    assert len(lu) == 2 and all(len(g["lineup"]["picks"][s]) == 5 and g["lineup"]["banned"][s] for g in lu for s in "FS")


def test_follow_check():
    ds, adv, rows = _setup()
    f = audit.follow_check(adv, ds, rows, budget=0.5)
    assert f["all"]["n"] == 12 and f["in_top8"].get("n", 0) + f["not_in_top8"].get("n", 0) == 12
    assert -1 <= f["all"]["real_gain"] <= 1


def test_follow_check_clusters_turns_by_match(monkeypatch):
    ds, adv, _ = _setup()
    rows = np.arange(20)
    ds.first_wins[rows] = rows % 2
    # 每场六个回合，先手方三次都命中第一名，后手方都没命中。双方的胜负互补。
    moves = iter(audit.actual_move(ds, r, n) for r in rows for n in audit.TURN_STARTS)

    def advise(st, side, budget):
        move = next(moves)
        return {"win": 0.5, "recommend": [{"heroes": move, "now": 0.5}] if side == "F" else []}

    monkeypatch.setattr(adv, "advise", advise)
    monkeypatch.setattr(adv, "win", lambda states: [0.5])
    f = audit.follow_check(adv, ds, rows, budget=0.5)
    assert f["all"]["n"] == 6 * len(rows)
    assert f["all"]["se"] == pytest.approx(0)
    for group in ("top1", "in_top8", "not_in_top8"):
        assert f[group]["n"] == 3 * len(rows)
        assert f[group]["se"] == pytest.approx(0.5 / np.sqrt(len(rows)))
        assert f[group]["se"] > 1.5 * 0.5 / np.sqrt(f[group]["n"])


def test_ban_check():
    ds, adv, rows = _setup()
    b = audit.ban_check(adv, ds, rows)  # 假模型没有后禁头：两列都是整体后禁率
    assert b["from_head"] == 0 and b["likely"] == b["rates_only"]
    assert 0 < b["likely"]["n"] <= 2 * len(rows)
    strength = {f"c{i}": 0.1 * (i % 5) for i in range(30)}
    head = search.Advisor(FakeModel(strength, {c: 0.0 for c in strength}, ban={c: 0.1 * i for i, c in enumerate(strength)}),
                          fake_priors({c: 5000 for c in strength}))
    h = audit.ban_check(head, ds, rows)
    assert h["from_head"] == 1 and h["likely"]["n"] == b["likely"]["n"]
    for v in (h["likely"], h["rates_only"]):
        assert 0 <= v["top1"] <= 1 and v["ll"] > 0 and 0 < v["p_true"] <= 1
    assert h["likely"]["ll"] != h["rates_only"]["ll"]


def _brute_near(ds, g, mine, theirs):
    """逐场数：真实对局里一方上场的有 ≥ mine 名在我方阵容里、另一方 ≥ theirs 名在对方阵容里（两种朝向都算）。"""
    from e7helper.core.rta import encode, rules

    lu, side = g["lineup"], g["side"]
    foe = "S" if side == "F" else "F"
    ours = {c for c in lu["picks"][side] if c != lu["banned"][side]}
    their = {c for c in lu["picks"][foe] if c != lu["banned"][foe]}
    n, won = 0, 0.0
    for r in np.flatnonzero(ds.extra == 0):
        t = ds.tokens[r]
        act = {}
        for s in rules.SIDES:
            picks = [ds.codes[t[encode.PICK_POS + j]] for j in encode.SIDE_PICKS[s]]
            ban = ds.codes[t[encode.BAN_POS[s]]] if t[encode.BAN_POS[s]] >= 0 else None
            act[s] = {c for c in picks if c != ban}
        for a, b in (("F", "S"), ("S", "F")):
            if len(act[a] & ours) >= mine and len(act[b] & their) >= theirs:
                n += 1
                won += ds.first_wins[r] if a == "F" else 1 - ds.first_wins[r]
    return n, won


def test_near_check_matches_brute_force():
    ds, adv, rows = _setup()
    games = audit.selfplay(adv, ds, rows, seed=0)["advise"]["lineups"]
    # 再加一局：阵容就是快照里某场真实对局（4 对 4 至少有这一场）
    r = int(rows[0])
    st = ds.state(r)
    games.append({"side": "F", "final": 0.93, "lineup": {"prebans": st.prebans, "picks": st.picks, "banned": st.banned}})
    out = audit.near_check(ds, games, adv)
    assert out["games"] == 3 and [(x["mine"], x["theirs"]) for x in out["levels"]] == audit.NEAR_LEVELS
    for lv in out["levels"]:
        n = w = 0
        for g in games:
            gn, gw = _brute_near(ds, g, lv["mine"], lv["theirs"])
            n, w = n + gn, w + gw
        assert lv["n"] == n
        if n:
            assert abs(lv["real"] - w / n) < 1e-9
            assert sum(c["n"] for c in lv["by_claim"]) == n
        if lv["mine"] >= audit.NEAR_PRED and lv.get("test", {}).get("n"):
            assert 0 <= lv["test"]["pred"] <= 1
            assert sum(c["test"].get("n", 0) for c in lv["by_claim"]) == lv["test"]["n"]
    top = out["levels"][0]  # 4 对 3：那场真实对局一定在里面，落在「搜索说 ≥ 90%」那一档
    assert top["n"] >= 1 and top["by_claim"][-1]["n"] >= 1 and top["by_claim"][-1]["games"] >= 1


def test_near_check_ci_clusters_by_real_game(monkeypatch):
    """同样的阵容输入 4 次：命中次数翻 4 倍，但真实胜率、区间、测试期的预测都不变（标准误按真实对局聚类，B14i2 评审）；
    每场只命中一次时区间就是二项的。测试期预测分批算（批量设成 1）和一次算一样。"""
    monkeypatch.setattr(audit, "NEAR_PRED", 2)  # 合成快照里 2 对 2 才有好几场测试期的近邻
    ds, adv, rows = _setup()
    games = audit.selfplay(adv, ds, rows, seed=0)["advise"]["lineups"]
    st = ds.state(int(rows[0]))
    games.append({"side": "S", "final": 0.75, "lineup": {"prebans": st.prebans, "picks": st.picks, "banned": st.banned}})
    one = audit.near_check(ds, games, adv)
    monkeypatch.setattr(audit, "NEAR_BATCH", 1)
    four = audit.near_check(ds, games * 4, adv)
    checked = tested = 0
    for a, b in zip(one["levels"], four["levels"]):
        assert b["n"] == 4 * a["n"]
        if not a["n"]:
            continue
        checked += 1
        assert b["real"] == pytest.approx(a["real"]) and b["ci"] == pytest.approx(a["ci"])
        assert b["distinct"] == a["distinct"] <= a["n"]
        if a["distinct"] == a["n"]:
            assert a["ci"] == pytest.approx(1.96 * np.sqrt(a["real"] * (1 - a["real"]) / a["n"]))
        for x, y in zip(a["by_claim"], b["by_claim"]):
            assert y["n"] == 4 * x["n"] and (not x["n"] or y["ci"] == pytest.approx(x["ci"]))
        t1, t4 = a.get("test"), b.get("test")
        if t1 and t1["n"]:
            assert t4["n"] == 4 * t1["n"] and t4["ci"] == pytest.approx(t1["ci"])
            assert t4["pred"] == pytest.approx(t1["pred"])
            tested = max(tested, t1["distinct"])
    assert checked >= 1 and tested >= 2
