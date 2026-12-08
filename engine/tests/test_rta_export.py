"""B14b：Transformer 导出 ONNX → onnxruntime 推理和 torch 一致、parity 核对、运行时接口（要 torch）。
B14g：三种「谁先动」的胜率头（混合接口）；旧格式（一个头、看段位）照样能导出、能读。"""

import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("onnxscript")

from e7helper.core.rta import encode  # noqa: E402
from e7helper.core.rta import model as rmodel  # noqa: E402
from e7helper.core.rta.train import export, fit  # noqa: E402
from rta_fakes import synthetic_dataset  # noqa: E402


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    ds = synthetic_dataset(n=400)
    root = tmp_path_factory.mktemp("rta")
    cfg = fit.TrainConfig(model="transformer", d=16, layers=1, heads=2, epochs=1, batch=64, min_picks=1, device="cpu",
                          test_days=6, val_days=6, warmup=2)
    fit.train(ds, cfg, out_dir=root / "run")
    model, vocab, ckpt = fit.load_run(root / "run")
    rows = np.arange(len(ds))[-40:]
    states = [ds.state(int(r), n % 12) for n, r in enumerate(rows)]
    x = ds.encode(vocab, rows)
    out = root / "bundle"
    check = export.write_bundle(model, vocab, ckpt, out, states=states, check_inputs=(x["heroes"], x["ctx"]),
                                info={"run": "test"})
    return ds, model, vocab, ckpt, out, check


def test_onnx_matches_torch(bundle):
    _, _, _, _, out, check = bundle
    assert check["n"] == 40
    assert check["win_logit"] < 1e-4 and check["pick_logit"] < 1e-4 and check["win_prob"] < 1e-5
    meta = json.loads((out / rmodel.META_FILE).read_text(encoding="utf-8"))
    assert meta["kind"] == "transformer" and meta["opset"] == 18 and meta["run"] == "test"
    assert meta["format"] == 2 and meta["first_heads"] == ["F", "S", "U"] and meta["grades"] is False
    assert set(p.name for p in out.iterdir()) >= {rmodel.MODEL_FILE, rmodel.META_FILE, rmodel.PARITY_FILE}


def test_runtime_parity_and_api(bundle):
    ds, model, vocab, ckpt, out, _ = bundle
    m = rmodel.RtaModel(out)
    res = m.check()
    assert res["ok"] and res["cases"] == 40 and res["encode_ok"]
    assert m.first and not m.grades
    assert m.calibration == ckpt["calibration"] and all(len(m.calibration[h]["scale"]) == 12 for h in "FSU")
    states = [ds.state(5, n) for n in range(12)]
    ev = m.evaluate(states)
    assert ev.win.shape == (12,) and ((ev.win > 0) & (ev.win < 1)).all()
    # 不给先动概率 = 「不知道」的头；给了就按它混合先动 / 后动两种
    assert ev.heads.shape == (12, 3) and np.allclose(ev.win, ev.heads[:, encode.HEAD_U])
    assert np.allclose(m.win(states, first=1.0), ev.heads[:, encode.HEAD_F])
    assert np.allclose(m.win(states, first=0.0), ev.heads[:, encode.HEAD_S])
    f = np.linspace(0, 1, 12)
    assert np.allclose(m.win(states, first=f), f * ev.heads[:, 0] + (1 - f) * ev.heads[:, 1])
    assert np.allclose(m.heads(states), ev.heads)
    # 段位不影响胜率
    regraded = [rmodel.encode.DraftState.from_dict({**st.to_dict(), "grades": ["gold", "legend"]}) for st in states]
    assert np.allclose(m.heads(regraded), ev.heads)
    assert np.allclose(ev.picks[:10].sum(axis=1), 1) and (ev.picks[10:] == 0).all()
    # 不能选的（已选、被预禁、PAD / UNK）概率是 0
    x = encode.encode_states(states, vocab)
    ok = encode.pick_mask(x["heroes"], x["state"], vocab.size)
    assert (ev.picks[:10][~ok[:10]] == 0).all()
    top = m.next_picks(states[3], k=5)
    assert len(top) == 5 and all(c and c.startswith("c") for c, _ in top)
    assert [p for _, p in top] == sorted((p for _, p in top), reverse=True)
    assert m.win(states[:2]).tolist() == pytest.approx(ev.win[:2].tolist())


