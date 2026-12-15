"""选秀推荐的验收统计（B14c，开发用，`e7helper rta audit`）：要训练快照，只看测试期（最后 7 天）双方 ≥ 优胜者的对局。

- `rare_check`：真实对局每个回合开头，让轮到的一方跑 advise：推荐第一名 / 前 8 名里有没有冷门英雄（训练时被选
  < 1000 次）、这一手的常见度、用时；对照真实玩家在同样局面实际选的。
- `selfplay`：我方每手按推荐第一名、对手按选人头抽（前 8 名），预禁 / 后禁双方都按各自的推荐；看最终胜率会不会推到
  极端。`greedy` 是对照组：B14b 那种不筛候选的一层贪心。
- `follow_check`：用切分模型（没见过测试期）当推荐器，看真实对局里实际选的正好在推荐前 8 名里的那一方，
  「实际胜率 − 选之前的模型胜率」是不是不低于没选推荐的那一方（推荐有没有钻模型的空子）。
- `ban_check`（B14i2）：用切分模型当推荐器，真实对局选完 10 手时两方各一个样本：后禁推荐里「对方会禁我方哪名」
  （`their_likely`，有后禁头时按它）第一名是不是实际被禁的那名、实际那名的概率；同一批样本上只用整体后禁率的对照。
- `near_check`（B14i2，2026-11-13 原型 `near.py`）：自对弈最终上场的 4 打 4，在快照（正式赛季）里找「我方 4 人中至少 a 人、
  对方 4 人中至少 b 人」的真实对局，比真实胜率和搜索说的；再按搜索说的胜率分档看高胜率段；测试期的那些另给切分模型对它们
  的预测（分清是模型对真实对局就高估，还是搜索挑阵容挑出来的高估）。

B14g2：胜率一律和搜索同一口径（`Advisor.win`：按先动概率混合；快照的段位是赛后的，只影响先动概率）。
"""

from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from . import encode, rules, sim
from .dataset import Dataset
from .search import Advisor, ban_dist, other

TURN_STARTS = [n for n in range(encode.N_PICKS) if n == 0 or rules.mover(n) != rules.mover(n - 1)]  # 0 1 3 5 7 9
Progress = Callable[[str, int, int], None] | None


def test_rows(ds: Dataset, k: int, rng: np.random.Generator) -> np.ndarray:
    sp = ds.split()
    test = sp["test"][ds.champion_plus()[sp["test"]]]
    return rng.choice(test, min(k, len(test)), replace=False)


def actual_move(ds: Dataset, row: int, n: int) -> list[str]:
    """第 row 场在已选 n 手时，轮到的一方这一轮实际选的英雄。"""
    k = rules.left_in_turn(n)
    return [ds.codes[int(i)] for i in ds.tokens[row, encode.PICK_POS + n:encode.PICK_POS + n + k]]


def _pct(xs, q) -> float:
    return float(np.percentile(xs, q)) if len(xs) else float("nan")


