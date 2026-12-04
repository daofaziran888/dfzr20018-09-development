"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, sealing

# 封存流转专用路由含 /api/loading_request/... 固定路径，须排在通用动态路由之前。
ROUTERS = [sealing, resource]
