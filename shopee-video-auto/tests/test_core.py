import csv
from pathlib import Path

import pytest
import yaml

from shopee_auto.cli import summarize_hierarchy
from shopee_auto.device import Phone, TargetNotFound
from shopee_auto.flow import FlowRunner, StepFailed
from shopee_auto.jobs import Job, load_jobs, mark

ROOT = Path(__file__).resolve().parent.parent


# ---------- อุปกรณ์จำลอง ----------
class FakeSel:
    def __init__(self, dev, kw):
        self.dev, self.kw = dev, kw

    @property
    def exists(self):
        return self.dev.on_screen(self.kw)

    def click(self):
        self.dev.log.append(("click", self.kw))


class FakeDevice:
    def __init__(self, visible):
        self.visible = visible  # รายการ dict ที่ "อยู่บนจอ"
        self.log = []

    def on_screen(self, kw):
        return kw in self.visible

    def __call__(self, **kw):
        return FakeSel(self, kw)

    def click(self, x, y):
        self.log.append(("click_xy", (x, y)))

    def send_keys(self, text, clear=False):
        self.log.append(("type", text))

    def press(self, key):
        self.log.append(("press", key))

    def app_start(self, pkg, stop=False):
        self.log.append(("start", pkg))

    def shell(self, cmd):
        self.log.append(("shell", cmd))

    def push(self, src, dst):
        self.log.append(("push", dst))


def runner(dev, cfg, dry=False):
    phone = Phone(dev)
    return FlowRunner(phone, cfg, dry_run=dry, sleep=lambda s: None)


# ---------- jobs ----------
def test_caption_and_hashtags():
    j = Job(row=2, video="a.mp4", caption="ของดี", hashtags="#a, b  #a c")
    assert j.hashtag_list() == ["#a", "#b", "#c"]
    assert j.full_caption() == "ของดี\n#a #b #c"
    # ยาวเกิน -> ตัดแฮชแท็กท้ายก่อน
    assert j.full_caption(max_len=10) == "ของดี\n#a"


def test_load_and_mark_roundtrip(tmp_path):
    p = tmp_path / "jobs.csv"
    p.write_text((ROOT / "jobs.example.csv").read_text(encoding="utf-8"), encoding="utf-8")
    jobs = load_jobs(p)
    assert len(jobs) == 3 and all(j.is_pending for j in jobs)
    mark(jobs, jobs[0], "done", p)
    again = load_jobs(p)
    assert not again[0].is_pending and again[0].posted_at
    assert again[1].caption == jobs[1].caption  # ภาษาไทย/อีโมจิไม่เพี้ยน
    with open(p, encoding="utf-8-sig") as f:
        assert next(csv.reader(f))[0] == "video"


# ---------- device ----------
def test_tap_falls_back_to_coords():
    dev = FakeDevice(visible=[])
    Phone(dev).tap([{"text": "ไม่มี"}, {"coords": [0.5, 0.9]}], timeout=0)
    assert dev.log == [("click_xy", (0.5, 0.9))]


def test_tap_missing_raises():
    with pytest.raises(TargetNotFound):
        Phone(FakeDevice([])).tap([{"text": "x"}], timeout=0)


# ---------- flow ----------
CFG = {
    "settings": {"package": "com.shopee.th", "step_delay": 0, "default_timeout": 0},
    "targets": {
        "btn": [{"text": "ถัดไป"}],
        "field": [{"className": "android.widget.EditText"}],
        "add": [{"text": "เพิ่มสินค้า"}],
        "post": [{"text": "โพสต์"}],
        "popup": [{"text": "อนุญาต"}],
    },
}
STEPS = [
    {"do": "start_app", "wait": 0},
    {"do": "tap", "target": "popup", "optional": True},
    {"do": "tap", "target": "btn"},
    {"do": "type", "target": "field", "text": "{caption}"},
    {"do": "tap", "target": "add", "when": "product"},
    {"do": "type", "target": "field", "text": "{product}", "when": "product"},
    {"do": "post", "target": "post"},
    {"do": "back"},
]
ALL_VISIBLE = [{"text": "ถัดไป"}, {"className": "android.widget.EditText"}, {"text": "เพิ่มสินค้า"}, {"text": "โพสต์"}]


def test_full_flow_with_product():
    dev = FakeDevice(ALL_VISIBLE)
    out = runner(dev, CFG).run(STEPS, {"caption": "สวัสดี #a", "product": "พัดลม"})
    assert "skip:tap:optional" in out
    typed = [x[1] for x in dev.log if x[0] == "type"]
    assert typed == ["สวัสดี #a", "พัดลม"]
    assert ("click", {"text": "โพสต์"}) in dev.log


