"""Real local HTTP listeners, with no model, external network or cloud usage."""
from unittest.mock import Mock
import http.client
import json
import socket
import threading
import pytest
import serverless_handler as sh


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]


def fetch(p,path):
    c=http.client.HTTPConnection("127.0.0.1",p,timeout=4)
    try:
        c.request("GET",path)
        r=c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


@pytest.fixture
def isolated(monkeypatch,tmp_path):
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("PORT_HEALTH","")
    monkeypatch.delenv("HEALTH_CHECK_PATH",raising=False)
    monkeypatch.setenv("STUDIO_BIND","127.0.0.1")
    monkeypatch.setenv("DOWNLOAD_GDRIVE_PRODUCTS","0")
    fail = Mock(side_effect=RuntimeError("synthetic engine failure"))
    monkeypatch.setattr(sh,"ensure_models_and_comfy",fail)
    return fail


def test_idle_http_does_not_warm_gpu(isolated):
    p=port()
    srv,manager=sh.start_inner_web_server(p)
    try:
        status, payload=fetch(p,"/ping")
        assert status==200
        assert json.loads(payload)["version"]==(sh.ROOT/"VERSION").read_text().strip()
        assert fetch(p,"/")[0]==200
        assert fetch(p,"/favicon.ico")[0]==204
        assert json.loads(fetch(p,"/api/health")[1])["engine"]=="idle"
        assert fetch(p,"/api/projects")[0]==200
        assert fetch(p,"/api/schema")[0]==200
        isolated.assert_not_called()
    finally:
        srv.shutdown()
        srv.server_close()


def test_queue_health_is_lightweight(isolated):
    report=sh.handler({"input":{"action":"health"}})
    assert report["status"]=="ok"
    isolated.assert_not_called()


def test_invalid_queue_job_does_not_start_engine(isolated):
    with pytest.raises(ValueError,match="image"):
        sh.handler({"input":{}})
    isolated.assert_not_called()


def test_missing_resume_does_not_start_engine(isolated):
    with pytest.raises(FileNotFoundError):
        sh.handler({"input":{"action":"resume","project_id":"absent"}})
    isolated.assert_not_called()



def test_separate_health_port_and_token(isolated,monkeypatch):
    health=port()
    app=port()
    while app==health:
        app=port()
    monkeypatch.setenv("HEALTH_CHECK_PATH","/ready")
    monkeypatch.setenv("PORT_HEALTH",str(health))
    srv,manager=sh.start_inner_web_server(app,"local-test")
    try:
        assert fetch(health,"/ready")[0]==200
        assert fetch(health,"/api/projects")[0]==404
        assert fetch(app,"/ping")[0]==200
        assert fetch(app,"/")[0]==404
        assert fetch(app,"/local-test")[0]==307
        assert fetch(app,"/local-test/")[0]==200
        isolated.assert_not_called()
    finally:
        srv.shutdown()
        srv.server_close()


def test_engine_failure_visible_and_recoverable(isolated):
    p=port()
    srv,manager=sh.start_inner_web_server(p)
    try:
        with pytest.raises(RuntimeError,match="synthetic"):
            manager.start_engine()
        assert json.loads(fetch(p,"/api/health")[1])["engine"]=="failed"
        assert fetch(p,"/ping")[0]==200
        assert isolated.call_count==1
        isolated.side_effect=None
        manager.start_engine()
        assert json.loads(fetch(p,"/api/health")[1])["engine"]=="ready"
    finally:
        srv.shutdown()
        srv.server_close()


def test_queue_sdk_only(monkeypatch,isolated):
    import sys
    sdk=Mock()
    monkeypatch.setitem(sys.modules,"runpod",sdk)
    monkeypatch.setenv("SERVERLESS_MODE","queue")
    bind=Mock(side_effect=AssertionError("queue must not bind web ports"))
    monkeypatch.setattr(sh,"start_inner_web_server",bind)
    sh.main()
    sdk.serverless.start.assert_called_once_with({"handler":sh.handler})
    isolated.assert_not_called()


