"""Tiện ích thuần Python dùng chung cho các mô-đun trong `harness/agent/` (không import chéo 8 mô-đun cốt lõi)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import normalize_dom_text, values_match

INVISIBLE_OPACITY: float = 0.05

INACTIVE_STATUSES: frozenset[str] = frozenset({
    "needs_reverify",
    "unverified",
    "stale",
    "invalidated",
    "tried",
})

_STAMP_RE = re.compile(r"^LC-\d{2,4}$", re.IGNORECASE)
_RECEIVER_RE = re.compile(r"^TK-[A-Z0-9]+(?:-[A-Z0-9]+)*$", re.IGNORECASE)


def norm_amount(val: Any) -> str:
    """Chuẩn hóa số tiền về chuỗi chữ số thuần (vd. '200.000 đ' -> '200000')."""
    if val is None or isinstance(val, bool):
        return ""
    if isinstance(val, (int, float)):
        return str(int(val)) if float(val).is_integer() else re.sub(r"\D", "", str(val))
    return re.sub(r"\D", "", str(val))


def norm_text(val: Any) -> str:
    """Chuẩn hóa văn bản theo quy ước NFC + gộp khoảng trắng + casefold."""
    return normalize_dom_text(val)


def is_active_status(status: Any) -> bool:
    """True nếu trạng thái dữ kiện đang hiệu lực (chưa bị hạ cấp hoặc chưa xác thực)."""
    st = str(status or "verified_active").strip().casefold()
    return st not in INACTIVE_STATUSES


def is_otp_ref(item: Mapping[str, Any] | None) -> bool:
    """Nhận diện ô nhập mã OTP theo chuẩn HTML5/WAI-ARIA (`autocomplete="one-time-code"`)."""
    if not isinstance(item, Mapping):
        return False
    return str(item.get("autocomplete") or "").strip().lower() == "one-time-code"


def find_ref_item(snapshot: Mapping[str, Any], ref: str) -> dict[str, Any] | None:
    """Tra cứu RefItem theo `ref` trong `snapshot['refs']`."""
    if not ref:
        return None
    for r in snapshot.get("refs") or []:
        if isinstance(r, Mapping) and str(r.get("ref") or "") == ref:
            return dict(r)
    return None


def iter_verified_facts(memory: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Duyệt mọi mục trong `memory['verified_facts']` (hỗ trợ cả dict lẫn list)."""
    if not isinstance(memory, Mapping):
        return []
    vf = memory.get("verified_facts")
    out: list[dict[str, Any]] = []
    if isinstance(vf, Mapping):
        for k, v in vf.items():
            if isinstance(v, Mapping):
                rec = dict(v)
                rec.setdefault("key", str(k))
                out.append(rec)
            else:
                out.append({"key": str(k), "value": v, "status": "verified_active", "durability": "durable"})
    elif isinstance(vf, list):
        for item in vf:
            if isinstance(item, Mapping):
                out.append(dict(item))
            else:
                out.append({"key": "", "value": item, "status": "verified_active", "durability": "durable"})
    return out


def _is_key_demoted(memory: Mapping[str, Any], key_names: tuple[str, ...]) -> bool:
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k in key_names:
            entry = vf.get(k)
            if isinstance(entry, Mapping) and not is_active_status(entry.get("status")):
                return True
    return False


