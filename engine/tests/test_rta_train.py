"""B14b：RTA 模型的网络、训练循环、评估（要 torch：python -m uv sync --group train，没装就跳过）。
B14g：默认结构不看段位、胜率头分三种「谁先动」；旧结构（grades=True、first=False）照样能建、能读。"""

import json
import math

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from e7helper.core.rta import encode  # noqa: E402
from e7helper.core.rta.train import evaluate, fit, nets  # noqa: E402
from rta_fakes import synthetic_dataset  # noqa: E402


@pytest.fixture(scope="module")
def ds():
    return synthetic_dataset()


@pytest.fixture(scope="module")
def batch(ds):
    vocab = ds.vocab(np.arange(len(ds)), min_picks=1)
    x = ds.encode(vocab)
    return vocab, torch.as_tensor(x["heroes"][:32]), torch.as_tensor(x["ctx"][:32]), torch.as_tensor(x["y"][:32])


@pytest.fixture(scope="module")
def heads32(ds):
    vocab = ds.vocab(np.arange(len(ds)), min_picks=1)
    return torch.as_tensor(ds.encode(vocab)["head"][:32])


@pytest.mark.parametrize("kind", list(nets.MODELS))
@pytest.mark.parametrize("old", [False, True])
def test_models_shapes(batch, heads32, kind, old):
    vocab, h, c, y = batch
    flags = {"grades": True, "first": False} if old else {}
    model = nets.build(kind, vocab.size, vocab.n_rules, d=16, layers=1, k=4, **flags)
    win, pick = model.predict(h, c)
    assert win.shape == ((32, encode.N_STATES) if old else (32, encode.N_STATES, encode.N_HEADS))
    assert (pick is None) == (not model.has_pick)
    if pick is not None:
        assert pick.shape == (32, encode.N_PICKS, vocab.size)
    wl, pc, _, _ = nets.losses(model, h, c, y, vocab.size, None if old else heads32)
    assert torch.isfinite(wl) and (pc is None or torch.isfinite(pc))


def test_grades_ignored_by_new_models(batch):
    vocab, h, c, _ = batch
    torch.manual_seed(0)
    for kind in ("hybrid", "fm"):
        model = nets.build(kind, vocab.size, vocab.n_rules, d=16, layers=1, k=4).eval()
        assert not any("grade" in name for name, _ in model.named_parameters())
        c2 = c.clone()
        c2[:, :2] = (c2[:, :2] + 3) % encode.N_GRADES
        with torch.no_grad():
            assert torch.equal(model.predict(h, c)[0], model.predict(h, c2)[0])


def test_first_term_heads(batch):
    """先动敏感度：先手方先动 − 后手方先动 = 2 × (常数 + 在场英雄的敏感度之和)；不知道 = 基础 + 偏移。"""
    vocab, h, c, _ = batch
    model = nets.HeroLR(vocab.size, vocab.n_rules, grades=False, first=True)
    with torch.no_grad():
        model.first.t.weight.copy_(torch.arange(vocab.size, dtype=torch.float32)[:, None] / 100)
        model.first.t.weight[encode.PAD] = 0
        model.first.state.fill_(0.5)
        model.first.unknown.fill_(-0.25)
        win, _ = model.predict(h, c)
    base = win[..., encode.HEAD_U] + 0.25
    row = h[0].tolist()
    picks = row[encode.PICK_POS:encode.PICK_POS + 10]
    gap = win[0, :, encode.HEAD_F] - win[0, :, encode.HEAD_S]
    assert gap[0].item() == pytest.approx(1.0)  # 还没选人：只有常数
    assert gap[3].item() == pytest.approx(2 * (0.5 + sum(picks[:3]) / 100), abs=1e-5)
    assert gap[11].item() == pytest.approx(2 * (0.5 + (sum(picks) - row[15] - row[16]) / 100), abs=1e-5)
    assert torch.allclose((win[..., encode.HEAD_F] + win[..., encode.HEAD_S]) / 2, base, atol=1e-5)


