from app.db import Database
from app.video_comments import parse_aweme_id


def test_parse_aweme_id_patterns():
    assert parse_aweme_id("https://www.douyin.com/video/7706388495882849551") == "7706388495882849551"
    assert parse_aweme_id("https://www.douyin.com/user/x?modal_id=7706388495882849551") == "7706388495882849551"
    assert parse_aweme_id("7706388495882849551") == "7706388495882849551"
    assert parse_aweme_id("https://www.douyin.com/user/abc") is None
    assert parse_aweme_id("") is None


def test_save_and_search_video_comments(tmp_path):
    db = Database(tmp_path / "app.db")
    comments = [
        {"cid": "1", "nickname": "甲", "text": "这个有用吗？", "digg_count": 5, "ip_label": "山东"},
        {"cid": "2", "nickname": "乙", "text": "收藏了", "digg_count": 2, "ip_label": "江苏"},
        {"cid": "1", "nickname": "甲", "text": "重复评论", "digg_count": 5, "ip_label": "山东"},
        {"cid": "", "nickname": "丙", "text": "无 id"},
    ]
    assert db.save_video_comments("7706388495882849551", comments) == 2
    assert db.save_video_comments("7706388495882849551", comments) == 0  # 已存在不重复插入
    rows = db.list_video_comments()
    assert len(rows) == 2 and rows[0]["text"] == "这个有用吗？"
    assert [r["text"] for r in db.list_video_comments("收藏")] == ["收藏了"]
    assert db.list_video_comments("不存在") == []