def rare_check(adv: Advisor, ds: Dataset, rows: np.ndarray, budget: float, progress: Progress = None) -> dict:
    rare = adv.cfg.rare_picks
    recs = []
    for i, row in enumerate(rows):
        for n in TURN_STARTS:
            st = ds.state(int(row), n)
            side = rules.mover(n)
            t = time.perf_counter()
            out = adv.advise(st, side, budget=budget)
            dt = time.perf_counter() - t
            prior = adv.model.evaluate([st]).picks[0]
            real = actual_move(ds, int(row), n)
            top = out["recommend"]
            recs.append({
                "n": n, "seconds": dt, "truncated": out["stats"]["truncated"], "depth": out["stats"]["depth"],
                "top1_rare": bool(top and top[0]["rare"]), "top8_rare": any(r["rare"] for r in top),
                "top1_common": min(top[0]["common"]) if top else float("nan"),
                "top1_uncertain": bool(top and top[0].get("uncertain")),
                "top1_win": top[0]["win"] if top else float("nan"), "now": out["win"],
                "real_rare": any(adv.training_picks.get(c, 0) < rare for c in real),
                "real_common": min(float(prior[adv.model.vocab.hero(c)]) for c in real),
            })
        if progress:
            progress("冷门比例 / 用时", i + 1, len(rows))
    # 预禁用时：每个局面先清掉缓存（很多对局的段位 / 规则一样）
    pre = {"known": [], "unknown": []}
    for i, row in enumerate(rows[:20]):
        grades, rule, cat = _context(ds, int(row))
        for label, side in (("known", rules.SIDES[i % 2]), ("unknown", None)):
            adv.clear_cache()
            t = time.perf_counter()
            adv.preban(side, grades=grades, rule=rule, rule_category=cat)
            pre[label].append(time.perf_counter() - t)
    sec = np.array([r["seconds"] for r in recs])
    by_n = {}
    for n in TURN_STARTS:
        s = np.array([r["seconds"] for r in recs if r["n"] == n])
        by_n[n] = {"p50": _pct(s, 50), "p95": _pct(s, 95), "max": float(s.max())}
    mean = lambda k: float(np.mean([r[k] for r in recs]))  # noqa: E731
    tc = np.array([r["top1_common"] for r in recs])
    rc = np.array([r["real_common"] for r in recs])
    return {
        "states": len(recs), "matches": len(rows), "budget": budget,
        "seconds": {"p50": _pct(sec, 50), "p95": _pct(sec, 95), "max": float(sec.max()), "by_n": by_n},
        "truncated": mean("truncated"), "depth3": float(np.mean([r["depth"] >= 3 for r in recs])),
        "top1_rare": mean("top1_rare"), "top8_rare": mean("top8_rare"), "real_rare": mean("real_rare"),
        "top1_common": {"median": _pct(tc, 50), "below_0.5%": float((tc < 0.005).mean()), "below_1%": float((tc < 0.01).mean())},
        "real_common": {"median": _pct(rc, 50), "below_0.5%": float((rc < 0.005).mean()), "below_1%": float((rc < 0.01).mean())},
        "top1_uncertain": mean("top1_uncertain"),
        "preban_seconds": {k: {"p50": _pct(v, 50), "p95": _pct(v, 95), "max": float(max(v))} for k, v in pre.items() if v},
        "top1_gain": float(np.mean([r["top1_win"] - r["now"] for r in recs])),
    }


def sample_preban(adv: Advisor, role: str, rng: np.random.Generator) -> list[str]:
    pairs = adv.priors.preban_pairs(role)[:100]
    p = np.array([s for _, s in pairs])
    return list(pairs[int(rng.choice(len(pairs), p=p / p.sum()))][0])


def _context(ds: Dataset, row: int) -> tuple[tuple[str | None, str | None], str | None, str | None]:
    st = ds.state(row, 0)
    return st.grades, st.rule, st.rule_category


