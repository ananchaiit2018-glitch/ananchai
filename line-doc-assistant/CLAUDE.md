# ผู้ช่วยรับเอกสารผ่าน LINE (line-doc-assistant)

เจ้าหน้าที่ส่งรูป/PDF **หนังสือรับ** เข้า LINE → OCR ไทยในเครื่อง → เจ้าหน้าที่ตรวจและยืนยันบน Dashboard
→ ตัวรับงานคอมสำนักงานดึงไฟล์ (ตรวจ sha256) แล้วลงทะเบียนผ่าน adapter → แจ้งผลกลับ LINE
ผู้ใช้: ตชด. มว.ฉก.ตชด.๔๔๔๑ ใช้มือถือเป็นหลัก · Windows 10/11 · ตอนนี้อยู่ใน **Demo Mode** (ยังไม่เชื่อม LINE จริง/เว็บเดิม)
Stack: Python 3.12, FastAPI + Jinja2, sqlite3 (คิว/ประวัติเท่านั้น), Tesseract `tha`, pypdfium2, Pillow, httpx, pytest

## แผนที่
```
app/main.py         create_app(): routes ทั้งหมด (webhook, agent API, dashboard), middleware CSRF/headers
app/jobs.py         Service + state machine, ข้อความตอบ LINE (MSG_*), AUDIT_TH — ตรรกะหลักอยู่ที่นี่
app/files.py        sniff ชนิดไฟล์, กัน PDF อันตราย, store() แบบ atomic, image_to_pdf() (A4)
app/ocr.py          อ่าน PDF text-layer ก่อน, ไม่ได้ค่อย OCR; normalize_thai
app/extract.py      ดึง เลขที่/วันที่/ส่วนราชการ/เรียน/เรื่อง — CHECK="กรุณาตรวจสอบ"
app/db.py           schema + migration แบบ ALTER ADD COLUMN; app/config.py โหลด .env + data/secrets.env
app/line_client.py  reply/push/get_content (Demo: outbox table + data/demo-line-content)
agent/office_agent.py   ตัวรับงานคอมสำนักงาน: heartbeat, claim, ดาวน์โหลด+ตรวจ sha256, เรียก adapter, report
agent/adapters/     base.py (สัญญา SubmitResult) · demo_register.py (ใช้งานได้) · legacy_web.py (โครง ยังห้ามเขียน)
tests/test_flow.py  เทสต์ทั้งระบบ (fixtures ใน tests/fixtures)
docs/               สถาปัตยกรรม.md · ข้อมูลที่ต้องขอ.md
```

## กฎที่ผู้ใช้กำหนด (ห้ามฝ่าฝืน)
- ห้ามสร้างระบบทะเบียนใหม่แทนของเดิม · ห้ามแก้เว็บเดิม · ห้ามเขียนฐานข้อมูลเดิมโดยตรง · ห้ามลบข้อมูลเดิม · ห้ามออกเลขทะเบียนเอง/ซ้ำ
- LINE ใช้ลงทะเบียน **หนังสือรับเท่านั้น** — `_clean_values` บังคับ `kind="in"`
- ห้ามบันทึกเข้าทะเบียนก่อนผู้มีสิทธิ์กดยืนยัน (`Service.confirm`) และต้องตรวจผลจากเว็บจริง
- ผิดพลาดแล้ว **ห้ามส่งซ้ำอัตโนมัติ** — ส่งใหม่ได้ผ่าน `requeue` ที่ต้องติ๊ก "ตรวจแล้ว ยังไม่ได้บันทึก" เท่านั้น
- อ่านไม่ชัด → ทำเครื่องหมาย "กรุณาตรวจสอบ" ห้ามเดา; ตัวเลขไทยที่ได้จาก OCR ภาพ ติดธงเสมอ; ห้าม snap ค่าเข้ารายการตัวเลือก
- ห้ามสมมติชื่อช่อง/ปุ่มของเว็บเดิม — `LegacyWebAdapter` เขียนได้หลังได้ URL + ภาพหน้าจอจริง + อนุญาต + สำรองข้อมูลแล้ว (ดู `.claude/references/legacy-adapter.md`)
- ห้ามลบไฟล์ต้นฉบับก่อนยืนยันว่าคอมสำนักงานเก็บสำเร็จ (`purge_files` เช็ก `office_sha256 = sha256`)
- ห้ามส่งเอกสารให้ AI ภายนอก (`use_claude=False`) เว้นผู้ดูแลอนุญาต · ห้ามเก็บรหัสผ่าน/token ในซอร์สโค้ด (ใช้ `.env`, `data/secrets.env`)
- ข้อความตอบ LINE 4 ข้อความใน `app/jobs.py` (MSG_RECEIVED/READ_DONE/SAVED/FAILED) เป็นถ้อยคำที่ผู้ใช้กำหนด ห้ามเปลี่ยน
- ห้ามเขียนทับ/ลบโฟลเดอร์ `data/` ของผู้ใช้; เปลี่ยน schema ต้องเป็น migration ที่ไม่ทำลายข้อมูล (ดู `DB.__init__`)

## แนวทางในโค้ด
- สถานะงาน: received → reading → review → confirmed → processing → done/failed (+ cancelled, rejected); เปลี่ยนสถานะที่มีการแย่งกันใช้ `db.tx()` (BEGIN IMMEDIATE)
- ทุกการกระทำต้อง `db.audit(action, actor, job_id, detail)` และเพิ่มคำไทยใน `AUDIT_TH`
- ไฟล์: ตรวจชนิดจาก magic bytes ไม่ใช่นามสกุล; เก็บที่ `files/<job_id>/<sha256>.<ext>` ผ่าน `files.store`
- ข้อความ error ที่ผู้ใช้เห็นเป็นภาษาไทยภาษาพูด เข้าใจง่าย; UI ต้องใช้ได้บนมือถือ 390px (ปุ่มยืนยัน/แก้ไข/ยกเลิก ติดล่างจอ)
- ธีม: เขียว #0F7A4D / ขาว / น้ำเงิน #1D5FBF ตัวแปรใน `app/static/app.css`

## วิธีทำงาน
- ผู้ใช้ไม่ใช่นักพัฒนา: อธิบายเป็นภาษาไทยภาษาพูด สั้น ตรง; ทำทีละส่วน ทดสอบทุกขั้น
- ก่อนบอกว่าเสร็จ: รัน pytest + รันเดโมจริงและดูภาพหน้าจอ (เดสก์ท็อปและมือถือ)
- งานที่แตะระบบเดิมหรือข้อมูลผู้ใช้: สำรอง + ขออนุญาตก่อนเสมอ
- Commit/push เฉพาะ branch ที่ session กำหนด ห้ามเปิด PR ถ้าไม่ได้สั่ง

## คำสั่ง
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
DATA_DIR=/tmp/x .venv/bin/python -m uvicorn app.main:create_app --factory --port 8800
.venv/bin/python agent/office_agent.py --once        # ใช้ SERVER_URL / DATA_DIR / OFFICE_INBOX จาก env
```

## ส่วนต่อขยาย
- ระบบทะเบียนใหม่/แบบอื่น → คลาสใหม่ใน `agent/adapters/` ตาม `RegisterAdapter` แล้วผูกใน `build_adapter()`
- ช่องข้อมูลใหม่ที่อ่านจากเอกสาร → `FIELDS` + กฎใน `app/extract.py` + ฟอร์มใน `templates/review.html`