def test_win_loss_uses_known_first_mover():
    win = torch.zeros(4, encode.N_STATES, encode.N_HEADS)
    win[..., encode.HEAD_F] = 5.0  # 先手方先动的头说「先手方一定赢」
    y = torch.tensor([1.0, 1.0, 0.0, 0.0])
    head = torch.tensor([encode.HEAD_F, encode.HEAD_U, encode.HEAD_S, encode.HEAD_U])

    def ll(z: float, t: float) -> float:
        return torch.nn.functional.binary_cross_entropy_with_logits(torch.tensor(z), torch.tensor(t)).item()

    # 4 场「不知道」头（都是 0 logit）+ 已知的 2 场（第 1 场用 F 头 5.0、第 3 场用 S 头 0.0）
    expect = (4 * ll(0.0, 1.0) + ll(5.0, 1.0) + ll(0.0, 0.0)) / 6
    assert nets.win_loss_of(win, y, head).item() == pytest.approx(expect, rel=1e-5)
    assert nets.win_loss_of(win, y, None).item() == pytest.approx(ll(0.0, 1.0), rel=1e-5)
    assert fit.win_loss_np(win.numpy(), y.numpy(), head.numpy()) == pytest.approx(expect, rel=1e-4)


def test_hero_lr_sums_strength(batch):
    vocab, h, c, _ = batch
    model = nets.HeroLR(vocab.size, vocab.n_rules)
    with torch.no_grad():
        model.strength.weight.copy_(torch.arange(vocab.size, dtype=torch.float32)[:, None])
        model.strength.weight[encode.PAD] = 0
    win, _ = model.predict(h, c)
    row = h[0].tolist()
    f = [row[encode.PICK_POS + k] for k, s in enumerate("FSSFFSSFFS") if s == "F"]
    s = [row[encode.PICK_POS + k] for k, s_ in enumerate("FSSFFSSFFS") if s_ == "S"]
    assert win[0, 0] == 0  # 还没选人
    assert win[0, 3] == f[0] - s[0] - s[1]
    assert win[0, 10] == sum(f) - sum(s)
    assert win[0, 11] == sum(f) - sum(s) - row[15] + row[16]  # 后禁后去掉双方被禁的


def test_fm_members_drop_banned(batch):
    vocab, h, _, _ = batch
    model = nets.FactorizationMachine(vocab.size, vocab.n_rules, k=4)
    mf, ms = model._members(h)
    assert mf[0, 10].sum() == 5 and ms[0, 10].sum() == 5
    assert mf[0, 11].sum() == 4 and ms[0, 11].sum() == 4
    picks = h[0, :15]
    assert not (mf[0, 11] * (picks == h[0, 15])).any() and not (ms[0, 11] * (picks == h[0, 16])).any()
    # 对子项：两两内积 = 直接求和
    e = torch.randn(1, 15, 4)
    m = torch.zeros(1, 12, 15)
    m[0, 0, [5, 8, 9]] = 1
    direct = sum((e[0, i] * e[0, j]).sum() for i, j in ((5, 8), (5, 9), (8, 9)))
    assert torch.isclose(model._pairs(m, e)[0, 0], direct, atol=1e-5)


def test_pick_available_matches_numpy(batch):
    vocab, h, _, _ = batch
    t = nets.pick_available(h, vocab.size).numpy()
    for n in range(encode.N_PICKS):
        ref = encode.pick_mask(h.numpy(), np.full(len(h), n), vocab.size)
        ref[:, encode.UNK] = True  # 训练里 UNK 算一类、可选；运行时推荐不出 UNK
        assert np.array_equal(t[:, n], ref)
    tgt, w = nets.pick_targets(h)
    assert tgt.shape == (32, 10, 2) and torch.allclose(w.sum(-1), torch.ones(10))
    assert t[np.arange(32)[:, None], np.arange(10)[None, :], tgt[..., 0].numpy()].all()  # 目标总是可选的