def test_flow_skips_product_steps_when_empty():
    dev = FakeDevice(ALL_VISIBLE)
    out = runner(dev, CFG).run(STEPS, {"caption": "x", "product": ""})
    assert "skip:tap:when-product" in out
    assert ("click", {"text": "เพิ่มสินค้า"}) not in dev.log


def test_dry_run_stops_before_post():
    dev = FakeDevice(ALL_VISIBLE)
    out = runner(dev, CFG, dry=True).run(STEPS, {"caption": "x", "product": "p"})
    assert out[-1] == "post:dry-run"
    assert ("click", {"text": "โพสต์"}) not in dev.log
    assert ("press", "back") not in dev.log


def test_missing_required_target_reports_step():
    dev = FakeDevice([])
    with pytest.raises(StepFailed) as e:
        runner(dev, CFG).run(STEPS, {"caption": "x"})
    assert "ขั้นที่ 3" in str(e.value)


def test_shipped_config_is_valid():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    known = {"start_app", "tap", "wait", "wait_gone", "type", "sleep", "back", "key", "swipe_up", "post", "toggle", "pick_product"}
    for step in cfg["flow"]:
        assert step["do"] in known, step
        if "target" in step:
            assert step["target"] in cfg["targets"], step
    assert sum(1 for s in cfg["flow"] if s["do"] == "post") == 1


def test_summarize_hierarchy():
    xml = ('<hierarchy><node text="โพสต์" content-desc="" resource-id="com.shopee.th:id/post" '
           'clickable="true" bounds="[0,0][10,10]"/><node text="" content-desc="" resource-id=""/></hierarchy>')
    lines = summarize_hierarchy(xml)
    assert len(lines) == 1 and 'text="โพสต์"' in lines[0] and lines[0].startswith("👆")


# ---------- สวิตช์ป้ายกำกับ AI ----------
from PIL import Image  # noqa: E402

from shopee_auto.jobs import parse_bool  # noqa: E402

W, H = 900, 2000
LABEL = {"textContains": "ป้ายกำกับ AI"}
LABEL_BOUNDS = {"left": 40, "top": 1080, "right": 600, "bottom": 1125}
SWITCH_BOX = (750, 1165, 855, 1225)  # ตำแหน่งสวิตช์ตามภาพหน้าจอจริง


class SwitchDevice(FakeDevice):
    """จอจำลอง: หัวข้อป้ายกำกับ AI เป็นข้อความธรรมดา สวิตช์เป็นภาพ (อ่านได้จากสีเท่านั้น)"""

    def __init__(self, on: bool):
        super().__init__(visible=[LABEL])
        self.on = on

    def __call__(self, **kw):
        sel = FakeSel(self, kw)
        sel.info = {"checkable": False, "checked": False, "bounds": LABEL_BOUNDS}
        return sel

    def screenshot(self, *a, **k):
        img = Image.new("RGB", (W, H), (255, 255, 255))
        color = (76, 200, 90) if self.on else (225, 225, 228)
        l, t, r, b = SWITCH_BOX
        for x in range(l, r):
            for y in range(t, b):
                img.putpixel((x, y), color)
        return img

    def click(self, x, y):
        super().click(x, y)
        l, t, r, b = SWITCH_BOX
        if l <= x <= r and t <= y <= b:
            self.on = not self.on


@pytest.mark.parametrize("start,want,clicks", [(True, True, 0), (False, True, 1), (True, False, 1), (False, False, 0)])
def test_ai_switch_by_color(start, want, clicks, monkeypatch):
    monkeypatch.setattr("shopee_auto.device.time.sleep", lambda s: None)
    dev = SwitchDevice(on=start)
    Phone(dev).set_toggle([LABEL], want, timeout=0)
    assert dev.on is want
    assert sum(1 for x in dev.log if x[0] == "click_xy") == clicks


def test_ai_switch_checkable_widget(monkeypatch):
    monkeypatch.setattr("shopee_auto.device.time.sleep", lambda s: None)
    dev = FakeDevice([{"className": "android.widget.Switch"}])
    state = {"checked": True}

    class Sel(FakeSel):
        @property
        def info(self):
            return {"checkable": True, "checked": state["checked"], "bounds": {}}

        def click(self):
            state["checked"] = not state["checked"]

    dev.__class__ = type("D", (FakeDevice,), {"__call__": lambda self, **kw: Sel(self, kw)})
    assert Phone(dev).set_toggle([{"className": "android.widget.Switch"}], True, timeout=0) == "already"
    assert Phone(dev).set_toggle([{"className": "android.widget.Switch"}], False, timeout=0) == "toggled"
    assert state["checked"] is False


