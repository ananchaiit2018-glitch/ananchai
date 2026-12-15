"""ตัวรันขั้นตอน (flow) ตามที่เขียนไว้ใน config.yaml

แต่ละขั้นตอนมี do: เป็นคำสั่ง
  start_app                 เปิดแอป Shopee ใหม่ (ปิดของเก่าก่อน)
  tap        target         แตะปุ่ม (scroll: 3 = ปัดหาได้ 3 ครั้ง)
  pick_product              กด "เพิ่ม" เฉพาะสินค้าที่ชื่อตรงกับ product/product_match (ไม่เจอ = ยกเลิก ไม่โพสต์)
  toggle     target, value  ตั้งสวิตช์/ช่องติ๊กให้ "เปิด" เมื่อ value ไม่ว่าง เช่น value: "{ai_content}"
                            (อ่านสถานะปัจจุบันก่อน ไม่กดซ้ำจนหลุดติ๊ก)
  wait       target         รอจนเห็นองค์ประกอบ
  wait_gone  target         รอจนองค์ประกอบหายไป (เช่น แถบกำลังอัปโหลด)
  type       target, text   แตะช่องแล้วพิมพ์ข้อความ ใช้ {caption} {product} {video} ได้
  sleep      seconds        หยุดรอ
  back                      กดย้อนกลับ
  key        key            กดปุ่มคีย์บอร์ด เช่น enter, search, back
  swipe_up                  ปัดขึ้น
  post       target         กดโพสต์ (ข้ามเมื่อรันแบบ --dry-run)

ตัวเลือกเพิ่มต่อขั้นตอน:
  optional: true     ไม่เจอก็ข้ามไป ไม่ถือว่าผิดพลาด
  when: product      ทำเฉพาะเมื่อคิวงานนั้นมีค่า product (หรือชื่อคอลัมน์อื่น)
  timeout: 15        วินาทีที่รอหา (ค่าเริ่มต้นจาก settings.default_timeout)
  name: "..."        ชื่อขั้นตอนไว้ดูใน log
"""
from __future__ import annotations

import logging
import random
import time

from .device import Phone, TargetNotFound

log = logging.getLogger("shopee_auto")


class StepFailed(RuntimeError):
    def __init__(self, index: int, step: dict, cause: Exception):
        self.index, self.step, self.cause = index, step, cause
        label = step.get("name") or f"{step.get('do')} {step.get('target', '')}".strip()
        super().__init__(f"ขั้นที่ {index + 1} ({label}): {cause}")


class _SafeVars(dict):
    def __missing__(self, key):
        return ""


class FlowRunner:
    def __init__(self, phone: Phone, config: dict, dry_run: bool = False, sleep=time.sleep):
        self.phone = phone
        self.cfg = config
        self.targets: dict = config.get("targets", {}) or {}
        s = config.get("settings", {}) or {}
        self.package = s.get("package", "com.shopee.th")
        self.default_timeout = float(s.get("default_timeout", 12))
        self.step_delay = s.get("step_delay", [0.6, 1.4])
        self.dry_run = dry_run
        self.post_tapped = False  # กดโพสต์ไปแล้วหรือยัง (ใช้ตัดสินว่าสายหลุดก่อน/หลังโพสต์)
        self._sleep = sleep

    def _target(self, step: dict):
        t = step.get("target")
        if isinstance(t, str):
            if t not in self.targets:
                raise KeyError(f"ไม่มี target ชื่อ '{t}' ในส่วน targets ของ config")
            return self.targets[t]
        return t

    def _human_pause(self):
        lo, hi = (self.step_delay if isinstance(self.step_delay, (list, tuple)) else (self.step_delay, self.step_delay))
        self._sleep(random.uniform(float(lo), float(hi)))

    def run(self, steps: list[dict], variables: dict) -> list[str]:
        """รันทุกขั้นตอน คืนรายการสิ่งที่ทำ (ไว้แสดงผล/ทดสอบ)"""
        done: list[str] = []
        self.post_tapped = False
        vars_ = _SafeVars(variables)
        for i, step in enumerate(steps):
            action = step.get("do")
            cond = step.get("when")
            if cond and not str(vars_.get(cond, "")).strip():
                done.append(f"skip:{action}:when-{cond}")
                continue
            timeout = float(step.get("timeout", self.default_timeout))
            if action == "post" and self.dry_run:
                log.warning("DRY-RUN: หยุดก่อนกดโพสต์ (ตรวจหน้าจอมือถือได้เลย)")
                done.append("post:dry-run")
                break
            try:
                done.append(self._do(action, step, vars_, timeout))
            except TargetNotFound as e:
                if step.get("optional"):
                    log.info("ข้าม (optional) %s: %s", action, step.get("target"))
                    done.append(f"skip:{action}:optional")
                    continue
                raise StepFailed(i, step, e) from e
            except Exception as e:  # noqa: BLE001
                raise StepFailed(i, step, e) from e
            self._human_pause()
        return done

    def _do(self, action: str, step: dict, vars_: dict, timeout: float) -> str:
        p = self.phone
        if action == "start_app":
            p.start_app(self.package, stop=step.get("stop", True))
            self._sleep(float(step.get("wait", 6)))
        elif action == "tap":
            scrolls = int(step.get("scroll", 0))
            if scrolls:
                c, sel = p.find_scrolling(self._target(step), timeout, scrolls)
                sel.click() if sel is not None else p.d.click(*c["coords"])
            else:
                p.tap(self._target(step), timeout)
        elif action == "pick_product":
            from .match import keywords

            words = keywords(vars_.get("product", ""), vars_.get("product_match", ""))
            if not words:
                raise TargetNotFound("ไม่ได้ระบุสินค้า")
            title = p.add_matching_product(words, int(step.get("scroll", 2)))
            vars_["picked_product"] = title
        elif action == "toggle":
            want = str(step.get("value", "yes")).format_map(vars_).strip().lower() not in ("", "0", "no", "false")
            result = p.set_toggle(self._target(step), want, timeout, int(step.get("scroll", 0)))
            log.info("สวิตช์ %s -> %s (%s)", step.get("target"), "เปิด" if want else "ปิด", result)
        elif action == "wait":
            p.find(self._target(step), timeout)
        elif action == "wait_gone":
            deadline = time.time() + timeout
            while p.exists(self._target(step)):
                if time.time() > deadline:
                    raise TargetNotFound(f"รอเกิน {timeout:.0f} วินาทีแล้วยังไม่หาย: {step.get('target')}")
                self._sleep(2)
        elif action == "type":
            text = str(step.get("text", "")).format_map(vars_)
            p.type_text(text, self._target(step), timeout, clear=step.get("clear", True))
            if step.get("hide_keyboard", False):
                p.press("back")
        elif action == "sleep":
            self._sleep(float(step.get("seconds", 1)))
        elif action == "back":
            p.press("back")
        elif action == "key":
            p.press(str(step.get("key", "enter")))
        elif action == "swipe_up":
            p.swipe_up()
        elif action == "post":
            p.tap(self._target(step), timeout)
            self.post_tapped = True
        else:
            raise ValueError(f"ไม่รู้จักคำสั่ง do: {action}")
        return f"{action}:{step.get('target', '')}".rstrip(":")
