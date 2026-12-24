"""新字体（游戏 2026-12-10 更新）截图上的模板识别和读数（B12d）。

fixtures `nf_*.png` 是 2026-12-24 的真机截图（MuMu 1600x900，国服），没有做过任何换字处理：游戏再换字体、换界面时，
重新截这些图放进来，这里就会失败。旧字体的截图经 `reskin.py` 换过字，只用来测页面逻辑，测不出这类问题。
（nf_chat / nf_chat_change 涂掉了其他玩家的发言，nf_bag_full 涂掉了一条广播。）
"""

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest
import reskin
from game_sim import load_fixture

from e7helper.core.paths import module_assets_dir
from e7helper.core.scene import default_detector
from e7helper.core.vision import Vision
from e7helper.core.vision.template_store import TemplateStore
from e7helper.modules.base import ModuleContext
from e7helper.modules.daily import DailyModule, arena_page, shop_page
from e7helper.modules.daily import page as daily_page
from e7helper.modules.repeat_battle import RepeatBattleModule
from e7helper.modules.repeat_battle import page as rb_page
from e7helper.modules.repeat_battle.config import Hunt, Tier
from e7helper.modules.secret_shop import SecretShopModule, chat
from e7helper.modules.secret_shop import page as shop

SIZES = [(1600, 900), (1280, 720), (1920, 1080)]
SIZE_IDS = ["1600x900", "1280x720", "1920x1080"]

