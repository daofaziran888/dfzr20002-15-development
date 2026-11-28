"""通行预约领域服务：同一通道同一时段只放一辆推车，冲突时拦下后到的一笔。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import exhibition
from app.store import store


class PassageReservationService(BaseModuleService):
    MODULE = "passage_reservation"
    ENTITY = "通行预约"
    OPERATION_TERM = "放行通行"
    LIST_FIELDS = ["预约编号", "通道", "搬移单", "时段起", "时段止", "推车数", "通行方向", "登记编号", "负责人", "备注说明"]
    REQUIRED_FIELDS = ["预约编号", "通道", "时段起", "时段止"]
    STATUS_ORDER = ["待通行", "通行中", "已通行"]
    ACTION_RULES = {"放行通行": "通行中", "确认通行": "已通行", "撤回记录": "已通行"}
    NEGATIVE_ACTIONS = []
    RELATED_MODULES = ["furniture_move"]

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        reservation_no = str(values.get("预约编号", "")).strip()
        if reservation_no and any(str(r.get("预约编号", "")) == reservation_no for r in store.rows(self.MODULE)):
            errors.append(f"预约编号 {reservation_no} 已存在")
        if not str(values.get("时段起", "")).strip():
            errors.append("时段起不能为空")
        if not str(values.get("时段止", "")).strip():
            errors.append("时段止不能为空")
        return errors

    def validate_action(self, entry_id: int, action: str) -> tuple[bool, str]:
        reservation = store.find(self.MODULE, entry_id)
        if reservation is None:
            return False, "通行预约不存在"
        if action == "放行通行":
            conflicts = exhibition.passage_conflicts(str(reservation.get("通道", "")))["conflicts"]
            for conflict in conflicts:
                if str(reservation.get("预约编号", "")) == conflict["second_reservation"]:
                    return False, conflict["reason"]
        return True, ""

    def domain_snapshot(self) -> dict[str, Any]:
        base = super().domain_snapshot()
        base["open_conflicts"] = exhibition.passage_conflicts()["count"]
        return base
