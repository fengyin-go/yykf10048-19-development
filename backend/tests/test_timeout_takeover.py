# 超时回收接管流程验收：待接续查询单、稳定分页、幂等领取与派单补报。
from __future__ import annotations

import pytest

from app.services.takeover import takeover_service
from app.services import SERVICES
from app.store import store


def _make_timeout(recovery_no: str, recovery_time: str) -> int:
    entry, missing = SERVICES["timeout"].create_entry({
        "租约编号": recovery_no,
        "超时时长": "30m",
        "回收时间": recovery_time,
        "回收原因": "租约超时未回执",
        "负责人": "值班员甲",
        "附注": "",
    })
    assert not missing
    assert entry is not None
    # 登记后默认草稿，提交确认后进入待确认（pending 保持 True），构成待接管待办。
    entry, message = SERVICES["timeout"].run_action(entry["id"], "提交确认")
    assert entry is not None, message
    return entry["id"]


@pytest.fixture(autouse=True)
def reset_modules():
    """每个用例前清空回收待办与接管过程数据，避免示例数据和用例间互相干扰。"""
    with store.edit_many("timeout", "timeout_ticket", "timeout_claim"):
        store.rows("timeout").clear()
        store.rows("timeout_ticket").clear()
        store.rows("timeout_claim").clear()
    yield


@pytest.fixture()
def backlog(reset_modules):
    """录入 L8..L13 共 6 条待接管回收记录，其中 L8/L9/L10 为相同回收分钟。"""
    ids = {}
    for label in ("L8", "L9", "L10", "L11", "L12", "L13"):
        minute = "2026-12-04 10:30" if label in ("L8", "L9", "L10") else "2026-12-04 10:31"
        ids[label] = _make_timeout(label, minute)
    return ids


class TestStablePagination:
    def test_same_minute_records_locate_one_by_one(self, backlog):
        # 用相同分钟录入 L8、L9、L10 后分页，仍能逐条定位 3 条。
        ticket = takeover_service.create_ticket()
        ticket_id = ticket["id"]
        assert ticket["快照条数"] >= 6

        seen: list[int] = []
        cursor = 0
        pages = []
        while True:
            _, items, next_cursor = takeover_service.ticket_page(ticket_id, cursor, size=2)
            pages.append([item["id"] for item in items])
            seen.extend(item["id"] for item in items)
            if next_cursor is None:
                break
            cursor = next_cursor

        # 每页不超过 2 条，且 6 条记录全部稳定出现、无重复无丢失。
        assert all(len(page) <= 2 for page in pages)
        assert len(seen) == len(set(seen)) == ticket["快照条数"]

        # 相同回收时间的 L8/L9/L10 按 id 兜底排序，次序稳定可逐条定位。
        ordered = [backlog[label] for label in ("L8", "L9", "L10")]
        _, first_page, _ = takeover_service.ticket_page(ticket_id, 0, size=3)
        assert [item["id"] for item in first_page] == ordered

    def test_timeout_list_is_stable_with_equal_recovery_time(self, backlog):
        # 超时回收列表本身：相同回收时间按 id 稳定排序，重复查询次序一致。
        first, total_first = SERVICES["timeout"].list_entries(page=1, size=100)
        second, total_second = SERVICES["timeout"].list_entries(page=1, size=100)
        assert [row["id"] for row in first] == [row["id"] for row in second]
        assert total_first == total_second
        order = [row["id"] for row in first]
        l8, l9, l10 = backlog["L8"], backlog["L9"], backlog["L10"]
        assert order.index(l8) < order.index(l9) < order.index(l10)