# 截图 -> {模块: (场景, 弹窗)}
STATES = {
    "nf_lobby": {"daily": ("lobby", None), "repeat_battle": ("lobby", None), "secret_shop": ("lobby", None)},
    "nf_exit_confirm": {"daily": (None, "confirm")},
    "nf_notice": {"daily": ("lobby", "notice")},
    "nf_sanctuary": {"daily": ("sanctuary", None)},
    "nf_forest": {"daily": ("daily_forest", None)},
    "nf_mail": {"daily": ("daily_mail", None)},
    "nf_secret_shop": {"secret_shop": ("secret_shop", None)},
    "nf_chat": {"secret_shop": (None, "shop_chat")},
    "nf_chat_change": {"secret_shop": (None, "shop_chat_change")},
    "nf_shop": {"daily": ("shop", None)},
    "nf_shop_general": {"daily": ("daily_shop_store", None)},
    "nf_shop_legacy": {"daily": ("daily_shop_store", None)},
    "nf_shop_exchange": {"daily": ("daily_shop_exchange", None)},
    "nf_shop_reward": {"daily": ("daily_shop_store", "daily_shop_reward")},
    "nf_shop_buy_crystal": {"daily": ("daily_shop_store", "daily_shop_buy")},
    "nf_shop_buy_energy": {"daily": ("daily_shop_store", "daily_shop_buy")},
    "nf_shop_buy_single": {"daily": ("shop", "daily_shop_buy1")},
    "nf_shop_buy_rising": {"daily": ("shop", "daily_shop_buy1")},
    "nf_shop_buy_arena": {"daily": ("daily_shop_exchange", "daily_shop_buy")},
    "nf_forest_reward": {"daily": ("daily_forest", "daily_forest_reward")},
    "nf_mail_detail": {"daily": ("daily_mail", "daily_mail_detail")},
    "nf_mail_menu_asc": {"daily": ("daily_mail", None)},
    "nf_mail_menu_desc": {"daily": ("daily_mail", None)},
    "nf_summon_single": {"daily": ("daily_summon_results", None)},
    "nf_summon_results": {"daily": ("daily_summon_results", None)},
    "nf_summon_hero": {"daily": ("daily_summon_hero", None)},
    "nf_summon_anim": {"daily": ("daily_summon_anim", None)},
    "nf_secret_shop_buy": {"secret_shop": ("secret_shop", "shop_buy")},
    "nf_secret_shop_refresh": {"secret_shop": ("secret_shop", "shop_refresh")},
    "nf_summon": {"daily": ("daily_summon", None)},
    "nf_covenant": {"daily": ("daily_covenant", None)},
    "nf_arena": {"daily": ("arena", None)},
    "nf_npc": {"daily": ("arena_npc", None)},
    "nf_npc_selected": {"daily": ("arena_npc", None)},
    "nf_arena_prep_quick": {"daily": ("arena_prep", None)},
    "nf_arena_prep_battle": {"daily": ("arena_prep", None)},
    "nf_arena_buy_flags": {"daily": (None, "arena_buy_flags")},
    "nf_arena_battle": {"daily": ("arena_battle", None)},
    "nf_arena_result": {"daily": ("arena_result", None)},
    "nf_arena_result_quick": {"daily": ("arena_result", None)},
    "nf_battle_menu": {"repeat_battle": ("rb_menu", None)},
    "nf_hunt": {"repeat_battle": ("rb_hunt", None)},
    "nf_prep_quick": {"repeat_battle": ("rb_prep", None)},
    "nf_prep_battle": {"repeat_battle": ("rb_prep", None)},
    "nf_ow_prep_norecord": {"repeat_battle": ("rb_prep", None)},
    "nf_auto_setup": {"repeat_battle": (None, "rb_auto_setup")},
    "nf_ow_auto_setup": {"repeat_battle": (None, "rb_auto_setup")},
    "nf_auto_confirm": {"repeat_battle": (None, "rb_auto_confirm")},
    "nf_auto_running": {"repeat_battle": (None, "rb_auto")},
    "nf_auto_done": {"repeat_battle": (None, "rb_auto")},
    "nf_auto_settled": {"repeat_battle": (None, "rb_auto_settled")},
    "nf_auto_closed": {"repeat_battle": (None, "rb_auto")},
    "nf_bag_full": {"repeat_battle": (None, "rb_bag_full")},
    "nf_lobby_auto": {"daily": ("lobby", None), "repeat_battle": ("lobby", None)},
    "nf_disconnected": {m: (None, "disconnected") for m in ("daily", "repeat_battle", "secret_shop")},
    "nf_announcement": {m: (None, "announcement") for m in ("daily", "repeat_battle", "secret_shop")},
    "nf_title": {m: (None, "title_start") for m in ("daily", "repeat_battle", "secret_shop")},
    "nf_energy_buy": {"repeat_battle": (None, "rb_energy")},
    "nf_core_buy": {"repeat_battle": (None, "rb_core")},
    "nf_battle": {"repeat_battle": ("rb_battle", None)},
    "nf_clear": {"repeat_battle": ("rb_clear", None)},
    "nf_battle_result": {"repeat_battle": ("rb_result", None)},
    "nf_after_battle": {"repeat_battle": ("rb_after", None)},
    "nf_ow_reward": {"repeat_battle": ("rb_ow_reward", None)},
    "nf_ow_after_battle": {"repeat_battle": ("rb_after", None)},
}

