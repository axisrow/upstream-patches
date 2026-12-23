"""Offline exact-release account/read deadline probe; never use real accounts.

Matches the official codex-rs/app-server/tests/suite/v2/workspace_routing.rs
fixture and auth_fixtures.rs at rust-v0.180.0. The runner must have only lo.
"""
import base64
import datetime as dt
import http.server
import json
import os
import pathlib
import queue
import socket
import subprocess
import sys
import tempfile
import threading
import time

BINARY = str(pathlib.Path(sys.argv[1]).resolve())
def enc(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

def run_case(delay):
    hits = []
    class Fixture(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            path = self.path.split("?", 1)[0]
            hits.append(path)
            if path.endswith("/wham/accounts/check"):
                assert self.headers.get("ChatGPT-Account-Id") == "selected"
                time.sleep(delay)
                payload = {"accounts": [
                    {"id": "other", "workspace_backend_origin": "https://other.example", "account_routing_override": "us"},
                    {"id": "selected", "name": "Selected workspace", "workspace_backend_origin": "https://chatgpt.com", "account_routing_override": "NO_CONSTRAINT"}],
                    "default_account_id": "other"}
                status = 200
            elif path.endswith("/wham/config/bundle"):
                payload = {}
                status = 200
            else:
                payload = {}
                status = 404
            raw = json.dumps(payload).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass
        def do_POST(self):
            hits.append("POST " + self.path.split("?",1)[0])
            self.send_error(404)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="codex-routing-fixture-") as tmp:
            home = pathlib.Path(tmp)
            codex_home = home / "codex"
            codex_home.mkdir(mode=0o700)
            for child in ("runtime", "cache", "config", "data", "temp"):
                (home / child).mkdir(mode=0o700)
            url = f"http://127.0.0.1:{server.server_port}/backend-api/"
            (codex_home / "config.toml").write_text(
                f"chatgpt_base_url = '{url}'\ncli_auth_credentials_store = 'file'\n")
            # The upstream test fixture uses a non-secret unsigned placeholder
            # solely for parsing account routing locally. Never send it outside lo.
            jwt = ".".join([enc({"alg":"none","typ":"JWT"}),
                enc({"email":"user@example.invalid","https://api.openai.com/auth":{"chatgpt_plan_type":"pro"}}),
                "c2lnbmF0dXJl"])
            auth = codex_home / "auth.json"
            auth.write_text(json.dumps({"auth_mode":"chatgpt","OPENAI_API_KEY":None,
                "tokens":{"id_token":jwt,"access_token":"synthetic-token",
                          "refresh_token":"synthetic-refresh-token","account_id":"selected"},
                "last_refresh":dt.datetime.now(dt.timezone.utc).isoformat()}))
            auth.chmod(0o600)
            env = {"PATH":"/usr/bin:/bin","HOME":tmp,"CODEX_HOME":str(codex_home),
                   "TMPDIR":str(home/"temp"),"XDG_RUNTIME_DIR":str(home/"runtime"),
                   "XDG_CACHE_HOME":str(home/"cache"),"XDG_CONFIG_HOME":str(home/"config"),
                   "XDG_DATA_HOME":str(home/"data"),"LANG":"C.UTF-8",
                   "NO_PROXY":"127.0.0.1,localhost"}
            with open(home/"stderr.log", "w+") as stderr:
                p = subprocess.Popen([BINARY,"app-server","--listen","stdio://"], cwd=tmp,
                    env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,text=True,
                    bufsize=1,start_new_session=True)
                responses = queue.Queue()
                def read_stream():
                    for line in p.stdout:
                        try: responses.put(json.loads(line))
                        except json.JSONDecodeError: pass
                    responses.put(None)
                threading.Thread(target=read_stream, daemon=True).start()
                def send(data):
                    p.stdin.write(json.dumps(data)+"\n")
                    p.stdin.flush()
                def await_id(rid, max_wait):
                    end = time.monotonic()+max_wait
                    while time.monotonic()<end:
                        try: event = responses.get(timeout=max(0.01,end-time.monotonic()))
                        except queue.Empty: break
                        if event is None: raise RuntimeError("app-server exited before response")
                        if event.get("id")==rid: return event
                    raise TimeoutError("no matching RPC response")
                try:
                    send({"jsonrpc":"2.0","id":1,"method":"initialize",
                          "params":{"clientInfo":{"name":"routing-stable-client","version":"1.0.0"}}})
                    initial = await_id(1,50)
                    if "result" not in initial: raise RuntimeError("initialize returned error")
                    send({"jsonrpc":"2.0","method":"initialized"})
                    t = time.monotonic()
                    send({"jsonrpc":"2.0","id":2,"method":"account/read","params":{"refreshToken":False}})
                    reply = await_id(2,45)
                    elapsed = round(time.monotonic()-t,3)
                    checks = sum(x.endswith("/wham/accounts/check") for x in hits)
                    if "result" in reply:
                        r = reply["result"]
                        account = r.get("account") or {}
                        routing = r.get("workspaceRouting") or {}
                        result = {"delay_s":delay,"elapsed_s":elapsed,"accounts_check_requests":checks,
                                  "result":"success","selected":routing.get("chatgptAccountId")=="selected",
                                  "workspace_name_matches":account.get("workspaceName")=="Selected workspace"}
                    else:
                        e = reply.get("error") or {}
                        result = {"delay_s":delay,"elapsed_s":elapsed,"accounts_check_requests":checks,
                                  "result":"error","code":e.get("code"),"message":e.get("message")}
                    print(json.dumps(result),flush=True)
                    return result
                finally:
                    p.terminate()
                    try:p.wait(timeout=5)
                    except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
    finally:
        server.shutdown()
        server.server_close()

def main():
    interfaces = {n for _,n in socket.if_nameindex()}
    if interfaces != {"lo"}:
        raise SystemExit("BLOCKED: not an isolated loopback-only network namespace")
    print("network_guard=lo_only; no real credentials, no inference",flush=True)
    fast = run_case(0)
    if not (fast["result"]=="success" and fast["selected"] and fast["workspace_name_matches"]
            and fast["accounts_check_requests"] >= 1 and fast["elapsed_s"] < 15):
        raise SystemExit("BLOCKED: healthy fixture control failed")
    slow = run_case(45)
    if (slow.get("result")=="error" and slow.get("code")==-32603
            and slow.get("message")=="workspace routing discovery timed out"
            and slow["accounts_check_requests"]>=1 and 13 <= slow["elapsed_s"] <= 20):
        print("REPRODUCED: exact timeout; synthetic local fixture only",flush=True)
    else:
        raise SystemExit("NOT REPRODUCED as specified; inspect actual result")
if __name__=="__main__":
    main()