def test_ai_content_vars():
    assert parse_bool("ใช่") and not parse_bool("no", True) and parse_bool("", True)
    assert Job(row=2, video="a", ai_content="").as_template_vars(ai_default=True)["ai_content"] == "yes"
    assert Job(row=2, video="a", ai_content="no").as_template_vars(ai_default=True)["ai_content"] == ""


def test_flow_toggle_step_turns_ai_off_when_no(monkeypatch):
    monkeypatch.setattr("shopee_auto.device.time.sleep", lambda s: None)
    dev = SwitchDevice(on=True)
    cfg = {"settings": {"step_delay": 0, "default_timeout": 0}, "targets": {"ai": [LABEL]}}
    steps = [{"do": "toggle", "target": "ai", "value": "{ai_content}"}]
    runner(dev, cfg).run(steps, Job(row=2, video="a", ai_content="no").as_template_vars())
    assert dev.on is False
    runner(dev, cfg).run(steps, Job(row=2, video="a").as_template_vars(ai_default=True))
    assert dev.on is True


def test_pacing_helpers():
    from datetime import datetime

    from shopee_auto.jobs import duplicate_videos, in_active_hours, posted_today

    now = datetime(2026, 12, 15, 10, 0)
    jobs = [Job(row=2, video="a.mp4", status="done", posted_at="2026-12-15 09:10:00"),
            Job(row=3, video="b.mp4", status="done", posted_at="2026-12-14 20:00:00"),
            Job(row=4, video="videos/A.mp4")]
    assert posted_today(jobs, now) == 1
    assert duplicate_videos(jobs) == {"a.mp4": [2, 4]}
    assert in_active_hours([9, 22], now) and not in_active_hours([9, 22], datetime(2026, 12, 15, 23, 30))
    assert in_active_hours([22, 2], datetime(2026, 12, 15, 1, 0)) and in_active_hours([], now)


# ---------- ถอดมือถือ ----------
class AlivePhone:
    def __init__(self, ok):
        self.ok = ok

    def alive(self):
        return self.ok


def test_wait_for_phone_waits_until_replugged():
    from shopee_auto.cli import wait_for_phone

    attempts = iter([RuntimeError("no device"), AlivePhone(False), AlivePhone(True)])

    def fake_connect(cfg):
        a = next(attempts)
        if isinstance(a, Exception):
            raise a
        return a

    cfg = {"settings": {"reconnect_wait_minutes": 10, "reconnect_settle_seconds": 0}}
    p = wait_for_phone(cfg, AlivePhone(False), sleep=lambda s: None, connect_fn=fake_connect)
    assert p is not None and p.alive()


def test_check_status_is_not_reposted():
    assert not Job(row=2, video="a", status="check: สายหลุดหลังกดโพสต์").is_pending
    assert Job(row=2, video="a", status="error: x").is_pending


# ---------- สลับสินค้า ----------
def test_rotate_alternates_products():
    from shopee_auto.jobs import rotate_by_product

    jobs = [Job(row=i, video=f"{p}{i}.mp4", product=p) for i, p in enumerate("AAABBC", 2)]
    order = [j.product for j in rotate_by_product(jobs)]
    assert order == ["A", "B", "C", "A", "B", "A"]


def test_rotate_starts_with_least_recent_and_respects_daily_cap():
    from datetime import datetime

    from shopee_auto.jobs import rotate_by_product

    now = datetime(2026, 12, 15, 12)
    jobs = [Job(row=2, video="a0", product="A", status="done", posted_at="2026-12-15 09:00:00"),
            Job(row=3, video="b0", product="B", status="done", posted_at="2026-12-14 09:00:00"),
            Job(row=4, video="a1", product="A"), Job(row=5, video="a2", product="A"),
            Job(row=6, video="b1", product="B"), Job(row=7, video="b2", product="B"),
            Job(row=8, video="c1", product="C")]
    assert [j.video for j in rotate_by_product(jobs, 0, now)] == ["c1", "b1", "a1", "b2", "a2"]
    # วันละ 1 คลิปต่อสินค้า: A ลงไปแล้ววันนี้ -> ไม่มี A
    assert [j.video for j in rotate_by_product(jobs, 1, now)] == ["c1", "b1"]