def test_fit_calibration():
    from e7helper.core.rta.model import calibrate, calibration_arrays

    rng = np.random.default_rng(0)
    z = rng.normal(size=20000)
    y = (rng.random(20000) < 1 / (1 + np.exp(-z))).astype(np.float32)
    # 第 0 列过度自信 2 倍；第 1 列过于保守并且整体偏向后手
    logits = np.stack([2.0 * z, 0.5 * z - 0.15], axis=1)
    cal = evaluate.fit_calibration(logits, y)
    assert math.isclose(cal["scale"][0], 0.5, rel_tol=0.08) and abs(cal["bias"][0]) < 0.05
    assert math.isclose(cal["scale"][1], 2.0, rel_tol=0.08) and math.isclose(cal["bias"][1], 0.3, abs_tol=0.05)
    p = calibrate(logits, np.arange(2)[None, :], cal)
    assert abs(p[:, 1].mean() - y.mean()) < 0.01
    # 早期的温度格式也认：斜率 1/T、截距 0
    s, b = calibration_arrays(2.0)
    assert np.allclose(s, 0.5) and np.allclose(b, 0) and len(s) == 12
    # B14g 三个头：先手方先动的头只用先手方先动的对局拟合
    head = rng.integers(0, 3, 20000)
    l3 = np.stack([logits] * 3, axis=2)
    l3[head == encode.HEAD_F, :, encode.HEAD_F] = 0.0  # 先手方先动的对局里 F 头没信息
    cal3 = evaluate.fit_calibration(l3, y, head)
    assert set(cal3) == set(encode.FIRST_HEADS)
    assert math.isclose(cal3["S"]["scale"][0], 0.5, rel_tol=0.1) and math.isclose(cal3["U"]["scale"][0], 0.5, rel_tol=0.1)
    s, _ = calibration_arrays(cal3, encode.HEAD_S)
    assert s[0] == cal3["S"]["scale"][0]


def test_popularity_and_infer(ds):
    vocab = ds.vocab(np.arange(len(ds)), min_picks=1)
    x = ds.encode(vocab)
    pop = evaluate.popularity(x["heroes"], vocab.size)
    assert pop.shape == (10, vocab.size) and (pop[:, :encode.FIRST_HERO] == 0).all()
    model = nets.build("transformer", vocab.size, vocab.n_rules, d=16, layers=1)
    out = evaluate.infer(model, x["heroes"], x["ctx"], vocab.size, batch=128, pop=pop)
    assert out["win"].shape == (len(ds), 12, 3)
    for key in ("pick", "pop"):
        s = out[key]
        assert 0 <= s["top1"] <= s["top5"] <= s["top8"] <= 1 and len(s["per_state"]) == 10


def test_train_writes_run(ds, tmp_path):
    cfg = fit.TrainConfig(model="transformer", d=16, layers=1, heads=2, epochs=3, batch=64, test_days=6, val_days=6,
                          min_picks=1, warmup=5, log_every=3, patience=5, device="cpu")
    result = fit.train(ds, cfg, out_dir=tmp_path / "run")
    run = tmp_path / "run"
    assert result["status"] == "done" and result["epochs_run"] == 3
    assert set(result["calibration"]) == set(encode.FIRST_HEADS)  # B14g：每个头一组
    for cal in result["calibration"].values():
        assert len(cal["scale"]) == len(cal["bias"]) == encode.N_STATES  # 每个局面一组
    for name in ("config.json", "vocab.json", "metrics.jsonl", "status.json", "best.pt", "result.json"):
        assert (run / name).exists()
    lines = [json.loads(line) for line in (run / "metrics.jsonl").read_text(encoding="utf-8").splitlines()]
    kinds = [line["kind"] for line in lines]
    assert kinds.count("val") == 3 and kinds[-1] == "end" and "step" in kinds
    val = next(line for line in lines if line["kind"] == "val")
    assert {"loss", "win_loss", "n10", "n11", "n11_champ", "pick", "best_epoch", "bad_epochs", "train_win_loss",
            "train_n11", "lr", "n11_first", "n11_first_u"} <= set(val)
    assert json.loads((run / "status.json").read_text(encoding="utf-8"))["status"] == "done"
    model, vocab, ckpt = fit.load_run(run)
    assert ckpt["calibration"] == result["calibration"] and vocab.size == ckpt["n_heroes"]
    config = json.loads((run / "config.json").read_text(encoding="utf-8"))
    assert config["data"]["val"] > 0 and config["data"]["test"] > 0
    assert config["grades"] is False and config["first"] is True and config["first_known"]["train"] > 0