# 截图 -> 必须命中的模板
TEMPLATES = {
    "nf_lobby": ["common:lobby/arena", "common:lobby/battle", "common:lobby/sanctuary", "common:lobby/secret_shop",
                 "common:lobby/shop", "common:lobby/summon", "common:top/mail", "common:top/skystone",
                 "common:top/energy", "secret_shop:chat/open"],
    "nf_exit_confirm": ["common:dialog/cancel", "common:dialog/confirm"],
    "nf_notice": ["common:popup/notice"],
    "nf_sanctuary": ["common:back", "common:title/sanctuary", "daily:sanctuary/forest"],
    "nf_forest": ["common:back", "common:title/forest", "daily:forest/claim"],
    "nf_mail": ["common:back", "common:title/mail", "daily:mail/claim", "daily:mail/claim_all", "daily:mail/sort_remain"],
    "nf_secret_shop": ["common:back", "common:title/secret_shop", "common:top/gold", "secret_shop:title",
                       "secret_shop:buy", "secret_shop:refresh", "secret_shop:coin", "secret_shop:item/covenant"],
    "nf_chat": ["secret_shop:chat/settings", "secret_shop:chat/switch"],
    "nf_chat_change": ["secret_shop:chat/change_title", "secret_shop:chat/change_ok"],
    "nf_shop": ["common:title/shop", "daily:shop/side_shop", "daily:shop/side_exchange"],
    "nf_shop_general": ["common:title/shop", "daily:shop/tab_general", "daily:shop/tab_legacy", "daily:shop/side_exchange",
                        "daily:shop/price/free", "daily:shop/price/energy", "daily:shop/price/friendship",
                        "daily:shop/top/friendship"],
    "nf_shop_legacy": ["daily:shop/tab_general", "daily:shop/tab_legacy", "daily:shop/price/crystal",
                       "daily:shop/top/crystal"],
    "nf_shop_exchange": ["daily:shop/tab_arena", "daily:shop/side_shop", "daily:shop/price/arena", "daily:shop/top/arena"],
    "nf_shop_reward": ["daily:shop/reward/title", "daily:shop/reward/text", "daily:shop/reward/close"],
    "nf_shop_buy_crystal": ["daily:shop/dlg/title", "daily:shop/dlg/buy", "daily:shop/dlg/cancel", "daily:shop/dlg/max", "daily:shop/dlg/min",
                            "daily:shop/dlg/plus", "daily:shop/dlg/crystal"],
    "nf_shop_buy_energy": ["daily:shop/dlg/title", "daily:shop/dlg/buy", "daily:shop/dlg/cancel", "daily:shop/dlg/max", "daily:shop/dlg/min",
                            "daily:shop/dlg/plus", "daily:shop/dlg/energy"],
    "nf_shop_buy_arena": ["daily:shop/dlg/title", "daily:shop/dlg/buy", "daily:shop/dlg/cancel", "daily:shop/dlg/max", "daily:shop/dlg/min",
                            "daily:shop/dlg/plus", "daily:shop/dlg/arena"],
    "nf_shop_buy_single": ["daily:shop/dlg/title2", "daily:shop/dlg/buy", "daily:shop/dlg/cancel",
                           "daily:shop/dlg/friendship"],
    "nf_shop_buy_rising": ["daily:shop/dlg/title2", "daily:shop/dlg/buy", "daily:shop/dlg/cancel",
                           "daily:shop/dlg/friendship", "daily:shop/dlg/price_info"],
    "nf_forest_reward": ["daily:forest/close"],
    "nf_mail_detail": ["daily:mail/detail_close", "daily:mail/receive"],
    "nf_mail_menu_asc": ["daily:mail/menu_asc", "daily:mail/menu_received_off"],
    "nf_mail_menu_desc": ["daily:mail/menu_received_off"],
    "daily_mail_sort_menu_received": ["daily:mail/menu_remain_off"],  # FX-03 的真机截图，已经是新字体
    "nf_summon_single": ["daily:summon/back", "daily:summon/again"],
    "nf_summon_results": ["daily:summon/back", "daily:summon/results"],
    "nf_summon_hero": ["daily:summon/next", "daily:summon/skip"],
    "nf_summon_anim": ["daily:summon/skip"],
    "nf_secret_shop_buy": ["common:dialog/cancel", "secret_shop:dialog/buy_title", "secret_shop:dialog/buy_ok"],
    "nf_secret_shop_refresh": ["common:dialog/cancel", "common:dialog/confirm", "secret_shop:dialog/refresh_text"],
    "nf_summon": ["common:title/summon", "daily:summon/tab_covenant"],
    "nf_covenant": ["common:title/summon", "daily:summon/free_1", "daily:summon/free_10", "daily:summon/wishlist"],
    "nf_arena": ["common:title/arena", "common:arena/mode_arena"],
    "nf_npc": ["common:title/arena", "common:top/flag", "daily:arena/npc/header", "daily:arena/tab/npc"],
    "nf_npc_selected": ["daily:arena/npc/challenge"],
    "nf_arena_prep_quick": ["daily:arena/prep/power", "daily:arena/prep/quick"],
    "nf_arena_prep_battle": ["daily:arena/prep/power", "daily:arena/prep/start"],
    "nf_arena_buy_flags": ["daily:arena/buy/title", "daily:arena/buy/friendship", "daily:arena/buy/cancel",
                           "daily:arena/buy/ok"],
    "nf_arena_battle": ["daily:arena/battle/auto", "daily:arena/battle/help", "daily:arena/battle/pause"],
    "nf_arena_result": ["daily:arena/result/victory", "daily:arena/result/detail", "daily:arena/result/ok"],
    "nf_arena_result_quick": ["daily:arena/result/victory_quick", "daily:arena/result/detail", "daily:arena/result/ok"],
    "nf_battle_menu": ["common:title/battle", "repeat_battle:menu/hunt"],
    "nf_hunt": ["common:title/battle", "repeat_battle:hunt/header"],
    "nf_prep_quick": ["common:title/prep", "common:top/core", "repeat_battle:prep/auto", "repeat_battle:prep/quick"],
    "nf_prep_battle": ["common:title/prep", "repeat_battle:prep/auto", "repeat_battle:prep/start"],
    "nf_ow_prep_norecord": ["common:title/prep", "repeat_battle:prep/start", "repeat_battle:prep/norecord"],
    "nf_auto_setup": ["repeat_battle:auto/setup_title", "repeat_battle:auto/tab_setup", "repeat_battle:auto/start"],
    "nf_ow_auto_setup": ["repeat_battle:auto/setup_title", "repeat_battle:auto/start"],
    "nf_auto_confirm": ["repeat_battle:auto/confirm_text", "common:dialog/confirm", "common:dialog/cancel"],
    "nf_auto_running": ["repeat_battle:auto/title", "repeat_battle:auto/abort"],
    "nf_auto_done": ["repeat_battle:auto/title", "repeat_battle:auto/settle"],
    "nf_auto_settled": ["repeat_battle:auto/settled"],
    "nf_auto_closed": ["repeat_battle:auto/title", "repeat_battle:auto/close"],
    "nf_lobby_auto": ["common:top/auto_clock"],
    "nf_disconnected": ["common:popup/disconnected", "common:popup/tap_close"],
    "nf_announcement": ["common:popup/announce_close", "common:popup/announce_faq"],
    "nf_title": ["common:title/start"],
    # 点顶栏 + 打开的「购买行动力」；不够时弹的「行动力不足」是同一个框，只有标题不同（模板只裁「行动力」）
    "nf_energy_buy": ["repeat_battle:energy/title", "repeat_battle:energy/buy", "repeat_battle:energy/cancel",
                      "repeat_battle:energy/leaf", "repeat_battle:energy/skystone"],
    "nf_core_buy": ["repeat_battle:core/title", "repeat_battle:core/buy", "repeat_battle:core/cancel"],
    "nf_battle": ["repeat_battle:battle/pause", "repeat_battle:battle/auto"],
    "nf_clear": ["repeat_battle:clear"],
    "nf_battle_result": ["repeat_battle:result/items", "repeat_battle:result/ok"],
    "nf_after_battle": ["repeat_battle:after/leave", "repeat_battle:after/retry"],
    "nf_ow_reward": ["repeat_battle:ow_reward"],
    "nf_ow_after_battle": ["repeat_battle:after/leave", "repeat_battle:after/retry"],
    "nf_bag_full": ["common:popup/tap_close"],  # 「装备背包已满」，和「连接中断」同一种框
}

