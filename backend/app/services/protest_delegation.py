"""代表队申诉委托：把代理资格绑定到具体场次，并记录撤权后的接续关系。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import protest_support as support
from app.store import store


class ProtestDelegationService(BaseModuleService):
    MODULE = "protest_delegation"
    ENTITY = "申诉代理委托"
    OPERATION_TERM = "确认委托"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "代表队", "争议场次", "受托人", "委托人", "代理权限",
        "承接委托", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["代表队", "争议场次", "受托人", "委托人"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "确认委托": "已确认",
        "重新授权": "已确认",
        "提交确认": "待确认",
        "撤回委托": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回委托"]

    ALIASES = {
        "队伍": "代表队",
        "代表队名称": "代表队",
        "申诉方": "代表队",
        "队伍名称": "代表队",
        "场次": "争议场次",
        "场次编号": "争议场次",
        "争议场次编号": "争议场次",
        "对应场次": "争议场次",
        "关联场次": "争议场次",
        "代理人": "受托人",
        "受委托人": "受托人",
        "被委托人": "受托人",
        "授权人": "委托人",
        "领队": "委托人",
        "领队姓名": "委托人",
        "权限": "代理权限",
        "委托权限": "代理权限",
        "授权范围": "代理权限",
        "有效期": "失效时间",
        "截止时间": "失效时间",
        "终止时间": "失效时间",
        "原委托": "承接委托",
        "承接原委托": "承接委托",
        "接续委托": "承接委托",
        "前序委托": "承接委托",
    }
    CANONICAL = [
        "id", "代表队", "争议场次", "场次编号", "所属赛项", "对阵双方",
        "受托人", "委托人", "代理权限", "授权状态", "受托人证件",
        "登记编号", "负责人", "生效版本", "备注说明", "status",
        "失效时间", "撤回时间", "撤回人", "撤回原因", "承接委托",
        "来源材料", "签收人", "签收时间", "签发时间", "当前授权",
        "原受托人",
    ]

    # ------------------------------------------------------------------ create

    def _prepare(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = support.normalize_values(
            {key: value for key, value in values.items() if value is not None},
            self.ALIASES,
            self.CANONICAL,
        )
        values.pop("id", None)
        missing = []
        for field in self.REQUIRED_FIELDS:
            if field == "争议场次":
                # 场次可用「争议场次」或更精确的「场次编号」给出。
                if not (support.norm(values.get("争议场次"))
                        or support.norm(values.get("场次编号"))):
                    missing.append(field)
            elif not support.norm(values.get(field)):
                missing.append(field)
        if missing:
            return None, [f"缺少必填字段：{'、'.join(missing)}"]

        team = support.norm(values.get("代表队"))
        roster = next(
            (row for row in store.cross_read("team_roster")
             if support.norm(row.get("代表队名称")) == team),
            None,
        )
        if roster is None:
            return None, [f"代表队「{team}」不是已注册的代表队"]
        if roster.get("status") != "已确认":
            return None, [f"代表队「{team}」名册尚未审核，不能办理申诉委托"]

        slot, error = support.lookup_match(
            values.get("场次编号") or values.get("争议场次")
        )
        if slot is None:
            return None, [error or "争议场次不存在"]
        values.update(support.slot_context(slot))
        values["代表队"] = team

        delegate = support.norm(values.get("受托人"))
        principal = support.norm(values.get("委托人"))
        if delegate == principal:
            return None, ["委托人与受托人不能是同一人"]
        if not support.norm(values.get("代理权限")):
            values["代理权限"] = support.DEFAULT_PERMISSION

        previous_ref = support.norm(values.get("承接委托"))
        if previous_ref:
            previous = self._find_delegation(previous_ref)
            if previous is None:
                return None, [f"承接委托「{previous_ref}」不存在"]
            if support.norm(previous.get("代表队")) != team:
                return None, [f"承接委托「{previous_ref}」不属于代表队「{team}」"]
            if support.row_slot_id(previous) != str(slot.get("id")):
                return None, [
                    f"承接委托「{previous_ref}」不是场次"
                    f"「{support.slot_key(slot)}」的委托，不能跨场次接续"
                ]
            if support.delegation_active(previous):
                return None, [f"承接委托「{previous_ref}」仍有效，无需另行接续"]
            if support.norm(previous.get("承接委托")):
                return None, [f"承接委托「{previous_ref}」本身已是接续委托"]
            values["承接委托"] = str(previous.get("id"))
            values["原受托人"] = support.norm(previous.get("受托人"))

        duplicate = next(
            (row for row in store.rows(self.MODULE)
             if support.norm(row.get("代表队")) == team
             and support.row_slot_id(row) == str(slot.get("id"))
             and support.norm(row.get("受托人")) == delegate
             and support.delegation_active(row)),
            None,
        )
        if duplicate is not None:
            return None, [
                f"受托人「{delegate}」已持有该场次的有效委托"
                f"（{support.norm(duplicate.get('登记编号')) or duplicate.get('id')}），"
                "请直接使用原委托"
            ]

        values["授权状态"] = self._initial_state(values.get("授权状态"))
        values["当前授权"] = values["授权状态"] == "有效"
        return values, []

    @staticmethod
    def _initial_state(value: Any) -> str:
        state = support.norm(value)
        if state in {"有效", "授权中", "生效中", "可用"}:
            return "有效"
        if state in support.INACTIVE_DELEGATION_STATES:
            return state
        return "有效"

    def _find_delegation(self, reference: str) -> dict[str, Any] | None:
        rows = self.rows_for_lookup()
        for row in rows:
            if str(row.get("id")) == reference:
                return row
        folded = reference.casefold()
        for row in rows:
            if support.norm(row.get("登记编号")).casefold() == folded:
                return row
        return None

    @staticmethod
    def rows_for_lookup() -> list[dict[str, Any]]:
        return store.read_current("protest_delegation")

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values, errors = self._prepare(values)
        if errors:
            return None, errors
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update(values)
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry.setdefault("登记编号", support.next_number("DELE-", rows))
        entry.setdefault("负责人", support.norm(entry.get("委托人")) or "仲裁组")
        entry.setdefault("生效版本", "v1.0")
        entry.setdefault("签发时间", support.now_text())
        entry.setdefault("授权状态", "有效")
        if entry["授权状态"] == "有效":
            # 同一场次出现多份委托时（可能在收件时一并交接），最新签发且
            # 明确有效的一份作为当前授权，其余保留以便追溯。
            for row in rows:
                if (support.norm(row.get("代表队")) == entry["代表队"]
                        and support.row_slot_id(row) == entry.get("场次编号")):
                    row["当前授权"] = False
        rows.append(entry)
        return entry, []

    # ----------------------------------------------------------------- actions

    def _cross_action_validate(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> str | None:
        if action == "撤回委托":
            # 撤权不要求授权仍有效：领队出差期间随时可以收回。
            state = support.norm(entry.get("授权状态") or entry.get("委托状态"))
            if state in support.INACTIVE_DELEGATION_STATES:
                return f"委托已是「{state}」状态，无需重复撤回"
            return None
        if action in ("确认委托", "重新授权"):
            if support.delegation_active(entry):
                return f"委托「{entry.get('登记编号') or entry_id}」已是有效状态"
            if support.is_expired(entry.get("失效时间")):
                return "委托已过有效期，不能直接确认，请重新签发"
            slot_id = support.row_slot_id(entry)
            if slot_id is None:
                return "委托没有绑定有效场次"
            other = support.current_delegation(
                support.norm(entry.get("代表队")), slot_id
            )
            if other is not None and int(other.get("id", 0)) != entry_id:
                return (
                    f"该场次已授权「{support.norm(other.get('受托人'))}」，"
                    "需先撤回原委托或签发接续委托"
                )
        return None

    def _cross_action_post(
        self, entry_id: int, action: str, entry: dict[str, Any], old_status: str
    ) -> None:
        if action == "撤回委托":
            entry["授权状态"] = "已撤回"
            entry["当前授权"] = False
            entry["撤回时间"] = entry.get("撤回时间") or support.now_text()
            entry["撤回人"] = support.norm(entry.get("撤回人")) or support.norm(
                entry.get("委托人")
            )
            self._after_revocation(entry)
        elif action in ("确认委托", "重新授权"):
            entry["授权状态"] = "有效"
            entry["当前授权"] = True
            entry.pop("撤回时间", None)
            for row in store.rows(self.MODULE):
                if (row is not entry
                        and support.norm(row.get("代表队")) == support.norm(entry.get("代表队"))
                        and support.row_slot_id(row) == support.row_slot_id(entry)):
                    row["当前授权"] = False
        elif action == "提交确认":
            entry["授权状态"] = "待确认"
            entry["当前授权"] = False

    def _after_revocation(self, entry: dict[str, Any]) -> None:
        """撤权后：未受理材料标记为待接管，但案件仍可凭接续委托继续补交。

        已受理材料保持原发送人与原委托快照，不因撤权而改写，便于追溯。
        """
        slot_id = support.row_slot_id(entry)
        team = support.norm(entry.get("代表队"))
        other_active = [
            row for row in store.rows(self.MODULE)
            if row is not entry and support.delegation_current(row)
        ]
        successor = next(
            (
                row for row in other_active
                if support.norm(row.get("承接委托")) == str(entry.get("id"))
            ),
            None,
        )
        if successor is None:
            successor = next(
                (
                    row for row in other_active
                    if support.norm(row.get("代表队")) == team
                    and support.row_slot_id(row) == slot_id
                ),
                None,
            )

        with store.edit("protest_material"):
            for material in store.rows("protest_material"):
                if support.norm(material.get("委托ID")) != str(entry.get("id")):
                    continue
                if support.material_status(material) != "已送达":
                    continue
                material["status"] = "已接管"
                material["受理状态"] = "已接管"
                material["pending"] = False
                if successor is not None:
                    material["接管委托"] = str(successor.get("id"))
                    material["接管受托人"] = support.norm(successor.get("受托人"))
                note = support.norm(material.get("备注说明"))
                material["备注说明"] = (
                    f"{note}；委托 {entry.get('登记编号') or entry.get('id')} 已撤回，"
                    "该份未受理材料随原授权失效"
                ).strip("；")

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["active"] = sum(1 for row in rows if support.delegation_active(row))
        base["delegations"] = [
            {
                "id": row.get("id"),
                "team": row.get("代表队"),
                "slot": row.get("争议场次"),
                "delegate": row.get("受托人"),
                "active": support.delegation_active(row),
            }
            for row in rows
        ]
        return base