def test_build_from_folders(tmp_path):
    from shopee_auto.jobs import build_from_folders

    fan = tmp_path / "พัดลมพกพา"
    fan.mkdir()
    for n in ("1.mp4", "2.mp4", "3.mp4", "note.txt"):
        (fan / n).write_bytes(b"x")
    (fan / "captions.txt").write_text("แคปชัน ก\nแคปชัน ข\n", encoding="utf-8")
    (fan / "hashtags.txt").write_text("#พัดลม #ของใช้\n", encoding="utf-8")
    bag = tmp_path / "bag"
    bag.mkdir()
    (bag / "x.MOV").write_bytes(b"x")
    (bag / "product.txt").write_text("กระเป๋าสะพายข้าง ผ้าแคนวาส\n", encoding="utf-8")
    (bag / "ai.txt").write_text("no", encoding="utf-8")

    existing = [Job(row=2, video="พัดลมพกพา/1.mp4", product="พัดลมพกพา", caption="แคปชัน ก")]
    added = build_from_folders(tmp_path, existing)
    assert [j.video for j in added] == ["bag/x.MOV", "พัดลมพกพา/2.mp4", "พัดลมพกพา/3.mp4"]
    assert added[0].product == "กระเป๋าสะพายข้าง ผ้าแคนวาส" and added[0].ai_content == "no"
    assert [j.caption for j in added[1:]] == ["แคปชัน ข", "แคปชัน ก"]  # วนแคปชัน ไม่ซ้ำกับคลิปก่อน
    assert added[1].hashtags == "#พัดลม #ของใช้"
    assert len({j.row for j in existing + added}) == 4


# ---------- สินค้าต้องตรงคลิป ----------
from shopee_auto.match import filename_matches_product, find_product_add_button, keywords  # noqa: E402

# จำลองหน้า "เพิ่มสินค้า" ตามภาพหน้าจอจริง
RESULTS_XML = """<hierarchy>
<node text="ค้นหาสินค้า" bounds="[40,232][860,318]"/>
<node text="ASICS Novablast 6 Wide รองเท้าวิ่งผู้ชาย" bounds="[268,558][860,600]"/>
<node text="ค่าคอมสูงสุด 5%" bounds="[268,645][490,685]"/>
<node text="฿5,500" bounds="[268,730][380,770]"/>
<node text="เพิ่ม" bounds="[636,706][868,773]"/>
<node text="iMI พาวเวอร์แบงค์มินิ 20000mAh มีสายชาร์จในตัว" bounds="[268,812][860,890]"/>
<node text="เพิ่ม" bounds="[636,960][868,1027]"/>
<node text="GENIO LAMODE กางเกงขายาวผู้ชาย ทรงตรง" bounds="[268,1066][860,1145]"/>
<node text="เพิ่ม" bounds="[636,1214][868,1281]"/>
</hierarchy>"""


def test_picks_add_button_of_matching_row_only():
    title, pt = find_product_add_button(RESULTS_XML, keywords("ASICS Novablast 6"))
    assert title.startswith("ASICS") and pt == (752, 739)
    title, pt = find_product_add_button(RESULTS_XML, keywords("", "GENIO กางเกง"))
    assert pt == (752, 1247)


def test_no_match_means_no_tap():
    assert find_product_add_button(RESULTS_XML, keywords("ASICS Novablast 5")) == (None, None)
    assert find_product_add_button(RESULTS_XML, keywords("แก้วเก็บความเย็น")) == (None, None)


def test_pick_product_step_fails_closed_and_never_posts(monkeypatch):
    monkeypatch.setattr("shopee_auto.device.time.sleep", lambda s: None)
    dev = FakeDevice([{"text": "โพสต์"}])
    dev.dump_hierarchy = lambda *a, **k: RESULTS_XML
    dev.swipe_ext = lambda *a, **k: None
    cfg = {"settings": {"step_delay": 0, "default_timeout": 0}, "targets": {"post": [{"text": "โพสต์"}]}}
    steps = [{"do": "pick_product", "when": "product"}, {"do": "post", "target": "post"}]
    with pytest.raises(StepFailed):
        runner(dev, cfg).run(steps, {"product": "แก้วเก็บความเย็น"})
    assert dev.log == []  # ไม่กดอะไรเลย ไม่โพสต์
    runner(dev, cfg).run(steps, {"product": "ASICS Novablast 6"})
    assert dev.log[0] == ("click_xy", (752, 739)) and ("click", {"text": "โพสต์"}) in dev.log


def test_filename_must_fit_product():
    assert filename_matches_product("ASICS_01.mp4", "ASICS Novablast 6")
    assert filename_matches_product("ASICS_Novablast6/ASICS_03.mp4", "ASICS Novablast 6 Wide")
    assert filename_matches_product("แก้ว_01.mp4", "แก้วเก็บความเย็น 30oz")
    assert not filename_matches_product("แก้ว_01.mp4", "ASICS Novablast 6")
    assert not filename_matches_product("ASICS_02.mp4", "แก้วเก็บความเย็น")
    assert filename_matches_product("01.mp4", "อะไรก็ได้")  # ไม่มีชื่อให้เทียบ