def _play(adv: Advisor, ds: Dataset, row: int, side: str, rng: np.random.Generator, greedy: bool) -> dict:
    """一局：我方 side 按推荐（greedy = 不筛候选的一层贪心）、对手按选人头抽。返回每一手之后我方的胜率。"""
    m = adv.model
    grades, rule, cat = _context(ds, row)
    foe = other(side)
    mine_g, theirs_g = (grades if side == "F" else grades[::-1])
    if greedy:
        my_pre = sample_preban(adv, side, rng)
    else:
        my_pre = adv.preban(side, grades=(mine_g, theirs_g), rule=rule, rule_category=cat)["recommend"][0]["heroes"]
    st = encode.DraftState(prebans={side: list(my_pre), foe: sample_preban(adv, foe, rng)}, grades=grades, rule=rule,
                           rule_category=cat)
    curve = []
    while st.n_picks < encode.N_PICKS:
        n = st.n_picks
        mover = rules.mover(n)
        if mover == side:
            if greedy:
                code = sim.suggest(m, st, side, k=1, min_common=0.0, keep_top=10 ** 6)[0].code
                st = sim.with_pick(st, side, code)
            else:
                out = adv.advise(st, side)
                for code in out["recommend"][0]["heroes"]:
                    st = sim.with_pick(st, side, code)
        else:
            code, _ = sim.opponent_pick(m, st, rng)
            st = sim.with_pick(st, mover, code)
        curve.append(float(sim.my_win(adv.win([st])[0], side)))
    if greedy:
        rows_, cols, mat = sim.ban_matrix(m, st, side)
        mine_ban = rows_[sim.maximin_row(mat)]
    else:
        ban = adv.advise(st, side)["ban"]
        rows_, cols, mat = ban["rows"], ban["cols"], np.array(ban["matrix"])
        mine_ban = ban["recommend"]
    theirs_ban = cols[sim.minimax_col(np.asarray(mat))]  # 对手按对它最稳妥的禁
    st = sim.with_bans(st, {foe: mine_ban, side: theirs_ban})
    final = float(sim.my_win(adv.win([st])[0], side))
    rare = sum(1 for c in st.picks[side] if adv.training_picks.get(c, 0) < adv.cfg.rare_picks)
    lineup = {"prebans": st.prebans, "picks": st.picks, "banned": st.banned}
    return {"final": final, "curve": curve, "rare": rare, "side": side, "lineup": lineup}


def _summary(games: list[dict]) -> dict:
    f = np.array([g["final"] for g in games])
    return {"games": len(games), "median": _pct(f, 50), "mean": float(f.mean()), "p95": _pct(f, 95), "max": float(f.max()),
            "min": float(f.min()), "ge90": int((f >= 0.9).sum()), "ge95": int((f >= 0.95).sum()),
            "rare_heroes_per_game": float(np.mean([g["rare"] for g in games])),
            "by_side": {s: _pct([g["final"] for g in games if g["side"] == s], 50) for s in rules.SIDES}}


def selfplay(adv: Advisor, ds: Dataset, rows: np.ndarray, seed: int, progress: Progress = None) -> dict:
    out = {}
    for label, greedy in (("advise", False), ("greedy", True)):
        games = []
        for i, row in enumerate(rows):
            rng = np.random.default_rng(seed + i)  # 两组用同样的种子（对手的预禁一样）
            games.append(_play(adv, ds, int(row), rules.SIDES[i % 2], rng, greedy))
            if progress:
                progress("自对弈" if not greedy else "对照：不筛的一层贪心", i + 1, len(rows))
        out[label] = _summary(games)
        if not greedy:  # 按推荐的每局阵容都留着（看胜率高的那几局是什么阵容）
            out[label]["lineups"] = [{k: g[k] for k in ("side", "final", "lineup")} for g in games]
    return out


def _cluster_se(rows: np.ndarray, values: np.ndarray) -> tuple[float, int]:
    """逐样本均值的标准误和对局数。同一场的残差先加总，再在对局之间算方差。"""
    _, inv = np.unique(rows, return_inverse=True)
    dev = np.bincount(inv, weights=values - values.mean())
    return float(np.sqrt((dev ** 2).sum())) / len(values), len(dev)