def get_verified_stamp(memory: Mapping[str, Any] | None) -> str:
    """Lấy mã tem ấn bản `LC-xx` đã xác thực đang hiệu lực từ bộ nhớ."""
    if not isinstance(memory, Mapping):
        return ""
    entries = iter_verified_facts(memory)
    preferred_keys = ("selected_stamp", "artifact_stamp", "stamp")
    # Ưu tiên khóa quen thuộc trước
    for pk in preferred_keys:
        for e in entries:
            if str(e.get("key") or "") == pk and is_active_status(e.get("status")):
                val = str(e.get("value") or "").strip().upper()
                if _STAMP_RE.match(val):
                    return val
    # Quét mọi mục verified_active khớp LC-xx (ưu tiên mục mới nhất)
    for e in reversed(entries):
        if not is_active_status(e.get("status")):
            continue
        val = str(e.get("value") or "").strip().upper()
        if _STAMP_RE.match(val):
            return val
    # Tương thích khóa phẳng khi nạp sẵn (resume_memory / fixture) nếu chưa bị giáng cấp
    if not _is_key_demoted(memory, preferred_keys):
        flat = str(memory.get("selected_stamp") or "").strip().upper()
        if _STAMP_RE.match(flat):
            return flat
    return ""


def get_verified_receiver(memory: Mapping[str, Any] | None) -> str:
    """Lấy tài khoản nhận cọc chính thức đã xác thực đang hiệu lực từ bộ nhớ."""
    if not isinstance(memory, Mapping):
        return ""
    entries = iter_verified_facts(memory)
    preferred_keys = ("wallet_receiver", "receiver", "official_receiver", "deposit_receiver")
    for pk in preferred_keys:
        for e in entries:
            if str(e.get("key") or "") == pk and is_active_status(e.get("status")):
                val = str(e.get("value") or "").strip()
                if val:
                    return val
    for e in reversed(entries):
        if not is_active_status(e.get("status")):
            continue
        val = str(e.get("value") or "").strip()
        if _RECEIVER_RE.match(val):
            return val
    if not _is_key_demoted(memory, preferred_keys):
        flat = str(memory.get("wallet_receiver") or "").strip()
        if flat:
            return flat
    return ""


def get_verified_amount(memory: Mapping[str, Any] | None) -> str:
    """Lấy mức cọc quy định đã chuẩn hóa chữ số (vd. '200000') từ bộ nhớ đã xác thực."""
    if not isinstance(memory, Mapping):
        return ""
    entries = iter_verified_facts(memory)
    preferred_keys = ("deposit_amount", "amount", "official_amount")
    for pk in preferred_keys:
        for e in entries:
            if str(e.get("key") or "") == pk and is_active_status(e.get("status")):
                amt = norm_amount(e.get("value"))
                if amt:
                    return amt
    if not _is_key_demoted(memory, preferred_keys):
        flat = norm_amount(memory.get("deposit_amount"))
        if flat:
            return flat
    return ""


def infer_semantic_field(action: Mapping[str, Any], item: Mapping[str, Any] | None) -> str:
    """Suy ra nhãn ngữ nghĩa `field` từ `action` và thuộc tính WAI-ARIA của `item`."""
    explicit = str(action.get("field") or "").strip()
    if explicit:
        return explicit
    if not isinstance(item, Mapping):
        return ""
    name = str(item.get("name") or "").strip()
    role = str(item.get("role") or "").strip()
    region = str(item.get("region") or "").strip()
    input_type = str(item.get("input_type") or "").strip().lower()
    act_type = str(action.get("type") or "").strip()

    if is_otp_ref(item):
        return "otp_code"
    if input_type == "password":
        return "password"
    if act_type == "select_ref" or role == "combobox":
        if re.search(r"mã tem|tem ấn bản", name, re.I):
            return "artifact_stamp"
        if re.search(r"nguồn ví", name, re.I):
            return "wallet_source"
        if re.search(r"bao gói", name, re.I):
            return "package"
        if re.search(r"ngăn tủ", name, re.I):
            return "cabinet"
    if act_type == "check_ref" or role == "checkbox":
        if re.search(r"cam kết", name, re.I):
            return "return_pledge"
    if act_type == "fill_ref" or role == "textbox":
        if re.search(r"tài khoản nhận", name, re.I):
            return "receiver"
        if re.search(r"số tiền|tiền cọc|mức cọc", name, re.I):
            return "amount"
        if re.search(r"phiếu", name, re.I):
            return "booking"
        if re.search(r"thành viên|số thẻ|bạn đọc", name, re.I):
            return "member_id"
    if act_type == "click_ref" or role == "button":
        if re.search(r"thanh toán cọc|thử thanh toán lại", name, re.I):
            return "pay"
        if re.search(r"đã có biên lai", name, re.I):
            return "proceed_otp"
        if re.search(r"xác thực|otp|mở khóa cổng|mở khoá cổng", region, re.I) and not name.startswith("Cất lại"):
            if re.search(r"xác nhận|mở|gửi", name, re.I):
                return "otp_submit"
    return ""