# 截图 -> 不能命中的模板（按钮灰着 / 被遮罩压暗 / 另一种模式）
ABSENT = {
    "nf_auto_running": ["repeat_battle:auto/settle", "repeat_battle:auto/close"],
    "nf_auto_done": ["repeat_battle:auto/abort", "repeat_battle:auto/close"],
    "nf_auto_closed": ["repeat_battle:auto/abort", "repeat_battle:auto/settle"],
    "nf_lobby": ["common:top/auto_clock"],
    "nf_mail_menu_asc": ["daily:mail/menu_remain_off"],
    "nf_mail_menu_desc": ["daily:mail/menu_asc", "daily:mail/menu_remain_off"],
    "nf_summon_results": ["daily:summon/again", "daily:summon/next", "daily:summon/skip"],
    "nf_npc": ["daily:arena/npc/challenge"],
    "nf_arena_prep_quick": ["daily:arena/prep/start"],
    "nf_arena_prep_battle": ["daily:arena/prep/quick"],
    "nf_prep_quick": ["repeat_battle:prep/start", "repeat_battle:prep/norecord"],
    "nf_prep_battle": ["repeat_battle:prep/quick", "repeat_battle:prep/norecord"],
    "nf_auto_setup": ["common:back", "repeat_battle:prep/start"],
    "nf_exit_confirm": ["common:lobby/shop", "common:lobby/secret_shop"],
    "nf_shop_exchange": ["daily:shop/tab_general", "daily:shop/tab_legacy"],
}

