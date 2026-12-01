"""申诉代理资格测试：委托按场次隔离、撤权接续、回执校验与材料去重。"""
from __future__ import annotations

import importlib
import os
import sys
from unittest.mock import patch

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """为每个测试创建独立的临时数据库。"""
    db_path = str(tmp_path / "test.sqlite3")

    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        import app.services.base

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "protest", "ranking",
            "referee", "score_entry", "sport_event", "summary", "team_roster",
            "timeline", "venue_plan", "volunteer", "protest_delegation",
            "protest_receipt", "protest_material", "protest_support",
        ]
        for name in names:
            importlib.reload(importlib.import_module(f"app.services.{name}"))
        importlib.reload(importlib.import_module("app.services"))

        yield mod_store.store


def services():
    from app.services.protest import ProtestService
    from app.services.protest_delegation import ProtestDelegationService
    from app.services.protest_material import ProtestMaterialService
    from app.services.protest_receipt import ProtestReceiptService
    return (
        ProtestService(),
        ProtestDelegationService(),
        ProtestReceiptService(),
        ProtestMaterialService(),
    )


def prepared_case(slot: str = "1", team: str = "北京队", delegate: str = "甲"):
    """建立申诉 + 委托 + 已签发的受理回执。场次 1/3 同属男子100米不同组。"""
    protest_svc, delegation_svc, receipt_svc, material_svc = services()
    protest, missing = protest_svc.create_entry({
        "申诉方": team,
        "争议场次": "男子100米" if slot in ("1", "3") else slot,
        "申诉理由": "对手抢跑",
        "场次编号": slot,
    })
    assert protest is not None, missing
    delegation, errors = delegation_svc.create_entry({
        "代表队": team,
        "争议场次": slot,
        "受托人": delegate,
        "委托人": "刘领队",
    })
    assert delegation is not None, errors
    receipt, errors = receipt_svc.create_entry({
        "关联申诉": str(protest["id"]),
        "代表队": team,
        "争议场次": slot,
    })
    assert receipt is not None, errors
    receipt, message = receipt_svc.run_action(receipt["id"], "签发回执")
    assert receipt is not None, message
    return protest, delegation, receipt


def submit(material_svc, protest, delegation, receipt, sender, digest="v1", slot="1"):
    return material_svc.create_entry({
        "申诉ID": str(protest["id"]),
        "代表队": "北京队",
        "发送人": sender,
        "材料名称": "现场视频",
        "材料摘要": digest,
        "场次编号": slot,
        "委托编号": str(delegation["id"]),
        "回执编号": receipt["回执编号"],
    })