def test_runtime_batches_and_parity_detects_change(bundle, tmp_path):
    ds, _, vocab, _, out, _ = bundle
    m = rmodel.RtaModel(out)
    states = [ds.state(int(i % len(ds)), int(i % 12)) for i in range(rmodel.MAX_BATCH + 7)]
    ev = m.evaluate(states)
    assert ev.win.shape == (len(states),)
    # parity 里的期望改一下 → 核对不通过
    bad = tmp_path / "bad"
    bad.mkdir()
    for f in out.iterdir():
        (bad / f.name).write_bytes(f.read_bytes())
    parity = json.loads((bad / rmodel.PARITY_FILE).read_text(encoding="utf-8"))
    parity["cases"][0]["win"] += 0.01
    (bad / rmodel.PARITY_FILE).write_text(json.dumps(parity), encoding="utf-8")
    assert not rmodel.RtaModel(bad).check()["ok"]
    # 三个头里任何一个对不上也不通过
    parity["cases"][0]["win"] -= 0.01
    parity["cases"][1]["heads"][encode.HEAD_S] += 0.01
    (bad / rmodel.PARITY_FILE).write_text(json.dumps(parity), encoding="utf-8")
    assert not rmodel._load.__wrapped__(str(bad)).check()["ok"]


def test_hybrid_exports_and_matches_torch(tmp_path):
    ds = synthetic_dataset(n=300)
    cfg = fit.TrainConfig(model="hybrid", d=16, layers=1, heads=2, k=4, epochs=1, batch=64, min_picks=1, device="cpu",
                          test_days=6, val_days=6, warmup=2)
    fit.train(ds, cfg, out_dir=tmp_path / "run")
    model, vocab, ckpt = fit.load_run(tmp_path / "run")
    rows = np.arange(len(ds))[-24:]
    x = ds.encode(vocab, rows)
    check = export.write_bundle(model, vocab, ckpt, tmp_path / "bundle", states=[ds.state(int(r), 11) for r in rows[:6]],
                                check_inputs=(x["heroes"], x["ctx"]), info={})
    assert check["win_logit"] < 1e-4 and check["pick_logit"] < 1e-4
    assert rmodel.RtaModel(tmp_path / "bundle").check()["ok"]
    # 宽部分（因子分解机，三个头）确实加在读出位置上
    with torch.no_grad():
        h, c = torch.as_tensor(x["heroes"]), torch.as_tensor(x["ctx"])
        full, _ = model(h, c)
        deep, _ = super(type(model), model).forward(h, c)
        wide, _ = model.fm.predict(h, c)
    assert wide.shape == (24, 12, 3)
    assert torch.allclose((full - deep)[:, torch.as_tensor(encode.STATE_POS)], wide, atol=1e-5)


def test_old_format_bundle_still_loads(tmp_path):
    """B14g 之前的格式（一个胜率头、看段位）：导出、读、混合接口都能用，三种情况一样。"""
    ds = synthetic_dataset(n=300)
    cfg = fit.TrainConfig(model="hybrid", d=16, layers=1, heads=2, k=4, epochs=1, batch=64, min_picks=1, device="cpu",
                          test_days=6, val_days=6, warmup=2, grades=True, first=False)
    fit.train(ds, cfg, out_dir=tmp_path / "run")
    model, vocab, ckpt = fit.load_run(tmp_path / "run")
    rows = np.arange(len(ds))[-12:]
    x = ds.encode(vocab, rows)
    export.write_bundle(model, vocab, ckpt, tmp_path / "bundle", states=[ds.state(int(r), 11) for r in rows[:6]],
                        check_inputs=(x["heroes"], x["ctx"]), info={})
    m = rmodel.RtaModel(tmp_path / "bundle")
    assert m.check()["ok"] and not m.first and m.grades
    states = [ds.state(int(r), int(n)) for n, r in enumerate(rows)]
    heads = m.heads(states)
    assert np.allclose(heads[:, 0], heads[:, 1]) and np.allclose(heads[:, 0], heads[:, 2])
    assert np.allclose(m.win(states, first=0.8), heads[:, 2])


