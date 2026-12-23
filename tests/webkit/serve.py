import functools, http.server, json, os, re, sys, threading
ROOT, OUT, PORT = sys.argv[1], sys.argv[2], int(sys.argv[3])
HERE = os.path.dirname(os.path.abspath(__file__))
class H(http.server.SimpleHTTPRequestHandler):
    down = False; hits = []
    def log_message(self, *a): pass
    def send(self, data, ctype):
        self.send_response(200); self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        if self.path.startswith('/__file/'): open(os.path.join(OUT, os.path.basename(self.path)), 'wb').write(body)
        elif self.path == '/__down': H.down = body == b'1'
        elif self.path == '/__log': open(os.path.join(OUT, 'log.txt'), 'ab').write(body + b'\n')
        elif self.path == '/__done': open(os.path.join(OUT, 'done.json'), 'wb').write(body)
        self.send(b'ok', 'text/plain')
    def do_GET(self):
        p = self.path.split('?')[0]
        if p.startswith('/__'): return self.send(open(os.path.join(HERE, p[3:]), 'rb').read(), 'text/html; charset=utf-8')
        if H.down: self.close_connection = True; self.connection.close(); return
        if p in ('/', '/index.html'):
            h = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
            h = re.sub(r"const SUPABASE_URL\s*=\s*'[^']*';", "const SUPABASE_URL = 'https://test.supabase.co';", h)
            h = re.sub(r"const SUPABASE_ANON_KEY\s*=\s*'[^']*';", "const SUPABASE_ANON_KEY = 'anon-test-key';", h)
            return self.send(h.encode(), 'text/html; charset=utf-8')
        super().do_GET()
http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(H, directory=ROOT)).serve_forever()