def follow_check(adv: Advisor, ds: Dataset, rows: np.ndarray, budget: float, progress: Progress = None) -> dict:
    """adv 应该用切分模型（没见过测试期）。每一手记三样（都是这一手出手方的视角）：实际胜负 − 选之前的模型胜率
    （实际兑现的提升）、模型对这一手的原始提升（选之后 − 选之前）、推荐里这一项的提升（`now` − 选之前，扣过高估的）。"""
    groups: dict[str, list[tuple[int, float, float, float]]] = {"in_top8": [], "not_in_top8": [], "top1": [], "all": []}
    for i, row in enumerate(rows):
        for n in TURN_STARTS:
            st = ds.state(int(row), n)
            side = rules.mover(n)
            out = adv.advise(st, side, budget=budget)
            real = frozenset(actual_move(ds, int(row), n))
            sets = [frozenset(r["heroes"]) for r in out["recommend"]]
            won = float(ds.first_wins[row] == (1 if side == "F" else 0))
            after = float(sim.my_win(adv.win([ds.state(int(row), n + rules.left_in_turn(n))])[0], side))
            raw = after - out["win"]
            rec = out["recommend"][sets.index(real)] if real in sets else None
            item = (int(row), won - out["win"], raw, (rec["now"] - out["win"]) if rec else float("nan"))
            groups["all"].append(item)
            groups["in_top8" if rec else "not_in_top8"].append(item)
            if sets and real == sets[0]:
                groups["top1"].append(item)
        if progress:
            progress("跟着推荐（切分模型）", i + 1, len(rows))

    def stat(xs):
        if not xs:
            return {"n": 0}
        rows, real, raw, adj = np.asarray(xs, dtype=np.float64).T
        se, distinct = _cluster_se(rows, real)
        out = {"n": len(xs), "real_gain": float(real.mean()), "se": se if distinct > 1 else float("nan"),
               "model_gain": float(raw.mean()),
               "realized": float(real.mean() / raw.mean()) if abs(raw.mean()) > 1e-6 else float("nan")}
        if np.isfinite(adj).all():  # 只有实际选的在推荐里时才有「推荐给的提升」
            out["advised_gain"] = float(np.nanmean(adj))
            out["realized_advised"] = float(real.mean() / np.nanmean(adj)) if abs(np.nanmean(adj)) > 1e-6 else float("nan")
        return out

    return {**{k: stat(v) for k, v in groups.items()}, "budget": budget}


def ban_check(adv: Advisor, ds: Dataset, rows: np.ndarray, progress: Progress = None) -> dict:
    """adv 应该用切分模型（没见过测试期）。rows 里每场选完 10 手的局面，两方各问一次后禁推荐：对方会禁我方哪名的分布
    （`their_likely`）对实际被禁的那名：第一名命中、log loss、实际那名的平均概率；同一批样本只用整体后禁率（没有后禁头时
    的做法）的对照。"""
    vocab = adv.model.vocab
    recs: list[tuple[int, np.ndarray, np.ndarray, bool]] = []
    for i, row in enumerate(rows):
        st = ds.state(int(row), encode.N_PICKS)
        actual = ds.state(int(row)).banned
        for side in rules.SIDES:
            want = actual.get(side)
            ban = adv.advise(st, side)["ban"]
            codes = [x["code"] for x in ban["their_likely"]]
            if not want or codes.count(want) != 1:  # 没有后禁记录、或被禁的不在可禁的 4 名里
                continue
            q = np.array([x["prob"] for x in ban["their_likely"]])
            rates = adv.ban_rates[[vocab.hero(c) for c in codes]][None]
            recs.append((codes.index(want), q, ban_dist(None, rates, adv.cfg)[0], ban.get("likely_from") == "head"))
        if progress:
            progress("后禁预测命中（切分模型）", i + 1, len(rows))

    def stat(k: int) -> dict:
        if not recs:
            return {"n": 0}
        t = np.array([r[0] for r in recs])
        q = np.stack([r[k] for r in recs])
        p = np.clip(q[np.arange(len(t)), t], 1e-12, None)
        return {"n": int(len(t)), "top1": float((q.argmax(axis=1) == t).mean()), "ll": float(-np.log(p).mean()),
                "p_true": float(p.mean())}

    return {"matches": int(len(rows)), "from_head": float(np.mean([r[3] for r in recs])) if recs else 0.0,
            "likely": stat(1), "rates_only": stat(2)}


