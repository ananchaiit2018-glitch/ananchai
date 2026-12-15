"""คิวงาน: อ่าน/เขียนไฟล์ jobs.csv (1 แถว = 1 คลิป)

คอลัมน์:
  video     ชื่อไฟล์วีดีโอในโฟลเดอร์ videos/ หรือพาธเต็ม
  caption   ข้อความแคปชัน
  hashtags  แฮชแท็ก คั่นด้วยช่องว่างหรือจุลภาค (ใส่ # หรือไม่ใส่ก็ได้)
  product   คำค้น/ชื่อ/รหัสสินค้าที่จะติดในคลิป (ว่างได้ = ไม่ติดสินค้า)
  product_match คำที่ "ต้องมีครบ" ในชื่อสินค้าบนจอ ถึงจะกดเพิ่ม เช่น "ASICS Novablast 6" (ว่าง = ใช้คำใน product)
  ai_content ติ๊ก "เนื้อหาสร้างด้วย AI" หรือไม่: yes/no (ว่าง = ใช้ค่า settings.ai_content_default)
  status    ว่าง = รอลง, done = ลงแล้ว, error: ... = ล้มเหลว (รันใหม่จะลองซ้ำ)
  posted_at เวลาที่ลงสำเร็จ (ระบบเติมให้)
"""
from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

FIELDS = ["video", "caption", "hashtags", "product", "product_match", "ai_content", "status", "posted_at"]
TRUE_WORDS = {"1", "true", "yes", "y", "ใช่", "ติ๊ก", "on", "ai"}
FALSE_WORDS = {"0", "false", "no", "n", "ไม่", "ไม่ติ๊ก", "off"}


def parse_bool(value, default: bool = False) -> bool:
    v = str(value or "").strip().lower()
    if v in TRUE_WORDS:
        return True
    if v in FALSE_WORDS:
        return False
    return default


@dataclass
class Job:
    row: int
    video: str
    caption: str = ""
    hashtags: str = ""
    product: str = ""
    product_match: str = ""
    ai_content: str = ""
    status: str = ""
    posted_at: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def is_pending(self) -> bool:
        # done = ลงแล้ว, check = ต้องตรวจในแอปเองก่อน (เช่น สายหลุดหลังกดโพสต์) -> ไม่ลงซ้ำอัตโนมัติ
        return not self.status.strip().lower().startswith(("done", "check"))

    def hashtag_list(self) -> list[str]:
        tags = []
        for raw in re.split(r"[\s,]+", self.hashtags.strip()):
            raw = raw.strip().lstrip("#")
            if raw and f"#{raw}" not in tags:
                tags.append(f"#{raw}")
        return tags

    def full_caption(self, max_len: int = 0) -> str:
        body = self.caption.strip()
        tags = self.hashtag_list()

        def join() -> str:
            return "\n".join(p for p in (body, " ".join(tags)) if p)

        text = join()
        # ยาวเกินกำหนด: ตัดแฮชแท็กท้ายๆ ออกทีละอันก่อน ค่อยตัดข้อความ
        while max_len and len(text) > max_len and tags:
            tags.pop()
            text = join()
        return text[:max_len] if max_len else text

    def video_path(self, videos_dir: str | Path) -> Path:
        """หาไฟล์วีดีโอ: พาธเต็ม -> videos_dir/ชื่อ -> ค้นในโฟลเดอร์ย่อยทุกชั้นด้วยชื่อไฟล์
        (เช่น ใส่แค่ ASICS_01.mp4 แต่ไฟล์อยู่ที่ D:/ShopeeClips/ASICS_Novablast6/ASICS_01.mp4)"""
        p = Path(self.video.replace("\\", "/"))
        if p.is_absolute():
            return p
        direct = Path(videos_dir) / p
        if direct.is_file() or not Path(videos_dir).is_dir():
            return direct
        found = [f for f in Path(videos_dir).rglob(p.name) if f.is_file()]
        if len(found) > 1:
            raise FileNotFoundError(f"พบไฟล์ชื่อ {p.name} มากกว่า 1 ที่: {[str(f) for f in found]} ใส่โฟลเดอร์นำหน้าในคอลัมน์ video")
        return found[0] if found else direct

    def as_template_vars(self, max_caption_len: int = 0, ai_default: bool = True) -> dict:
        ai = parse_bool(self.ai_content, ai_default)
        return {
            "ai_content": "yes" if ai else "",
            "ai_content_off": "" if ai else "yes",
            "caption": self.full_caption(max_caption_len),
            "product": self.product.strip(),
            "product_match": self.product_match.strip(),
            "video": Path(self.video).name,
            **self.extra,
        }


