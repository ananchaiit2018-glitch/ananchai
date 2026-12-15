"""คำสั่งหลัก

  python -m shopee_auto build              สร้างคิวจากโฟลเดอร์ videos/<ชื่อสินค้า>/
  python -m shopee_auto plan               ดูลำดับการลง (สลับสินค้า)
  python -m shopee_auto check              ตรวจการเชื่อมต่อมือถือ แอป Shopee และไฟล์คิว
  python -m shopee_auto inspect [ชื่อ]      ถ่ายจอ + ดึงรายการปุ่มบนหน้าจอปัจจุบัน (ไว้ปรับ config)
  python -m shopee_auto run --dry-run      ทดลองทำทุกขั้น แต่หยุดก่อนกดโพสต์
  python -m shopee_auto run                ลงคลิปจริงตามคิว
"""
from __future__ import annotations

import argparse
import logging
import random
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import yaml

from .device import Phone
from .flow import FlowRunner
from .match import filename_matches_product
from .jobs import (build_from_folders, duplicate_videos, in_active_hours, load_jobs, mark,
                   posted_today, rotate_by_product, save_jobs)

log = logging.getLogger("shopee_auto")
ROOT = Path(__file__).resolve().parent.parent


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(log_dir: Path, verbose: bool) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S")
    root = logging.getLogger("shopee_auto")
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = logging.FileHandler(log_dir / f"run-{datetime.now():%Y%m%d}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    root.handlers[:] = [sh, fh]


def connect(cfg: dict) -> Phone:
    s = cfg.get("settings", {})
    return Phone.connect(s.get("device_serial") or None, remote_dir=s.get("remote_dir", "/sdcard/DCIM/ShopeeAuto"))


def wait_for_phone(cfg: dict, phone: Phone | None, sleep=time.sleep, connect_fn=None) -> Phone | None:
    """ถ้ามือถือถูกถอด รอจนเสียบกลับ (สูงสุด settings.reconnect_wait_minutes) คืน Phone ที่ใช้ได้ หรือ None"""
    s = cfg.get("settings", {})
    connect_fn = connect_fn or connect
    if phone is not None and phone.alive():
        return phone
    minutes = float(s.get("reconnect_wait_minutes", 120))
    log.warning("📱 มือถือไม่ได้เชื่อมต่อ (ถอดสาย?) รอให้เสียบกลับภายใน %.0f นาที ... ระบบจะทำต่อเอง", minutes)
    deadline = time.time() + minutes * 60
    while time.time() < deadline:
        sleep(15)
        try:
            p = connect_fn(cfg)
            if p.alive():
                settle = float(s.get("reconnect_settle_seconds", 20))
                log.info("📱 เสียบกลับแล้ว รอ %.0f วินาทีให้เครื่องพร้อม แล้วทำต่อ", settle)
                sleep(settle)
                return p
        except Exception:  # noqa: BLE001
            pass
    log.error("รอมือถือนานเกินกำหนด หยุดทำงาน (รันใหม่เมื่อพร้อม คลิปที่ยังไม่ลงจะอยู่ในคิวเหมือนเดิม)")
    return None


# ---------------- check ----------------
def cmd_check(args, cfg) -> int:
    s = cfg.get("settings", {})
    ok = True
    jobs_path = Path(args.jobs)
    if jobs_path.exists():
        jobs = load_jobs(jobs_path)
        pending = [j for j in jobs if j.is_pending]
        print(f"[คิว] {jobs_path.name}: ทั้งหมด {len(jobs)} รายการ, รอลง {len(pending)}")
        for j in pending:
            vp = j.video_path(ROOT / s.get("videos_dir", "videos"))
            if not vp.is_file():
                ok = False
                print(f"  ✗ แถว {j.row}: ไม่พบไฟล์ {vp}")
            elif not j.product.strip():
                print(f"  ! แถว {j.row}: ไม่ได้ใส่สินค้า (จะลงคลิปโดยไม่ติดสินค้า)")
            elif not filename_matches_product(j.video, j.product, j.product_match):
                ok = ok and not s.get("block_mismatched_filename", True)
                print(f"  ✗ แถว {j.row}: ชื่อไฟล์ {j.video} ดูไม่ตรงกับสินค้า '{j.product}' — ตรวจว่าใส่สินค้าถูกคลิป")
        for name, rows in duplicate_videos(jobs).items():
            print(f"  ! วีดีโอ {name} อยู่ในคิวซ้ำ (แถว {rows}) — การลงคลิปซ้ำเสี่ยงโดนลดการมองเห็น/ระงับ")
        print(f"[ความถี่] วันนี้ลงไปแล้ว {posted_today(jobs)}/{s.get('daily_limit', 0) or 'ไม่จำกัด'} คลิป, "
              f"ช่วงเวลาที่ลง {s.get('active_hours') or 'ตลอดวัน'}")
    else:
        ok = False
        print(f"[คิว] ไม่พบไฟล์ {jobs_path}")

    try:
        phone = connect(cfg)
        print("[มือถือ]", phone.info())
        pkg = s.get("package", "com.shopee.th")
        if phone.is_installed(pkg):
            print(f"[แอป] พบ {pkg}")
        else:
            ok = False
            print(f"[แอป] ✗ ไม่พบ {pkg} ในเครื่อง (ตรวจ settings.package)")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"[มือถือ] ✗ เชื่อมต่อไม่ได้: {e}")
        print("  - เปิด 'ตัวเลือกสำหรับนักพัฒนา' > 'การแก้ไขข้อบกพร่อง USB' แล้วกดอนุญาตบนมือถือ")
        print("  - ลองคำสั่ง: adb devices  (ต้องเห็นสถานะ device)")
    print("พร้อมใช้งาน ✓" if ok else "ยังมีสิ่งที่ต้องแก้ ✗")
    return 0 if ok else 1


