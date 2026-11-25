from fastapi.testclient import TestClient

from app import db
from app.main import create_app


def test_health_reports_db_status(tmp_path, monkeypatch):
    async def fake_check():
        return "ok"

    monkeypatch.setattr(db, "check_db", fake_check)
    client = TestClient(create_app(frontend_dist=tmp_path / "missing"))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "ok"}


async def test_check_db_not_configured(monkeypatch):
    monkeypatch.setattr(db, "get_settings", lambda: type("S", (), {"database_url": ""})())
    assert await db.check_db() == "not_configured"


def test_serves_spa_but_not_for_api(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>journey</html>")
    client = TestClient(create_app(frontend_dist=dist))
    assert "journey" in client.get("/admin").text
    assert client.get("/api/nope").status_code == 404
    assert "root:" not in client.get("/../../etc/passwd").text
