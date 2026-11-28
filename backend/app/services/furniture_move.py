"""家具搬移单领域服务：由家具单件 + 通行预约出具，单件搬移全程唯一保管人。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import exhibition
from app.store import store


class FurnitureMoveService(BaseModuleService):
    MODULE = "furniture_move"
    ENTITY = "家具搬移单"
    OPERATION_TERM = "交接保管人"
    LIST_FIELDS = ["搬移单号", "家具单件", "家具类型", "源展位", "目标展位", "当前保管人",
                   "接收人", "通行预约", "源占位", "目标占位", "请求编号", "登记编号", "备注说明"]
    REQUIRED_FIELDS = ["家具单件", "源展位", "目标展位", "接收人", "通行预约", "请求编号"]
    STATUS_ORDER = ["待搬移", "搬移中", "已完成"]
    ACTION_RULES = {"交接保管人": "搬移中", "完成搬移": "已完成", "撤回记录": "待搬移"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["furniture_item", "occupancy", "passage_reservation", "booth"]

    def validate_action(self, entry_id: int, action: str) -> tuple[bool, str]:
        move = store.find(self.MODULE, entry_id)
        if move is None:
            return False, "家具搬移单不存在"
        if action == "交接保管人":
            if move.get("status") == exhibition.MOVE_STATUS_DONE:
                return False, "搬移单已完成，不能再交接"
        if action == "完成搬移":
            if move.get("status") != exhibition.MOVE_STATUS_MOVING:
                return False, "搬移单尚未交接保管人，车还没有出门"
        if action == "撤回记录":
            if move.get("status") == exhibition.MOVE_STATUS_MOVING:
                return False, "搬移途中不能撤回搬移单"
        return True, ""

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        result = exhibition.issue_furniture_move(values)
        if not result["ok"]:
            return None, [result["reason"]]
        return result["move"], []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "交接保管人":
            move = store.find(self.MODULE, entry_id)
            if move is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            # 工作台动作默认交给搬运组；指定其他保管人时走 /handoff 接口
            result = exhibition.handoff_furniture_move(entry_id, "搬运组")
            return (result["move"], result["reason"]) if result["ok"] else (None, result["reason"])
        if action == "完成搬移":
            result = exhibition.complete_furniture_move(entry_id)
            return (result["move"], result["reason"]) if result["ok"] else (None, result["reason"])
        return super().run_action(entry_id, action)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        moves = store.rows(self.MODULE)
        base["active_moves"] = sum(1 for r in moves if r.get("status") == "搬移中")
        base["pending_moves"] = sum(1 for r in moves if r.get("status") == "待搬移")
        return base