# ---------------- inspect ----------------
def summarize_hierarchy(xml_text: str) -> list[str]:
    lines = []
    for n in ET.fromstring(xml_text).iter("node"):
        text = n.get("text", "").strip()
        desc = n.get("content-desc", "").strip()
        rid = n.get("resource-id", "").strip()
        if not (text or desc or rid):
            continue
        flag = "👆" if n.get("clickable") == "true" else "  "
        bits = []
        if text:
            bits.append(f'text="{text[:40]}"')
        if desc:
            bits.append(f'description="{desc[:40]}"')
        if rid:
            bits.append(f'resourceId="{rid}"')
        lines.append(f"{flag} {' '.join(bits)}  {n.get('bounds', '')}")
    return lines


def cmd_inspect(args, cfg) -> int:
    phone = connect(cfg)
    name = args.name or datetime.now().strftime("screen-%H%M%S")
    img, xml = phone.snapshot(ROOT / "logs" / "inspect", name)
    print(f"บันทึกภาพหน้าจอ: {img}\nบันทึกโครงสร้างจอ: {xml}\n")
    print("องค์ประกอบบนจอ (👆 = กดได้) — คัดลอก text/description/resourceId ไปใส่ใน config.yaml:")
    for line in summarize_hierarchy(xml.read_text(encoding="utf-8")):
        print(line)
    return 0


# ---------------- build ----------------
def cmd_build(args, cfg) -> int:
    s = cfg.get("settings", {})
    videos_dir = ROOT / s.get("videos_dir", "videos")
    jobs_path = Path(args.jobs)
    jobs = load_jobs(jobs_path) if jobs_path.exists() else []
    added = build_from_folders(videos_dir, jobs)
    if not added:
        print("ไม่มีคลิปใหม่ในโฟลเดอร์สินค้า (videos/<ชื่อสินค้า>/)")
        return 0
    save_jobs(jobs_path, jobs + added)
    by_product: dict[str, int] = {}
    for j in added:
        by_product[j.product] = by_product.get(j.product, 0) + 1
    print(f"เพิ่มเข้าคิว {len(added)} คลิป -> {jobs_path.name}")
    for prod, n in by_product.items():
        print(f"  • {prod}: {n} คลิป")
    print("เปิด jobs.csv ตรวจแคปชันได้ก่อนรัน")
    return 0


