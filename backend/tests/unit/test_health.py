from fastapi.testclient import TestClient

from app.main import create_app


def test_health_ok(tmp_path):
    client = TestClient(create_app(frontend_dist=tmp_path / "missing"))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": "skipped"}


def test_serves_spa_but_not_for_api(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>journey</html>")
    client = TestClient(create_app(frontend_dist=dist))
    assert "journey" in client.get("/admin").text
    assert client.get("/api/nope").status_code == 404
    assert client.get("/../../etc/passwd").status_code in (200, 404)
    assert "root:" not in client.get("/../../etc/passwd").text
