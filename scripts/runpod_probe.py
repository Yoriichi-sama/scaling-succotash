"""Optional standalone routing probe. No Studio, volume, CUDA or credentials required."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import platform
import threading


class Probe(BaseHTTPRequestHandler):
    def do_GET(self):
        path=self.path.split("?",1)[0]
        check=os.getenv("HEALTH_CHECK_PATH") or "/ping"
        if path not in ("/","/ping",check):
            return self.send_error(404)
        payload=json.dumps({"service":"alex-probe-r13-github","http":"ready","arch":platform.machine(),
                            "gpu":"not tested"}).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self,*args):
        pass


if __name__=="__main__":
    port=int(os.getenv("PORT") or "8765")
    health=int(os.getenv("PORT_HEALTH") or port)
    print(f"[ALEX PROBE] starting app={port} health={health} arch={platform.machine()}",flush=True)
    servers=[ThreadingHTTPServer((os.getenv("STUDIO_BIND","0.0.0.0"),p),Probe)
             for p in dict.fromkeys((port,health))]
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever,daemon=True).start()
    print("[ALEX PROBE] ready",flush=True)
    servers[0].serve_forever()