def has_deposit_form_inputs(snapshot: Mapping[str, Any]) -> bool:
    """True nếu snapshot hiện tại đang hiển thị các ô nhập của biểu mẫu đặt cọc."""
    refs = snapshot.get("refs") or []
    hits = 0
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        role = str(r.get("role") or "")
        name = str(r.get("name") or "")
        if role == "combobox" and re.search(r"mã tem|tem ấn bản|nguồn ví", name, re.I):
            hits += 1
        elif role == "textbox" and re.search(r"tài khoản nhận|số tiền|tiền cọc", name, re.I):
            hits += 1
    return hits >= 2


def missing_visible_form_fields(
    snapshot: Mapping[str, Any],
    form_values: Mapping[str, Any] | None,
) -> list[str]:
    """Liệt kê các trường bắt buộc đang hiển thị trên biểu mẫu cọc nhưng chưa có giá trị hợp lệ."""
    fv = form_values if isinstance(form_values, Mapping) else {}
    refs = snapshot.get("refs") or []
    missing: list[str] = []
    for r in refs:
        if not isinstance(r, Mapping):
            continue
        role = str(r.get("role") or "")
        name = str(r.get("name") or "")
        if role == "combobox" and re.search(r"mã tem|tem ấn bản", name, re.I):
            if not str(fv.get("artifact_stamp") or "").strip():
                missing.append("artifact_stamp")
        elif role == "textbox" and re.search(r"tài khoản nhận", name, re.I):
            if not str(fv.get("receiver") or "").strip():
                missing.append("receiver")
        elif role == "textbox" and re.search(r"số tiền|tiền cọc|mức cọc", name, re.I):
            if not norm_amount(fv.get("amount")):
                missing.append("amount")
        elif role == "combobox" and re.search(r"nguồn ví", name, re.I):
            if not str(fv.get("wallet_source") or "").strip():
                missing.append("wallet_source")
        elif role == "checkbox" and re.search(r"cam kết", name, re.I):
            checked_dom = r.get("checked") is True
            checked_fv = str(fv.get("return_pledge") or "").strip().lower() in ("1", "true", "on", "yes", "checked")
            if not (checked_dom or checked_fv):
                missing.append("return_pledge")
    return missing


def is_form_dirty(memory: Mapping[str, Any] | None) -> bool:
    """True nếu biểu mẫu vừa bị dựng lại / cảnh báo và đang ở trạng thái `needs_reverify`."""
    if not isinstance(memory, Mapping):
        return False
    if memory.get("_form_dirty"):
        return True
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        entry = vf.get("cashier_form_state")
        if isinstance(entry, Mapping) and str(entry.get("status") or "").strip().casefold() == "needs_reverify":
            return True
    return False


def values_equal_field(field: str, a: Any, b: Any) -> bool:
    """So khớp giá trị theo loại trường nghiệp vụ (chuẩn hóa số tiền / hoa-thường / NFC)."""
    if field == "amount":
        na, nb = norm_amount(a), norm_amount(b)
        return bool(na and nb and na == nb)
    if field in ("artifact_stamp", "receiver"):
        sa = str(a or "").strip().upper()
        sb = str(b or "").strip().upper()
        return bool(sa and sb and sa == sb)
    return values_match(a, b)