NEAR_LEVELS = [(4, 3), (4, 2), (3, 3), (3, 2), (2, 2)]  # 我方上场 4 人中至少几人、对方 4 人中至少几人
NEAR_PRED = 3  # 我方至少中这么多人的档才给切分模型的预测（2 对 2 太多）
CLAIM_BINS = [0.0, 0.7, 0.8, 0.85, 0.9, 1.01]  # 按搜索说的最终胜率分档
NEAR_BATCH = 4096  # 测试期近邻交给 Advisor.win 时一批多少场（模型会留下整批的选人输出，别一次全送）


class _Active:
    """真实对局每一方上场的英雄（5 名去掉被禁的那名）的倒排：英雄 → 行。"""

    def __init__(self, ds: Dataset, rows: np.ndarray):
        tok = ds.tokens[rows]
        self.n = len(rows)
        self.cid = {c: i for i, c in enumerate(ds.codes)}
        self.inv: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for side in rules.SIDES:
            picks = tok[:, [encode.PICK_POS + j for j in encode.SIDE_PICKS[side]]]
            act = np.where(picks != tok[:, encode.BAN_POS[side]][:, None], picks, -1)
            r, c = np.nonzero(act >= 0)
            h = act[r, c]
            o = np.argsort(h, kind="stable")
            self.inv[side] = (r[o], np.searchsorted(h[o], np.arange(len(ds.codes) + 1)))

    def overlap(self, heroes: list[str], side: str) -> np.ndarray:
        """每场真实对局 side 这一方上场的英雄里有几名在 heroes 里 [n]。"""
        rows, start = self.inv[side]
        ids = [self.cid[c] for c in heroes if c in self.cid]
        if not ids:
            return np.zeros(self.n, dtype=np.int64)
        return np.bincount(np.concatenate([rows[start[i]:start[i + 1]] for i in ids]), minlength=self.n)


