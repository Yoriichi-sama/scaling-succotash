"""Per-session local access to your authenticated Runpod Load Balancing Studio."""
import argparse
import getpass
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
import secrets
import sys
import webbrowser
from urllib.parse import urlsplit, quote, unquote


class LocalStudio(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, endpoint, api_key, studio_token="", port=0):
        if not re.fullmatch(r"[a-z0-9]{5,48}", endpoint):
            raise ValueError("Enter only the Runpod endpoint ID, without a URL.")
        if not re.fullmatch(r"[!-~]{8,1024}", api_key):
            raise ValueError("Enter the API key alone, without a Bearer prefix.")
        if studio_token and not re.fullmatch(r"[a-zA-Z0-9_.~-]+", studio_token):
            raise ValueError("Use a URL-safe STUDIO_TOKEN.")
        self.host = endpoint + ".api.runpod.ai"
        self.key = api_key
        self.base = "/" + quote(studio_token, safe="") + "/" if studio_token else "/"
        self.prefix = "/" + secrets.token_urlsafe(24) + "/"
        self.worker = ""
        super().__init__(("127.0.0.1", port), Handler)
        self.address = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.address

    def connect(self):
        return http.client.HTTPSConnection(self.host, timeout=345)

    def handle_error(self, request, client_address):
        print("Local request interrupted. Check saved projects before resubmitting.", flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def problem(self, code, msg):
        body=json.dumps({"error":msg}).encode()
        self.send_response(code)
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.forward(False)

    def do_POST(self):
        self.forward(True)

    def forward(self, post):
        server = self.server
        target = urlsplit(self.path)
        if (self.headers.get("Host") != server.address or target.scheme or target.netloc
                or not target.path.startswith(server.prefix)):
            return self.problem(404, "Open the private link printed by the launcher.")
        origin = self.headers.get("Origin")
        if (origin and origin != server.origin) or self.headers.get("Sec-Fetch-Site") == "cross-site":
            return self.problem(403, "This session only accepts local Studio requests.")
        relative = target.path[len(server.prefix):]
        decoded = unquote(relative)
        if (decoded.startswith("/") or "\\" in decoded or "%" in decoded
                or any(p in (".","..") for p in decoded.split("/"))):
            return self.problem(400, "Invalid Studio path.")
        headers = {"Authorization":"Bearer "+server.key, "Accept-Encoding":"identity"}
        if not post and self.headers.get("Range"):
            headers["Range"]=self.headers["Range"]
        if server.worker:
            headers["X-Runpod-Worker-Id"]=server.worker
        body = None
        if post:
            if (origin != server.origin or (not relative.startswith("api/projects") and relative!="api/catalog/load")
                    or self.headers.get("X-Studio-Request")!="1"
                    or self.headers.get_content_type()!="application/json"
                    or self.headers.get("Transfer-Encoding")):
                # Windows can reset the socket on close with unread body bytes,
                # losing the 403. Discard only a short, fixed-length form locally.
                size = self.headers.get("Content-Length", "")
                if (not self.headers.get("Transfer-Encoding") and
                        re.fullmatch(r"[0-9]{1,4}", size) and int(size) <= 4096):
                    self.connection.settimeout(0.5)
                    try:
                        self.rfile.read(int(size))
                    except OSError:
                        pass
                return self.problem(403, "Use the Studio form.")
            length=self.headers.get("Content-Length","")
            if not re.fullmatch(r"\d{1,9}",length) or not 0<int(length)<=17*1024*1024:
                return self.problem(413, "Choose a photo up to 12 MB.")
            self.connection.settimeout(45)
            body=self.rfile.read(int(length))
            if len(body)!=int(length):
                return self.problem(400, "Incomplete photo upload.")
            headers.update({"Content-Type":"application/json","X-Studio-Request":"1",
                            "Origin":"https://"+server.host})
        path=server.base+relative
        if target.query:
            path+="?"+target.query
        connection=server.connect()
        sent=False
        try:
            connection.request(self.command,path,body=body,headers=headers)
            result=connection.getresponse()
            worker=result.getheader("X-Runpod-Worker-Id","")
            if re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",worker):
                server.worker=worker
            print(f"{self.command} HTTP {result.status} worker={worker if worker==server.worker else 'unknown'}",flush=True)
            if result.status==401:
                return self.problem(401, "Runpod rejected authentication. Check your local key, account and endpoint permission.")
            if 300<=result.status<400:
                return self.problem(502,"Unexpected redirect. Verify the endpoint ID and Studio access settings.")
            self.send_response(result.status)
            for name in ("Content-Type","Content-Length","Content-Encoding","Content-Disposition","Accept-Ranges","Content-Range",
                         "Content-Security-Policy","X-Content-Type-Options","X-Studio-Request-Id","X-Request-Id"):
                val=result.getheader(name)
                if val:
                    self.send_header(name,val)
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.end_headers()
            sent=True
            while chunk:=result.read(65536):
                self.wfile.write(chunk)
        except (OSError,http.client.HTTPException):
            if not sent:
                self.problem(502,"Could not reach the Runpod endpoint. Check saved projects before retrying.")
        finally:
            connection.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint",help="Endpoint ID only")
    parser.add_argument("--no-browser",action="store_true")
    args=parser.parse_args()
    key=os.getenv("RUNPOD_API_KEY","").strip()
    if not key:
        if not sys.stdin.isatty():
            parser.error("Use an interactive terminal or a local RUNPOD_API_KEY environment variable.")
        key=getpass.getpass("Runpod API key (hidden, local only): ").strip()
    try:
        app=LocalStudio(args.endpoint,key,os.getenv("STUDIO_TOKEN","").strip())
    except ValueError as exc:
        parser.error(str(exc))
    with app:
        url=app.origin+app.prefix
        print("Open this private local address. Do not share it.\n"+url,flush=True)
        print("Keep this window open. Ctrl+C stops local access.",flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            app.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__=="__main__":
    main()
