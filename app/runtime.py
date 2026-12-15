"""把各个组件装配到一起：数据库、设置、抖音客户端、录制器、调度器。"""
from __future__ import annotations

import logging

from .db import Database
from .douyin.client import DouyinClient
from .recorder import RecorderManager
from .scheduler import Scheduler
from .settings import Settings, app_home

log = logging.getLogger("douyin.runtime")


class Runtime:
    def __init__(self, db_path=None) -> None:
        self.db = Database(db_path or app_home() / "data" / "app.db")
        self.settings = Settings(self.db)
        self.client = DouyinClient()
        self.client.configure(self.settings.get("proxy_mode"), self.settings.get("proxy_url"))
        self.recorders = RecorderManager(self.db, self.settings, self.client)
        self.scheduler = Scheduler(self.db, self.settings, self.client, self.recorders)

    def apply_settings(self) -> None:
        self.client.configure(self.settings.get("proxy_mode"), self.settings.get("proxy_url"))

    async def start(self) -> None:
        stale = self.db.fail_stale_recordings("服务重启，录制中断")
        if stale:
            log.warning("有 %d 条上次未收尾的录制记录已标记为失败", stale)
        await self.scheduler.start()
        log.info("服务已启动，监控 %d 个主播", self.scheduler.streamer_count())

    async def shutdown(self) -> None:
        await self.scheduler.stop()
        await self.recorders.stop_all()
        await self.client.aclose()
        log.info("服务已停止")