def test_old_runs_load_with_old_structure(ds, tmp_path):
    """B14g 之前的 run（设置里没有 grades / first）按旧结构读：看段位、一个胜率头。"""
    cfg = fit.TrainConfig(model="fm", k=4, epochs=1, batch=64, grades=True, first=False, test_days=6, val_days=6,
                          min_picks=1, device="cpu")
    result = fit.train(ds, cfg, out_dir=tmp_path / "old")
    assert len(result["calibration"]["scale"]) == 12  # 一个头：旧格式的校准
    ckpt = torch.load(tmp_path / "old" / "best.pt", weights_only=False)
    del ckpt["config"]["grades"], ckpt["config"]["first"]
    torch.save(ckpt, tmp_path / "old" / "best.pt")
    model, vocab, _ = fit.load_run(tmp_path / "old")
    assert model.bias.grades and model.first is None
    x = ds.encode(vocab, np.arange(8))
    win, _ = model.predict(torch.as_tensor(x["heroes"]), torch.as_tensor(x["ctx"]))
    assert win.shape == (8, encode.N_STATES)


def test_first_mover_signal_learned(ds, tmp_path):
    """合成数据里 c3 先动才厉害：学到的敏感度明显高于别的英雄；知道谁先动的头比「不知道」的好。"""
    cfg = fit.TrainConfig(model="lr", epochs=8, batch=32, lr=0.05, test_days=6, val_days=6, min_picks=1, warmup=1,
                          device="cpu", log_every=100)
    result = fit.train(ds, cfg, out_dir=tmp_path / "lr")
    model, vocab, _ = fit.load_run(tmp_path / "lr")
    t = model.first.t.weight.detach().numpy()[:, 0]
    c3 = vocab.hero("c3")
    others = np.delete(t[encode.FIRST_HERO:], c3 - encode.FIRST_HERO)
    assert t[c3] > others.mean() + 3 * others.std()
    v = result["best_val"]
    assert v["n11_first"]["log_loss"] < v["n11_first_u"]["log_loss"]


def test_lr_learns_signal(ds, tmp_path):
    cfg = fit.TrainConfig(model="lr", epochs=8, batch=32, lr=0.05, test_days=6, val_days=6, min_picks=1, warmup=1,
                          device="cpu", log_every=100)
    result = fit.train(ds, cfg, out_dir=tmp_path / "lr")
    assert result["best_val"]["n10"]["auc"] > 0.65  # c0–c2 在哪边决定胜负


def test_full_and_stop(ds, tmp_path):
    import threading

    cal = {h: {"scale": [1.1] * 12, "bias": [0.01] * 12} for h in encode.FIRST_HEADS}
    cfg = fit.TrainConfig(model="fm", k=4, epochs=2, batch=64, full=True, calibration=cal, min_picks=1, device="cpu")
    result = fit.train(ds, cfg, out_dir=tmp_path / "full")
    assert result["status"] == "done" and result["calibration"] == cal and result["best_epoch"] == 2
    stop = threading.Event()
    stop.set()
    result = fit.train(ds, fit.TrainConfig(model="lr", epochs=3, min_picks=1, device="cpu"), out_dir=tmp_path / "stop",
                       stop=stop)
    assert result["status"] == "stopped"


def test_lr_schedules():
    cfg = fit.TrainConfig(lr=1e-3, warmup=10)
    assert fit._lr_at(0, 100, cfg) == pytest.approx(1e-4) and fit._lr_at(10, 100, cfg) == pytest.approx(1e-3)
    assert fit._lr_at(99, 100, cfg) == pytest.approx(5e-5, rel=0.01)  # 余弦退火到 5%
    const = fit.TrainConfig(lr=1e-3, warmup=10, schedule="constant")
    assert fit._lr_at(99, 100, const) == fit._lr_at(50, 100, const) == 1e-3


@pytest.mark.parametrize("after, epochs_run", [(1.0, 2), (0.0, 3)])
def test_patience_counts_only_after_lr_decays(ds, tmp_path, after, epochs_run):
    # 学习率几乎为 0：验证损失不会再变好。patience_after=1 时一开始就计数（第 2 轮停）；=0 时永远不计数（跑满）
    cfg = fit.TrainConfig(model="lr", epochs=3, lr=1e-12, warmup=1, patience=1, patience_after=after, min_picks=1,
                          device="cpu", test_days=6, val_days=6)
    result = fit.train(ds, cfg, out_dir=tmp_path / "run")
    assert result["epochs_run"] == epochs_run and result["best_epoch"] == 1