class TestDelegationScope:

    def test_same_event_other_group_gets_no_authority(self, fresh_store):
        """同赛项另一组不能借用本场次的代理资格。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()

        other_slot, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "3",
            "受托人": "丙",
            "委托人": "刘领队",
        })
        assert other_slot is not None, errors

        entry, missing = material_svc.create_entry({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "丙",
            "材料名称": "其它组材料",
            "材料摘要": "other-group",
            "场次编号": "1",
            "回执编号": receipt["回执编号"],
        })
        assert entry is None
        assert "无权提交" in missing[0]

        entry, missing = material_svc.create_entry({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "丙",
            "材料名称": "其它组材料",
            "材料摘要": "other-group",
            "场次编号": "3",
            "回执编号": receipt["回执编号"],
        })
        assert entry is None
        assert "争议场次" in missing[0] or "不一致" in missing[0]

    def test_ambiguous_event_name_requires_concrete_slot(self, fresh_store):
        """只写赛项名称且该赛项有多组时，不能签发委托。"""
        _p, delegation_svc, _r, _m = services()
        entry, missing = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "男子100米",
            "受托人": "甲",
            "委托人": "刘领队",
        })
        assert entry is None
        assert "多个场次" in missing[0]

    def test_delegation_requires_reviewed_roster(self, fresh_store):
        _p, delegation_svc, _r, _m = services()
        entry, missing = delegation_svc.create_entry({
            "代表队": "广州队",
            "争议场次": "1",
            "受托人": "甲",
            "委托人": "杨领队",
        })
        assert entry is None
        assert "尚未审核" in missing[0]

    def test_duplicate_active_delegation_rejected(self, fresh_store):
        _p, delegation_svc, _r, _m = services()
        first, _ = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "甲",
            "委托人": "刘领队",
        })
        second, missing = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "甲",
            "委托人": "刘领队",
        })
        assert first is not None
        assert second is None
        assert "有效委托" in missing[0]


class TestReceiptLifecycle:

    def test_receipt_must_match_protest_team_and_slot(self, fresh_store):
        protest, _delegation, receipt = prepared_case(slot="1")
        _p, _d, receipt_svc, _m = services()

        entry, missing = receipt_svc.create_entry({
            "关联申诉": str(protest["id"]),
            "代表队": "上海队",
            "争议场次": "1",
        })
        assert entry is None
        assert "申诉方" in missing[0]

        entry, missing = receipt_svc.create_entry({
            "关联申诉": str(protest["id"]),
            "代表队": "北京队",
            "争议场次": "3",
        })
        assert entry is None
        assert "争议场次" in missing[0]

    def test_only_one_usable_receipt_per_case(self, fresh_store):
        protest, _delegation, _receipt = prepared_case(slot="1")
        _p, _d, receipt_svc, _m = services()
        duplicate, missing = receipt_svc.create_entry({
            "关联申诉": str(protest["id"]),
            "代表队": "北京队",
            "争议场次": "1",
        })
        assert duplicate is None
        assert "已签发受理回执" in missing[0]

    def test_closed_receipt_blocks_supplement(self, fresh_store):
        protest, delegation, receipt = prepared_case(slot="1")
        _p, _d, receipt_svc, material_svc = services()
        closed, message = receipt_svc.run_action(receipt["id"], "关闭回执")
        assert closed is not None, message

        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "甲",
            "材料名称": "补证",
            "材料摘要": "late",
            "场次编号": "1",
            "委托编号": str(delegation["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert entry is None
        assert ok is False
        assert "不可用" in message


class TestMaterialSupplement:

    def test_accepted_material_is_traceable_after_revocation(self, fresh_store):
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        material, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert material is not None, missing
        accepted, message = material_svc.run_action(material["id"], "受理材料")
        assert accepted is not None, message

        delegation_svc.run_action(delegation["id"], "撤回委托")
        from app.store import store
        stored = store.find("protest_material", material["id"])
        assert stored["受理状态"] == "已受理"
        assert stored["发送人"] == "甲"
        assert stored["委托快照"]["受托人"] == "甲"
        assert stored["委托编号"] == delegation["登记编号"]

    def test_successor_can_continue_after_revocation(self, fresh_store):
        """甲已受理原件后撤权；乙接续后仍能补交，案件继续办理。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        material, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert material is not None, missing
        material_svc.run_action(material["id"], "受理材料")
        delegation_svc.run_action(delegation["id"], "撤回委托")

        successor, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
            "承接委托": str(delegation["id"]),
        })
        assert successor is not None, errors

        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "补证",
            "材料摘要": "v2",
            "场次编号": "1",
            "委托编号": str(successor["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is True, message
        assert entry["受理状态"] == "已受理"

    def test_old_delegate_cannot_submit_after_revocation(self, fresh_store):
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        delegation_svc.run_action(delegation["id"], "撤回委托")

        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "甲",
            "材料名称": "撤权后补证",
            "材料摘要": "late",
            "场次编号": "1",
            "委托编号": str(delegation["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert entry is None
        assert ok is False
        assert "无权提交" in message

    def test_successor_inherits_only_own_team_and_slot(self, fresh_store):
        protest, delegation, _receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, _m = services()
        delegation_svc.run_action(delegation["id"], "撤回委托")
        entry, missing = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "3",
            "受托人": "乙",
            "委托人": "刘领队",
            "承接委托": str(delegation["id"]),
        })
        assert entry is None
        assert "不能跨场次接续" in missing[0]

    def test_same_material_from_old_and_new_delegate_is_single(self, fresh_store):
        """旧代理和新代理同时发出同一份补证，仲裁只消费一份。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        original, missing = submit(
            material_svc, protest, delegation, receipt, "甲", digest="video-1"
        )
        assert original is not None, missing
        material_svc.run_action(original["id"], "受理材料")
        delegation_svc.run_action(delegation["id"], "撤回委托")

        successor, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
            "承接委托": str(delegation["id"]),
        })
        assert successor is not None, errors

        duplicate, message, ok, deduped = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "现场视频",
            "材料摘要": "video-1",
            "场次编号": "1",
            "委托编号": str(successor["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is True
        assert deduped is True
        assert duplicate["id"] == original["id"]
        assert "已由" in message

        from app.store import store
        rows = [r for r in store.cross_read("protest_material")
                if r.get("材料摘要") == "video-1"]
        assert len(rows) == 1

        protest_svc, _, _, _ = services()
        package = protest_svc.arbitration_materials(protest["id"])[0]
        assert len(package["consumed"]) == 1
        assert package["consumed"][0]["发送人"] == "甲"

    def test_unaccepted_original_needs_successor_resign(self, fresh_store):
        """甲送达但未受理时撤权，乙接手；仲裁必须用乙补签后的材料。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        original, missing = submit(
            material_svc, protest, delegation, receipt, "甲", digest="v1"
        )
        assert original is not None, missing
        assert original["受理状态"] == "已送达"

        delegation_svc.run_action(delegation["id"], "撤回委托")
        from app.store import store
        assert store.find("protest_material", original["id"])["受理状态"] == "已接管"

        protest_svc, _, _, _ = services()
        package = protest_svc.arbitration_materials(protest["id"])[0]
        assert package["summary"] == "需由当前受托人补签后才能仲裁"
        assert package["pending"][0]["can_use_original"] is False
        assert package["pending"][0]["needs_resign"] is True

        entry, message = protest_svc.run_action(protest["id"], "仲裁申诉")
        # 尚无仲裁结果时先报结果缺失；这里补上结果再验证拦截。
        entry, message, package = protest_svc.arbitrate(protest["id"], "申诉驳回，维持原判")
        assert entry is None
        assert "补签" in message

        successor, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
            "承接委托": str(delegation["id"]),
        })
        assert successor is not None, errors
        resigned, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "现场视频",
            "材料摘要": "v1",
            "场次编号": "1",
            "委托编号": str(successor["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is True, message
        assert resigned["受理状态"] == "已受理"
        assert resigned.get("补签原件") == str(original["id"])
        assert store.find("protest_material", original["id"])["受理状态"] == "已替代"

        package = protest_svc.arbitration_materials(protest["id"])[0]
        assert package["summary"] == "仅可使用原代理已受理的材料"
        assert package["consumed"][0]["发送人"] == "乙"

        result, message, package = protest_svc.arbitrate(protest["id"], "申诉驳回，维持原判")
        assert result is not None, message
        assert [item["发送人"] for item in package["consumed"]] == ["乙"]

    def test_material_cannot_move_to_another_case(self, fresh_store):
        """已登记过的同一材料不会形成第二份案件，也不会挂到别的申诉下。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, _d, _r, material_svc = services()
        first, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert first is not None, missing

        protest_svc, _ds, _rs, _ms = services()
        second_protest, errors = protest_svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "重复登记",
            "场次编号": "1",
        })
        assert second_protest is not None, errors

        duplicate, message, ok, deduped = material_svc.supplement({
            "申诉ID": str(second_protest["id"]),
            "代表队": "北京队",
            "发送人": "甲",
            "材料名称": "现场视频",
            "材料摘要": "v1",
            "场次编号": "1",
            "委托编号": str(delegation["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is False
        assert "受理回执" in message or "关联申诉不一致" in message


    def test_registered_material_does_not_form_second_case(self, fresh_store):
        """同一份材料已经登记过的，不会在另一申诉下形成第二份案件。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, receipt_svc, material_svc = services()
        first, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert first is not None, missing

        protest_svc, _, _, _ = services()
        second_protest, errors = protest_svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "重复登记",
            "场次编号": "1",
        })
        assert second_protest is not None, errors
        second_receipt, errors = receipt_svc.create_entry({
            "关联申诉": str(second_protest["id"]),
            "代表队": "北京队",
            "争议场次": "1",
        })
        assert second_receipt is not None, errors
        second_receipt, message = receipt_svc.run_action(
            second_receipt["id"], "签发回执"
        )
        assert second_receipt is not None, message

        entry, message = material_svc.create_entry({
            "申诉ID": str(second_protest["id"]),
            "代表队": "北京队",
            "发送人": "甲",
            "材料名称": "现场视频",
            "材料摘要": "v1",
            "场次编号": "1",
            "委托编号": str(delegation["id"]),
            "回执编号": second_receipt["回执编号"],
        })
        assert entry is None
        assert "不另立案件" in message[0]

        from app.store import store
        rows = [
            row for row in store.cross_read("protest_material")
            if row.get("材料摘要") == "v1"
        ]
        assert len(rows) == 1


