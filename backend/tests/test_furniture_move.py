"""家具跨展位搬移：单件、占位、通行预约和搬移单的联动测试。

覆盖：
1. 家具配置只有按展位确认才能发起搬移
2. 搬移单由家具单件 + 通行预约出具，可由搬移单回查占位和接收人
3. 搬移途中只有一位当前保管人
4. 货未搬走时源占位不能提前当成空位
5. 同一占位不能从两个展位分别释放
6. 同一通道通行预约冲突时只放一辆车
7. 重送同一请求只产生一次占位
"""
import sys
import unittest

import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import copy

from app.services import exhibition, service_for
from app.store import store


class IsolatedStoreTest(unittest.TestCase):
    """每个用例开始时快照内存表，结束后恢复，避免用例之间互相污染。"""

    def setUp(self):
        self.store = store
        self._snapshot = copy.deepcopy(store._tables)
        self._ids = dict(store._id_counters)
        self._events = list(store.event_log.entries)

    def tearDown(self):
        store._tables = self._snapshot
        store._id_counters = self._ids
        store.event_log.entries = self._events
        store.rebuild_indices()


class TestFurnitureMoveIssue(IsolatedStoreTest):
    """搬移单出具：家具单件 + 通行预约。"""

    def test_move_requires_confirmed_furniture_config(self):
        """源展位没有已确认的家具方案时不能出具搬移单。"""
        # BOOT-B01 没有家具方案；临时放一件单件进去，验证卡在家具配置确认这一关
        item = {
            "id": 90, "status": "在场", "pending": False, "abnormal": False,
            "单件编号": "FUIT-TEST-B01", "家具类型": "测试柜", "所属展位": "BOOT-B01",
            "占用位": "SLOT-B01-01", "保管人": "李布展", "登记编号": "FUIT-TEST-B01",
            "负责人": "陈设计", "生效版本": "v1.0", "备注说明": "",
        }
        self.store.rows("furniture_item").append(item)
        self.addCleanup(self.store.rows("furniture_item").remove, item)
        result = exhibition.issue_furniture_move({
            "家具单件": "FUIT-TEST-B01", "源展位": "BOOT-B01", "目标展位": "BOOT-A01",
            "接收人": "张策展", "通行预约": "PASG-0001", "请求编号": "REQ-NO-CONFIG",
        })
        self.assertFalse(result["ok"])
        self.assertIn("家具配置", result["reason"])

    def test_move_requires_item_and_reservation(self):
        """缺少家具单件或通行预约都不能出具搬移单。"""
        result = exhibition.issue_furniture_move({"请求编号": "REQ-EMPTY"})
        self.assertFalse(result["ok"])
        self.assertIn("缺少必填字段", result["reason"])

    def test_move_trace_returns_occupancy_and_receiver(self):
        """用搬移单回查应能拿到关联占位和接收人。"""
        trace = exhibition.move_trace("FUMO-0001")
        self.assertTrue(trace["ok"])
        self.assertEqual(trace["move"]["家具单件"], "FUIT-0001")
        self.assertEqual(trace["receiver"], "钱总监")
        self.assertEqual(trace["source_occupancy"]["占位编号"], "SLOT-A01-01")
        self.assertEqual(trace["target_occupancy"]["占位编号"], "SLOT-A02-03")
        self.assertEqual(trace["occupancy_count"], 2)

    def test_move_is_issued_from_item_and_reservation(self):
        """搬移单同时引用家具单件和通行预约，并带出源/目标展位。"""
        move = exhibition.find_furniture_move("FUMO-0001")
        self.assertIsNotNone(move)
        self.assertEqual(move["家具单件"], "FUIT-0001")
        self.assertEqual(move["通行预约"], "PASG-0001")
        self.assertEqual(move["源展位"], "BOOT-A01")
        self.assertEqual(move["目标展位"], "BOOT-A02")


class TestSingleCustodian(IsolatedStoreTest):
    """搬移途中只能有一位当前保管人。"""

    def test_handoff_sets_single_custodian(self):
        """第一次交接把保管人设为搬运组，重复交给同一人保持幂等。"""
        first = exhibition.handoff_furniture_move("FUMO-0002", "搬运组")
        self.assertTrue(first["ok"])
        self.assertEqual(first["move"]["当前保管人"], "搬运组")
        self.assertEqual(first["move"]["status"], "搬移中")

        again = exhibition.handoff_furniture_move("FUMO-0002", "搬运组")
        self.assertTrue(again["ok"])
        self.assertTrue(again.get("idempotent"))

        other = exhibition.handoff_furniture_move("FUMO-0002", "陈设计")
        self.assertFalse(other["ok"], "搬移途中不能同时交给第二个人")
        self.assertIn("保管人", other["reason"])

    def test_complete_move_lands_at_target(self):
        """搬移完成后单件归到目标展位，接收人成为保管人。"""
        handoff = exhibition.handoff_furniture_move("FUMO-0002", "搬运组")
        self.assertTrue(handoff["ok"], handoff.get("reason"))
        result = exhibition.complete_furniture_move("FUMO-0002")
        self.assertTrue(result["ok"], result.get("reason"))
        self.assertEqual(result["item"]["所属展位"], "BOOT-B01")
        self.assertEqual(result["item"]["保管人"], "李布展")
        trace = exhibition.move_trace("FUMO-0002")
        self.assertEqual(trace["target_occupancy"]["status"], "占用")
        self.assertTrue(trace["source_is_free"])


