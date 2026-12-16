"""把各个组件装配到一起：数据库、设置、抖音客户端、录制器、调度器。"""
from __future__ import annotations

import logging

from .ai_analysis import AnalysisManager
from .chat_capture import ChatCaptureManager
from .db import Database
from .douyin.client import DouyinClient
from .maintenance import RetentionManager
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
        self.chat_capture = ChatCaptureManager(self.db, self.settings)
        self.recorders = RecorderManager(self.db, self.settings, self.client, chat_capture=self.chat_capture)
        self.scheduler = Scheduler(self.db, self.settings, self.client, self.recorders)
        self.analysis = AnalysisManager(self.db, self.settings)
        self.retention = RetentionManager(self.db, self.settings)

    def apply_settings(self) -> None:
        self.client.configure(self.settings.get("proxy_mode"), self.settings.get("proxy_url"))

    async def start(self) -> None:
        stale = self.db.fail_stale_recordings("服务重启，录制中断")
        if stale:
            log.warning("有 %d 条上次未收尾的录制记录已标记为失败", stale)
        requeued = self.db.reset_interrupted_ai()
        if requeued:
            log.info("有 %d 个上次未完成的 AI 分析已重新排队", requeued)
        await self.scheduler.start()
        await self.analysis.start()
        await self.retention.start()
        log.info("服务已启动，监控 %d 个主播", self.scheduler.streamer_count())

    async def shutdown(self) -> None:
        await self.retention.stop()
        await self.scheduler.stop()
        await self.recorders.stop_all()
        await self.analysis.stop()
        await self.chat_capture.stop()
        await self.client.aclose()
        log.info("服务已停止")