class TestHandoverAtIntake:

    def test_two_delegations_handed_over_at_intake(self, fresh_store):
        """同一案的两份委托在收件时交接：只有最新一份是当前授权。"""
        protest, first, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        second, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
        })
        assert second is not None, errors

        from app.store import store
        assert store.find("protest_delegation", first["id"])["当前授权"] is False
        assert store.find("protest_delegation", second["id"])["当前授权"] is True

        # 旧受托人不能再新发材料
        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "甲",
            "材料名称": "新材料",
            "材料摘要": "new",
            "场次编号": "1",
            "委托编号": str(first["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is False
        assert "不是该场次的当前授权" in message

        # 当前受托人可以
        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "新材料",
            "材料摘要": "new",
            "场次编号": "1",
            "委托编号": str(second["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is True, message

    def test_delegations_handed_over_before_acceptance_dedupe(self, fresh_store):
        """交接过程中的两份委托先后送达同一份材料，只保留一份。"""
        protest, first, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        delivered, missing = submit(
            material_svc, protest, first, receipt, "甲", digest="shared"
        )
        assert delivered is not None, missing

        second, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
        })
        assert second is not None, errors

        merged, message = material_svc.create_entry({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "现场视频",
            "材料摘要": "shared",
            "场次编号": "1",
            "委托编号": str(second["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert merged is not None, message
        assert merged["id"] == delivered["id"]

        from app.store import store
        rows = [
            row for row in store.cross_read("protest_material")
            if row.get("材料摘要") == "shared"
        ]
        assert len(rows) == 1
        assert "乙" in rows[0].get("合并来源", "")


class TestSupplementRoutes:

    def test_supplement_route_rejects_wrong_case_in_body(self, fresh_store):
        from app.routers.protest import MaterialSupplementInput, supplement_material

        protest, delegation, receipt = prepared_case(slot="1")
        protest_svc, _d, _r, _m = services()
        other, errors = protest_svc.create_entry({
            "申诉方": "北京队",
            "争议场次": "男子100米",
            "申诉理由": "另一案",
            "场次编号": "3",
        })
        assert other is not None, errors

        response = supplement_material(
            protest["id"],
            MaterialSupplementInput(
                申诉ID=str(other["id"]),
                发送人="甲",
                委托编号=str(delegation["id"]),
                回执编号=receipt["回执编号"],
                材料名称="现场视频",
                材料摘要="v1",
            ),
        )
        assert response.ok is False
        assert "不一致" in response.message

    def test_arbitration_route_reports_package(self, fresh_store):
        from app.routers.protest import ArbitrationInput, arbitrate

        protest, delegation, receipt = prepared_case(slot="1")
        _p, _d, _r, material_svc = services()
        material, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert material is not None, missing
        material_svc.run_action(material["id"], "受理材料")

        response = arbitrate(protest["id"], ArbitrationInput(仲裁结果="申诉驳回，维持原判"))
        assert response["ok"] is True, response["message"]
        package = response["data"]["materials"]
        assert len(package["consumed"]) == 1
        assert package["consumed"][0]["委托编号"] == delegation["登记编号"]
        assert package["receipt"]["available"] is False or (
            package["receipt"]["受理状态"] == "已关闭"
        )

    def test_arbitration_route_blocks_unaccepted_original(self, fresh_store):
        from app.routers.protest import ArbitrationInput, arbitrate

        protest, delegation, receipt = prepared_case(slot="1")
        _p, _d, _r, material_svc = services()
        original, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert original is not None, missing

        response = arbitrate(protest["id"], ArbitrationInput(仲裁结果="申诉驳回，维持原判"))
        assert response["ok"] is False
        assert "尚未受理" in response["message"]

        from app.store import store
        assert store.find("protest", protest["id"])["status"] != "已确认"


class TestArbitrationGate:

    def test_arbitration_requires_result_and_consumes_accepted_only(self, fresh_store):
        protest, delegation, receipt = prepared_case(slot="1")
        protest_svc, _d, _r, material_svc = services()
        original, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert original is not None, missing

        entry, message, _package = protest_svc.arbitrate(protest["id"], "申诉驳回，维持原判")
        assert entry is None
        assert "尚未受理" in message

        material_svc.run_action(original["id"], "受理材料")
        result, message, package = protest_svc.arbitrate(protest["id"], "申诉驳回，维持原判")
        assert result is not None, message
        assert len(package["consumed"]) == 1
        assert package["protest_status"] == "已确认"

        from app.store import store
        assert store.find("protest_receipt", receipt["id"])["受理状态"] == "已关闭"

    def test_revocation_keeps_unfinished_case_actionable(self, fresh_store):
        """收权时仍未交齐材料的案件可以由接续委托继续办理。"""
        protest, delegation, receipt = prepared_case(slot="1")
        _p, delegation_svc, _r, material_svc = services()
        original, missing = submit(material_svc, protest, delegation, receipt, "甲")
        assert original is not None, missing
        delegation_svc.run_action(delegation["id"], "撤回委托")

        successor, errors = delegation_svc.create_entry({
            "代表队": "北京队",
            "争议场次": "1",
            "受托人": "乙",
            "委托人": "刘领队",
            "承接委托": str(delegation["id"]),
        })
        assert successor is not None, errors

        entry, message, ok, _dup = material_svc.supplement({
            "申诉ID": str(protest["id"]),
            "代表队": "北京队",
            "发送人": "乙",
            "材料名称": "补充说明",
            "材料摘要": "v9",
            "场次编号": "1",
            "委托编号": str(successor["id"]),
            "回执编号": receipt["回执编号"],
        })
        assert ok is True, message

        from app.store import store
        assert store.find("protest", protest["id"])["status"] != "已撤回"