def test_evaluate_run_first_report(ds, tmp_path):
    """B14g1：三头模型的评估给混合 / 只用速度表 / 不知道 / 知道谁先动、先动差分布、先动概率准确度，先动概率另存 npy。"""
    from e7helper.core.rta.speed import SpeedTable

    cfg = fit.TrainConfig(model="fm", k=4, epochs=1, batch=64, test_days=6, val_days=6, min_picks=1, device="cpu")
    fit.train(ds, cfg, out_dir=tmp_path / "run")
    hist = lambda k: [0] * k + [1000] + [0] * (9 - k)  # noqa: E731
    table = SpeedTable.from_hists({f"c{i}": {"legend": hist(i % 10)} for i in range(40)}, jitter=5.0)
    res = evaluate.evaluate_run(tmp_path / "run", ds, "test", speed_table=table)
    assert res["mix"] == "speed"
    for key in ("win", "win_speed", "win_unknown", "win_first", "win_first_u"):
        assert set(res[key]["all"]) == {str(n) for n in range(12)}
    assert {"段位:同档", "段位:差1档"} <= set(res["win"])
    assert res["known"] == int((ds.first_mover[ds.split(6, 6)["test"]] >= 0).sum())
    assert set(res["first_gap"]) == {"10", "11"} and 0 <= res["first_gap"]["11"]["ge10"] <= 1
    assert 0 < res["first_prob"]["log_loss"] and 0 < res["first_prob_speed"]["log_loss"]
    first = np.load(tmp_path / "run" / "eval-test-first.npy")
    assert first.shape == (res["n"], 12) and (tmp_path / "run" / "eval-test-first-ref.npy").exists()
    json.loads((tmp_path / "run" / "eval-test.json").read_text(encoding="utf-8"))  # 能存成 JSON（没有数组）


def test_subsets_new_heroes(ds):
    """B14j3：新英雄的子集是参数；不给就没有，快照里没有的英雄 = 没有一场含她。"""
    vocab, rows = ds.vocab(np.arange(len(ds)), min_picks=1), np.arange(len(ds))
    assert not any("含" in k for k in evaluate.subsets(ds, rows, vocab))
    out = evaluate.subsets(ds, rows, vocab, {"甲": "c1", "乙": "c2", "没有": "c999"})
    has = {c: (ds.tokens == ds.codes.index(c)).any(axis=1) for c in ("c1", "c2")}
    assert (out["含甲"] == has["c1"]).all() and (out["不含乙"] == ~has["c2"]).all()
    assert not out["含没有"].any() and (out["不含新英雄"] == ~(has["c1"] | has["c2"])).all()


# —— B14i1：后禁头、因子分解机后禁后单独参数 ——

def test_bannable_slots():
    """每一方可禁的 4 手：这一方按顺序的第 1、2、4、5 手（第 3 手是保护位）。"""
    assert encode.BANNABLE == {"F": [0, 3, 7, 8], "S": [1, 2, 6, 9]}
    assert all(len(set(v)) == 4 for v in encode.BANNABLE.values())


def test_ban_targets(batch):
    vocab, h, _, _ = batch
    tgt, ok = nets.ban_targets(h)
    assert ok.all()  # 合成数据每场双方都禁了可禁的一手
    picks = h[:, encode.PICK_POS:encode.PICK_POS + encode.N_PICKS]
    for i in range(8):
        for j, side in enumerate("FS"):
            assert picks[i, encode.BANNABLE[side][tgt[i, j]]] == h[i, encode.BAN_POS[side]]
    bad = h[:4].clone()
    bad[0, encode.BAN_POS["F"]] = encode.PAD  # 没填
    bad[1, encode.BAN_POS["F"]] = picks[1, 4]  # 先手方的保护位（第 5 手 = 先手方第 3 手）
    bad[2, encode.PICK_POS + encode.BANNABLE["S"][0]] = encode.UNK  # 后手方两手都是 UNK、被禁的也是 UNK：对不上是哪一个
    bad[2, encode.PICK_POS + encode.BANNABLE["S"][1]] = encode.UNK
    bad[2, encode.BAN_POS["S"]] = encode.UNK
    _, ok2 = nets.ban_targets(bad)
    assert ok2.tolist() == [[False, True], [False, True], [True, False], [True, True]]
    # 均匀的后禁 logit：交叉熵 = log 4，不能用的标签不算
    assert nets.ban_loss(torch.zeros(4, 10), *nets.ban_targets(bad)).item() == pytest.approx(math.log(4), rel=1e-6)


