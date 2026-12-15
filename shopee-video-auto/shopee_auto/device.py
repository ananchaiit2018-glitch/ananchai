"""ตัวควบคุมโทรศัพท์ (Android ผ่าน ADB + uiautomator2)

target ใน config.yaml คือ "รายการตัวเลือก" ลองทีละตัวจนเจอ เช่น
  create_button:
    - {text: "สร้าง"}
    - {descriptionContains: "Create"}
    - {resourceIdMatches: ".*btn_create.*"}
    - {coords: [0.5, 0.93]}      # สำรองสุดท้าย: แตะตำแหน่ง (สัดส่วนจอ 0-1)
ตัวเลือกที่ไม่ใช่ coords จะส่งตรงให้ uiautomator2 เช่น d(text="สร้าง")
"""
from __future__ import annotations

import logging
import posixpath
import time
from pathlib import Path

log = logging.getLogger("shopee_auto")


class TargetNotFound(RuntimeError):
    pass


def _norm_candidates(target) -> list[dict]:
    if target is None:
        return []
    if isinstance(target, dict):
        return [target]
    return list(target)


class Phone:
    def __init__(self, d, remote_dir: str = "/sdcard/DCIM/ShopeeAuto"):
        self.d = d
        self.remote_dir = remote_dir

    @classmethod
    def connect(cls, serial: str | None = None, **kw) -> "Phone":
        import uiautomator2 as u2  # import ตอนใช้จริง เทสต์จะได้ไม่ต้องมีมือถือ

        d = u2.connect(serial) if serial else u2.connect()
        return cls(d, **kw)

    # ---------- ข้อมูลเครื่อง ----------
    def info(self) -> dict:
        i = self.d.info
        di = getattr(self.d, "device_info", {}) or {}
        return {
            "model": di.get("model"),
            "android": di.get("version"),
            "serial": di.get("serial"),
            "screen": f"{i.get('displayWidth')}x{i.get('displayHeight')}",
            "screen_on": i.get("screenOn"),
        }

    def alive(self) -> bool:
        """มือถือยังต่ออยู่และสั่งงานได้ไหม (ถอดสาย/ปิดดีบัก = False)"""
        try:
            return "ok" in self.d.shell("echo ok", timeout=8).output
        except Exception:  # noqa: BLE001
            return False

    def is_installed(self, package: str) -> bool:
        out = self.d.shell(f"pm list packages {package}").output
        return f"package:{package}" in out.split()

    # ---------- ไฟล์วีดีโอ ----------
    def push_video(self, local: Path) -> str:
        if not local.is_file():
            raise FileNotFoundError(f"ไม่พบไฟล์วีดีโอ: {local}")
        remote = posixpath.join(self.remote_dir, local.name)
        self.d.shell(f"mkdir -p '{self.remote_dir}'")
        log.info("ส่งไฟล์ %s -> %s", local.name, remote)
        self.d.push(str(local), remote)
        # ตั้งเวลาไฟล์เป็นปัจจุบัน -> ขึ้นเป็นคลิปล่าสุดในแกลเลอรี
        self.d.shell(f"touch '{remote}'")
        self.scan_media(remote)
        return remote

    def scan_media(self, remote: str) -> None:
        # Android 10 ลงไป
        self.d.shell(f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d 'file://{remote}'")
        # Android 11+
        self.d.shell("content call --method scan_volume --uri content://media --arg external_primary")
        time.sleep(2)

    def delete_remote(self, remote: str) -> None:
        self.d.shell(f"rm -f '{remote}'")
        self.scan_media(remote)

    # ---------- หา/แตะ องค์ประกอบบนจอ ----------
    def find(self, target, timeout: float = 10.0):
        """คืน (candidate, selector) ตัวแรกที่เจอ; coords ถือว่าเจอเสมอ (ใช้เป็นตัวสำรองท้ายสุด)"""
        cands = _norm_candidates(target)
        if not cands:
            raise TargetNotFound("ไม่ได้กำหนดตัวเลือก (target ว่าง)")
        ui_cands = [c for c in cands if "coords" not in c]
        coord_cands = [c for c in cands if "coords" in c]
        deadline = time.time() + timeout
        while True:
            for c in ui_cands:
                sel = self._select(c)
                if sel is not None and sel.exists:
                    return c, sel
            if time.time() >= deadline:
                break
            time.sleep(0.5)
        if coord_cands:
            return coord_cands[0], None
        raise TargetNotFound(f"หาไม่เจอบนจอ: {cands}")

    def _select(self, c: dict):
        """รองรับการหาสวิตช์ที่อยู่ข้างข้อความ เช่น
        {textContains: "AI", right: {className: "android.widget.Switch"}}
        {textContains: "AI", sibling: {checkable: true}}"""
        base = {k: v for k, v in c.items() if k not in ("right", "sibling", "child")}
        sel = self.d(**base)
        for rel in ("right", "sibling", "child"):
            if rel in c:
                if not sel.exists:
                    return None
                sel = getattr(sel, rel)(**c[rel])
        return sel

    def find_scrolling(self, target, timeout: float, scrolls: int):
        """หา ถ้าไม่เจอให้ปัดหน้าจอขึ้นแล้วหาใหม่ (สูงสุด scrolls ครั้ง)"""
        ui_only = [c for c in _norm_candidates(target) if "coords" not in c]
        for _ in range(scrolls):
            try:
                return self.find(ui_only, timeout)
            except TargetNotFound:
                self.swipe_up()
                time.sleep(1)
        return self.find(target, timeout)

    # ---------- สวิตช์ / ช่องติ๊ก ----------
    @staticmethod
    def _is_green(px) -> bool:
        r, g, b = px[:3]
        return g > 140 and g - r > 50 and g - b > 40

    @staticmethod
    def _is_switch_grey(px) -> bool:
        r, g, b = px[:3]
        return 195 <= min(r, g, b) and max(r, g, b) <= 238 and max(r, g, b) - min(r, g, b) < 14

    def _switch_area(self, bounds: dict, size) -> tuple[int, int, int, int]:
        """พื้นที่ที่น่าจะเป็นสวิตช์: ถ้า element แคบ (ตัวสวิตช์เอง) ใช้ขอบเขตของมัน
        ถ้ากว้าง (เป็นข้อความหัวข้อ) ใช้ฝั่งขวาของจอในระดับเดียวกับหัวข้อ"""
        w, h = size
        l, t, r, b = bounds["left"], bounds["top"], bounds["right"], bounds["bottom"]
        if r - l < w * 0.3:
            return l, t, r, b
        return int(w * 0.78), max(0, int(t - h * 0.02)), int(w * 0.99), min(h, int(b + h * 0.08))

    def _read_switch_pixels(self, bounds: dict):
        """คืน (เปิดอยู่?, จุดกลางสวิตช์) จากสีบนจอ: เขียว = เปิด, เทา = ปิด"""
        img = self.d.screenshot()
        img = img.convert("RGB")
        l, t, r, b = self._switch_area(bounds, img.size)
        green, grey = [], []
        for y in range(t, b, 3):
            for x in range(l, r, 3):
                px = img.getpixel((x, y))
                if self._is_green(px):
                    green.append((x, y))
                elif self._is_switch_grey(px):
                    grey.append((x, y))
        pts = green if len(green) >= 20 else grey
        if len(pts) < 20:
            return None, None
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        center = ((min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2)
        return len(green) >= 20, center

    def toggle_state(self, sel) -> tuple[bool | None, tuple | None]:
        """อ่านสถานะ: ใช้ค่า checked จากระบบถ้า element กดติ๊กได้จริง ไม่งั้นดูจากสี"""
        info = sel.info
        if info.get("checkable"):
            return bool(info.get("checked")), None
        return self._read_switch_pixels(info["bounds"])

    def set_toggle(self, target, want: bool, timeout: float = 10.0, scrolls: int = 0) -> str:
        """ทำให้สวิตช์/ช่องติ๊กอยู่ในสถานะ want (อ่านสถานะก่อน จะไม่กดจนหลุดติ๊ก)"""
        c, sel = self.find_scrolling(target, timeout, scrolls) if scrolls else self.find(target, timeout)
        if sel is None:
            raise TargetNotFound("สวิตช์ต้องระบุด้วยข้อความ/ไอดี ไม่ใช่พิกัด (ต้องอ่านสถานะได้)")
        state, point = self.toggle_state(sel)
        if state is None:
            raise TargetNotFound("อ่านสถานะสวิตช์ไม่ได้ (ไม่กดเพื่อกันปิดผิด) ใช้ inspect ตรวจตัวเลือก")
        if state == want:
            return "already"
        if point:
            self.d.click(*point)
        else:
            sel.click()
        time.sleep(1.0)
        after, _ = self.toggle_state(sel)
        if after is not None and after != want:
            raise TargetNotFound(f"กดแล้วสถานะไม่เปลี่ยน (ต้องการ {'เปิด' if want else 'ปิด'})")
        return "toggled"

    def exists(self, target, timeout: float = 0) -> bool:
        try:
            c, sel = self.find([c for c in _norm_candidates(target) if "coords" not in c], timeout)
            return True
        except TargetNotFound:
            return False

    def tap(self, target, timeout: float = 10.0) -> dict:
        c, sel = self.find(target, timeout)
        if sel is None:
            x, y = c["coords"]
            log.debug("แตะพิกัด %s,%s", x, y)
            self.d.click(x, y)
        else:
            log.debug("แตะ %s", c)
            sel.click()
        return c

    def type_text(self, text: str, field=None, timeout: float = 10.0, clear: bool = True) -> None:
        """พิมพ์ข้อความ (รองรับภาษาไทย/อีโมจิ ผ่านคีย์บอร์ดของ uiautomator2)"""
        if field:
            self.tap(field, timeout)
            time.sleep(0.6)
        self.d.send_keys(text, clear=clear)

    def press(self, key: str) -> None:
        self.d.press(key)

    def start_app(self, package: str, stop: bool = True) -> None:
        self.d.app_start(package, stop=stop)

    def swipe_up(self) -> None:
        self.d.swipe_ext("up", scale=0.6)

    # ---------- เลือกสินค้าให้ตรง ----------
    def add_matching_product(self, words: list[str], scrolls: int = 2) -> str:
        from .match import find_product_add_button

        for attempt in range(scrolls + 1):
            title, point = find_product_add_button(self.d.dump_hierarchy(), words)
            if point:
                log.info("พบสินค้าตรง: %s", title)
                self.d.click(*point)
                return title
            if attempt < scrolls:
                self.swipe_up()
                time.sleep(1.5)
        raise TargetNotFound(f"ไม่พบสินค้าที่ชื่อมีคำ {words} ในผลค้นหา — ยกเลิก ไม่โพสต์ (กันติดสินค้าผิด)")

    # ---------- ดีบัก ----------
    def snapshot(self, folder: Path, name: str) -> tuple[Path, Path]:
        folder.mkdir(parents=True, exist_ok=True)
        img = folder / f"{name}.png"
        xml = folder / f"{name}.xml"
        self.d.screenshot(str(img))
        xml.write_text(self.d.dump_hierarchy(pretty=True), encoding="utf-8")
        return img, xml
