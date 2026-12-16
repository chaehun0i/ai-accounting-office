# 실제 데이터베이스와 마이그레이션 상태를 읽는 준비성 검사를 확인한다.
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database.readiness import DatabaseReadiness, migration_heads
from app.health import router


def test_actual_postgres_and_revision_readiness_is_read_only(identity_database):
    engine = identity_database
    with engine.connect() as connection:
        before = tuple(connection.scalars(text("SELECT version_num FROM alembic_version")))
    app = FastAPI()
    app.include_router(router)
    app.state.database_readiness = DatabaseReadiness(engine, migration_heads())
    with TestClient(app) as client:
        response = client.get("/ready")
        assert response.status_code == 200, response.text
        assert response.json()["postgres"] == "available"
        assert response.json()["migrations"] == "current"
        assert response.json()["llm"] == "not_probed"
        app.state.database_readiness = DatabaseReadiness(engine, ("unapplied-revision",))
        mismatch = client.get("/ready")
        assert mismatch.status_code == 503
        assert mismatch.json()["reason_code"] == "MIGRATION_MISMATCH"
        assert client.get("/health").status_code == 200
    with engine.connect() as connection:
        assert tuple(connection.scalars(text("SELECT version_num FROM alembic_version"))) == before


def test_operational_probe_tracks_postgres_failure_and_normalization(identity_database, tmp_path):
    from socket import socket
    from threading import Thread
    from time import monotonic, sleep

    import uvicorn
    from sqlalchemy import create_engine

    from app.core.operations import Operations
    from app.operations_cli import sample

    live = identity_database
    unavailable = create_engine(live.url.set(database="missing_ops_probe_test"))
    app = FastAPI()
    app.include_router(router)
    app.state.database_readiness = DatabaseReadiness(live, migration_heads())
    store = Operations(tmp_path / "ops.db")
    server = uvicorn.Server(uvicorn.Config(app, log_config=None, access_log=False))

    with socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        worker = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = monotonic() + 5
            while not server.started and monotonic() < deadline:
                sleep(0.01)
            assert server.started
            assert sample(store, "127.0.0.1", port) == "READY"
            app.state.database_readiness = DatabaseReadiness(unavailable, migration_heads())
            for _ in range(2):
                assert sample(store, "127.0.0.1", port) == "DATABASE_UNAVAILABLE"
            incident = store.inspect()["incidents"][0]
            store.respond(int(str(incident["id"])), "acknowledged")
            app.state.database_readiness = DatabaseReadiness(live, ("bad-revision",))
            assert sample(store, "127.0.0.1", port) == "MIGRATION_MISMATCH"
            assert len(store.inspect()["incidents"]) == 2
            app.state.database_readiness = DatabaseReadiness(live, migration_heads())
            assert sample(store, "127.0.0.1", port) == "READY"
            store.respond(int(str(incident["id"])), "closed")
            assert [
                item["transition"]
                for item in store.inspect()["events"]
                if item["incident_id"] == incident["id"]
            ] == ["OPENED", "ACKNOWLEDGED", "RECOVERED", "CLOSED"]
        finally:
            server.should_exit = True
            worker.join(timeout=5)
            unavailable.dispose()
        assert not worker.is_alive()
