"""RTA 选秀推荐接口（B14c，给 B14e 的选秀助手页面用）。要 token。胜率一律是「我方」的。

| 路由 | 说明 |
|---|---|
| `GET /rta/model` | 随包模型、第二个模型、数据先验的信息，`codes` = 主模型里有的英雄（B14h）；没有模型 503 `no_model` |
| `POST /rta/advise` | 当前局面：轮到我方 → `recommend`（5–8 个，两手回合另有按英雄的 `heroes`）；轮到对手 → `opponent`（可能怎么选、威胁）；选完 10 手 → `ban`（4 × 4 矩阵、推荐、纳什混合）；后禁也完了 → 只有胜率。局面不合法 422 `invalid_state`（detail 是中文问题列表） |
| `POST /rta/preban` | 预禁推荐（先后手可以不知道、可以固定一名） |
| `POST /rta/first` | 先动概率（B14d1）：两队英雄 + 段位 → 每方、每名英雄第一个行动的概率；没有速度表 503 `no_speed_data` |
| `GET /rta/pool`、`PUT /rta/pool`、`DELETE /rta/pool` | 英雄池（B14d1）：`{heroes: [{code, speed?}], default}`，存在 `<数据目录>/modules/rta_draft/pool.json`；B14h 起只收模型里有的英雄（PUT 有别的 422 `not_in_model`，GET / advise 跳过以前存的）；B14e2 起没设置过时是默认的热门英雄（`default: true`，被选最多的 60 名，补采英雄按折成整季的次数排），DELETE 删掉存的、回到默认 |
| `GET /rta/priors` | 每名英雄本赛季的出场数据（B14e1，选秀页的英雄网格排序 / 标记用）：被选次数、后禁率、预禁率、是否冷门 |

局面的格式和 `DraftState.to_dict()` 一样，按先手方 F / 后手方 S 分：`prebans`、`picks`（这一方按顺序的选人）、
`banned`（F = 先手方被禁的那名）、`grades`（[先手方, 后手方]）、`rule`（`"unknown"` = 不知道（B14h 起是各条规则的平均），null = 没有规则，
其余是 opening_rule_desc_tid）。`side` 是我方是先手还是后手。搜索一次 2–4 秒（`budget` 秒封顶，到时间返回浅一层的
结果，`stats.truncated`）；同一局面的结果有缓存。

B14d1：advise 不传 `pool` 时用保存的英雄池（`use_saved_pool: false` 不限制）；B14e2：没设置过用默认的热门英雄，
英雄池里能选的（没被选、没被禁）不够这一轮要选的名数时这一轮不限制，结果里 `pool_short: true`（存的英雄池是空的
也是这样）；轮到对手时 `opponent.win` 和每种选法的 `win` 是「我方的读数」（之后我方从英雄池里选最好的回应，见
`search.py`）。

B14g2：胜率按先动概率混合「我方先动时 / 后动时」两种（段位、我方英雄池里填的速度只影响先动概率；没有速度表时用
「不知道谁先动」的）。每个推荐、对方的每种选法、`opponent`、后禁矩阵每格（`ban.win_first` / `ban.win_second` /
`ban.first`）和每行（`row_stats`）、结束时的结果都带 `win_first` / `win_second`（我方先动时 / 后动时）和 `first`
（我方先动的概率：选秀中只按双方已经选出的英雄、用速度表算——推荐 = 加上这一组、对方的选法 = 加上对方这一手，一方还没有英雄时 null；后禁每格 = 4 打 4 混合用的、每行 = 按对方会禁哪名的分布（`their_likely`）平均；没有速度表时 null）；`first` 在顶层是当前局面的
`{mine, partial, heroes?}`（`heroes` = 按速度表每名在场英雄第一个行动的概率，见 `speed.annotate`）。
我方英雄的速度用英雄池里填的，请求里的 `speeds` 优先。
"""

from __future__ import annotations

import copy
import threading
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from e7helper.core.rta import encode, rules, search, speed
from e7helper.core.rta import pool as rpool

from .engine import ApiError

Side = Literal["F", "S"]