def cmd_plan(args, cfg) -> int:
    """แสดงลำดับที่จะลง (สลับสินค้า) โดยไม่ต่อมือถือ"""
    s = cfg.get("settings", {})
    jobs = load_jobs(Path(args.jobs))
    order = rotate_by_product(jobs, int(s.get("max_per_product_per_day", 0) or 0),
                                    gap_hours=float(s.get("product_gap_hours", 0) or 0)) \
        if s.get("rotate_products", True) else [j for j in jobs if j.is_pending]
    if not order:
        print("ไม่มีคลิปรอลง")
        return 0
    print(f"ลำดับการลงคลิป ({len(order)} คลิปที่ลงได้ตามข้อจำกัดวันนี้):")
    for i, j in enumerate(order, 1):
        print(f"{i:>3}. [{j.product or '-'}] {j.video}")
    return 0


# ---------------- run ----------------
def cmd_run(args, cfg) -> int:
    s = cfg.get("settings", {})
    jobs_path = Path(args.jobs)
    jobs = load_jobs(jobs_path)
    if s.get("rotate_products", True):
        pending = rotate_by_product(jobs, int(s.get("max_per_product_per_day", 0) or 0),
                                    gap_hours=float(s.get("product_gap_hours", 0) or 0))
    else:
        pending = [j for j in jobs if j.is_pending]
    limit = args.limit if args.limit is not None else int(s.get("max_posts_per_run", 10))
    daily = int(s.get("daily_limit", 0) or 0)
    if daily:
        left = daily - posted_today(jobs)
        if left <= 0:
            print(f"วันนี้ลงครบ {daily} คลิปแล้ว (settings.daily_limit) พรุ่งนี้ค่อยรันต่อ")
            return 0
        limit = min(limit, left)
    pending = pending[:limit]
    if not pending:
        print("ไม่มีคลิปรอลง (status ว่างหรือ error)")
        return 0
    hours = s.get("active_hours")
    if not args.dry_run and not in_active_hours(hours):
        print(f"ตอนนี้อยู่นอกช่วงเวลาที่ตั้งไว้ {hours} (settings.active_hours) ไม่ลงคลิป")
        return 0

    phone = wait_for_phone(cfg, None)
    if phone is None:
        return 1
    runner = FlowRunner(phone, cfg, dry_run=args.dry_run)
    steps = cfg.get("flow", [])
    videos_dir = ROOT / s.get("videos_dir", "videos")
    err_dir = ROOT / "logs" / "errors"
    gap_lo, gap_hi = s.get("post_interval_minutes", [5, 12])
    max_len = int(s.get("max_caption_length", 0) or 0)
    ok_count = fail_count = 0

    log.info("เริ่มลงคลิป %d รายการ%s", len(pending), " (DRY-RUN)" if args.dry_run else "")
    idx = 0
    unplug_retries = 0
    while idx < len(pending):
        job = pending[idx]
        phone = wait_for_phone(cfg, phone)
        if phone is None:
            break
        runner.phone = phone
        log.info("=== [%d/%d] แถว %d: %s | สินค้า: %s", idx + 1, len(pending), job.row, job.video, job.product or "-")
        remote = None
        if (job.product.strip() and s.get("block_mismatched_filename", True)
                and not filename_matches_product(job.video, job.product, job.product_match)):
            log.error("✗ แถว %d: ชื่อไฟล์ %s ไม่ตรงกับสินค้า '%s' ไม่ลง (กันติดสินค้าผิด)", job.row, job.video, job.product)
            mark(jobs, job, "error: ชื่อไฟล์ไม่ตรงกับสินค้า ตรวจคอลัมน์ product", jobs_path)
            idx += 1
            continue
        try:
            remote = phone.push_video(job.video_path(videos_dir))
            runner.run(steps, job.as_template_vars(max_len, bool(s.get("ai_content_default", True))))
            if args.dry_run:
                log.info("DRY-RUN เสร็จ: ไม่บันทึกสถานะ ตรวจหน้าจอมือถือแล้วกดยกเลิกเอง")
                return 0
            mark(jobs, job, "done", jobs_path)
            ok_count += 1
            fail_count = unplug_retries = 0
            log.info("✓ ลงสำเร็จ แถว %d", job.row)
            if s.get("delete_after_post", True):
                phone.delete_remote(remote)
        except Exception as e:  # noqa: BLE001
            if not phone.alive():
                # สายหลุด/ถอดมือถือ: ไม่ใช่ความผิดพลาดของคลิป
                if runner.post_tapped:
                    log.warning("สายหลุดหลังกดโพสต์แล้ว แถว %d: ทำเครื่องหมาย check ไว้ ไม่ลงซ้ำอัตโนมัติ", job.row)
                    mark(jobs, job, "check: สายหลุดหลังกดโพสต์ ตรวจในแอปว่าขึ้นหรือยัง (ถ้าไม่ขึ้นให้ลบคำนี้ออก)", jobs_path)
                    idx += 1
                    unplug_retries = 0
                else:
                    unplug_retries += 1
                    if unplug_retries > 3:
                        log.error("สายหลุดซ้ำหลายครั้งที่แถว %d หยุดทำงาน (ตรวจสาย USB)", job.row)
                        break
                    log.warning("สายหลุดระหว่างทำแถว %d (ยังไม่ได้โพสต์) จะลองคลิปนี้ใหม่เมื่อเสียบกลับ", job.row)
                continue
            fail_count += 1
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                img, _ = phone.snapshot(err_dir, f"row{job.row}-{stamp}")
                log.error("✗ แถว %d ล้มเหลว: %s (ภาพหน้าจอ: %s)", job.row, e, img)
            except Exception:  # noqa: BLE001
                log.error("✗ แถว %d ล้มเหลว: %s", job.row, e)
            mark(jobs, job, f"error: {str(e)[:120]}", jobs_path)
            if fail_count >= int(s.get("stop_after_failures", 3)):
                log.error("ล้มเหลวติดกันหลายครั้ง หยุดทำงานเพื่อความปลอดภัย")
                break
            idx += 1
            continue

        idx += 1
        if idx < len(pending):
            if not in_active_hours(hours):
                log.info("หมดช่วงเวลาที่ตั้งไว้ %s หยุดรอบนี้ (คลิปที่เหลือรอรันครั้งหน้า)", hours)
                break
            wait = random.uniform(float(gap_lo), float(gap_hi)) * 60
            log.info("พัก %.1f นาที ก่อนคลิปถัดไป (ถอดมือถือไปใช้ช่วงนี้ได้ เสียบกลับก่อนครบเวลา)", wait / 60)
            time.sleep(wait)

    log.info("สรุป: สำเร็จ %d รายการ", ok_count)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="shopee_auto", description="ระบบลงคลิป Shopee Video อัตโนมัติผ่านมือถือ Android")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--jobs", default=None, help="ไฟล์คิว (ค่าเริ่มต้น settings.jobs_file)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("build", help="สร้าง/เพิ่มคิวจากโฟลเดอร์ videos/<สินค้า>/")
    sub.add_parser("plan", help="ดูลำดับการลง (สลับสินค้า)")
    pi = sub.add_parser("inspect")
    pi.add_argument("name", nargs="?")
    pr = sub.add_parser("run")
    pr.add_argument("--dry-run", action="store_true", help="ทำทุกขั้นแต่ไม่กดโพสต์")
    pr.add_argument("--limit", type=int, help="จำนวนคลิปสูงสุดรอบนี้")
    args = ap.parse_args(argv)

    cfg = load_config(Path(args.config))
    if not args.jobs:
        args.jobs = str(ROOT / cfg.get("settings", {}).get("jobs_file", "jobs.csv"))
    setup_logging(ROOT / "logs", args.verbose)
    return {"check": cmd_check, "inspect": cmd_inspect, "run": cmd_run,
            "build": cmd_build, "plan": cmd_plan}[args.cmd](args, cfg)


if __name__ == "__main__":
    sys.exit(main())