def near_check(ds: Dataset, lineups: list[dict], adv: Advisor | None = None, progress: Progress = None) -> dict:
    """lineups = 自对弈每局的 {side, final, lineup}（`selfplay` 的 `lineups`）。每档：真实对局数、真实胜率（我方阵容那一方）
    ± 1.96 标准误、同一批按场数加权的「搜索说的」、有相近对局的局数；按搜索说的分档的同样几项；adv（应该是切分模型）给了时，
    相近对局里测试期的那些另给真实胜率和 adv 对它们的预测（和搜索同一口径，`Advisor.win`）。
    同一场真实对局可能被好几局自对弈（或两种朝向）命中：胜率按命中次数算，标准误按真实对局聚类（`distinct` = 不同的真实
    对局数），重复命中不会让区间变窄。"""
    official = np.flatnonzero(ds.extra == 0)
    idx = _Active(ds, official)
    y = ds.first_wins[official].astype(np.float64)
    is_test = np.isin(official, ds.split()["test"])
    bins = list(zip(CLAIM_BINS[:-1], CLAIM_BINS[1:]))
    # 每档逐次命中记下：真实对局的行号、我方阵容那一方赢没赢、落在哪个分档、是不是测试期、朝向
    agg = {lv: {"row": [], "won": [], "bin": [], "test": [], "side": [], "claim": 0.0, "bin_claim": [0.0] * len(bins),
                "games": 0, "bin_games": [0] * len(bins)} for lv in NEAR_LEVELS}
    for gi, g in enumerate(lineups):
        side, claim, lu = g["side"], float(g["final"]), g["lineup"]
        foe = other(side)
        ours = [c for c in lu["picks"][side] if c != lu["banned"].get(side)]
        theirs = [c for c in lu["picks"][foe] if c != lu["banned"].get(foe)]
        b = next(k for k, (lo, hi) in enumerate(bins) if lo <= claim < hi)
        hits = {lv: 0 for lv in NEAR_LEVELS}
        for as_side in rules.SIDES:  # 真实对局里我方这个阵容在先手方 / 后手方
            o, t = idx.overlap(ours, as_side), idx.overlap(theirs, other(as_side))
            for lv in NEAR_LEVELS:
                m = np.flatnonzero((o >= lv[0]) & (t >= lv[1]))
                if not len(m):
                    continue
                a = agg[lv]
                a["row"].append(official[m].astype(np.int32))  # 逐次命中记下来（类型尽量小：2 对 2 一百局约 150 万次）
                a["won"].append((y[m] if as_side == "F" else 1.0 - y[m]).astype(np.int8))
                a["bin"].append(np.full(len(m), b, dtype=np.int8))
                a["test"].append(is_test[m])
                a["side"].append(np.full(len(m), as_side == "F"))
                a["claim"] += claim * len(m)
                a["bin_claim"][b] += claim * len(m)
                hits[lv] += len(m)
        for lv in NEAR_LEVELS:
            agg[lv]["games"] += int(hits[lv] > 0)
            if hits[lv]:
                agg[lv]["bin_games"][b] += 1
        if progress:
            progress("近邻核对", gi + 1, len(lineups))
    cat = {}
    for lv, a in agg.items():
        cat[lv] = {k: (np.concatenate(a[k]) if a[k] else np.zeros(0, dtype=np.int8)) for k in ("row", "won", "bin", "test", "side")}
        for k in ("row", "won", "bin", "test", "side"):
            a[k] = None  # 拼好就放掉分段的那份
    first: dict[int, float] = {}  # 测试期近邻的行号 → adv 说的先手方胜率
    if adv is not None:
        rows = sorted({int(r) for lv in NEAR_LEVELS if lv[0] >= NEAR_PRED
                       for r in cat[lv]["row"][cat[lv]["test"].astype(bool)]})
        for s in range(0, len(rows), NEAR_BATCH):
            chunk = rows[s:s + NEAR_BATCH]
            first.update(zip(chunk, adv.win([ds.state(r) for r in chunk]).tolist()))

    def rate(row: np.ndarray, won: np.ndarray) -> dict:
        """真实胜率 ± 1.96 标准误，标准误按真实对局聚类（同一场的几次命中算一组）。"""
        n = len(won)
        if not n:
            return {"n": 0}
        won = won.astype(np.float64)
        p = float(won.mean())
        se, distinct = _cluster_se(row, won)
        return {"n": n, "real": p, "ci": 1.96 * se, "distinct": distinct}

    def test_rate(c: dict, sel: np.ndarray) -> dict:
        sel = sel & c["test"].astype(bool)
        out = rate(c["row"][sel], c["won"][sel])
        if out["n"]:
            p = np.array([first[int(r)] for r in c["row"][sel]]) if first else None
            out["pred"] = None if p is None else float(np.where(c["side"][sel], p, 1.0 - p).mean())
        return out

    out = {"games": len(lineups), "claim_mean": float(np.mean([g["final"] for g in lineups])) if lineups else None,
           "levels": []}
    for lv, a in agg.items():
        c = cat[lv]
        n = len(c["won"])
        item = {"mine": lv[0], "theirs": lv[1], **rate(c["row"], c["won"]), "games_with": a["games"],
                "claim": a["claim"] / n if n else None, "by_claim": []}
        for k, (lo, hi) in enumerate(bins):
            sel = c["bin"] == k
            nb = int(sel.sum())
            item["by_claim"].append({"from": lo, "to": min(hi, 1.0), "games": a["bin_games"][k],
                                     **rate(c["row"][sel], c["won"][sel]), "claim": a["bin_claim"][k] / nb if nb else None})
        if lv[0] >= NEAR_PRED:
            item["test"] = test_rate(c, np.ones(n, dtype=bool))
            for k, cb in enumerate(item["by_claim"]):  # 同一档里测试期的那些：真实 vs 切分模型对它们的预测
                cb["test"] = test_rate(c, c["bin"] == k)
        out["levels"].append(item)
    return out
