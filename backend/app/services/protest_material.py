"""申诉材料：送达、受理与补交。材料始终挂在原申诉案件下，不另立案件。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import protest_support as support
from app.store import store


class ProtestMaterialService(BaseModuleService):
    MODULE = "protest_material"
    ENTITY = "申诉材料"
    OPERATION_TERM = "受理材料"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "申诉ID", "争议场次", "代表队", "发送人", "材料名称",
        "材料摘要", "受理状态", "委托编号", "回执编号",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["申诉ID", "争议场次", "代表队", "发送人", "材料名称"]
    STATUS_ORDER = ["草稿", "已送达", "已受理", "已退回", "已接管", "已替代"]
    ACTION_RULES = {
        "受理材料": "已受理",
        "退回材料": "已退回",
        "重新送达": "已送达",
    }
    NEGATIVE_ACTIONS = ["退回材料", "已接管", "已替代"]

    ALIASES = {
        "申诉": "申诉ID",
        "关联申诉": "申诉ID",
        "申诉编号": "申诉ID",
        "申诉记录": "申诉ID",
        "场次": "争议场次",
        "场次编号": "场次编号",
        "关联场次": "争议场次",
        "对应场次": "争议场次",
        "队伍": "代表队",
        "申诉方": "代表队",
        "代表队名称": "代表队",
        "提交人": "发送人",
        "发送人": "发送人",
        "送达人": "发送人",
        "受托人": "发送人",
        "代理人": "发送人",
        "委托": "委托编号",
        "委托ID": "委托ID",
        "代理委托": "委托编号",
        "回执": "回执编号",
        "回执ID": "回执ID",
        "受理回执": "回执编号",
        "摘要": "材料摘要",
        "材料指纹": "材料摘要",
        "材料哈希": "材料摘要",
        "内容摘要": "材料摘要",
        "标题": "材料名称",
        "材料标题": "材料名称",
        "名称": "材料名称",
        "内容": "材料内容",
        "正文": "材料内容",
        "状态": "受理状态",
        "补交说明": "备注说明",
        "原发送人": "原发送人",
        "补签原件": "补签原件",
        "原委托": "原委托编号",
    }
    CANONICAL = [
        "id", "申诉ID", "争议场次", "场次编号", "所属赛项", "对阵双方",
        "代表队", "发送人", "材料名称", "材料摘要", "材料内容",
        "材料说明", "受理状态", "来源", "送达时间", "受理时间",
        "受理人", "委托ID", "委托编号", "委托快照", "回执ID",
        "回执编号", "回执快照", "登记编号", "负责人", "生效版本",
        "备注说明", "status", "补签原件", "原发送人", "原委托编号",
        "接管委托", "接管受托人", "回执时间", "去重键",
    ]

    # ------------------------------------------------------------- submission

    def _submit(
        self,
        values: dict[str, Any],
        *,
        source: str,
        accept_now: bool,
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """通用提交：校验回执、场次和当前授权，成功时返回材料。"""
        values = support.normalize_values(
            {key: value for key, value in values.items() if value is not None},
            self.ALIASES,
            self.CANONICAL,
        )
        values.pop("id", None)
        values.pop("status", None)

        # 代表队和场次可由申诉记录本身补齐；其余字段必须显式给出。
        missing = [
            field for field in ("申诉ID", "发送人", "材料名称")
            if not support.norm(values.get(field))
        ]
        if missing:
            return None, f"缺少必填字段：{'、'.join(missing)}", False

        protest, error = support.resolve_protest(values.get("申诉ID"))
        if protest is None:
            return None, error or "关联申诉不存在", False
        if support.norm(protest.get("status")) in {"已撤回", "已关闭"}:
            return None, (
                f"申诉「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                f"当前状态为「{support.norm(protest.get('status'))}」，不能再提交材料"
            ), False
        values["申诉ID"] = str(protest.get("id"))

        team = support.norm(values.get("代表队")) or support.protest_team(protest)
        if not team:
            return None, "缺少代表队", False
        if support.protest_team(protest) and team != support.protest_team(protest):
            return None, (
                f"申诉「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                f"的申诉方为「{support.protest_team(protest)}」，"
                f"「{team}」无权提交该案材料"
            ), False
        values["代表队"] = team

        # 缺少场次时由申诉记录本身确定；申诉未绑定具体场次才要求补齐。
        slot_reference = (
            support.norm(values.get("场次编号"))
            or support.norm(values.get("争议场次"))
        )
        protest_slot = support.protest_slot_id(protest)
        slot, error = support.lookup_match(slot_reference or protest_slot)
        if slot is None:
            return None, error or "缺少争议场次，不能确定材料归属", False
        if protest_slot is not None and protest_slot != str(slot.get("id")):
            return None, (
                f"场次「{support.slot_key(slot)}」不是申诉"
                f"「{support.norm(protest.get('登记编号')) or protest.get('id')}」"
                "指向的争议场次"
            ), False
        if support.protest_event_name(protest) and (
            support.protest_event_name(protest) != support.norm(slot.get("所属赛项"))
        ):
            return None, "材料场次与申诉所述争议赛项不一致", False
        values.update(support.slot_context(slot))

        receipt, error = support.resolve_receipt(
            values.get("回执编号") or values.get("回执ID"), protest
        )
        if receipt is None:
            return None, error or "缺少可用的申诉受理回执", False
        ok, message = support.receipt_usable(receipt)
        if not ok:
            return None, f"受理回执不可用：{message}", False
        if support.row_slot_id(receipt) not in (None, str(slot.get("id"))):
            return None, "受理回执绑定的场次与材料场次不一致", False
        if support.norm(receipt.get("代表队")) not in ("", team):
            return None, "受理回执不属于当前代表队", False

        sender = support.norm(values.get("发送人"))
        if not sender:
            return None, "缺少发送人（受托人）", False
        purpose = "补交材料" if source == "补交" else "提交申诉材料"
        delegation, error = support.resolve_delegation(
            values.get("委托编号") or values.get("委托ID"),
            team=team,
            slot_id=str(slot.get("id")),
            sender=sender,
            purpose=purpose,
        )
        if delegation is None:
            return None, f"无权提交：{error}", False

        digest, error = support.fingerprint(values)
        if digest is None:
            return None, error, False
        values["材料摘要"] = digest
        if not support.norm(values.get("材料名称")):
            values["材料名称"] = digest[:40]

        rows = store.rows(self.MODULE)

        # 同一代表队 + 同一场次 + 同一摘要视为同一份材料：已在其它申诉
        # 案件登记的，也沿用原记录，不另立第二份案件。
        other_case = next(
            (
                row for row in rows
                if support.norm(row.get("代表队")) == team
                and support.row_slot_id(row) == str(slot.get("id"))
                and support.norm(row.get("材料摘要")) == digest
                and support.norm(row.get("申诉ID")) != str(protest.get("id"))
                and support.material_status(row) in {"已受理", "已送达"}
            ),
            None,
        )
        if other_case is not None:
            state = support.material_status(other_case)
            location = (
                f"申诉「{support.norm(other_case.get('申诉ID'))}」"
                f"（{support.norm(other_case.get('登记编号')) or other_case.get('id')}）"
            )
            if state == "已受理":
                return other_case, (
                    f"材料「{digest}」已在{location}受理入卷，"
                    "同一份材料不另立案件"
                ), True
            return None, (
                f"材料「{digest}」已在{location}登记但尚未受理；"
                "请在该案件的补交接口办理，不另立案件"
            ), False

        # 同一案、同一场次、同一摘要只保留一份在卷材料。先看是否已有
        # 已受理记录，避免旧代理与新代理同时补交时形成第二份可用材料。
        for row in rows:
            if support.norm(row.get("申诉ID")) != str(protest.get("id")):
                continue
            if support.row_slot_id(row) != str(slot.get("id")):
                continue
            if support.norm(row.get("材料摘要")) != digest:
                continue
            state = support.material_status(row)
            if state == "已受理":
                return row, (
                    f"材料「{digest}」已由「{support.norm(row.get('发送人'))}」"
                    f"于 {support.norm(row.get('受理时间')) or '此前'} 受理入卷"
                    f"（{support.norm(row.get('登记编号')) or row.get('id')}）；"
                    "仲裁只消费这一份，不再登记新的材料"
                ), True
            if state == "已送达":
                same_delegate = (
                    support.norm(row.get("发送人")) == sender
                    and support.norm(row.get("委托ID")) == str(delegation.get("id"))
                )
                if not accept_now:
                    # 两位受托人（旧代理/新代理）可能同时送达同一份材料：
                    # 收件只保留先到的一份，后到者合并引用。
                    if not same_delegate:
                        row["合并来源"] = (
                            f"{support.norm(row.get('合并来源'))}、{sender}".strip("、")
                        )
                        row["备注说明"] = (
                            f"{support.norm(row.get('备注说明'))}；"
                            f"{sender} 同时送达同一份材料"
                        ).strip("；")
                    return row, (
                        f"材料「{digest}」已由「{support.norm(row.get('发送人'))}」"
                        "送达，同一份材料只保留一条记录"
                    ), True
                if same_delegate:
                    # 同一受托人先送达、后补交同一份材料：就地受理这一份。
                    row["受理状态"] = "已受理"
                    row["status"] = "已受理"
                    row["pending"] = False
                    row["abnormal"] = False
                    row["来源"] = "补交"
                    row["受理时间"] = support.now_text()
                    row["受理人"] = (
                        support.norm(receipt.get("受理人")) or "仲裁组"
                    )
                    return row, (
                        f"材料「{digest}」此前已送达，本次补交直接受理入卷"
                    ), True
                # 补交入卷时，先到的送达件被这一份替代，仲裁仍只消费一份。
                values["补签原件"] = str(row.get("id"))
                values["原发送人"] = support.norm(row.get("发送人"))
                values["原委托编号"] = support.norm(row.get("委托编号"))
                self._supersede(row, values)
                break

        values.update({
            "委托ID": str(delegation.get("id")),
            "委托编号": support.norm(delegation.get("登记编号")),
            "委托快照": self._delegation_snapshot(delegation),
            "回执ID": str(receipt.get("id")),
            "回执编号": support.norm(receipt.get("回执编号")),
            "回执快照": {
                "回执编号": support.norm(receipt.get("回执编号")),
                "受理状态": support.norm(receipt.get("受理状态") or receipt.get("status")),
                "受理时间": support.norm(receipt.get("受理时间")),
                "受理人": support.norm(receipt.get("受理人")),
            },
            "发送人": sender,
            "来源": source,
            "送达时间": support.now_text(),
            "去重键": f"{protest.get('id')}|{slot.get('id')}|{digest}",
        })
        if accept_now:
            values["受理时间"] = values["送达时间"]
            values["受理人"] = support.norm(receipt.get("受理人")) or "仲裁组"

        original = next(
            (
                row for row in rows
                if support.norm(row.get("去重键")) == values["去重键"]
                and support.material_status(row) in {"已接管", "已退回"}
            ),
            None,
        )
        if original is not None:
            values["补签原件"] = str(original.get("id"))
            values["原发送人"] = support.norm(original.get("发送人"))
            values["原委托编号"] = support.norm(original.get("委托编号"))
            self._supersede(original, values)

        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update(values)
        entry["受理状态"] = "已受理" if accept_now else "已送达"
        entry["status"] = entry["受理状态"]
        entry["pending"] = not accept_now
        entry["abnormal"] = False
        entry.setdefault("登记编号", support.next_number("MATE-", rows))
        entry.setdefault("负责人", "仲裁组")
        entry.setdefault("生效版本", "v1.0")
        rows.append(entry)
        return entry, f"{self.ENTITY}已{'入卷' if accept_now else '送达'}", False

    @staticmethod
    def _delegation_snapshot(delegation: dict[str, Any]) -> dict[str, Any]:
        return {
            "委托ID": delegation.get("id"),
            "委托编号": support.norm(delegation.get("登记编号")),
            "代表队": support.norm(delegation.get("代表队")),
            "争议场次": support.norm(delegation.get("争议场次")),
            "受托人": support.norm(delegation.get("受托人")),
            "委托人": support.norm(delegation.get("委托人")),
            "代理权限": support.norm(delegation.get("代理权限")),
        }

    @staticmethod
    def _supersede(original: dict[str, Any], values: dict[str, Any]) -> None:
        original["状态"] = "已替代"
        original["受理状态"] = "已替代"
        original["pending"] = False
        original["替代材料"] = values.get("材料摘要")
        original["替代时间"] = support.now_text()
        original["备注说明"] = (
            f"{support.norm(original.get('备注说明'))}；"
            f"由「{values.get('发送人')}」按委托"
            f"{values.get('委托编号') or values.get('委托ID')} 补签替代"
        ).strip("；")

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, message, _duplicate = self._submit(
            values, source=support.norm(values.get("来源")) or "送达", accept_now=False
        )
        if entry is None:
            return None, [message]
        return entry, []

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        # 登记走 `_create_entry` 完成完整提交；这里只做必填检查，避免
        # 校验阶段产生合并/替代等写副作用。
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not support.norm(values.get(field))
        ]
        if missing:
            return f"缺少必填字段：{'、'.join(missing)}"
        return None

    def supplement(
        self, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str, bool, bool]:
        """补交接口：材料直接入卷；仅凭仍可用的回执和当前授权。"""
        with store.edit(self.MODULE):
            entry, message, duplicate = self._submit(
                dict(values), source="补交", accept_now=True
            )
        return entry, message, entry is not None, duplicate

    # ---------------------------------------------------------------- actions

    def _cross_action_validate(
        self, entry_id: int, action: str, entry: dict[str, Any]
    ) -> str | None:
        state = support.material_status(entry)
        if action == "受理材料":
            if state == "已受理":
                return "材料已受理，无需重复操作"
            if state != "已送达":
                return (
                    f"材料当前状态为「{state}」，不能直接受理；"
                    "如原授权已撤回，请由接续受托人补签后提交"
                )
            receipt, error = support.resolve_receipt(
                entry.get("回执编号") or entry.get("回执ID"),
                support.resolve_protest(entry.get("申诉ID"))[0],
            )
            if receipt is None:
                return error
            ok, message = support.receipt_usable(receipt)
            if not ok:
                return f"受理回执不可用：{message}"
            slot_id = support.row_slot_id(entry)
            if slot_id is None:
                return "材料没有绑定有效场次"
            if support.row_slot_id(receipt) not in (None, slot_id):
                return "受理回执绑定的场次与材料场次不一致"
            delegation = next(
                (
                    row for row in store.cross_read("protest_delegation")
                    if str(row.get("id")) == support.norm(entry.get("委托ID"))
                ),
                None,
            )
            if delegation is None or not support.delegation_current(delegation):
                successor = support.current_delegation(
                    support.norm(entry.get("代表队")), slot_id
                )
                if successor is not None:
                    return (
                        f"原委托已失效，不能直接受理；"
                        f"请由当前受托人「{support.norm(successor.get('受托人'))}」补签后提交"
                    )
                return "原委托已失效，且该场次没有新的有效委托，材料不能入卷"
        if action == "退回材料" and state in {"已替代", "已退回"}:
            return f"材料当前状态为「{state}」，无需退回"
        return None

    def _cross_action_post(
        self, entry_id: int, action: str, entry: dict[str, Any], old_status: str
    ) -> None:
        if action == "受理材料":
            entry["受理状态"] = "已受理"
            entry["受理时间"] = support.now_text()
            entry["受理人"] = support.norm(entry.get("受理人")) or "仲裁组"
            entry["pending"] = False
            entry["abnormal"] = False
        elif action == "退回材料":
            entry["受理状态"] = "已退回"
            entry["pending"] = False
            entry["abnormal"] = True
            if not support.norm(entry.get("退回原因")):
                entry["退回原因"] = (
                    support.norm(entry.get("备注说明")) or "材料不符合入卷条件"
                )
        elif action == "重新送达":
            entry["受理状态"] = "已送达"
            entry["pending"] = True
            entry["abnormal"] = False

    # ------------------------------------------------------- arbitration view

    def arbitration_package(
        self, protest: dict[str, Any], slot_id: str | None = None
    ) -> dict[str, Any]:
        """返回仲裁可实际消费的材料，并指出旧代理原件是否需要新代理补签。

        已受理材料不受事后撤权影响；同一摘要只消费一份。未受理的原始材料
        即使由原受托人送达，也不能直接使用，需要当前受托人补签。
        """
        rows = [
            row for row in store.rows(self.MODULE)
            if support.norm(row.get("申诉ID")) == str(protest.get("id"))
            and (slot_id is None or support.row_slot_id(row) == str(slot_id))
        ]
        usable = support.dedupe_usable(rows)
        consumed = []
        digests = set()
        for row in usable:
            digest = support.norm(row.get("材料摘要"))
            digests.add(digest)
            consumed.append({
                "材料编号": support.norm(row.get("登记编号")) or row.get("id"),
                "材料名称": support.norm(row.get("材料名称")),
                "材料摘要": digest,
                "发送人": support.norm(row.get("发送人")),
                "受理时间": support.norm(row.get("受理时间")),
                "受理人": support.norm(row.get("受理人")),
                "委托编号": support.norm(row.get("委托编号")),
                "委托快照": row.get("委托快照") or {},
                "回执编号": support.norm(row.get("回执编号")),
            })

        pending = []
        for row in support.sort_materials(rows):
            state = support.material_status(row)
            if state not in {"已送达", "已接管", "已退回"}:
                continue
            digest = support.norm(row.get("材料摘要"))
            if digest in digests:
                continue
            slot = support.row_slot_id(row)
            current = None
            if slot:
                current = support.current_delegation(
                    support.norm(row.get("代表队")), slot
                )
            delegation_still_active = self._delegation_active(row.get("委托ID"))
            successor = None
            if not delegation_still_active and slot:
                successor = current
            needs_resign = not delegation_still_active
            pending.append({
                "材料编号": support.norm(row.get("登记编号")) or row.get("id"),
                "材料名称": support.norm(row.get("材料名称")),
                "材料摘要": digest,
                "原发送人": support.norm(row.get("发送人")),
                "原委托编号": support.norm(row.get("委托编号")),
                "原委托是否仍有效": delegation_still_active,
                "状态": state,
                "can_use_original": False,
                "needs_resign": needs_resign,
                "successor": (
                    support.norm(successor.get("受托人")) if successor else ""
                ),
                "successor_delegation": (
                    support.norm(successor.get("登记编号")) if successor else ""
                ),
                "说明": (
                    (
                        "原授权仍有效，但材料尚未受理，需先受理后才能被仲裁消费"
                        if not needs_resign else
                        "原件由「{}」送达但未受理，授权已失效，不能直接使用".format(
                            support.norm(row.get("发送人"))
                        )
                    )
                    + (
                        f"；请由当前受托人「{support.norm(successor.get('受托人'))}」补签"
                        if successor else
                        ("；该场次暂无有效委托，需先签发接续委托" if needs_resign else "")
                    )
                ),
            })

        return {
            "protest_id": protest.get("id"),
            "protest_number": support.norm(protest.get("登记编号")),
            "slot": slot_id,
            "consumed": consumed,
            "pending": pending,
            "can_use_original_only": bool(pending) and not consumed,
            "needs_resign": any(item["needs_resign"] for item in pending),
            "summary": (
                "没有可用材料"
                if not consumed and not pending
                else (
                    "仅可使用原代理已受理的材料"
                    if consumed and not pending
                    else (
                        "需由当前受托人补签后才能仲裁"
                        if pending and not consumed
                        else "已受理材料可用，其余需补签"
                    )
                )
            ),
        }

    @staticmethod
    def _delegation_active(delegation_id: Any) -> bool:
        reference = support.norm(delegation_id)
        if not reference:
            return False
        return any(
            str(row.get("id")) == reference and support.delegation_current(row)
            for row in store.rows("protest_delegation")
        )

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        rows = store.rows(self.MODULE)
        base["accepted"] = sum(
            1 for row in rows if support.material_status(row) == "已受理"
        )
        return base
