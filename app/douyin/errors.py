class DouyinError(Exception):
    """访问抖音数据失败的总类。"""


class DetectionLimited(DouyinError):
    """抖音限流/反爬/返回空壳页，稍后重试即可恢复。"""


class AntiBotChallenge(DetectionLimited):
    """页面返回了 JS 反爬挑战，而不是真正的数据。"""


class ProfileNotFound(DouyinError):
    """根据 sec_uid 查不到用户资料。"""


class RoomUnavailable(DetectionLimited):
    """直播间页面里没有可用的房间数据。"""
