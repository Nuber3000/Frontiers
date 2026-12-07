"""Exercise proxy headers against an upstream that already sends HSTS."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def run(caddy):
    root=Path(__file__).resolve().parents[1]
    class Upstream(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header('Strict-Transport-Security','max-age=31536000')
            self.send_header('Content-Length','2')
            self.end_headers(); self.wfile.write(b'ok')
        def log_message(self,*args): pass
    upstream=ThreadingHTTPServer(('127.0.0.1',0),Upstream)
    thread=threading.Thread(target=upstream.serve_forever,daemon=True); thread.start()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
    process=None
    try:
        with tempfile.TemporaryDirectory(prefix='frontiers-caddy-check-') as name:
            directory=Path(name)
            config=(root/'deploy/Caddyfile').read_text(encoding='utf-8')
            config=config.replace('frontiersgame.top {',f'http://127.0.0.1:{port} {{')
            config=config.replace('reverse_proxy app:8000',f'reverse_proxy 127.0.0.1:{upstream.server_port}')
            config=config.replace('\n{\n','\n{\n\tadmin off\n',1)
            path=directory/'Caddyfile'; path.write_text(config,encoding='utf-8')
            env=os.environ.copy(); env['XDG_DATA_HOME']=str(directory/'data'); env['XDG_CONFIG_HOME']=str(directory/'config')
            with (directory/'log.txt').open('w',encoding='utf-8') as log:
                process=subprocess.Popen([caddy,'run','--config',str(path),'--adapter','caddyfile'],env=env,stdout=log,stderr=log,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                base=f'http://127.0.0.1:{port}'
                deadline=time.monotonic()+15
                while True:
                    try:
                        with urlopen(base,timeout=2) as response:
                            values=response.headers.get_all('Strict-Transport-Security')
                            assert values==['max-age=31536000'],values
                        break
                    except URLError:
                        if process.poll() is not None or time.monotonic()>deadline:
                            raise RuntimeError('Test Caddy did not start')
                        time.sleep(.05)
                try:
                    urlopen(Request(base,data=b'x'*65537),timeout=3)
                except HTTPError as error:
                    assert error.code==413,error.code
                else:
                    raise AssertionError('Proxy accepted oversized request')
                process.terminate(); process.wait(timeout=10); process=None
            print(json.dumps({'hsts_fields':len(values),'upstream_hsts_preserved_once':True,'oversized_request_status':413}))
    finally:
        if process is not None:
            process.terminate(); process.wait(timeout=10)
        upstream.shutdown(); upstream.server_close(); thread.join(timeout=3)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--caddy',default='caddy')
    args=parser.parse_args(); run(args.caddy)