class TestTakeoverFlow:
    def test_claim_writeback_and_trace_by_original_recovery_no(self, backlog):
        ticket = takeover_service.create_ticket()
        ticket_id = ticket["id"]

        # 死信队列凭待接续查询单领取 L8，接管结果回写回收待办。
        claim, message, created = takeover_service.claim(
            ticket_id, backlog["L8"], "WORKER-A")
        assert created
        assert claim["关联回收号"] == "L8"
        assert claim["接管状态"] == "已受理"
        assert "已受理" in message

        row = SERVICES["timeout"].get_entry(backlog["L8"])
        assert row["接管状态"] == "已受理"
        assert row["接管执行器"] == "WORKER-A"
        assert row["接管受理编号"] == claim["受理编号"]

        # 完成 L8 接管后，按原回收号（租约编号）仍能检索到。
        items, total = SERVICES["timeout"].list_entries(filters={"租约编号": "L8"})
        assert total == 1 and items[0]["id"] == backlog["L8"]

        # 已受理的接管记录也能按原回收编号在已领记录里追查。
        claims = takeover_service.list_claims(recovery_no="L8")
        assert len(claims) == 1 and claims[0]["id"] == claim["id"]

    def test_offline_claim_keeps_snapshot_second_page_still_processable(self, backlog):
        ticket = takeover_service.create_ticket()
        ticket_id = ticket["id"]

        # 另一组离线领走 L9（接手确认迟到：先受理，派单号稍后补报）。
        claim_l9, _, created = takeover_service.claim(
            ticket_id, backlog["L9"], "WORKER-B", remark="离线领取")
        assert created

        # 第一页仍按冻结快照返回，值班员无法仅凭第一页核实 L9 是否已派工，
        # 但 L9 已带受理标注；且系统不会把 L9 再派给另一位执行器。
        _, page1, _ = takeover_service.ticket_page(ticket_id, 0, size=2)
        page1_ids = [item["id"] for item in page1]
        assert backlog["L8"] in page1_ids and backlog["L9"] in page1_ids
        l9_item = next(item for item in page1 if item["id"] == backlog["L9"])
        assert l9_item["已领取"] is True
        assert l9_item["接管受理"]["受理编号"] == claim_l9["受理编号"]

        # 重复提交同一条接管申请只认已经领走的结果（幂等回显原受理）。
        again, message, created_again = takeover_service.claim(
            ticket_id, backlog["L9"], "WORKER-C")
        assert created_again is False
        assert again["id"] == claim_l9["id"]
        assert again["执行器编号"] == "WORKER-B"
        assert "回显原受理" in message

        # 翻到第二页仍能定位并办理 L10。
        _, page2, _ = takeover_service.ticket_page(ticket_id, 2, size=2)
        assert [item["id"] for item in page2] == [backlog["L10"], backlog["L11"]]
        claim_l10, _, created = takeover_service.claim(
            ticket_id, backlog["L10"], "WORKER-A")
        assert created and claim_l10["关联回收号"] == "L10"

        # 值班员可在已领记录里按关联回收号追踪 L9 的真实去向。
        tracked = takeover_service.list_claims(recovery_no="L9")
        assert len(tracked) == 1
        assert tracked[0]["执行器编号"] == "WORKER-B"
        assert tracked[0]["接管状态"] == "已受理"
        assert tracked[0]["派单号"] == ""

        # 恢复连接并补报实际派单号后，L9 必须按原号核到真实去向。
        updated, message = takeover_service.report_dispatch(backlog["L9"], "DISP-9009")
        assert updated["派单号"] == "DISP-9009"
        assert updated["接管状态"] == "已派单"
        assert "已补报" in message

        row_l9 = SERVICES["timeout"].get_entry(backlog["L9"])
        assert row_l9["派单号"] == "DISP-9009"
        assert row_l9["租约编号"] == "L9"

        tracked_after = takeover_service.list_claims(recovery_no="L9")
        assert tracked_after[0]["派单号"] == "DISP-9009"

        # 补报后再次重复领取，依旧回显原受理（含已补报的派单号），不二次派工。
        repeat, _, created = takeover_service.claim(ticket_id, backlog["L9"], "WORKER-D")
        assert created is False
        assert repeat["id"] == claim_l9["id"]
        assert repeat["派单号"] == "DISP-9009"

    def test_claim_outside_ticket_snapshot_rejected(self, backlog):
        ticket = takeover_service.create_ticket(filters={"租约编号": "L8"})
        ticket_id = ticket["id"]
        assert ticket["快照ids"] == [backlog["L8"]]
        # 清单外的记录不能凭这张查询单领取。
        record, message, created = takeover_service.claim(
            ticket_id, backlog["L10"], "WORKER-X")
        assert record is None and created is False
        assert "接续清单" in message

    def test_claim_rejected_after_normal_finalization(self, backlog):
        ticket = takeover_service.create_ticket()
        ticket_id = ticket["id"]
        # 查询单建立后，L12 走原回收确认流程办结（pending 变 False）。
        finalized, message = SERVICES["timeout"].run_action(backlog["L12"], "回收确认")
        assert finalized is not None and finalized["pending"] is False
        record, message, created = takeover_service.claim(
            ticket_id, backlog["L12"], "WORKER-X")
        assert record is None and created is False
        assert "已办结" in message
        # 未产生受理记录，已领记录里查不到 L12。
        assert takeover_service.list_claims(recovery_no="L12") == []

    def test_unknown_ticket_and_cursor(self, backlog):
        with pytest.raises(KeyError):
            takeover_service.ticket_page(99999, 0, size=2)
        ticket = takeover_service.create_ticket()
        with pytest.raises(ValueError):
            takeover_service.ticket_page(ticket["id"], ticket["快照条数"] + 5, size=2)

    def test_dispatch_report_requires_prior_claim(self, backlog):
        record, message = takeover_service.report_dispatch(backlog["L12"], "DISP-X")
        assert record is None and "尚未受理" in message

    def test_ticket_snapshot_is_frozen_against_new_registrations(self, backlog):
        ticket = takeover_service.create_ticket()
        snapshot_size = ticket["快照条数"]
        # 查询单建立后新登记的回收记录不会挤进既有快照，翻页位置保持稳定。
        new_id = _make_timeout("L14", "2026-12-04 10:32")
        _, items, _ = takeover_service.ticket_page(ticket["id"], 0, size=100)
        assert new_id not in [item["id"] for item in items]
        assert len(items) == snapshot_size

    def test_aux_modules_auto_created_on_legacy_database(self, backlog):
        # 模拟旧版本数据库：过程模块还没有 modules 表行，首次写入需自动补齐并持久化。
        from contextlib import closing

        with closing(store.connect()) as db:
            db.execute("DELETE FROM modules WHERE name IN ('timeout_ticket', 'timeout_claim')")
            db.commit()
        ticket = takeover_service.create_ticket()
        assert ticket["快照条数"] == len(backlog)
        claim, _, created = takeover_service.claim(
            ticket["id"], backlog["L8"], "WORKER-A")
        assert created and claim["受理编号"] == "CL-0001"
        # 重新打开连接读取，确认已落库而非仅停留在内存快照。
        with closing(store.connect()) as db:
            assert store.read(db, "timeout_ticket")
            assert len(store.read(db, "timeout_claim")) == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