class StateIn(BaseModel):
    prebans: dict[Side, list[str]] = Field(default_factory=lambda: {"F": [], "S": []})
    picks: dict[Side, list[str]] = Field(default_factory=lambda: {"F": [], "S": []})
    banned: dict[Side, str | None] = Field(default_factory=dict)
    grades: list[str | None] = Field(default_factory=lambda: [None, None], min_length=2, max_length=2)
    rule: str | None = encode.UNKNOWN_RULE
    rule_category: str | None = None

    def to_state(self) -> encode.DraftState:
        return encode.DraftState.from_dict(self.model_dump())


class AdviseIn(BaseModel):
    side: Side = Field(description="我方是先手 F 还是后手 S")
    state: StateIn = Field(default_factory=StateIn)
    pool: list[str] | None = Field(None, description="我的英雄池（编号）；不传 = 用保存的英雄池")
    use_saved_pool: bool = Field(True, description="不传 pool 时用保存的英雄池；false = 不限制")
    speeds: dict[str, int] | None = Field(None, description="我方英雄的速度（编号 → 速度），优先于英雄池里填的")
    top: int = Field(8, ge=1, le=16, description="推荐几个")
    budget: float = Field(5.0, ge=0, le=20, description="最多算几秒")


class PrebanIn(BaseModel):
    side: Side | None = Field(None, description="我方是先手 F / 后手 S；不知道就不传")
    grades: list[str | None] = Field(default_factory=lambda: [None, None], min_length=2, max_length=2,
                                     description="[我方, 对方] 的段位")
    rule: str | None = encode.UNKNOWN_RULE
    rule_category: str | None = None
    fixed: str | None = Field(None, description="固定预禁这一名，只推荐另一名")
    top: int = Field(8, ge=1, le=16)
    budget: float = Field(4.0, ge=0, le=20)


class FirstIn(BaseModel):
    mine: list[str] = Field(min_length=1, max_length=5, description="我方英雄")
    theirs: list[str] = Field(min_length=1, max_length=5, description="对方英雄")
    grades: list[str | None] = Field(default_factory=lambda: [None, None], min_length=2, max_length=2,
                                     description="[我方, 对方] 的段位；不知道按各段位混合")
    speeds: dict[str, int] | None = Field(None, description="我方英雄的速度；不传用英雄池里填的")