def load_jobs(path: str | Path) -> list[Job]:
    jobs = []
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel บันทึกแบบ ANSI ภาษาไทย
        text = raw.decode("cp874")
    import io

    with io.StringIO(text, newline="") as f:
        for i, rec in enumerate(csv.DictReader(f), start=2):
            rec = {(k or "").strip(): (v or "") for k, v in rec.items()}
            if not rec.get("video", "").strip():
                continue
            known = {k: rec.get(k, "") for k in FIELDS}
            extra = {k: v for k, v in rec.items() if k not in FIELDS and k}
            jobs.append(Job(row=i, extra=extra, **known))
    return jobs


def save_jobs(path: str | Path, jobs: list[Job]) -> None:
    """เขียนทับแบบปลอดภัย (เขียนไฟล์ชั่วคราวก่อนแล้วค่อยแทนที่) กันไฟล์พังถ้าไฟดับกลางทาง"""
    path = Path(path)
    extra_cols = []
    for j in jobs:
        for k in j.extra:
            if k not in extra_cols:
                extra_cols.append(k)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS + extra_cols)
        w.writeheader()
        for j in jobs:
            w.writerow({**{k: getattr(j, k) for k in FIELDS}, **j.extra})
    os.replace(tmp, path)


def mark(jobs: list[Job], job: Job, status: str, path: str | Path) -> None:
    job.status = status
    job.posted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S") if status == "done" else ""
    save_jobs(path, jobs)


# ---------- คุมความถี่การลง ----------
def posted_today(jobs: list[Job], now: datetime | None = None) -> int:
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    return sum(1 for j in jobs if not j.is_pending and j.posted_at.startswith(today))


def in_active_hours(hours, now: datetime | None = None) -> bool:
    """hours = [เริ่ม, สิ้นสุด] เป็นชั่วโมง 0-24 เช่น [9, 22]; ว่าง = ได้ตลอด"""
    if not hours:
        return True
    start, end = float(hours[0]), float(hours[1])
    n = now or datetime.now()
    h = n.hour + n.minute / 60
    return start <= h < end if start <= end else (h >= start or h < end)


def duplicate_videos(jobs: list[Job]) -> dict[str, list[int]]:
    """วีดีโอที่ถูกใส่ในคิวมากกว่า 1 ครั้ง (ไฟล์เดียวกัน)"""
    seen: dict[str, list[int]] = {}
    for j in jobs:
        key = Path(j.video).as_posix().lower()
        key = key.split("videos/", 1)[-1]
        seen.setdefault(key, []).append(j.row)
    return {k: v for k, v in seen.items() if len(v) > 1}


# ---------- สลับสินค้า ----------
def product_key(job: Job) -> str:
    return job.product.strip().lower() or f"__no_product_{job.row}"


