"""量选秀推荐里「对方会禁我方哪名」的常数（B14i2；每次重训后和 `rta_trust.py` 一起跑）。

搜索的后禁博弈里，对方禁我方可禁 4 名（保护位除外）的分布 = `search.ban_dist`：softmax(后禁头 logit / T) 和每名英雄的
整体后禁率按 λ 混合，每名至少 floor 再归一（`SearchConfig.ban_temp / ban_mix / ban_floor`）。这里用切分训练的模型（没见过
测试期）在测试期的真实对局上，每场两个样本（先手方 / 后手方的 4 名里实际被禁的是谁），对 (T, λ, floor) 的网格算
log loss 和第一名命中，取 log loss 最小的；同时报只用整体后禁率（没有后禁头时的做法）的对照和几个子集。

整体后禁率默认只用训练集里（正式赛季、双方 ≥ 优胜者）的对局算，口径同 `priors.json`（`--priors` 可以换成别的 priors.json，
例如随包的，它含测试期）。

用法（在 engine/ 下）：
  python -m uv run python tools/rta_ban_mix.py <快照.npz> <切分模型导出目录> [--test-days 7] [--json 结果.json]
切分模型导出目录 = `rta export <切分 run> --out <目录>` 的输出（随包第二个模型 assets/data/rta/second/ 就是）。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from e7helper.core.rta import encode, priors, search  # noqa: E402
from e7helper.core.rta.dataset import Dataset  # noqa: E402
from e7helper.core.rta.model import load  # noqa: E402

TEMPS = [0.8, 0.9, 1.0, 1.1, 1.25, 1.5]
MIXES = [0.0, 0.05, 0.1, 0.2, 0.3]
FLOORS = [0.0, 0.01, 0.02, 0.03, 0.05]
CHUNK = 4000
REL_BINS = [0.25, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0001]


def samples(ds: Dataset, folder: Path, test_days: int, priors_path: Path | None) -> dict:
    """测试期每场两个样本：z [M, 4]（后禁头在这一方可禁 4 手上的 logit）、rates [M, 4]、被禁的是第几个 t [M]、子集标记。"""
    m = load(folder)
    if not getattr(m, "has_ban", False):
        raise SystemExit(f"{folder} 没有后禁头（format 3 才有）")
    sp = ds.split(test_days)
    rows = sp["test"]
    if priors_path is not None:
        pri = priors.load(priors_path)
        rate_from = str(priors_path)
    else:
        train = sp["train"]
        train = train[(ds.extra[train] == 0) & ds.champion_plus()[train]]
        pri = priors.Priors(postban=priors.postban_counts(ds, train))
        rate_from = f"训练集 {len(train)} 场（正式赛季、双方 ≥ 优胜者）"
    rates = search.ban_rate_table(m.vocab, pri)
    picks = m.meta.get("training_picks") or {}
    counts = np.zeros(m.vocab.size)
    for i in range(encode.FIRST_HERO, m.vocab.size):
        counts[i] = picks.get(m.vocab.code(i), 0)
    rare_picks = search.SearchConfig().rare_picks
    x = ds.encode(m.vocab, rows)
    raw = ds.tokens[rows].astype(np.int64)  # 快照里的原始编号（-1 = 空位）：对哪名被禁用它，模型没见过的英雄也分得开
    champ = ds.champion_plus()[rows]
    out = {k: [] for k in ("z", "r", "t", "champ", "rare", "side")}
    causal = None
    for s in range(0, len(rows), CHUNK):
        h, c = x["heroes"][s:s + CHUNK], x["ctx"][s:s + CHUNK]
        _, _, b = m.run(h, c, ban=True)
        if causal is None:  # 后禁头读选完 10 手的位置，应该看不到被禁的两格：抹掉再算一次核对
            hp = h[:256].copy()
            hp[:, [encode.BAN_POS["F"], encode.BAN_POS["S"]]] = encode.PAD
            causal = float(np.abs(m.run(hp, c[:256], ban=True)[2] - b[:256]).max())
        for k, side in enumerate(("F", "S")):
            cols = encode.BANNABLE[side]
            pos = [encode.PICK_POS + j for j in cols]
            cand = h[:, pos]  # 模型编号：查后禁率、判冷门用
            r = raw[s:s + CHUNK]
            banned = r[:, encode.BAN_POS[side]]
            # 被禁的那名正好是可禁 4 名里的一名才算样本；用原始编号比，两名词表外的英雄（模型里都是 UNK）也分得开
            hit = (r[:, pos] == banned[:, None]) & (banned[:, None] >= 0)
            ok = hit.sum(axis=1) == 1
            out["z"].append(b[ok][:, cols].astype(np.float64))
            out["r"].append(rates[cand[ok]])
            out["t"].append(hit[ok].argmax(axis=1))
            out["champ"].append(champ[s:s + CHUNK][ok])
            out["rare"].append(((counts[cand[ok]] < rare_picks) | (cand[ok] < encode.FIRST_HERO)).any(axis=1))
            out["side"].append(np.full(int(ok.sum()), k))
    res = {k: np.concatenate(v) for k, v in out.items()}
    if not len(res["t"]):
        raise SystemExit("测试期没有可用的样本（被禁的那名要正好是可禁 4 名里的一名）")
    res.update(matches=int(len(rows)), causal=causal, rate_from=rate_from,
               days=(ds.day_str(ds.day[rows].min()), ds.day_str(ds.day[rows].max())))
    return res


def score(q: np.ndarray, t: np.ndarray) -> dict:
    """log loss / 第一名命中 / 实际那名的平均概率；空子集（例如测试期没有含冷门英雄的样本）给 n = 0、指标 None。"""
    if not len(t):
        return {"n": 0, "ll": None, "top1": None, "p_true": None}
    p = np.clip(q[np.arange(len(t)), t], 1e-12, None)
    return {"n": int(len(t)), "ll": float(-np.log(p).mean()), "top1": float((q.argmax(axis=1) == t).mean()),
            "p_true": float(p.mean())}


def calibration(q: np.ndarray, t: np.ndarray) -> dict:
    """第一名的概率分档：说的 vs 实际命中；4 个概率一起的 ECE（10 档）。"""
    top = q.max(axis=1)
    hit = q.argmax(axis=1) == t
    rel = []
    for lo, hi in zip(REL_BINS[:-1], REL_BINS[1:]):
        sel = (top >= lo) & (top < hi)
        if sel.any():
            rel.append({"from": lo, "to": min(hi, 1.0), "n": int(sel.sum()), "said": float(top[sel].mean()),
                        "hit": float(hit[sel].mean())})
    y = np.zeros_like(q)
    y[np.arange(len(t)), t] = 1.0
    flat, yy = q.ravel(), y.ravel()
    b = np.minimum((flat * 10).astype(int), 9)
    ece = sum(abs(flat[b == i].mean() - yy[b == i].mean()) * (b == i).sum() for i in range(10) if (b == i).any()) / len(flat)
    return {"top1": rel, "ece": float(ece)}


def measure(ds: Dataset, folder: Path, test_days: int = 7, priors_path: Path | None = None) -> dict:
    s = samples(ds, folder, test_days, priors_path)
    base = search.SearchConfig()
    subsets = {"全部": np.ones(len(s["t"]), dtype=bool), "双方 ≥ 优胜者": s["champ"], "4 名里有冷门": s["rare"],
               "先手方被禁": s["side"] == 0, "后手方被禁": s["side"] == 1}
    rates_only = {k: score(search.ban_dist(None, s["r"][m], base), s["t"][m]) for k, m in subsets.items()}
    grid = []
    for temp in TEMPS:
        for mix in MIXES:
            for floor in FLOORS:
                cfg = replace(base, ban_temp=temp, ban_mix=mix, ban_floor=floor)
                grid.append({"temp": temp, "mix": mix, "floor": floor, **score(search.ban_dist(s["z"], s["r"], cfg), s["t"])})
    grid.sort(key=lambda g: g["ll"])
    best = grid[0]
    cur = next(g for g in grid if (g["temp"], g["mix"], g["floor"]) == (base.ban_temp, base.ban_mix, base.ban_floor))
    out = {"matches": s["matches"], "samples": int(len(s["t"])), "days": s["days"], "rate_from": s["rate_from"],
           "causal_max_diff": s["causal"], "rates_only": rates_only, "grid": grid, "best": best, "current": cur,
           "subsets": {}, "calibration": {}}
    for name, cfg in (("best", replace(base, ban_temp=best["temp"], ban_mix=best["mix"], ban_floor=best["floor"])),
                      ("current", base)):
        q = search.ban_dist(s["z"], s["r"], cfg)
        out["subsets"][name] = {k: score(q[m], s["t"][m]) for k, m in subsets.items()}
        out["calibration"][name] = calibration(q, s["t"])
    out["calibration"]["rates_only"] = calibration(search.ban_dist(None, s["r"], base), s["t"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dataset", type=Path)
    ap.add_argument("model", type=Path, help="切分模型的导出目录（要有后禁头）")
    ap.add_argument("--test-days", type=int, default=7)
    ap.add_argument("--priors", type=Path, help="整体后禁率用这个 priors.json（默认只用快照的训练集算）")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    res = measure(Dataset.load(a.dataset), a.model, a.test_days, a.priors)
    print(f"测试期 {res['days'][0]} ~ {res['days'][1]}：{res['matches']} 场、{res['samples']} 个样本；整体后禁率来自 {res['rate_from']}")
    print(f"后禁头看不看得到被禁的两格（抹掉后 logit 最大差，应该 ≈ 0）：{res['causal_max_diff']:.2e}")
    print(f"{'子集':<14} {'只用整体后禁率':>22} {'后禁头（现在的常数）':>24} {'后禁头（最好的常数）':>24}")
    for k in res["rates_only"]:
        f = lambda d: f"{d['ll']:.4f} / {d['top1']:.1%}" if d["n"] else "无样本"  # noqa: E731
        print(f"{k:<14} {f(res['rates_only'][k]):>22} {f(res['subsets']['current'][k]):>24} {f(res['subsets']['best'][k]):>24}"
              f"   n={res['rates_only'][k]['n']}")
    print("网格前 10（log loss / 第一名命中）：")
    for g in res["grid"][:10]:
        print(f"  T={g['temp']:<5} λ={g['mix']:<5} floor={g['floor']:<5} {g['ll']:.4f} / {g['top1']:.1%}")
    c = res["current"]
    print(f"现在（T={c['temp']} λ={c['mix']} floor={c['floor']}）：{c['ll']:.4f} / {c['top1']:.1%}；"
          f"最好比现在好 {c['ll'] - res['best']['ll']:.4f}")
    for name in ("current", "best", "rates_only"):
        cal = res["calibration"][name]
        print(f"校准（{name}）：ECE {cal['ece']:.4f}；第一名的概率分档 说的 → 实际：" +
              "、".join(f"{r['from']:.2f}–{r['to']:.2f} {r['said']:.3f}→{r['hit']:.3f}（{r['n']}）" for r in cal["top1"]))
    if a.json:
        a.json.write_text(json.dumps(res, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
