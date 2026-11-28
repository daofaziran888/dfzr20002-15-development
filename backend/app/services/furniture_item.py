"""家具单件领域服务：每件家具独立编号、唯一当前保管人、随搬移单流转。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FurnitureItemService(BaseModuleService):
    MODULE = "furniture_item"
    ENTITY = "家具单件"
    OPERATION_TERM = "确认在场"
    LIST_FIELDS = ["单件编号", "家具类型", "所属展位", "占用位", "保管人", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["单件编号", "家具类型", "所属展位"]
    STATUS_ORDER = ["待入场", "在场", "搬移中", "已撤场"]
    ACTION_RULES = {"确认在场": "在场", "提交确认": "待入场", "撤回记录": "已撤场"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["booth", "occupancy", "furniture"]

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        item_no = str(values.get("单件编号", "")).strip()
        if item_no and any(str(r.get("单件编号", "")) == item_no for r in store.rows(self.MODULE)):
            errors.append(f"家具单件编号 {item_no} 已存在")
        booth_no = str(values.get("所属展位", "")).strip()
        if booth_no and store.find_booth(booth_no) is None:
            errors.append(f"展位 {booth_no} 不存在，请先登记展位")
        return errors

    def validate_action(self, entry_id: int, action: str) -> tuple[bool, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return False, "家具单件不存在"
        if action == "撤回记录" and entry.get("status") == "搬移中":
            return False, "家具单件正在搬移途中，不能直接撤场"
        return True, ""