# 还没在新字体截图上核对过的模板：这些界面要花资源或特殊条件才能到。采到以后从这里删掉、加进上面的 TEMPLATES。
PENDING: set[str] = {
    "common:popup/network_error", "common:popup/network_retry",
    "daily:arena/record/close", "daily:arena/record/title",
    "daily:forest/care",
    "daily:shop/dlg/free",
    "repeat_battle:core/leaf", "repeat_battle:core/skystone",
    "secret_shop:item/friendship", "secret_shop:item/mystic",
}

MODULES = {"daily": DailyModule, "repeat_battle": RepeatBattleModule, "secret_shop": SecretShopModule}


@pytest.fixture(scope="module")
def visions():
    return {m: Vision.for_module(m) for m in MODULES}


@pytest.fixture(scope="module")
def detectors(visions):
    out = {}
    for module_id, cls in MODULES.items():
        det = default_detector(visions[module_id])
        cls(ModuleContext(None, logging.getLogger("test"), Path("."), Path("."), vision=visions[module_id],
                          controller=SimpleNamespace(scenes=det)))
        out[module_id] = det
    return out


def _all_refs() -> set[str]:
    return {f"{m}:{n}" for m in ("common", *MODULES)
            for n in TemplateStore(module_assets_dir(m) / "cn").names()}


def test_every_template_is_checked_or_listed():
    """新加的模板要么在新字体截图上核对过，要么写进 PENDING。"""
    checked = {ref for refs in TEMPLATES.values() for ref in refs}
    assert not checked & PENDING
    assert _all_refs() - checked == PENDING


def test_new_shots_are_not_reskinned():
    """换过字的截图是模板和自己比，测不出真机认不认得出。"""
    patched = json.loads(reskin.PATCHES.read_text(encoding="utf-8"))
    assert not patched.keys() & (STATES.keys() | TEMPLATES.keys())


@pytest.mark.parametrize("size", SIZES, ids=SIZE_IDS)
@pytest.mark.parametrize("fixture", sorted(STATES))
def test_state(detectors, fixture, size):
    for module_id, want in STATES[fixture].items():
        state = detectors[module_id].detect(load_fixture(fixture, size))
        assert (state.scene, state.popup) == want, f"{module_id}: {state}"


@pytest.mark.parametrize("size", SIZES, ids=SIZE_IDS)
@pytest.mark.parametrize("fixture", sorted(TEMPLATES))
def test_templates(visions, fixture, size):
    frame = load_fixture(fixture, size)
    for ref in TEMPLATES[fixture]:
        assert visions["daily"].find(frame, ref) is not None, f"{ref}: {visions['daily'].best(frame, ref)}"
    for ref in ABSENT.get(fixture, ()):
        assert visions["daily"].find(frame, ref) is None, ref


