"""申诉处理领域服务：仲裁申诉后影响对应场次的成绩状态，冻结或解冻成绩记录。

受理与补交由 `protest_receipt` / `protest_delegation` / `protest_material`
三个模块共同约束：材料必须凭可用的受理回执、由当前授权受托人提交，仲裁
环节只消费已受理且未重复的材料。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import protest_support as support
from app.store import store


class ProtestService(BaseModuleService):
    MODULE = "protest"
    ENTITY = "申诉记录"
    OPERATION_TERM = "仲裁申诉"
    ACTION_HOLD = None
    LIST_FIELDS = ["申诉方", "争议场次", "场次编号", "申诉理由", "仲裁结果", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["申诉方", "争议场次", "申诉理由"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"仲裁申诉": "已确认", "提交确认": "待确认", "撤回记录": "已撤回", "结案": "已确认"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def __init__(self):
        self.material_service = None

    def _material_service(self):
        if self.material_service is None:
            from app.services.protest_material import ProtestMaterialService
            self.material_service = ProtestMaterialService()
        return self.material_service

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        match_name = (values.get("争议场次") or "").strip()
        if match_name:
            requested = support.norm(values.get("场次编号"))
            if requested:
                slot, error = support.lookup_match(requested)
                if slot is None:
                    return error
                # 显式指定场次时，争议场次描述仍需指向同一场次或同一赛项。
                described = support.norm(match_name)
                if described not in (
                    support.norm(slot.get("所属赛项")),
                    support.slot_key(slot),
                    support.norm(slot.get("对阵双方")),
                    str(slot.get("id")),
                ):
                    return (
                        f"场次编号 {requested} 与争议场次「{match_name}」不一致"
                    )
                values["场次编号"] = str(slot.get("id"))
                values["所属赛项"] = support.norm(slot.get("所属赛项"))
            else:
                slot, error = support.lookup_match(match_name)
                if slot is not None:
                    values["场次编号"] = str(slot.get("id"))
                    values["所属赛项"] = support.norm(slot.get("所属赛项"))
                elif error and "存在多个场次" not in error:
                    return error
                # 赛项下存在多个场次时，案件仍可先按赛项登记；后续委托与
                # 材料必须落到具体场次，不能借同赛项其它组次共享资格。

        # 校验申诉方代表队存在
        protester = (values.get("申诉方") or "").strip()
        if protester:
            rosters = store.cross_read("team_roster")
            roster = next((r for r in rosters if r.get("代表队名称") == protester), None)
            if roster is None:
                return f"申诉方「{protester}」不是已注册的代表队"
            if roster.get("status") != "已确认":
                return f"申诉方「{protester}」代表队名册尚未审核"

        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "仲裁申诉":
            match_name = (entry.get("争议场次") or "").strip()
            slot = None
            if match_name:
                slot, error = support.lookup_match(
                    entry.get("场次编号") or match_name
                )
                if slot is not None:
                    entry["场次编号"] = str(slot.get("id"))
                elif error and "存在多个场次" not in error:
                    return error or f"争议场次「{match_name}」不存在"

            # 仲裁结果必填
            arbitration = (entry.get("仲裁结果") or "").strip()
            if not arbitration:
                return "仲裁申诉需填写仲裁结果"

            # 仲裁只能消费已受理的材料；未受理的原件需由当前受托人补签。
            # 已有可用材料时，未受理的送达件不进入仲裁（也不阻塞仲裁）。
            package = self._material_service().arbitration_package(
                entry, str(slot.get("id")) if slot else None
            )
            if not package["consumed"] and package["pending"]:
                first = package["pending"][0]
                if not first["needs_resign"]:
                    return (
                        f"材料「{first['材料摘要']}」已由「{first['原发送人']}」送达，"
                        "但尚未受理入卷；请先受理后再提交仲裁"
                    )
                if first.get("successor"):
                    return (
                        f"材料「{first['材料摘要']}」由原受托人「{first['原发送人']}」"
                        "送达后尚未受理，原授权已失效，不能直接使用；"
                        f"需由当前受托人「{first['successor']}」补签并受理后才能仲裁"
                    )
                return (
                    f"材料「{first['材料摘要']}」由原受托人「{first['原发送人']}」"
                    "送达后尚未受理，且该场次暂无有效委托；"
                    "请先签发接续委托并由新受托人补签后再仲裁"
                )
        if action in ("撤回记录", "结案"):
            state = support.norm(entry.get("status"))
            if state == "已撤回":
                return "申诉已撤回，无需重复操作"
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        """仲裁申诉后处理：根据仲裁结果冻结/解冻成绩、调整场次状态。"""
        if action == "仲裁申诉":
            match_name = (entry.get("争议场次") or "").strip()
            arbitration = (entry.get("仲裁结果") or "").strip()
            protest_id = str(entry.get("id", entry_id))

            if "申诉成立" in arbitration or "改判" in arbitration:
                self._freeze_scores(match_name, protest_id)

            if "申诉驳回" in arbitration or "维持" in arbitration:
                self._unfreeze_scores(match_name, protest_id)

            support.close_receipts_for_protest(
                int(entry.get("id", entry_id)), "申诉已仲裁，受理回执关闭"
            )
        elif action in ("撤回记录", "结案"):
            support.close_receipts_for_protest(
                int(entry.get("id", entry_id)), "申诉已撤回，受理回执关闭"
            )

    def arbitration_materials(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """查询仲裁实际可用的材料，并判断原件是否需要新代理补签。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"申诉记录 {entry_id} 不存在或已归档"
        slot_id = None
        if entry.get("争议场次"):
            slot, _error = support.lookup_match(
                entry.get("场次编号") or entry.get("争议场次")
            )
            slot_id = str(slot.get("id")) if slot else None
        package = self._material_service().arbitration_package(entry, slot_id)
        package["protest_status"] = support.norm(entry.get("status"))
        package["arbitration"] = support.norm(entry.get("仲裁结果"))

        receipt = support.usable_receipt_for(entry, slot_id)
        if receipt is None:
            package["receipt"] = {
                "available": False,
                "message": "该案没有可用的申诉受理回执，不能再补交材料",
            }
        else:
            package["receipt"] = {
                "available": True,
                "id": receipt.get("id"),
                "回执编号": support.norm(receipt.get("回执编号")),
                "受理状态": support.norm(
                    receipt.get("受理状态") or receipt.get("status")
                ),
                "受理时间": support.norm(receipt.get("受理时间")),
                "受理人": support.norm(receipt.get("受理人")),
            }
        package["current_delegation"] = None
        if slot_id:
            current = support.current_delegation(support.protest_team(entry), slot_id)
            if current is not None:
                package["current_delegation"] = {
                    "id": current.get("id"),
                    "登记编号": support.norm(current.get("登记编号")),
                    "受托人": support.norm(current.get("受托人")),
                    "代理权限": support.norm(current.get("代理权限")),
                }
        return package, "仲裁材料可用性已核对"

    def arbitrate(
        self, entry_id: int, result: str
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        """登记仲裁结果并执行仲裁，返回仲裁实际消费的材料。

        仲裁结果必须与仲裁动作绑定，避免先改结果、材料尚未到位就冻结成绩。
        """
        result = (result or "").strip()
        if not result:
            return None, "仲裁申诉需填写仲裁结果", None
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"申诉记录 {entry_id} 不存在或已归档", None
            previous = entry.get("仲裁结果")
            entry["仲裁结果"] = result
            entry, message = self._run_action(entry_id, "仲裁申诉")
            if entry is None:
                # 仲裁未成立时不留下结果，保证材料与结果一致。
                stored = store.find(self.MODULE, entry_id)
                if stored is not None:
                    stored["仲裁结果"] = previous
                return None, message, None
        package = self.arbitration_materials(entry_id)[0]
        return entry, message, package


    def _freeze_scores(self, match_name: str, protest_id: str) -> None:
        """冻结争议场次相关的成绩记录和场次状态。"""
        if not match_name:
            return
        with store.edit("match_slot"):
            match_slots = store.rows("match_slot")
            for m in match_slots:
                if m.get("所属赛项") == match_name and m.get("status") == "已确认":
                    m["status"] = "已撤回"
                    m["pending"] = False
                    m["abnormal"] = True
                    m["备注说明"] = f"申诉 {protest_id} 成立，场次待重排"

        with store.edit("score_entry"):
            score_entries = store.rows("score_entry")
            for se in score_entries:
                se_match = (se.get("对应场次") or "").strip()
                if se_match == match_name:
                    se["frozen_by_protest"] = protest_id
                    se["status"] = "已撤回"
                    se["abnormal"] = True
                    se["pending"] = False

        # 更新排名为异常
        with store.edit("ranking"):
            rankings = store.rows("ranking")
            for r in rankings:
                if (r.get("计算依据") or "").strip() == match_name:
                    r["abnormal"] = True
                    r["备注说明"] = f"申诉 {protest_id} 成立，排名待重算"

    def _unfreeze_scores(self, match_name: str, protest_id: str) -> None:
        """解冻：申诉驳回后恢复成绩和场次状态。"""
        if not match_name:
            return
        with store.edit("score_entry"):
            score_entries = store.rows("score_entry")
            for se in score_entries:
                se_match = (se.get("对应场次") or "").strip()
                if se_match == match_name and se.get("frozen_by_protest") == protest_id:
                    se.pop("frozen_by_protest", None)
                    se["status"] = "待确认"
                    se["abnormal"] = False
                    se["pending"] = True

        with store.edit("match_slot"):
            match_slots = store.rows("match_slot")
            for m in match_slots:
                if m.get("所属赛项") == match_name and m.get("status") == "已撤回":
                    m["status"] = "已确认"
                    m["abnormal"] = False
                    m["pending"] = False
                    m["备注说明"] = f"申诉 {protest_id} 驳回，场次已恢复"

        # 恢复排名为正常
        with store.edit("ranking"):
            rankings = store.rows("ranking")
            for r in rankings:
                if (r.get("计算依据") or "").strip() == match_name:
                    r["abnormal"] = False
                    r["备注说明"] = "申诉驳回，排名已恢复"