def build_rta_router() -> APIRouter:
    r = APIRouter(tags=["RTA 选秀"])
    loading = threading.Lock()

    def advisor() -> search.Advisor:
        if not search.available():
            raise ApiError(503, "no_model", "没有随包的 RTA 模型")
        with loading:  # 第一次用时读模型（约 0.2 秒）
            return search.load()

    def model_codes() -> set[str] | None:
        """模型里有的英雄（B14h 用户意见：模型没训练进的英雄不进 RTA 助手和英雄池）；没有模型 = None（不检查）。"""
        return set(advisor().model.vocab.heroes) if search.available() else None

    def saved_pool() -> rpool.Pool:
        """保存的英雄池，跳过模型里没有的（换了模型、或者 B14h 以前存的）；没设置过 = 默认的热门英雄（B14e2）。"""
        p, codes = rpool.load_saved(), model_codes()
        if p is None:
            if codes is None:
                return rpool.Pool(default=True)
            adv = advisor()
            heroes = adv.model.vocab.heroes
            return rpool.default({c: adv.priors.popularity(c) for c in heroes}, heroes)
        return p if codes is None else p.model_copy(update={"heroes": [h for h in p.heroes if h.code in codes]})

    def speeds(extra: dict[str, int] | None, saved: rpool.Pool | None = None) -> dict[str, int]:
        return {**(saved or saved_pool()).speeds, **(extra or {})}

    @r.get("/rta/model", summary="模型信息")
    def model_info() -> dict:
        table = speed.load()
        # 选秀页准备这一步的开战规则按钮（B14e1；双方都在优胜者以上才有，每局随机一条）
        options = {"rules": [{"tid": tid, "label": label, "desc": desc}
                             for tid, (label, desc) in rules.OPENING_RULES.items()]}
        return {**advisor().info(), "speed": table.info() if table else None, "options": options}

    @r.get("/rta/priors", summary="英雄的出场数据")
    def priors_info() -> dict:
        """每名英雄：`picks` 正式赛季被选的次数、`rare`（实际训练被选 < rare_picks 次，推荐里标「数据少」）、
        `ban_rate` 可被后禁时被禁的比例（数据少是 null）、`preban` 双方 ≥ 优胜者时一方预禁它的比例
        （只从各前 300 组预禁组合里数，两个先后手平均，排序用）。没出现过的英雄不在里面（= 0 次）。
        按英雄补采的英雄（priors 的 `supplement`，例如自由赛季才有数据的优芬妮）：`picks` 用补采赛季的选取率折成整季的量、
        `preban` 用补采赛季里的预禁率（B14j2 审核：只数正式赛季时她是 0，选秀页英雄网格把她排到最后）。"""
        adv = advisor()
        pr = adv.priors
        pre: dict[str, float] = {}
        for side in rules.SIDES:
            pairs = pr.preban_pairs(side)
            for (a, b), share in pairs:
                for c in (a, b):
                    pre[c] = pre.get(c, 0.0) + share / len(rules.SIDES)
        picks = {**dict.fromkeys(adv.training_picks, 0), **pr.picks}
        for c, sup in pr.supplement.items():
            picks[c] = pr.popularity(c)
            pre[c] = max(pre.get(c, 0.0), float(sup.get("preban_rate", 0.0)))
        heroes = {c: {"picks": n, "rare": adv.training_picks.get(c, 0) < adv.cfg.rare_picks, "ban_rate": pr.ban_rate(c),
                      "preban": round(pre.get(c, 0.0), 5)} for c, n in picks.items()}
        return {"built": pr.meta.get("built"), "matches": pr.meta.get("matches"),
                "rare_picks": adv.cfg.rare_picks, "heroes": heroes}

    @r.post("/rta/advise", summary="选秀推荐")
    def advise(body: AdviseIn) -> dict:
        adv = advisor()
        saved = saved_pool()
        # 存的英雄池是空的也照样传（[] → 每一轮都「能选的不够」，推荐全部英雄并提示）
        pool = body.pool if body.pool is not None else (saved.codes if body.use_saved_pool else None)
        fixed = speeds(body.speeds, saved)
        state = body.state.to_state()
        try:
            out = adv.advise(state, body.side, pool=pool, top=body.top, budget=body.budget, speeds=fixed)
        except ValueError as e:
            problems = e.args[0] if e.args and isinstance(e.args[0], list) else [str(e)]
            raise ApiError(422, "invalid_state", "；".join(problems), detail=problems) from e
        out = copy.deepcopy(out)  # 推荐结果有缓存，不能改缓存里的
        out["pool"] = pool
        return speed.annotate(out, state, body.side, adv.speed, fixed)

    @r.post("/rta/first", summary="先动概率")
    def first(body: FirstIn) -> dict:
        table = speed.load()
        if table is None:
            raise ApiError(503, "no_speed_data", "还没有速度表（e7helper rta speed 生成）")
        fixed = speeds(body.speeds)
        units = ([speed.Unit("mine", c, body.grades[0], fixed.get(c)) for c in body.mine]
                 + [speed.Unit("theirs", c, body.grades[1]) for c in body.theirs])
        res = speed.first_mover(table, units)
        return {"mine": res["sides"].get("mine", 0.0), "theirs": res["sides"].get("theirs", 0.0),
                "heroes": res["heroes"], "jitter": table.jitter, "season": table.season}

    @r.get("/rta/pool", summary="英雄池")
    def get_pool() -> dict:
        return saved_pool().model_dump(mode="json")

    @r.put("/rta/pool", summary="保存英雄池")
    def put_pool(body: rpool.Pool) -> dict:
        codes = model_codes()
        bad = [h.code for h in body.heroes if codes is not None and h.code not in codes]
        if bad:
            raise ApiError(422, "not_in_model", f"模型里没有这些英雄：{'、'.join(bad)}", detail=bad)
        return rpool.save(body).model_dump(mode="json")

    @r.delete("/rta/pool", summary="英雄池恢复默认")
    def reset_pool() -> dict:
        rpool.reset()
        return saved_pool().model_dump(mode="json")

    @r.post("/rta/preban", summary="预禁推荐")
    def preban(body: PrebanIn) -> dict:
        adv = advisor()
        try:
            return adv.preban(body.side, grades=(body.grades[0], body.grades[1]), rule=body.rule,
                              rule_category=body.rule_category, fixed=body.fixed, top=body.top, budget=body.budget)
        except ValueError as e:
            problems = e.args[0] if e.args and isinstance(e.args[0], list) else [str(e)]
            raise ApiError(422, "invalid_state", "；".join(problems), detail=problems) from e

    return r