@pytest.mark.parametrize("kind", ["transformer", "hybrid"])
@pytest.mark.parametrize("wide", [0, 4])
def test_ban_head_shapes_and_loss(batch, heads32, kind, wide):
    vocab, h, c, y = batch
    torch.manual_seed(0)
    model = nets.build(kind, vocab.size, vocab.n_rules, d=16, layers=1, k=4, ban=True, ban_wide=wide).eval()
    assert model.has_ban and len(model(h, c)) == 3
    win, pick, ban = model.predict(h, c, ban=True)
    assert ban.shape == (32, encode.N_PICKS)
    assert len(model.predict(h, c)) == 2 and torch.equal(model.predict(h, c)[0], win)  # 默认照旧两项
    parts = nets.train_losses(model, h, c, y, vocab.size, heads32, nets.ban_targets(h))
    assert parts["ban"].item() == pytest.approx(math.log(4), abs=0.05)  # 刚建好的后禁头接近均匀
    wl, pc, _, _ = nets.losses(model, h, c, y, vocab.size, heads32)
    assert torch.isclose(wl, parts["win"]) and torch.isclose(pc, parts["pick"])


@pytest.mark.parametrize("wide", [0, 4])
def test_ban_head_sees_only_picks(batch, wide):
    """后禁头不能看到被禁的是谁（位置 15 / 16）：改了它们输出不变；改了选秀的一手输出会变。"""
    vocab, h, c, _ = batch
    torch.manual_seed(0)
    model = nets.build("hybrid", vocab.size, vocab.n_rules, d=16, layers=1, k=4, ban=True, ban_wide=wide).eval()
    with torch.no_grad():
        model.ban.bias.weight.normal_()
        _, _, ban = model.predict(h, c, ban=True)
        h2 = h.clone()
        h2[:, [encode.BAN_POS["F"], encode.BAN_POS["S"]]] = encode.UNK
        assert torch.allclose(model.predict(h2, c, ban=True)[2], ban)
        h3 = h.clone()
        h3[:, encode.PICK_POS + 1] = encode.UNK
        assert not torch.allclose(model.predict(h3, c, ban=True)[2], ban)


def test_models_without_ban_head(batch):
    vocab, h, c, y = batch
    for kind in nets.MODELS:
        model = nets.build(kind, vocab.size, vocab.n_rules, d=16, layers=1, k=4)
        assert not model.has_ban
        parts = nets.train_losses(model, h, c, y, vocab.size, None, nets.ban_targets(h))
        assert parts["ban"] is None and torch.isfinite(parts["win"])


def test_fm_post_sep_only_changes_postban(batch):
    """post_sep：另一套参数只影响后禁后（n = 11）；原来那套只影响 n = 0…10。不开时没有第二套参数，state_dict 和以前一样。"""
    vocab, h, c, _ = batch
    torch.manual_seed(0)
    plain = nets.FactorizationMachine(vocab.size, vocab.n_rules, k=4, grades=False, first=True)
    assert plain.post_params is None
    assert {k.split(".")[0] for k in plain.state_dict()} == {"bias", "strength", "v", "u", "w", "first", "coef",
                                                             "member_f", "member_s"}
    model = nets.FactorizationMachine(vocab.size, vocab.n_rules, k=4, grades=False, first=True, post_sep=True).eval()
    with torch.no_grad():
        base, _ = model.predict(h, c)
        for emb in (model.post_params.strength, model.post_params.v):
            emb.weight.add_(0.3)
        moved, _ = model.predict(h, c)
        assert torch.equal(moved[:, :encode.POSTBAN], base[:, :encode.POSTBAN])
        assert not torch.allclose(moved[:, encode.POSTBAN], base[:, encode.POSTBAN])
        model.strength.weight.add_(0.3)
        model.u.weight.add_(0.3)
        again, _ = model.predict(h, c)
        assert torch.equal(again[:, encode.POSTBAN], moved[:, encode.POSTBAN])
        assert not torch.allclose(again[:, 1:encode.POSTBAN], moved[:, 1:encode.POSTBAN])
    hy = nets.build("hybrid", vocab.size, vocab.n_rules, d=16, layers=1, k=4, post_sep=True)
    assert hy.fm.post_params is not None


