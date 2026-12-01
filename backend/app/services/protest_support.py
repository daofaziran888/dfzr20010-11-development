"""申诉委托、受理回执与补交材料的共享校验。

这些规则刻意围绕「案件 + 场次 + 代表队」三元组展开：委托只对名册中列明的
队伍和某一个具体场次生效，不能因为属于同一赛项就扩展到同赛项的其它组次。
"""
from __future__ import annotations

from datetime import datetime
import re
import unicodedata
from typing import Any

from app.store import store

ACTIVE_STATUSES = {"已确认", "有效", "授权中", "生效中", "可用"}
INACTIVE_DELEGATION_STATES = {
    "已撤回", "已失效", "已过期", "已暂停", "已解除", "已关闭",
}
CLOSED_RECEIPT_STATES = {
    "已关闭", "已失效", "已过期", "已撤回", "已作废",
}
USABLE_RECEIPT_STATES = {"可用", "有效", "已受理", "已确认", "已签发"}
DEFAULT_PERMISSION = "提交申诉材料、补交材料"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


FULLWIDTH_ALNUM = {
    codepoint: codepoint - 0xFEE0
    for codepoint in (
        list(range(0xFF10, 0xFF1A))   # ０-９
        + list(range(0xFF21, 0xFF3B))  # Ａ-Ｚ
        + list(range(0xFF41, 0xFF5B))  # ａ-ｚ
    )
}


def norm(value: Any) -> str:
    """统一全角/半角的字母数字与首尾空白。

    只折叠全角字母数字，保留中文标点（逗号、顿号、括号等），避免登记
    内容被兼容分解改写而在仲裁与归档时失真。
    """
    text = str(value or "")
    text = text.translate(FULLWIDTH_ALNUM)
    return unicodedata.normalize("NFC", text).strip()


def alias_text(value: Any) -> str:
    return re.sub(r"\s+", " ", norm(value))


def normalize_values(
    values: dict[str, Any], aliases: dict[str, str], canonical: list[str]
) -> dict[str, Any]:
    """把调用方可能使用的字段别名收敛到领域服务的标准字段。

    标准字段优先；别名仅补足缺失值，避免 ``{"场次": "1", "场次编号": "2"}``
    这类输入产生双重语义。
    """
    normalized: dict[str, Any] = {}
    canonical_set = set(canonical)
    for key, value in values.items():
        target = key if key in canonical_set else aliases.get(key)
        if target and target not in normalized:
            normalized[target] = value
    # 显式标准字段始终覆盖别名。
    for key in canonical:
        if key in values:
            normalized[key] = values[key]
    return normalized


def next_number(prefix: str, rows: list[dict[str, Any]], field: str = "登记编号") -> str:
    maximum = 0
    pattern = re.compile(rf"^{re.escape(prefix)}(\d+)$")
    for row in rows:
        for candidate in (row.get(field), row.get("登记编号"), row.get("id")):
            match = pattern.match(norm(candidate))
            if match:
                maximum = max(maximum, int(match.group(1)))
    return f"{prefix}{maximum + 1:04d}"


def is_expired(until: Any) -> bool:
    value = norm(until)
    if not value:
        return False
    # 只对看起来像 ISO 日期的值做比较；其它写法不擅自判定过期。
    if not re.match(r"^\d{4}-\d{2}-\d{2}", value):
        return False
    return value <= now_text()


# ---------------------------------------------------------------------------
# 申诉案件
# ---------------------------------------------------------------------------

def resolve_protest(value: Any) -> tuple[dict[str, Any] | None, str | None]:
    reference = norm(value)
    if not reference:
        return None, "缺少关联申诉"
    protests = store.rows("protest")
    for row in protests:
        if str(row.get("id")) == reference:
            return row, None
    folded = reference.casefold()
    for row in protests:
        if norm(row.get("登记编号")).casefold() == folded:
            return row, None
    return None, f"关联申诉「{reference}」不存在"


def protest_slot_id(protest: dict[str, Any] | None) -> str | None:
    """返回申诉明确指向的场次 id；仅写了赛项名称时返回 None。"""
    if not protest:
        return None
    sid = norm(protest.get("场次编号") or protest.get("争议场次编号"))
    if sid.isdigit():
        return sid
    match, _ = lookup_match(protest.get("争议场次"))
    return str(match["id"]) if match else None


