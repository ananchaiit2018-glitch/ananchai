"""ตรวจว่าสินค้าตรงกับคลิป (กันติดสินค้าผิด = เสี่ยงโดนแบน)"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path


def norm(text: str) -> str:
    return re.sub(r"[\s_\-]+", "", (text or "").lower())


def keywords(product: str, product_match: str = "") -> list[str]:
    """คำที่ต้องมีครบในชื่อสินค้า: ใช้ product_match ถ้ามี (คั่นด้วยเว้นวรรค/จุลภาค) ไม่งั้นใช้คำใน product"""
    src = product_match.strip() or product.strip()
    return [norm(w) for w in re.split(r"[\s,]+", src) if norm(w)]


def title_matches(title: str, words: list[str]) -> bool:
    t = norm(title)
    return bool(words) and all(w in t for w in words)


def _bounds(s: str):
    nums = [int(n) for n in re.findall(r"-?\d+", s or "")]
    return tuple(nums) if len(nums) == 4 else None


def find_product_add_button(xml_text: str, words: list[str], add_labels=("เพิ่ม", "Add")):
    """หาแถวสินค้าที่ชื่อมีคำครบ แล้วคืน (ชื่อสินค้า, จุดกลางปุ่มเพิ่มของแถวนั้น)
    ปุ่มต้องอยู่ใต้ชื่อ และก่อนชื่อสินค้าตัวถัดไป จะไม่กดปุ่มของแถวอื่น"""
    nodes = []
    for n in ET.fromstring(xml_text).iter("node"):
        b = _bounds(n.get("bounds", ""))
        if b:
            nodes.append((n.get("text", "").strip(), b))
    buttons = [b for t, b in nodes if t in add_labels]
    titles = [(t, b) for t, b in nodes if len(t) >= 8 and t not in add_labels]
    titles.sort(key=lambda x: x[1][1])
    for i, (t, b) in enumerate(titles):
        if not title_matches(t, words):
            continue
        top = b[1]
        nxt = next((tb[1] for tt, tb in titles[i + 1:] if tb[1] > b[3] and _is_product_title(tt)), 10**9)
        row_buttons = [bb for bb in buttons if top - 30 <= bb[1] < nxt]
        if row_buttons:
            bb = min(row_buttons, key=lambda x: x[1])
            return t, ((bb[0] + bb[2]) // 2, (bb[1] + bb[3]) // 2)
    return None, None


def _is_product_title(text: str) -> bool:
    # ชื่อสินค้ามักยาว ไม่ใช่ราคา/ค่าคอม/ยอดขาย
    return len(text) >= 15 and not re.match(r"^(฿|ค่าคอม|ขายแล้ว|EXTRA)", text)


def filename_matches_product(video: str, product: str, product_match: str = "") -> bool:
    """ชื่อไฟล์/โฟลเดอร์ต้องสอดคล้องกับสินค้า เช่น ASICS_01.mp4 กับ ASICS Novablast 6
    ใช้คำหน้าเครื่องหมาย _ ของชื่อไฟล์ หรือชื่อโฟลเดอร์ เทียบกับ product/product_match"""
    p = Path(video.replace("\\", "/"))
    target = norm(product + " " + product_match)
    candidates = [re.split(r"[_\-\s]", p.stem)[0], p.parent.name.split("_")[0]]
    candidates = [norm(c) for c in candidates if c and not c.isdigit() and norm(c) not in ("", ".")]
    if not candidates:
        return True  # ไม่มีชื่อให้เทียบ
    return any(c in target or target.startswith(c) for c in candidates)