def test_ban_head_learns_and_evaluates(tmp_path):
    """合成数据改成「每一方总是禁可禁 4 手里编号最大的英雄」：后禁头学得到（第一名命中远高于瞎猜 25%），
    run 名字、验证记录、评估都带后禁的指标；整体后禁率的对照照样有。"""
    ds = synthetic_dataset()
    for side in "FS":
        cand = ds.tokens[:, [encode.PICK_POS + k for k in encode.BANNABLE[side]]]
        ds.tokens[:, encode.BAN_POS[side]] = cand.max(axis=1)
    cfg = fit.TrainConfig(model="hybrid", d=16, layers=1, heads=2, k=4, epochs=4, batch=64, lr=5e-3, test_days=6,
                          val_days=6, min_picks=1, warmup=5, device="cpu", ban_lam=1.0, ban_wide=4, post_sep=True,
                          log_every=10)
    assert cfg.run_name() == "hy-d16-L1-lam1-ban1-post"
    result = fit.train(ds, cfg, out_dir=tmp_path / "run")
    v = result["best_val"]
    assert v["ban"]["top1"] > 0.6 and v["ban"]["ce"] < 1.2
    lines = [json.loads(line) for line in (tmp_path / "run" / "metrics.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(line["kind"] == "step" and line["ban"] is not None for line in lines)
    model, _, ckpt = fit.load_run(tmp_path / "run")
    assert model.has_ban and model.fm.post_params is not None and ckpt["config"]["ban_lam"] == 1.0
    from e7helper.core.rta.speed import SpeedTable

    hist = lambda k: [0] * k + [1000] + [0] * (9 - k)  # noqa: E731
    table = SpeedTable.from_hists({f"c{i}": {"legend": hist(i % 10)} for i in range(40)}, jitter=5.0)
    res = evaluate.evaluate_run(tmp_path / "run", ds, "test", speed_table=table)
    assert res["ban"]["top1"] > 0.6 and res["ban"]["n"] == 2 * res["n"]
    assert res["arch"] == {"ban_lam": 1.0, "ban_wide": 4, "ban_detach": False, "post_sep": True,
                           "post_residual": False}
    # 整体后禁率学不到「4 手里编号最大的」（同一名英雄有时最大有时不是），比后禁头差
    assert res["ban_rate"]["n"] == res["ban"]["n"] and res["ban_rate"]["ce"] > res["ban"]["ce"]


def test_ban_rates_counts():
    ds = synthetic_dataset(n=200)
    vocab = ds.vocab(np.arange(len(ds)), min_picks=1)
    heroes = ds.encode(vocab)["heroes"]
    rate = evaluate.ban_rates(heroes, vocab.size)
    tgt, ok = nets.ban_targets(torch.as_tensor(heroes))
    cand = torch.as_tensor(heroes)[:, encode.PICK_POS:encode.PICK_POS + 10][:, nets.BAN_CAND]
    hero = int(cand[0, 0, 0])
    seen = int((cand[ok] == hero).sum())
    banned = int((cand.gather(-1, tgt[..., None]).squeeze(-1)[ok] == hero).sum())
    assert rate[hero] == pytest.approx((banned + 5) / (seen + 20))
    assert rate[encode.PAD] == pytest.approx(5 / 20)  # 没出现过的 = 先验


def test_old_runs_load_without_ban(ds, tmp_path):
    """B14i1 之前的 run（设置里没有 ban_lam / ban_wide / post_sep）：没有后禁头、因子分解机不分后禁后。"""
    cfg = fit.TrainConfig(model="hybrid", d=16, layers=1, heads=2, k=4, epochs=1, batch=64, test_days=6, val_days=6,
                          min_picks=1, device="cpu")
    fit.train(ds, cfg, out_dir=tmp_path / "old")
    ckpt = torch.load(tmp_path / "old" / "best.pt", weights_only=False)
    for key in ("ban_lam", "ban_wide", "post_sep"):
        del ckpt["config"][key]
    torch.save(ckpt, tmp_path / "old" / "best.pt")
    model, _, ckpt = fit.load_run(tmp_path / "old")
    assert not model.has_ban and model.fm.post_params is None and ckpt["config"]["ban_lam"] == 0.0


@pytest.mark.parametrize("detach", [False, True])
def test_ban_detach_keeps_transformer_untouched(batch, detach):
    """ban_detach：后禁损失的梯度到不了 Transformer（各层、英雄嵌入），只更新后禁头自己的参数；不 detach 时会传回去。"""
    vocab, h, c, _ = batch
    torch.manual_seed(0)
    model = nets.build("hybrid", vocab.size, vocab.n_rules, d=16, layers=1, k=4, ban=True, ban_wide=4, ban_detach=detach)
    _, _, ban = model.predict(h, c, ban=True)
    nets.ban_loss(ban, *nets.ban_targets(h)).backward()
    touched = lambda ps: any(p.grad is not None and p.grad.abs().sum() > 0 for p in ps)  # noqa: E731
    assert touched(model.blocks.parameters()) != detach
    assert touched([model.hero.weight]) != detach
    assert touched([model.ban.proj.weight]) and touched([model.ban.a.weight]) and touched([model.ban.bias.weight])
    assert not touched(model.fm.parameters())  # 胜率的宽部分本来就和后禁无关
    cfg = fit.TrainConfig(model="hybrid", ban_lam=1.0, ban_detach=detach, post_sep=True)
    assert cfg.run_name() == "hy-d64-L2-lam1-ban1" + ("-detach" if detach else "") + "-post"


def test_fm_post_residual(batch):
    """post_residual：n11 = 原来那套 + 增量。增量只动 n11；原来那套 n0…n11 都动（n11 照样训练共用参数）；
    增量全是 0 时和不分开的因子分解机一样。"""
    vocab, h, c, _ = batch
    torch.manual_seed(0)
    model = nets.FactorizationMachine(vocab.size, vocab.n_rules, k=4, grades=False, first=True, post_sep=True,
                                      post_residual=True).eval()
    plain = nets.FactorizationMachine(vocab.size, vocab.n_rules, k=4, grades=False, first=True).eval()
    with torch.no_grad():
        plain.load_state_dict({k: v for k, v in model.state_dict().items() if not k.startswith("post_params.")})
        for emb in (model.post_params.strength, model.post_params.v, model.post_params.u, model.post_params.w):
            emb.weight.zero_()
        assert torch.allclose(model.predict(h, c)[0], plain.predict(h, c)[0])
        base, _ = model.predict(h, c)
        # 随机扰动（每名英雄加同一个常数在 4 打 4 的 n11 上会抵消）
        model.post_params.strength.weight.add_(0.3 * torch.randn_like(model.post_params.strength.weight))
        moved, _ = model.predict(h, c)
        assert torch.equal(moved[:, :encode.POSTBAN], base[:, :encode.POSTBAN])
        assert not torch.allclose(moved[:, encode.POSTBAN], base[:, encode.POSTBAN])
        model.strength.weight.add_(0.3 * torch.randn_like(model.strength.weight))
        again, _ = model.predict(h, c)
        assert not torch.allclose(again[:, encode.POSTBAN], moved[:, encode.POSTBAN])  # 原来那套也算进 n11
        assert not torch.allclose(again[:, 1:encode.POSTBAN], moved[:, 1:encode.POSTBAN])
    assert fit.TrainConfig(model="hybrid", post_sep=True, post_residual=True).run_name() == "hy-d64-L2-lam1-postres"
    hy = nets.build("hybrid", vocab.size, vocab.n_rules, d=16, layers=1, k=4, post_sep=True, post_residual=True)
    assert hy.fm.post_residual