def protest_event_name(protest: dict[str, Any] | None) -> str:
    if not protest:
        return ""
    match, _ = lookup_match(protest.get("争议场次"))
    if match:
        return norm(match.get("所属赛项"))
    return norm(protest.get("所属赛项") or protest.get("争议场次"))


def protest_team(protest: dict[str, Any] | None) -> str:
    return norm((protest or {}).get("申诉方"))


# ---------------------------------------------------------------------------
# 场次（必须落到具体场次，不能用赛项名称代替）
# ---------------------------------------------------------------------------

def lookup_match(value: Any) -> tuple[dict[str, Any] | None, str | None]:
    """按场次 id、登记编号、对阵双方或唯一赛项名称查找场次。

    赛项名称对应多个场次时视为歧义，要求调用方补充具体场次，从源头阻止
    「借同赛项另一组取得资格」。
    """
    reference = norm(value)
    if not reference:
        return None, "缺少争议场次"
    slots = store.rows("match_slot")
    if reference.isdigit():
        for slot in slots:
            if str(slot.get("id")) == reference:
                return slot, None
    folded = reference.casefold()
    by_registration = [
        slot for slot in slots
        if norm(slot.get("登记编号")).casefold() == folded
    ]
    if len(by_registration) == 1:
        return by_registration[0], None
    by_opponent = [
        slot for slot in slots
        if norm(slot.get("对阵双方")).casefold() == folded
    ]
    if len(by_opponent) == 1:
        return by_opponent[0], None
    by_event = [
        slot for slot in slots
        if norm(slot.get("所属赛项")).casefold() == folded
    ]
    if len(by_event) == 1:
        return by_event[0], None
    if len(by_event) > 1:
        choices = "、".join(
            f"{slot.get('id')}({norm(slot.get('登记编号')) or '无编号'})"
            for slot in by_event
        )
        return None, (
            f"赛项「{reference}」下存在多个场次（{choices}），"
            "请按具体场次编号办理，不能按赛项共用代理资格"
        )
    return None, f"争议场次「{reference}」不存在"


def slot_key(slot: dict[str, Any]) -> str:
    return norm(slot.get("登记编号")) or str(slot.get("id"))


def slot_context(slot: dict[str, Any]) -> dict[str, str]:
    return {
        "争议场次": slot_key(slot),
        "场次编号": str(slot.get("id")),
        "所属赛项": norm(slot.get("所属赛项")),
        "对阵双方": norm(slot.get("对阵双方")),
    }


def row_slot_id(row: dict[str, Any]) -> str | None:
    sid = norm(row.get("场次编号"))
    if sid.isdigit():
        return sid
    for field in ("争议场次", "关联场次", "转播场次"):
        match, _ = lookup_match(row.get(field))
        if match:
            return str(match["id"])
    return None


def same_slot(row: dict[str, Any], slot_id: str) -> bool:
    return row_slot_id(row) == str(slot_id)


# ---------------------------------------------------------------------------
# 受理回执
# ---------------------------------------------------------------------------

def receipt_linked_protest(row: dict[str, Any]) -> str | None:
    raw = row.get("关联申诉") or row.get("申诉ID")
    protest, _ = resolve_protest(raw)
    return str(protest["id"]) if protest else None


def receipt_usable(row: dict[str, Any] | None) -> tuple[bool, str]:
    if row is None:
        return False, "尚未取得申诉受理回执"
    state = norm(row.get("受理状态") or row.get("status"))
    if state in CLOSED_RECEIPT_STATES or state in {"草稿", "待确认"}:
        return False, f"申诉受理回执「{norm(row.get('回执编号')) or row.get('id')}」当前状态为「{state}」"
    if state not in USABLE_RECEIPT_STATES:
        return False, f"申诉受理回执「{norm(row.get('回执编号')) or row.get('id')}」当前状态为「{state}」"
    if is_expired(row.get("失效时间") or row.get("有效期至")):
        return False, f"申诉受理回执「{norm(row.get('回执编号')) or row.get('id')}」已过有效期"
    return True, "回执可用"