def test_runtime_without_ban_head(bundle):
    """B14i1 之前的格式（没有后禁头）：run 照旧两个输出，Evaluation.ban 是 None，parity 没有后禁的样例。"""
    ds, _, _, _, out, _ = bundle
    m = rmodel.RtaModel(out)
    assert not m.has_ban
    st = [ds.state(3, 10), ds.state(3, 11)]
    assert m.evaluate(st).ban is None
    x = rmodel.encode.encode_states(st, m.vocab)
    assert len(m.run(x["heroes"], x["ctx"])) == 2 and m.run(x["heroes"], x["ctx"], ban=True)[2] is None
    assert m.check()["ban_cases"] == 0


def test_ban_head_exports_and_runtime(tmp_path, monkeypatch):
    """B14i1：带后禁头 + 后禁后单独参数的混合结构：ONNX 三个输出和 torch 一致，meta format 3，运行时给每一手被禁的概率
    （每一方可禁 4 手上各自和为 1，保护位和没选完的局面是 0），parity 核对后禁、改了就不通过，分批也一样。"""
    ds = synthetic_dataset(n=300)
    cfg = fit.TrainConfig(model="hybrid", d=16, layers=1, heads=2, k=4, epochs=1, batch=64, min_picks=1, device="cpu",
                          test_days=6, val_days=6, warmup=2, ban_lam=1.0, ban_wide=4, post_sep=True)
    fit.train(ds, cfg, out_dir=tmp_path / "run")
    model, vocab, ckpt = fit.load_run(tmp_path / "run")
    rows = np.arange(len(ds))[-24:]
    x = ds.encode(vocab, rows)
    states = [ds.state(int(r), int(n)) for r, n in zip(rows, np.resize(np.arange(12), 24))]
    out = tmp_path / "bundle"
    check = export.write_bundle(model, vocab, ckpt, out, states=states, check_inputs=(x["heroes"], x["ctx"]), info={})
    assert check["win_logit"] < 1e-4 and check["pick_logit"] < 1e-4 and check["ban_logit"] < 1e-4
    meta = json.loads((out / rmodel.META_FILE).read_text(encoding="utf-8"))
    assert meta["format"] == 3 and meta["ban_head"] is True
    assert meta["arch"]["post_sep"] is True and meta["arch"]["ban_wide"] == 4 and meta["arch"]["ban_lam"] == 1.0
    m = rmodel.RtaModel(out)
    res = m.check()
    assert res["ok"] and m.has_ban and res["ban_cases"] == 4
    ev = m.evaluate(states)
    done = ev.state >= encode.N_PICKS
    for side in "FS":
        assert np.allclose(ev.ban[done][:, encode.BANNABLE[side]].sum(axis=1), 1.0)
    assert (ev.ban[~done] == 0).all()
    protected = [k for k in range(encode.N_PICKS) if k not in encode.BANNABLE["F"] + encode.BANNABLE["S"]]
    assert protected == [4, 5] and (ev.ban[:, protected] == 0).all()
    # 和 torch 的后禁 logit 换算出来的一致
    with torch.no_grad():
        _, _, ban_t = model.predict(torch.as_tensor(x["heroes"]), torch.as_tensor(x["ctx"]), ban=True)
    want = rmodel.ban_probs(ban_t.numpy(), np.full(len(rows), encode.N_PICKS))
    xs = encode.encode_states([ds.state(int(r), 10) for r in rows], vocab)
    assert np.allclose(m.evaluate([ds.state(int(r), 10) for r in rows]).ban, want, atol=1e-5)
    assert np.array_equal(xs["heroes"][:, :encode.BAN_POS["F"]], x["heroes"][:, :encode.BAN_POS["F"]])
    # 分批（> MAX_BATCH）和一批的结果一样
    one = m.run(x["heroes"], x["ctx"], ban=True)
    monkeypatch.setattr(rmodel, "MAX_BATCH", 7)
    many = m.run(x["heroes"], x["ctx"], ban=True)
    assert all(np.allclose(a, b, atol=1e-6) for a, b in zip(one, many)) and len(m.run(x["heroes"], x["ctx"])) == 2
    # parity 里后禁的期望改一下 → 核对不通过
    bad = tmp_path / "bad"
    bad.mkdir()
    for f in out.iterdir():
        (bad / f.name).write_bytes(f.read_bytes())
    parity = json.loads((bad / rmodel.PARITY_FILE).read_text(encoding="utf-8"))
    next(c for c in parity["cases"] if "ban" in c)["ban"][0] += 0.01
    (bad / rmodel.PARITY_FILE).write_text(json.dumps(parity), encoding="utf-8")
    assert not rmodel.RtaModel(bad).check()["ok"]