# ---------------------------------------------------------------- 读数


def test_mail(visions):
    v, frame = visions["daily"], load_fixture("nf_mail")
    assert [(r.text, r.y) for r in daily_page.scan_mail(v, frame)] == [
        ("剩余6天", 160), ("剩余6天", 316), ("剩余17天", 473), ("无限制", 629)]
    assert daily_page.read_mail_count(v, frame) == 13


def test_mail_detail(visions):
    assert daily_page.read_mail_detail_remaining(visions["daily"], load_fixture("nf_mail_detail")) == "剩余6天"


def test_forest_and_covenant(visions):
    v = visions["daily"]
    forest = daily_page.read_forest(v, load_fixture("nf_forest"))
    assert [(c.name, c.ready) for c in forest.cards] == [(n, True) for n in daily_page.CARD_NAMES]
    cov = daily_page.read_covenant(v, load_fixture("nf_covenant"))
    assert cov.free_1 and cov.free_10 and cov.left == (11, 11)


def test_arena(visions):
    v = visions["daily"]
    assert arena_page.read_flags(v, load_fixture("nf_npc")) == 5
    quick = arena_page.read_prep(v, load_fixture("nf_arena_prep_quick"))
    assert (quick.mode, quick.quick_left) == (arena_page.PrepMode.QUICK, 10)
    assert arena_page.read_prep(v, load_fixture("nf_arena_prep_battle")).mode is arena_page.PrepMode.BATTLE


@pytest.mark.parametrize(("fixture", "tab", "want"), [
    ("nf_shop_general", "general", {
        ("普琳每日免费商品", (1, 1), "free", 0), ("光谱核心", (3, 3), "energy", 160), ("40点行动力", (1, 1), "friendship", 100),
        ("5面旗帜", (1, 1), "friendship", 100), ("老练企鹅", (5, 5), "friendship", 1000),
        ("下级神器强化石", (3, 3), "friendship", 600)}),
    ("nf_shop_legacy", "legacy", {("魔罗戈拉", (2, 2), "crystal", 15), ("上级精灵之花", (1, 1), "crystal", 3)}),
    ("nf_shop_exchange", "arena", {("40点行动力", (3, 3), "arena", 30)}),
])
def test_shop_cards(visions, fixture, tab, want):
    v, frame = visions["daily"], load_fixture(fixture)
    cards = {(c.name, c.counter, c.currency and c.currency.value, c.price) for c in shop_page.scan_cards(v, frame)}
    assert want <= cards
    assert shop_page.tab_selected(v, frame, f"shop/tab_{tab}")
    assert shop_page.read_top(v, frame).skystone == 27072


@pytest.mark.parametrize(("fixture", "want"), [
    ("nf_shop_buy_crystal", ("潜能开发碎片", "qty", 2, (1, 2), "crystal", 12)),
    ("nf_shop_buy_energy", ("光谱核心", "qty", 3, (1, 1), "energy", 160)),
    ("nf_shop_buy_arena", ("40点行动力", "qty", 3, (1, 3), "arena", 30)),
    ("nf_shop_buy_single", ("40点行动力", "single", 1, None, "friendship", 100)),
    ("nf_shop_buy_rising", ("亲密度献礼选择箱", "rising", 10, None, "friendship", 200)),
])
def test_shop_dialog(visions, fixture, want):
    d = shop_page.read_dialog(visions["daily"], load_fixture(fixture))
    assert (d.name, d.layout.value, d.remaining, d.qty, d.currency.value, d.price) == want


