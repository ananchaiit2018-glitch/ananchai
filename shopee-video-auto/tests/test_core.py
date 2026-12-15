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
    known = {"start_app", "tap", "wait", "wait_gone", "type", "sleep", "back", "key", "swipe_up", "post"}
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
