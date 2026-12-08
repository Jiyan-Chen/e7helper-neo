"""选秀推荐用的数据先验（B14c）：随包 `assets/data/rta/priors.json`，由 `e7helper rta priors` 从训练快照生成。

模型自己给不了的几样，按真实对局的频率算：
- 每名英雄在正式赛季里被选的次数：人气（界面排序、默认英雄池）；B14j2 起「冷门」改看模型清单里的训练次数（`training_picks`）；
- 按英雄补采的对局（快照 `--extra`，B14j1）里这几名英雄的选取 / 预禁（`supplement`，B14j2 审核）：选取次数按补采赛季的选取率
  折成整个正式赛季的量，只给界面排序用（`Priors.popularity` / `preban_rate`），不并进上面的次数；
- 预禁组合的频率（双方 ≥ 优胜者，先手方 / 后手方分开）：预禁没有模型头，用它当对手预禁的分布和我方候选的先验；
- 后禁率（双方 ≥ 优胜者，一名英雄可被禁（不在保护位）时被禁的比例）：后禁矩阵里对方会禁谁的期望；
- 一方第 k 手（k = 0…4）各英雄被选的次数（B14g2，`speed.slot_counts`）：算先动概率时补还没选的那几手（`speed.FirstCalc`）。

以后每次重训（新赛季）都要和 `rta export` 一起重新生成。
"""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import encode, rules

PRIORS_FILE = "priors.json"
TOP_PREBAN_PAIRS = 300  # 每个先后手存多少组预禁组合


def bundled_path() -> Path:
    from .model import bundled_dir

    return bundled_dir() / PRIORS_FILE


def postban_counts(ds, rows: np.ndarray) -> dict[str, list[int]]:
    """这些行（调用方挑好，priors 用正式赛季里双方 ≥ 优胜者的）里每名英雄「可被后禁（除保护位）/ 被禁」的次数 →
    {编号: [被禁, 可被禁]}，按可被禁的次数从多到少。B14i2 的 `tools/rta_ban_mix.py` 只用训练集的行。"""
    tok = ds.tokens[rows]
    banned, bannable = Counter(), Counter()
    order = np.array(rules.PICK_ORDER)
    for side in rules.SIDES:
        cols = encode.PICK_POS + np.flatnonzero(order == side)  # 这一方按顺序的 5 手
        own = np.delete(tok[:, cols], rules.PROTECTED_SLOT, axis=1)
        bannable.update(int(h) for h in own.ravel() if h >= 0)
        banned.update(int(h) for h in tok[:, encode.BAN_POS[side]] if h >= 0)
    return {ds.codes[h]: [int(banned[h]), int(n)] for h, n in bannable.most_common()}


def build(ds, source: str = "") -> dict:
    """训练快照（`dataset.Dataset`）→ priors.json 的内容。只统计正式赛季；按英雄补采的对局会扭曲频率。
    预禁和后禁只看正式赛季里双方 ≥ 优胜者的对局。"""
    official = ds.extra == 0
    tokens = ds.tokens[official]
    picks = encode.pick_counts(tokens, ds.codes)
    champ = ds.champion_plus() & official
    tok = ds.tokens[champ]
    preban: dict[str, dict] = {}
    for side, (a, b) in encode.PREBAN_POS.items():
        pair = tok[:, [a, b]]
        pair = pair[(pair >= 0).all(axis=1) & (pair[:, 0] != pair[:, 1])]
        counts = Counter(tuple(sorted((ds.codes[x], ds.codes[y]))) for x, y in pair.tolist())
        preban[side] = {"total": int(len(pair)),
                        "pairs": [[x, y, n] for (x, y), n in counts.most_common(TOP_PREBAN_PAIRS)]}
    from .speed import slot_counts

    return {
        "format": 1, "built": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source,
        "dataset": {k: ds.meta.get(k) for k in ("season", "until", "first_day", "last_day", "kept")},
        "matches": len(tokens), "champion_plus": int(champ.sum()),
        "picks": dict(sorted(picks.items(), key=lambda kv: -kv[1])),
        "preban": preban,
        "postban": postban_counts(ds, np.flatnonzero(champ)),
        "slots": [dict(sorted(c.items(), key=lambda kv: -kv[1])) for c in slot_counts(tokens, ds.codes)],
        "supplement": supplement(ds, len(tokens)),
    }