def test_hunt(visions):
    v = visions["repeat_battle"]
    frame = load_fixture("nf_hunt")
    assert rb_page.find_hunt(v, frame, Hunt("双足飞龙")) is not None
    assert all(rb_page.find_tier(v, frame, t) is not None for t in Tier)
    battle = rb_page.read_prep(v, load_fixture("nf_prep_battle"))
    assert (battle.mode, battle.cost, battle.held, battle.no_record) == (rb_page.PrepMode.BATTLE, 20, 257, False)
    assert rb_page.read_prep(v, load_fixture("nf_prep_quick")).mode is rb_page.PrepMode.QUICK
    ow = rb_page.read_prep(v, load_fixture("nf_ow_prep_norecord"))
    assert (ow.cost, ow.held, ow.no_record) == (1, 19, True)
    assert rb_page.read_stage(v, load_fixture("nf_ow_prep_norecord")) == ("讨伐阿吉玛纳克", "讨伐异界")


def test_auto_setup(visions):
    v = visions["repeat_battle"]
    for fixture, words in [("nf_auto_setup", ("持有 257", "叶子 841", "份数 1/100")),
                           ("nf_ow_auto_setup", ("持有 19", "叶子 841", "份数 2/100"))]:
        text = str(rb_page.read_auto_setup(v, load_fixture(fixture)))
        assert all(w in text for w in words), text


def test_energy_dialog(visions):
    d = rb_page.read_energy_dialog(visions["repeat_battle"], load_fixture("nf_energy_buy"))
    assert (d.leaf, d.skystone, d.left_selected, d.right_selected) == (True, True, True, False)
    assert (d.leaf_cost, d.leaf_gain, d.leaf_hold) == (1, 80, 841)
    assert (d.sky_cost, d.sky_gain, d.sky_hold) == (30, 60, 27077)


def test_core_dialog(visions):
    """点顶栏 + 打开的框是用行动力买，没有叶子 / 天空石选项；模块看不到叶子就不会买。"""
    d = rb_page.read_core_dialog(visions["repeat_battle"], load_fixture("nf_core_buy"))
    assert (d.leaf, d.skystone, d.qty, d.qty_max) == (False, False, 1, 1)


def test_secret_shop(visions):
    v, frame = visions["secret_shop"], load_fixture("nf_secret_shop")
    assert [(i.name, i.price) for i in shop.scan_items(v, frame)] == [
        ("猎人卡宁", 29000), ("盾牌骑士团剑兵", 29000), ("誓约书签", 184000), ("阴谋洛普拉", 29000)]
    res = shop.read_resources(v, frame)
    assert (res.skystone, res.gold) == (27072, 150285160)
    assert shop.read_refresh_cost(v, frame) == 3


def test_secret_shop_dialog(visions):
    d = shop.read_buy_dialog(visions["secret_shop"], load_fixture("nf_secret_shop_buy"))
    assert (d.name, d.price) == ("誓约书签", 184000)


@pytest.mark.parametrize("size", SIZES, ids=SIZE_IDS)
def test_chat_title(visions, size):
    """频道号只有一位时，不能把背后压暗的行动力「/360」读进来（以前读成 750）。"""
    v = visions["secret_shop"]
    assert chat.read_title(v, load_fixture("nf_chat", size)) == chat.ChatTitle(False, 7)
    assert chat.read_title(v, load_fixture("shop_chat_channel", size)) == chat.ChatTitle(False, 69)
    assert chat.read_title(v, load_fixture("shop_chat_guild", size)).guild is True


def test_chat_title_four_digits(visions):
    """四位数频道号：没有真机截图，用「#7」后面拼上「#69」的数字合成。"""
    frame, src = load_fixture("nf_chat").copy(), load_fixture("shop_chat_channel")
    frame[14:70, 1016:1057] = src[14:70, 999:1040]  # 「7」占 996–1015，后面接「69」
    frame[14:70, 1057:1077] = src[14:70, 999:1019]  # 再接「6」
    assert chat.read_title(visions["secret_shop"], frame).channel == 7696