def rotate_by_product(jobs: list[Job], max_per_product_per_day: int = 0,
                      now: datetime | None = None, gap_hours: float = 0) -> list[Job]:
    """เรียงคิวที่รอลงให้สลับสินค้าวนกันไป (A, B, C, A, B, C ...)
    - สินค้าที่ไม่ได้ลงนานที่สุด (หรือยังไม่เคยลง) ได้ขึ้นก่อน
    - ไม่ลงสินค้าเดียวกันติดกัน ถ้ายังมีสินค้าอื่นเหลืออยู่
    - max_per_product_per_day > 0: สินค้าที่ลงวันนี้ครบแล้วจะถูกเลื่อนไปวันอื่น
    - gap_hours > 0: สินค้าที่เพิ่งลงไม่ถึง gap_hours ชั่วโมงจะรอก่อน และรอบหนึ่งลงได้สินค้าละ 1 คลิป"""
    today = (now or datetime.now()).strftime("%Y-%m-%d")
    last_posted: dict[str, str] = {}
    today_count: dict[str, int] = {}
    for j in jobs:
        if not j.is_pending and j.posted_at:
            k = product_key(j)
            last_posted[k] = max(last_posted.get(k, ""), j.posted_at)
            if j.posted_at.startswith(today):
                today_count[k] = today_count.get(k, 0) + 1

    groups: dict[str, list[Job]] = {}
    for j in jobs:
        if j.is_pending:
            groups.setdefault(product_key(j), []).append(j)
    # ลำดับรอบ: ยังไม่เคยลง -> ลงนานที่สุด -> เพิ่งลง (คงลำดับในไฟล์ถ้าเท่ากัน)
    order = sorted(groups, key=lambda k: last_posted.get(k, ""))

    if gap_hours:
        n = now or datetime.now()
        for k in list(groups):
            if k in last_posted:
                try:
                    hrs = (n - datetime.strptime(last_posted[k], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600
                except ValueError:
                    continue
                if hrs < gap_hours:
                    groups[k] = []
        for k in groups:
            groups[k] = groups[k][:1]

    out: list[Job] = []
    used = dict(today_count)
    while any(groups.values()):
        progressed = False
        for k in order:
            if not groups[k]:
                continue
            if max_per_product_per_day and used.get(k, 0) >= max_per_product_per_day:
                continue
            out.append(groups[k].pop(0))
            used[k] = used.get(k, 0) + 1
            progressed = True
        if not progressed:
            break
    return out


# ---------- สร้างคิวจากโฟลเดอร์ ----------
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".webm"}


def _read_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [ln.strip() for ln in path.read_text(encoding="utf-8-sig").splitlines() if ln.strip() and not ln.startswith("//")]


def build_from_folders(videos_dir: Path, jobs: list[Job]) -> list[Job]:
    """อ่านโฟลเดอร์ videos/<สินค้า>/ แล้วเพิ่มคลิปใหม่ (ที่ยังไม่อยู่ในคิว) เข้าคิว
    ในแต่ละโฟลเดอร์ใส่ไฟล์ช่วยได้ (ไม่ใส่ก็ได้):
      product.txt   คำค้นสินค้า (ไม่มี = ใช้ชื่อโฟลเดอร์)
      captions.txt  แคปชัน 1 บรรทัดต่อ 1 แบบ ระบบวนใช้ไม่ให้ซ้ำกันติดๆ
      hashtags.txt  แฮชแท็ก (บรรทัดเดียว หรือหลายบรรทัดให้วนใช้)
      ai.txt        yes / no สำหรับป้ายกำกับ AI
    คืนรายการงานใหม่ที่เพิ่ม"""
    existing = {Path(j.video).as_posix().lower() for j in jobs}
    existing_names = {Path(j.video.replace("\\", "/")).name.lower() for j in jobs}
    next_row = max([j.row for j in jobs], default=1) + 1
    added: list[Job] = []
    for folder in sorted(p for p in videos_dir.iterdir() if p.is_dir() and not p.name.startswith(".")):
        product = (_read_lines(folder / "product.txt") or [folder.name])[0]
        captions = _read_lines(folder / "captions.txt")
        hashtags = _read_lines(folder / "hashtags.txt")
        ai = (_read_lines(folder / "ai.txt") or [""])[0]
        already = sum(1 for j in jobs if Path(j.video).parent.name == folder.name)
        for clip in sorted(f for f in folder.iterdir() if f.suffix.lower() in VIDEO_EXT):
            rel = f"{folder.name}/{clip.name}"
            if rel.lower() in existing or clip.name.lower() in existing_names:
                continue
            n = already + len([a for a in added if Path(a.video).parent.name == folder.name])
            job = Job(row=next_row, video=rel, product=product, ai_content=ai,
                      caption=captions[n % len(captions)] if captions else "",
                      hashtags=hashtags[n % len(hashtags)] if hashtags else "")
            added.append(job)
            next_row += 1
    return added
