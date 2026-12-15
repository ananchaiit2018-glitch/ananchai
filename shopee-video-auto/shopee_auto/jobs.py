"""คิวงาน: อ่าน/เขียนไฟล์ jobs.csv (1 แถว = 1 คลิป)

คอลัมน์:
  video     ชื่อไฟล์วีดีโอในโฟลเดอร์ videos/ หรือพาธเต็ม
  caption   ข้อความแคปชัน
  hashtags  แฮชแท็ก คั่นด้วยช่องว่างหรือจุลภาค (ใส่ # หรือไม่ใส่ก็ได้)
  product   คำค้น/ชื่อ/รหัสสินค้าที่จะติดในคลิป (ว่างได้ = ไม่ติดสินค้า)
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

FIELDS = ["video", "caption", "hashtags", "product", "status", "posted_at"]


@dataclass
class Job:
    row: int
    video: str
    caption: str = ""
    hashtags: str = ""
    product: str = ""
    status: str = ""
    posted_at: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def is_pending(self) -> bool:
        return self.status.strip().lower() != "done"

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
        p = Path(self.video)
        return p if p.is_absolute() else Path(videos_dir) / p

    def as_template_vars(self, max_caption_len: int = 0) -> dict:
        return {
            "caption": self.full_caption(max_caption_len),
            "product": self.product.strip(),
            "video": Path(self.video).name,
            **self.extra,
        }


def load_jobs(path: str | Path) -> list[Job]:
    jobs = []
    with open(path, newline="", encoding="utf-8-sig") as f:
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
