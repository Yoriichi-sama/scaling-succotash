import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import serverless_handler as sh
from studio_local import LocalStudio
from studio.storage import atomic_json


def send(port,path,method="GET",headers=None,body=None):
    c=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
    try:
        c.request(method,path,body=body,headers=headers or {})
        r=c.getresponse()
        return r.status,dict(r.getheaders()),r.read()
    finally:
        c.close()


def test_local_authenticated_session(capsys):
    seen=[]
    secret="unit-test-only-DUMMY"
    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path,self.headers,self.rfile.read(int(self.headers.get("Content-Length","0")))))
            self.send_response(401 if self.path.endswith("/denied") else 200)
            self.send_header("X-Runpod-Worker-Id","worker-a")
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        do_POST=do_GET
        def log_message(self,*args):
            pass
    with ThreadingHTTPServer(("127.0.0.1",0),Upstream) as up, LocalStudio("abcd1234",secret,"private") as local:
        local.connect=lambda:http.client.HTTPConnection("127.0.0.1",up.server_port,timeout=4)
        for s in (up,local):
            threading.Thread(target=s.serve_forever,daemon=True).start()
        try:
            p=local.server_port
            root=local.prefix
            assert send(p,"/")[0]==404
            assert send(p,root,headers={"Host":"wrong.invalid"})[0]==404
            assert send(p,root+"api/projects",headers={"Origin":"https://wrong.invalid"})[0]==403
            assert send(p,root+"api/projects","POST",body=b'{}')[0]==403
            assert not seen
            for rel in ("","app.js?v=r133","api/projects","files/foo/images.zip"):
                status,h,data=send(p,root+rel)
                assert status==200 and secret not in str(h) and secret.encode() not in data
                assert seen[-1][0]=="/private/"+rel
            assert send(p,root+"api/projects","POST",{"Origin":local.origin,"Content-Type":"application/json","X-Studio-Request":"1"},b'{}')[0]==200
            assert seen[-1][2]==b'{}'
            assert send(p,root+"denied")[0]==401
            assert len(seen)==6
            assert all(v[1]["Authorization"]=="Bearer "+secret for v in seen)
            assert all(v[1]["X-Runpod-Worker-Id"]=="worker-a" for v in seen[1:])
            log=capsys.readouterr().out
            assert secret not in log and root not in log
        finally:
            local.shutdown()
            up.shutdown()


def test_restart_shared_and_empty(monkeypatch,tmp_path):
    monkeypatch.setenv("STUDIO_BIND","127.0.0.1")
    monkeypatch.setenv("PORT_HEALTH","")
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("STUDIO_REQUIRE_VOLUME","0")
    def boot():
        return sh.start_inner_web_server(port=0)
    one,m=boot()
    pid="20261212-201516-7af74aab"
    folder=m.projects/pid
    atomic_json(folder/"project.json",{"version":22,"generation_mode":"v22-complete-elevation"})
    atomic_json(folder/"web_job.json",{"status":"running","operation":"images"})
    one.shutdown()
    one.server_close()
    path="/api/projects/"+pid
    two,m=boot()
    try:
        status,h,raw=send(two.server_port,path)
        assert status==200 and json.loads(raw)["status"]=="interrupted"
        assert json.loads(send(two.server_port,"/api/health")[2])["storage"]=="unverified"
    finally:
        two.shutdown()
        two.server_close()
    monkeypatch.setenv("DATA_DIR",str(tmp_path/"fresh"))
    three,m=boot()
    try:
        status,h,raw=send(three.server_port,path)
        assert status==404 and json.loads(raw)["code"]=="project_unavailable"
        assert not list(m.projects.iterdir())
        assert (folder/"project.json").is_file()
    finally:
        three.shutdown()
        three.server_close()


def test_volume_guard_prevents_work(monkeypatch,tmp_path):
    monkeypatch.setenv("STUDIO_REQUIRE_VOLUME","1")
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("STUDIO_BIND","127.0.0.1")
    monkeypatch.setenv("PORT_HEALTH","")
    server,manager=sh.start_inner_web_server(port=0)
    try:
        assert send(server.server_port,"/ping")[0]==200
        assert json.loads(send(server.server_port,"/api/health")[2])["storage_blocked"]
        status,_,body=send(server.server_port,"/api/projects","POST",{"Content-Type":"application/json","X-Studio-Request":"1"},b'{}')
        assert status==503 and b"volume" in body
        assert manager.engine=="idle" and not list(manager.projects.iterdir())
    finally:
        server.shutdown()
        server.server_close()


def test_volume_guard_reopens_after_mount(monkeypatch,tmp_path):
    monkeypatch.setenv("STUDIO_REQUIRE_VOLUME","1")
    m=sh.ServerlessStudio(tmp_path)
    assert m.storage_blocked()
    monkeypatch.setattr(sh,"volume_mounted",lambda path: True)
    assert m.health()["storage"]=="runpod-volume"
    assert not m.storage_blocked()


def test_local_studio_real_server_routes(monkeypatch,tmp_path):
    monkeypatch.setenv("STUDIO_BIND","127.0.0.1")
    monkeypatch.setenv("PORT_HEALTH","")
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("STUDIO_REQUIRE_VOLUME","0")
    local=LocalStudio("abcd1234","unittest-key","local-test")
    upstream,m=sh.start_inner_web_server(port=0,token="local-test")
    local.connect=lambda:http.client.HTTPConnection("127.0.0.1",upstream.server_port,timeout=4)
    threading.Thread(target=local.serve_forever,daemon=True).start()
    try:
        p=local.server_port
        for path in ("","app.js?v=r133","app.css","api/health","api/schema","api/projects"):
            status,headers,raw=send(p,local.prefix+path)
            assert status==200 and raw and b"unittest-key" not in raw
        status,headers,raw=send(p,local.prefix+"api/projects/old-project")
        assert status==404 and json.loads(raw)["code"]=="project_unavailable"
        assert m.engine=="idle"
    finally:
        local.shutdown()
        local.server_close()
        upstream.shutdown()
        upstream.server_close()
