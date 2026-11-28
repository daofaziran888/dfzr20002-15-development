"""占位领域服务：供货未搬离前持续占用，只能由所属展位释放一次。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import exhibition
from app.store import store


class OccupancyService(BaseModuleService):
    MODULE = "occupancy"
    ENTITY = "占位"
    OPERATION_TERM = "释放占位"
    LIST_FIELDS = ["占位编号", "展位", "位置", "家具单件", "释放展位", "关联搬移单", "登记编号", "备注说明"]
    REQUIRED_FIELDS = ["占位编号", "展位", "位置"]
    STATUS_ORDER = ["预留", "占用", "搬移中", "已释放"]
    ACTION_RULES = {"释放占位": "已释放", "预留占位": "预留", "撤回记录": "已释放"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["booth", "furniture_item", "furniture_move"]

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        occupancy_no = str(values.get("占位编号", "")).strip()
        if occupancy_no and any(str(r.get("占位编号", "")) == occupancy_no for r in store.rows(self.MODULE)):
            errors.append(f"占位编号 {occupancy_no} 已存在")
        booth_no = str(values.get("展位", "")).strip()
        if booth_no and store.find_booth(booth_no) is None:
            errors.append(f"展位 {booth_no} 不存在，请先登记展位")
        return errors

    def validate_action(self, entry_id: int, action: str) -> tuple[bool, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return False, "占位不存在"
        if action in ("释放占位", "撤回记录"):
            result = exhibition.release_occupancy(
                str(entry.get("占位编号", "")), str(entry.get("展位", "")))
            if not result["ok"]:
                return False, result["reason"]
        return True, ""

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action in ("释放占位", "撤回记录"):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            result = exhibition.release_occupancy(
                str(entry.get("占位编号", "")), str(entry.get("展位", "")))
            if not result["ok"]:
                return None, result["reason"]
            return result["occupancy"], (
                result["reason"] if result.get("idempotent")
                else f"占位 {entry.get('占位编号', '')} 已释放")
        return super().run_action(entry_id, action)

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        base["free_slots"] = [
            r.get("占位编号", "") for r in store.rows(self.MODULE)
            if r.get("status") == "已释放"
        ]
        base["held_slots"] = [
            r.get("占位编号", "") for r in store.rows(self.MODULE)
            if r.get("status") in ("占用", "搬移中", "预留")
        ]
        return base