class TestOccupancyNotFreedEarly(IsolatedStoreTest):
    """货还没搬走的位置不能提前当成空位。"""

    def test_moving_slot_is_not_free(self):
        """搬移中的占位不算空位。"""
        result = exhibition.occupancy_free("SLOT-A01-01")
        self.assertTrue(result["ok"])
        self.assertFalse(result["free"])
        self.assertEqual(result["status"], "搬移中")

    def test_release_blocked_while_goods_not_moved(self):
        """家具未搬离时，即使所属展位也不能释放占位。"""
        result = exhibition.release_occupancy("SLOT-A01-01", "BOOT-A01")
        self.assertFalse(result["ok"])
        self.assertIn("尚未搬离", result["reason"])

    def test_slot_owner_only(self):
        """占位只能由所属展位释放，不能由另一个展位释放。"""
        result = exhibition.release_occupancy("SLOT-A01-01", "BOOT-A02")
        self.assertFalse(result["ok"])
        self.assertEqual(result["owner_booth"], "BOOT-A01")

    def test_release_after_move_is_idempotent(self):
        """搬移完成后源展位释放占位，重复释放不再有任何变化。"""
        move = exhibition.find_furniture_move("FUMO-0002")
        source_no = move["源占位"]
        first = exhibition.release_occupancy(source_no, move["源展位"])
        self.assertTrue(first["ok"], first.get("reason"))
        self.assertEqual(first["occupancy"]["status"], "已释放")
        second = exhibition.release_occupancy(source_no, move["源展位"])
        self.assertTrue(second["ok"])
        self.assertTrue(second.get("idempotent"))
        self.assertEqual(second["occupancy"]["释放展位"], move["源展位"])


class TestPassageConflict(IsolatedStoreTest):
    """同一时段只够一辆推车通过。"""

    def test_overlapping_reservations_conflict(self):
        """A01 与 A02 两笔作业在同一通道时段重叠。"""
        result = exhibition.passage_conflicts("A馆主通道")
        self.assertEqual(result["count"], 1)
        conflict = result["conflicts"][0]
        self.assertEqual(conflict["passage"], "A馆主通道")
        self.assertIn("只够一辆推车通过", conflict["reason"])

    def test_passage_order_says_who_first(self):
        """按搬移状态给出先用通道的搬移单和目标展位接收人。"""
        order = exhibition.passage_order("A馆主通道")
        first = order["can_use_first"]
        self.assertIsNotNone(first)
        self.assertEqual(first["move_no"], "FUMO-0001")
        self.assertEqual(first["move_status"], "搬移中")
        self.assertEqual(first["target_booth"], "BOOT-A02")
        self.assertEqual(first["receiver"], "钱总监")

    def test_later_reservation_blocked(self):
        """重叠时段里后到的预约放行被拒。"""
        service = service_for("passage_reservation")
        allowed, reason = service.validate_action(2, "放行通行")
        self.assertFalse(allowed)
        self.assertIn("只够一辆推车通过", reason)

    def test_board_by_move_status(self):
        """搬移调度按状态过滤搬移单。"""
        board = exhibition.passage_board("搬移中")
        self.assertGreaterEqual(board["total"], 1)
        for move in board["moves"]:
            self.assertEqual(move["status"], "搬移中")


class TestRequestIdempotency(IsolatedStoreTest):
    """重送同一请求只产生一次占位。"""

    def test_reissue_same_request_creates_one_occupancy(self):
        """同一请求编号重复提交返回原搬移单，目标占位只生成一次。"""
        reservation = {
            "id": 99, "status": "待通行", "pending": True, "abnormal": False,
            "预约编号": "PASG-0099", "通道": "A馆次通道", "搬移单": "",
            "时段起": "2026-11-28 11:00", "时段止": "2026-11-28 11:30",
            "推车数": 1, "通行方向": "BOOT-A01→BOOT-A02",
            "登记编号": "PASG-0099", "负责人": "搬运组", "生效版本": "v1.0", "备注说明": "",
        }
        self.store.rows("passage_reservation").append(reservation)
        values = {
            "家具单件": "FUIT-0003", "源展位": "BOOT-A01", "目标展位": "BOOT-A02",
            "接收人": "钱总监", "通行预约": "PASG-0099", "请求编号": "REQ-IDEMPOTENT-1",
        }
        before = len(self.store.rows("occupancy"))
        first = exhibition.issue_furniture_move(values)
        self.assertTrue(first["ok"], first.get("reason"))
        after_first = len(self.store.rows("occupancy"))
        self.assertEqual(after_first, before + 1, "首次请求应生成一个目标占位")

        second = exhibition.issue_furniture_move(values)
        self.assertTrue(second["ok"])
        self.assertTrue(second["idempotent"])
        self.assertEqual(second["move"]["搬移单号"], first["move"]["搬移单号"])
        self.assertEqual(len(self.store.rows("occupancy")), after_first,
                         "重复请求不应再产生占位")


if __name__ == "__main__":
    unittest.main(verbosity=2)