def resolve_receipt(
    value: Any, protest: dict[str, Any] | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    reference = norm(value)
    if not reference:
        if protest is None:
            return None, "缺少关联申诉受理回执"
        # 未显式指定回执时，绑定该案最近签发的可用回执（同一案保持一份）。
        candidates = [
            row for row in store.rows("protest_receipt")
            if receipt_linked_protest(row) == str(protest.get("id"))
            and receipt_usable(row)[0]
        ]
        if candidates:
            return max(candidates, key=lambda row: int(row.get("id", 0))), None
        return None, "该申诉尚未取得可用的受理回执"
    rows = store.rows("protest_receipt")
    found = None
    for row in rows:
        if str(row.get("id")) == reference:
            found = row
            break
    if found is None:
        folded = reference.casefold()
        for row in rows:
            if norm(row.get("回执编号")).casefold() == folded:
                found = row
                break
    if found is None:
        return None, f"申诉受理回执「{reference}」不存在"
    if protest is not None and receipt_linked_protest(found) != str(protest.get("id")):
        return None, "申诉受理回执与关联申诉不一致"
    return found, None


def usable_receipt_for(
    protest: dict[str, Any], slot_id: str | None = None
) -> dict[str, Any] | None:
    candidates = []
    for row in store.rows("protest_receipt"):
        if receipt_linked_protest(row) != str(protest.get("id")):
            continue
        if not receipt_usable(row)[0]:
            continue
        if slot_id and row_slot_id(row) not in (None, str(slot_id)):
            continue
        candidates.append(row)
    if not candidates:
        return None
    return max(candidates, key=lambda row: int(row.get("id", 0)))


def close_receipts_for_protest(protest_id: int, reason: str) -> int:
    """结案或撤回申诉时关闭回执。已送达材料仍保留，但不能再补交。"""
    closed = 0
    with store.edit("protest_receipt"):
        for row in store.rows("protest_receipt"):
            if receipt_linked_protest(row) != str(protest_id):
                continue
            if norm(row.get("受理状态") or row.get("status")) in CLOSED_RECEIPT_STATES:
                continue
            row["status"] = "已关闭"
            row["受理状态"] = "已关闭"
            row["关闭时间"] = now_text()
            row["备注说明"] = f"{norm(row.get('备注说明'))}；{reason}".strip("；")
            closed += 1
    return closed


# ---------------------------------------------------------------------------
# 代理委托
# ---------------------------------------------------------------------------

def delegation_active(row: dict[str, Any] | None) -> bool:
    if not row:
        return False
    status = norm(row.get("status"))
    state = norm(row.get("授权状态") or row.get("委托状态"))
    if state in INACTIVE_DELEGATION_STATES or status in INACTIVE_DELEGATION_STATES:
        return False
    if status not in ACTIVE_STATUSES and state not in ACTIVE_STATUSES:
        return False
    if is_expired(row.get("失效时间") or row.get("有效期至")):
        return False
    return True


def delegation_current(row: dict[str, Any] | None) -> bool:
    """有效且仍是对应场次的当前授权。

    收件时可能一次收到同一案的多份委托，签发新委托会把旧委托的
    `当前授权` 置为 False；只有当前授权才能继续补交材料。
    """
    if not delegation_active(row):
        return False
    return row.get("当前授权") is not False


def permission_allows(permission: Any, purpose: str) -> bool:
    text = norm(permission)
    if not text:
        # 未写限制时按委托默认权限处理。
        text = DEFAULT_PERMISSION
    if any(word in text for word in ("全部", "全权", "一切")):
        return True
    if purpose == "补交材料":
        return any(word in text for word in ("补交", "补证", "申诉材料"))
    return any(word in text for word in ("提交", "送达", "申诉材料"))


def resolve_delegation(
    value: Any = None,
    *,
    team: str,
    slot_id: str,
    sender: str = "",
    purpose: str = "提交申诉材料",
) -> tuple[dict[str, Any] | None, str | None]:
    rows = store.rows("protest_delegation")
    candidates = [
        row for row in rows
        if norm(row.get("代表队")) == norm(team)
        and same_slot(row, slot_id)
        and delegation_current(row)
    ]
    if not candidates:
        return None, f"代表队「{team}」在该场次没有有效的申诉代理委托"

    if value:
        reference = norm(value)
        selected = None
        for row in candidates:
            if str(row.get("id")) == reference:
                selected = row
                break
        if selected is None:
            folded = reference.casefold()
            for row in candidates:
                if norm(row.get("登记编号")).casefold() == folded:
                    selected = row
                    break
        if selected is None and sender:
            for row in candidates:
                if norm(row.get("受托人")) == norm(sender):
                    selected = row
                    break
        if selected is None:
            # 被撤权或被后面的委托取代时，要区分「不存在」和「已失效」。
            stale = next(
                (
                    row for row in rows
                    if norm(row.get("代表队")) == norm(team)
                    and str(row.get("id")) == reference
                    and same_slot(row, slot_id)
                ),
                None,
            )
            if stale is not None:
                state = norm(
                    stale.get("授权状态") or stale.get("委托状态") or stale.get("status")
                )
                return None, (
                    f"委托「{reference}」当前不是该场次的当前授权"
                    f"（状态：{state or '已失效'}）"
                )
            return None, (
                f"委托「{reference}」不属于代表队「{team}」在该场次的有效授权"
            )
    else:
        if sender:
            by_sender = [
                row for row in candidates
                if norm(row.get("受托人")) == norm(sender)
            ]
            if by_sender:
                candidates = by_sender
        if len(candidates) > 1:
            # 收件时可能同时收到同一案的多份委托；以最新签发并标记为
            # 当前授权的一份为准，否则要求调用方明确指定。
            current = [row for row in candidates if row.get("当前授权")]
            if len(current) == 1:
                candidates = current
            else:
                names = "、".join(
                    f"{norm(row.get('受托人'))}({norm(row.get('登记编号')) or row.get('id')})"
                    for row in candidates
                )
                return None, f"该场次存在多份有效委托（{names}），请指定使用委托"
        selected = candidates[0]

    if sender and norm(selected.get("受托人")) != norm(sender):
        return None, (
            f"提交人「{sender}」不是委托「{norm(selected.get('登记编号')) or selected.get('id')}」"
            f"列明的受托人「{norm(selected.get('受托人'))}」"
        )
    if not permission_allows(selected.get("代理权限"), purpose):
        return None, (
            f"委托「{norm(selected.get('登记编号')) or selected.get('id')}」未授予"
            f"「{purpose}」权限"
        )
    return selected, None


def current_delegation(team: str, slot_id: str) -> dict[str, Any] | None:
    candidates = [
        row for row in store.rows("protest_delegation")
        if norm(row.get("代表队")) == norm(team)
        and same_slot(row, slot_id)
        and delegation_current(row)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda row: int(row.get("id", 0)))


# ---------------------------------------------------------------------------
# 材料
# ---------------------------------------------------------------------------

def fingerprint(values: dict[str, Any]) -> tuple[str | None, str | None]:
    summary = ""
    for field in ("材料摘要", "材料指纹", "内容摘要", "摘要", "材料哈希"):
        if norm(values.get(field)):
            summary = alias_text(values.get(field))
            break
    if not summary:
        name = alias_text(values.get("材料名称") or values.get("材料标题") or values.get("名称"))
        body = alias_text(
            values.get("材料内容") or values.get("内容") or values.get("正文")
            or values.get("材料说明")
        )
        # 材料名称可能被两位受托人各自改写，去重应优先依据内容。
        if body:
            summary = f"{body}|{name}" if name else body
        elif name:
            summary = name
    if not summary:
        return None, "缺少材料摘要或材料名称，无法登记及去重"
    return summary, None


def material_status(row: dict[str, Any]) -> str:
    return norm(row.get("受理状态") or row.get("status"))


def sort_materials(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        rows,
        key=lambda row: (
            norm(row.get("送达时间")),
            int(row.get("id", 0)),
        ),
    )


def dedupe_usable(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一案中同一摘要只保留一份可消费材料。

    只有「已受理」的材料能被仲裁消费；同一摘要同时存在多份受理记录时，
    取最早受理的一份，旧代理与新代理重复提交不会形成第二份可用材料。
    """
    accepted: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if material_status(row) != "已受理":
            continue
        digest = norm(row.get("材料摘要")) or f"id:{row.get('id')}"
        accepted.setdefault(digest, []).append(row)
    result = []
    for group in accepted.values():
        result.append(sorted(
            group,
            key=lambda row: (norm(row.get("受理时间")), int(row.get("id", 0))),
        )[0])
    return sort_materials(result)