def _export_args(ds, vocab):
    rows = np.arange(len(ds))[-12:]
    x = ds.encode(vocab, rows)
    return dict(states=[ds.state(int(r), n) for n, r in enumerate(rows)], check_inputs=(x["heroes"], x["ctx"]), info={})


def _snapshot(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_export_refuses_missing_calibration(bundle, tmp_path):
    """CR-model #2：checkpoint 里没有校准参数（全量重训没带 --calibration-from）→ 报错、不写任何东西；显式允许才写恒等校准。"""
    ds, model, vocab, ckpt, _, _ = bundle
    no_cal = {**ckpt, "calibration": None}
    out = tmp_path / "bundle"
    # None 和只有温度标量（rta eval 在没有 val_logits 时写的 1.0，效果等于恒等校准）都算缺校准
    for bad in (None, 1.0):
        with pytest.raises(ValueError, match="--calibration-from"):
            export.write_bundle(model, vocab, {**ckpt, "calibration": bad}, out, **_export_args(ds, vocab))
    assert not out.exists() and not (tmp_path / ".bundle.tmp").exists()
    export.write_bundle(model, vocab, no_cal, out, **_export_args(ds, vocab), allow_identity_calibration=True)
    meta = json.loads((out / rmodel.META_FILE).read_text(encoding="utf-8"))
    assert all(meta["calibration"][h]["scale"] == [1.0] * 12 for h in "FSU")


@pytest.mark.parametrize("bad", [0.5, float("nan"), float("inf")])
def test_export_is_atomic_when_onnx_error_too_large(bundle, tmp_path, monkeypatch, bad):
    """CR-model #3：onnxruntime 和 torch 的误差超限（含 NaN / inf）→ 报错，目标目录里的旧文件（含 priors 之类别的文件）原样不动，
    同级不留临时目录。"""
    ds, model, vocab, ckpt, _, _ = bundle
    out = tmp_path / "bundle"
    out.mkdir()
    for name, data in ((rmodel.MODEL_FILE, b"old-onnx"), (rmodel.META_FILE, b'{"old": 1}'),
                       (rmodel.PARITY_FILE, b'{"old": 2}'), ("priors.json", b"{}")):
        (out / name).write_bytes(data)
    before = _snapshot(out)
    real = export.onnx_vs_torch
    monkeypatch.setattr(export, "onnx_vs_torch", lambda *a, **k: {**real(*a, **k), "win_logit": bad})
    with pytest.raises(RuntimeError, match="误差超限"):
        export.write_bundle(model, vocab, ckpt, out, **_export_args(ds, vocab))
    assert _snapshot(out) == before
    assert [p.name for p in tmp_path.iterdir()] == ["bundle"]
    # 误差正常时同一个目录能导出，priors.json 还在
    monkeypatch.setattr(export, "onnx_vs_torch", real)
    export.write_bundle(model, vocab, ckpt, out, **_export_args(ds, vocab))
    assert (out / "priors.json").read_bytes() == b"{}" and rmodel.RtaModel(out).check()["ok"]
    assert [p.name for p in tmp_path.iterdir()] == ["bundle"]
