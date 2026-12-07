"""业务路由汇总：跨模块路由与档案交割路由必须优先注册，避免被动态/{module}路由抢先匹配。"""
from __future__ import annotations

from app.routers import archive_workflow, cross_module, resource

ROUTERS = [cross_module, archive_workflow, resource]