@pytest.mark.parametrize("case",["wood","wood-marble"])
def test_http_job_does_not_start_until_submission(monkeypatch,isolated,tmp_path,case):
    import base64
    import test_v22
    t=test_v22.V22Tests(methodName="test_v22_single_pass_50_steps_and_no_sam")
    t.setUp()
    try:
        monkeypatch.setenv("STUDIO_GENERATION_MODE","v22")
        p=port()
        srv,manager=sh.start_inner_web_server(p)
        try:
            isolated.side_effect=None
            isolated.return_value=t.backend
            assert fetch(p,"/api/projects")[0]==200
            isolated.assert_not_called()
            c=http.client.HTTPConnection("127.0.0.1",p,timeout=6)
            body={"image":base64.b64encode((t.root/"building.png").read_bytes()).decode(),
                  "preferences":{"building_type":"residential","subtype":"villa","theme":"modern","seed":-1},
                  "random_case":case}
            c.request("POST","/api/projects",json.dumps(body),{"Content-Type":"application/json","X-Studio-Request":"1"})
            r=c.getresponse()
            obj=json.loads(r.read())
            assert r.status==201,obj
            trace=r.getheader("X-Studio-Request-Id")
            c.close()
            manager.worker.join(15)
            assert trace
            state=json.loads(fetch(p,"/api/projects/"+obj["id"])[1])
            assert state["status"]=="complete",state.get("error")
            assert "images.zip" in state["files"]
            assert len(t.backend.session.graphs)==5
            isolated.assert_called_once()
        finally:
            srv.shutdown()
            srv.server_close()
    finally:
        t.doCleanups()


def test_busy_file_retries_without_losing_prior_result(tmp_path, monkeypatch):
    from pathlib import Path
    from studio.storage import atomic_json
    target = tmp_path / "web_job.json"
    atomic_json(target, {"status":"running"})
    original = Path.replace
    attempts = []
    def sharing_violation(src, dst):
        attempts.append(src)
        if len(attempts)<3:
            assert json.loads(target.read_text())["status"]=="running"
            raise PermissionError("transient sharing violation")
        return original(src, dst)
    monkeypatch.setattr(Path, "replace", sharing_violation)
    atomic_json(target, {"status":"complete"})
    assert len(attempts)==3 and json.loads(target.read_text())["status"]=="complete"


def test_failed_status_write_releases_busy_state(tmp_path, monkeypatch):
    from studio import webapp
    manager=sh.ServerlessStudio(tmp_path)
    root=manager.projects/"write-failure"
    root.mkdir()
    def no_space(*args):
        raise OSError("storage full")
    monkeypatch.setattr(webapp,"atomic_json",no_space)
    with pytest.raises(OSError, match="storage full"):
        manager._start(root,"images")
    assert manager.active is None
    manager.active=root.name
    with pytest.raises(OSError, match="storage full"):
        manager._run(root, {"operation":"images"})
    assert manager.active is None

def test_marble_failure_visible_before_engine_start(isolated,monkeypatch,tmp_path,capsys):
    from studio import pipeline
    from PIL import Image
    import base64
    cat=tmp_path/"textures"
    wood=cat/"products/wood"
    wood.mkdir(parents=True)
    Image.new("RGB",(96,96),"brown").save(wood/"oak.png")
    monkeypatch.setattr(pipeline,"ROOT",cat)
    monkeypatch.setenv("STUDIO_GENERATION_MODE","v22")
    monkeypatch.setenv("DOWNLOAD_GDRIVE_PRODUCTS","1")
    p=port()
    srv,manager=sh.start_inner_web_server(p,"private-token")
    try:
        schema=json.loads(fetch(p,"/private-token/api/schema")[1])
        assert schema["catalog"]["wood"] and not schema["catalog"]["marble"]
        assert not schema["catalog_download_pending"]
        c=http.client.HTTPConnection("127.0.0.1",p,timeout=5)
        encoded=base64.b64encode((wood/"oak.png").read_bytes()).decode()
        c.request("POST","/private-token/api/projects",json.dumps({"image":encoded,"preferences":{"seed":-1},"random_case":"wood-marble"}),
            {"Content-Type":"application/json","X-Studio-Request":"1"})
        r=c.getresponse()
        body=json.loads(r.read())
        assert r.status==400 and "No valid marble" in body["error"]
        trace=r.getheader("X-Studio-Request-Id")
        assert trace
        c.close()
        log=capsys.readouterr().out
        assert trace in log and "private-token" not in log and encoded not in log
        assert not list(manager.projects.iterdir())
        isolated.assert_not_called()
    finally:
        srv.shutdown()
        srv.server_close()


def test_empty_catalogue_pending_preserves_lazy_download(isolated,monkeypatch,tmp_path):
    from studio import pipeline
    monkeypatch.setattr(pipeline,"ROOT",tmp_path)
    monkeypatch.setenv("DOWNLOAD_GDRIVE_PRODUCTS","1")
    download=Mock(side_effect=AssertionError("GET must never download"))
    monkeypatch.setattr(sh.subprocess,"run",download)
    p=port()
    srv,manager=sh.start_inner_web_server(p)
    try:
        assert json.loads(fetch(p,"/api/schema")[1])["catalog_download_pending"] is True
        monkeypatch.setenv("DOWNLOAD_GDRIVE_PRODUCTS","0")
        assert json.loads(fetch(p,"/api/schema")[1])["catalog_download_pending"] is False
        isolated.assert_not_called()
        download.assert_not_called()
    finally:
        srv.shutdown()
        srv.server_close()