def supplement(ds, official_matches: int) -> dict[str, dict]:
    """按英雄补采的对局（`ds.extra`，B14j1 的 `--extra`）→ 每名补采英雄在补采赛季里的选取 / 预禁。

    补采的对局都含这几名英雄，不能直接数（会把她们和同场的英雄都数多）；分母用快照记下的补采赛季一共多少场
    （`meta["extra_seen"]`），从快照里第一次选到她的那天算起（B14j3：中途才上线、或用 `--exclude 英雄@日期`
    去掉头几天的，前面那些天不能进分母）。`equiv_picks` = 选取率 × 正式赛季场数，和正式赛季的被选次数可比，界面排序用；
    `preban_rate` = 一方预禁她的比例，口径同 `/rta/priors` 的 `preban`。没有补采时返回 {}。"""
    rows = ds.extra != 0
    if not rows.any():
        return {}
    seen = ds.meta.get("extra_seen") or {}
    totals: Counter = Counter()
    seasons: dict[str, list[str]] = {}
    tok, day = ds.tokens[rows], ds.day[rows]
    for season, codes in (ds.meta.get("extra") or {}).items():
        for c in codes:
            has = ((tok[:, encode.PICK_POS:encode.PICK_POS + encode.N_PICKS] == ds.codes.index(c)).any(axis=1)
                   if c in ds.codes else np.zeros(len(tok), dtype=bool))
            since = ds.day_str(day[has].min()) if has.any() else ""
            totals[c] += sum(n for d, n in seen.get(season, {}).items() if d >= since)
            seasons.setdefault(c, []).append(season)
    picked = encode.pick_counts(tok, ds.codes)
    prebans = tok[:, [p for pair in encode.PREBAN_POS.values() for p in pair]]
    out = {}
    for c, total in totals.items():
        if not total or c not in ds.codes:
            continue
        n, k = int(picked.get(c, 0)), int((prebans == ds.codes.index(c)).sum())
        out[c] = {"seasons": seasons[c], "matches": int(total), "picks": n, "prebans": k,
                  "equiv_picks": round(n / total * official_matches), "preban_rate": round(k / (2 * total), 5)}
    return out


@dataclass
class Priors:
    picks: dict[str, int] = field(default_factory=dict)
    preban: dict[str, dict] = field(default_factory=dict)
    postban: dict[str, list[int]] = field(default_factory=dict)
    slots: list[dict[str, int]] = field(default_factory=list)  # B14g2：一方第 k 手各英雄被选的次数（旧文件没有 = []）
    meta: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> Priors:
        return cls(picks=dict(d.get("picks", {})), preban=dict(d.get("preban", {})), postban=dict(d.get("postban", {})),
                   slots=[dict(x) for x in d.get("slots") or []],
                   meta={k: v for k, v in d.items() if k not in ("picks", "preban", "postban", "slots")})

    def pick_count(self, code: str | None) -> int:
        return int(self.picks.get(code or "", 0))

    @property
    def supplement(self) -> dict[str, dict]:
        """按英雄补采的英雄（B14j2 审核）；旧文件没有 = {}。"""
        return self.meta.get("supplement") or {}

    def popularity(self, code: str | None) -> int:
        """界面排序用的被选次数：正式赛季的，补采英雄取它和折成整季的量（`equiv_picks`）中大的那个。"""
        sup = self.supplement.get(code or "")
        return max(self.pick_count(code), int(sup["equiv_picks"]) if sup else 0)

    def preban_pairs(self, side: str) -> list[tuple[tuple[str, str], float]]:
        """这一方（F / S）的预禁组合和占比，从多到少。"""
        d = self.preban.get(side) or {}
        total = max(int(d.get("total", 0)), 1)
        return [((a, b), n / total) for a, b, n in d.get("pairs", [])]

    def ban_rate(self, code: str, min_seen: int = 100) -> float | None:
        """可被禁时被禁的比例；数据太少（< min_seen 次可被禁）返回 None。"""
        b, n = self.postban.get(code, (0, 0))
        return b / n if n >= min_seen else None

    def mean_ban_rate(self) -> float:
        b = sum(v[0] for v in self.postban.values())
        n = sum(v[1] for v in self.postban.values())
        return b / n if n else 0.25


def load(path: Path | None = None) -> Priors:
    return _load(str(path or bundled_path()))


@lru_cache(maxsize=4)
def _load(path: str) -> Priors:
    return Priors.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def available(path: Path | None = None) -> bool:
    return (path or bundled_path()).exists()
