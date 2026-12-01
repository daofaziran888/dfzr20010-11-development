"""申诉受理回执：一个申诉案件对应一份受理回执，补交材料必须凭可用回执入卷。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import protest_support as support
from app.store import store


class ProtestReceiptService(BaseModuleService):
    MODULE = "protest_receipt"
    ENTITY = "申诉受理回执"
    OPERATION_TERM = "签发回执"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "回执编号", "关联申诉", "代表队", "争议场次", "受理状态",
        "受理人", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联申诉", "代表队", "争议场次"]
    STATUS_ORDER = ["草稿", "待确认", "已签发", "已关闭"]
    ACTION_RULES = {
        "签发回执": "已签发",
        "关闭回执": "已关闭",
        "提交确认": "待确认",
    }
    NEGATIVE_ACTIONS = ["关闭回执"]

    ALIASES = {
        "申诉": "关联申诉",
        "申诉ID": "关联申诉",
        "申诉编号": "关联申诉",
        "关联申诉ID": "关联申诉",
        "队伍": "代表队",
        "申诉方": "代表队",
        "代表队名称": "代表队",
        "场次": "争议场次",
        "场次编号": "争议场次",
        "对应场次": "争议场次",
        "关联场次": "争议场次",
        "状态": "受理状态",
        "回执状态": "受理状态",
        "有效期至": "失效时间",
        "时效": "失效时间",
    }
    CANONICAL = [
        "id", "回执编号", "关联申诉", "申诉ID", "代表队", "争议场次",
        "场次编号", "所属赛项", "对阵双方", "受理状态", "受理时间",
        "受理人", "失效时间", "登记编号", "负责人", "生效版本",
        "备注说明", "status", "关闭时间", "关闭原因",
    ]

    def _prepare(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = support.normalize_values(
            {key: value for key, value in values.items() if value is not None},
            self.ALIASES,
            self.CANONICAL,
        )
        values.pop("id", None)
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not support.norm(values.get(field))
        ]
        if missing:
            return None, [f"缺少必填字段：{'、'.join(missing)}"]

        protest, error = support.resolve_protest(values.get("关联申诉"))
        if protest is None:
            return None, [error or "关联申诉不存在"]
        values["关联申诉"] = str(protest.get("id"))

        team = support.norm(values.get("代表队"))
        if support.protest_team(protest) and team != support.protest_team(protest):
            return None, [
                f"申诉「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                f"的申诉方为「{support.protest_team(protest)}」，"
                f"不能由「{team}」取得受理回执"
            ]

        slot, error = support.lookup_match(values.get("场次编号") or values.get("争议场次"))
        if slot is None:
            return None, [error or "争议场次不存在"]
        protest_slot = support.protest_slot_id(protest)
        if protest_slot is not None and protest_slot != str(slot.get("id")):
            return None, [
                f"场次「{support.slot_key(slot)}」不是申诉"
                f"「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                "指向的争议场次"
            ]
        if support.protest_event_name(protest) and (
            support.protest_event_name(protest) != support.norm(slot.get("所属赛项"))
        ):
            return None, [
                f"场次「{support.slot_key(slot)}」的赛项与申诉所述争议赛项不一致"
            ]
        values.update(support.slot_context(slot))
        values["代表队"] = team

        existing = next(
            (
                row for row in store.rows(self.MODULE)
                if support.receipt_linked_protest(row) == str(protest.get("id"))
                and support.norm(row.get("受理状态") or row.get("status"))
                not in support.CLOSED_RECEIPT_STATES | {"草稿", "待确认"}
            ),
            None,
        )
        if existing is not None:
            return None, [
                f"申诉「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                f"已签发受理回执"
                f"「{support.norm(existing.get('回执编号')) or existing.get('id')}」，"
                "补交材料请直接使用该回执"
            ]

        state = support.norm(values.get("受理状态"))
        if not support.norm(values.get("回执编号")):
            values["回执编号"] = support.next_number(
                "RCPT-", store.rows(self.MODULE), field="回执编号"
            )
        values["受理状态"] = state if state in {"草稿", "待确认"} else "待确认"
        return values, []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values, errors = self._prepare(values)
        if errors:
            return None, errors
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update(values)
        entry["status"] = "草稿" if values.get("受理状态") == "草稿" else "待确认"
        entry["pending"] = True
        entry["abnormal"] = False
        entry.setdefault("受理人", support.norm(entry.get("负责人")) or "仲裁组")
        entry.setdefault("登记编号", entry.get("回执编号"))
        entry.setdefault("负责人", entry.get("受理人") or "仲裁组")
        entry.setdefault("生效版本", "v1.0")
        rows.append(entry)
        return entry, []

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        # 登记由 `_create_entry` 完成；校验阶段只读，避免重复扣号。
        return None

    def _cross_action_validate(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> str | None:
        if action == "签发回执":
            state = support.norm(entry.get("受理状态") or entry.get("status"))
            if state in support.CLOSED_RECEIPT_STATES:
                return f"回执「{entry.get('回执编号') or entry_id}」已关闭，不能重新签发"
            if state in support.USABLE_RECEIPT_STATES:
                return f"回执「{entry.get('回执编号') or entry_id}」已签发，无需重复操作"
            if support.is_expired(entry.get("失效时间")):
                return "回执已过有效期，请重新登记"
            protest, error = support.resolve_protest(entry.get("关联申诉"))
            if protest is None:
                return error
            if support.norm(protest.get("status")) in {"已撤回", "已关闭"}:
                return (
                    f"关联申诉「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                    f"当前状态为「{support.norm(protest.get('status'))}」，不能签发回执"
                )
            slot_id = support.row_slot_id(entry)
            if slot_id is None:
                return "回执没有绑定有效场次"
            other = next(
                (
                    row for row in store.rows(self.MODULE)
                    if row is not entry
                    and support.receipt_linked_protest(row) == str(protest.get("id"))
                    and support.receipt_usable(row)[0]
                ),
                None,
            )
            if other is not None:
                return (
                    f"该申诉已有可用回执"
                    f"「{support.norm(other.get('回执编号')) or other.get('id')}」"
                )
        if action == "关闭回执":
            state = support.norm(entry.get("受理状态") or entry.get("status"))
            if state in support.CLOSED_RECEIPT_STATES:
                return "回执已关闭，无需重复操作"
        return None

    def _cross_action_post(
        self, entry_id: int, action: str, entry: dict[str, Any], old_status: str
    ) -> None:
        if action == "签发回执":
            entry["受理状态"] = "可用"
            entry["受理时间"] = entry.get("受理时间") or support.now_text()
            entry["受理人"] = support.norm(entry.get("受理人")) or "仲裁组"
            entry.pop("关闭时间", None)
            entry.pop("关闭原因", None)
        elif action == "关闭回执":
            entry["受理状态"] = "已关闭"
            entry["关闭时间"] = entry.get("关闭时间") or support.now_text()
            entry["关闭原因"] = (
                support.norm(entry.get("关闭原因"))
                or support.norm(entry.get("备注说明"))
                or "受理回执已关闭"
            )
        elif action == "提交确认":
            entry["受理状态"] = "待确认"

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["usable"] = sum(1 for row in rows if support.receipt_usable(row)[0])
        return base
