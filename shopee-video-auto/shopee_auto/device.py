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
                sel = self.d(**c)
                if sel.exists:
                    return c, sel
            if time.time() >= deadline:
                break
            time.sleep(0.5)
        if coord_cands:
            return coord_cands[0], None
        raise TargetNotFound(f"หาไม่เจอบนจอ: {cands}")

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

    # ---------- ดีบัก ----------
    def snapshot(self, folder: Path, name: str) -> tuple[Path, Path]:
        folder.mkdir(parents=True, exist_ok=True)
        img = folder / f"{name}.png"
        xml = folder / f"{name}.xml"
        self.d.screenshot(str(img))
        xml.write_text(self.d.dump_hierarchy(pretty=True), encoding="utf-8")
        return img, xml
