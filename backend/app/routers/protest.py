"""申诉代理与材料补交接口。

- `POST /api/protest/{id}/materials`：补交材料，复核受理回执与当前授权。
- `GET  /api/protest/{id}/arbitration-materials`：仲裁实际可用的材料，
  以及原代理原件是否需要新代理补签。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services import protest_material as material_module
from app.services import protest_support as support
from app.services.protest import ProtestService

router = APIRouter(prefix="/api/protest", tags=["申诉代理"])


class MaterialSupplementInput(BaseModel):
    """补交材料请求；字段名与登记接口保持一致，便于复用。"""

    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    申诉ID: str | None = Field(default=None, description="关联申诉记录 id 或登记编号")
    场次: str | None = Field(default=None, description="争议场次：场次 id 或登记编号")
    代表队: str | None = Field(default=None, description="委托列明的代表队")
    发送人: str | None = Field(default=None, description="实际提交材料的受托人")
    委托编号: str | None = Field(default=None, description="本次使用的委托 id 或登记编号")
    回执编号: str | None = Field(default=None, description="申诉受理回执编号")
    材料名称: str | None = Field(default=None, description="材料名称")
    材料摘要: str | None = Field(default=None, description="用于去重的材料摘要")
    材料内容: str | None = Field(default=None, description="材料正文")
    补交说明: str | None = Field(default=None, description="补交说明")


class ArbitrationInput(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    仲裁结果: str = Field(min_length=1, description="仲裁结论，例如「申诉驳回，维持原判」")


FIELD_TO_ALIAS = {
    "申诉ID": "申诉ID",
    "场次": "场次编号",
    "代表队": "代表队",
    "发送人": "发送人",
    "委托编号": "委托编号",
    "回执编号": "回执编号",
    "材料名称": "材料名称",
    "材料摘要": "材料摘要",
    "材料内容": "材料内容",
    "补交说明": "备注说明",
}


@router.post("/{protest_id}/materials", response_model=ActionResult)
def supplement_material(
    protest_id: int, payload: MaterialSupplementInput
) -> ActionResult:
    """补交材料：只有可用回执 + 当前授权同时成立时材料才入卷。"""
    values: dict[str, Any] = {
        target: getattr(payload, source)
        for source, target in FIELD_TO_ALIAS.items()
        if getattr(payload, source) is not None
    }
    # 补交接口以路径中的申诉记录为准，拒绝请求体指向另一案件。
    claimed = support.norm(payload.申诉ID)
    if claimed:
        protest, _error = support.resolve_protest(claimed)
        if protest is None or int(protest.get("id")) != protest_id:
            return ActionResult(
                ok=False,
                message=f"请求体申诉「{claimed}」与路径申诉 {protest_id} 不一致",
                entry=None,
            )
    values["申诉ID"] = str(protest_id)

    service = material_module.ProtestMaterialService()
    entry, message, ok, duplicate = service.supplement(values)
    return ActionResult(ok=ok, message=message, entry=entry)


@router.get("/{protest_id}/arbitration-materials", response_model=dict)
def arbitration_materials(protest_id: int) -> dict[str, Any]:
    """返回仲裁环节可实际消费的材料及补签要求。"""
    package, message = ProtestService().arbitration_materials(protest_id)
    if package is None:
        return {"ok": False, "message": message, "data": None}
    return {"ok": True, "message": message, "data": package}


@router.post("/{protest_id}/arbitrate", response_model=dict)
def arbitrate(protest_id: int, payload: ArbitrationInput) -> dict[str, Any]:
    """提交仲裁：先复核材料可用性，再按仲裁结果冻结/解冻成绩。"""
    entry, message, package = ProtestService().arbitrate(
        protest_id, payload.仲裁结果
    )
    if entry is None:
        return {"ok": False, "message": message, "data": package}
    return {
        "ok": True,
        "message": message,
        "data": {
            "protest": entry,
            "materials": package,
        },
    }


@router.get("/{protest_id}/delegation", response_model=dict)
def current_delegation(protest_id: int) -> dict[str, Any]:
    """查询该案当前各场次仍有效的委托，供仲裁员核对补交资格。"""
    from app.store import store

    protest = store.find("protest", protest_id)
    if protest is None:
        return {"ok": False, "message": f"申诉记录 {protest_id} 不存在或已归档"}
    slot_id = support.protest_slot_id(protest)
    delegations = []
    for row in store.rows("protest_delegation"):
        if not support.delegation_current(row):
            continue
        if support.norm(row.get("代表队")) != support.protest_team(protest):
            continue
        if slot_id and support.row_slot_id(row) != slot_id:
            continue
        delegations.append(row)
    return {
        "ok": True,
        "message": "当前有效委托",
        "data": {
            "protest_id": protest_id,
            "slot_id": slot_id,
            "delegations": delegations,
        },
    }
