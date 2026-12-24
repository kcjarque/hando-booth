"""Booth failure suite — what happens on a bad event day.

regression.py checks that features work. This file breaks things on purpose:
venue Wi-Fi down, a CDN that hangs, the iPad camera dying, storage full, a
long day of sessions. Each check states what the guest or operator should get.

Serves the app itself (no server needed) and points it at a fake Supabase, so
nothing real is ever contacted. Telegram and Supabase are mocked.

    python3 tests/robustness.py [folder_with_index_html] [NET1,CAM3,...]
"""
import functools
import glob
import http.server
import io
import json
import os
import re
import sys
import threading
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..'))
ONLY = [x for x in (sys.argv[2] if len(sys.argv) > 2 else '').split(',') if x]
CDN = re.compile(r'https://(cdnjs\.cloudflare\.com|cdn\.jsdelivr\.net|unpkg\.com|fonts\.(googleapis|gstatic)\.com)/')
results = []


class App(http.server.SimpleHTTPRequestHandler):
    """Static server that swaps in a fake Supabase project."""
    down = False

    def log_message(self, *a): pass

    def do_GET(self):
        if App.down:
            self.close_connection = True
            self.connection.close()
            return
        path = self.path.split('?')[0]
        if path in ('/', '/index.html'):
            html = open(os.path.join(ROOT, 'index.html'), encoding='utf-8').read()
            html = re.sub(r"const SUPABASE_URL\s*=\s*'[^']*';", "const SUPABASE_URL = 'https://test.supabase.co';", html)
            html = re.sub(r"const SUPABASE_ANON_KEY\s*=\s*'[^']*';", "const SUPABASE_ANON_KEY = 'anon-test-key';", html)
            data = html.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()


App.extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, '.mjs': 'text/javascript', '.js': 'text/javascript', '.woff2': 'font/woff2'}
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(App, directory=ROOT))
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://localhost:{srv.server_port}/'


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {detail}' if detail else ''), flush=True)


def scenario(name):
    def wrap(fn):
        if ONLY and name.split()[0] not in ONLY: return fn
        App.down = False
        try: fn()
        except Exception as e: check(name, False, 'crashed: ' + str(e).splitlines()[0][:170])
        finally:
            for c in list(b.contexts):
                try: c.close()
                except Exception: pass
        return fn
    return wrap


def launch(p):
    exes = glob.glob('/Users/*/Library/Caches/ms-playwright/chromium-*/chrome-mac*/*.app/Contents/MacOS/*')
    kw = {'executable_path': sorted(exes)[-1]} if exes else {}
    return p.chromium.launch(args=['--headless=new', '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream', '--js-flags=--expose-gc', '--enable-precise-memory-info'], **kw)


def page_for(init='', cdn=None, sw=False, goto=True):
    ctx = b.new_context(viewport={'width': 820, 'height': 1180}, permissions=['camera', 'microphone'], service_workers='allow' if sw else 'block')
    ctx.set_default_timeout(15000)
    ctx.add_init_script("""
      if (!localStorage.getItem('hb_tg_bot_token')) {
        localStorage.setItem('hb_tg_bot_token', '123456:TEST');
        localStorage.setItem('hb_tg_chat_id', '-100123');
        localStorage.setItem('hb_countdown', '3');
      }
    """ + init)
    pg = ctx.new_page()
    pg.errors, pg.sent, pg.uploads = [], [], []
    pg.net = {'telegram': True, 'supabase': True, 'tg_refuse': None}
    pg.on('pageerror', lambda e: pg.errors.append(str(e)))
    pg.on('dialog', lambda d: d.accept())

    def tg(route):
        m = route.request.url.rsplit('/', 1)[-1]
        if not pg.net['telegram'] or pg.net['tg_refuse'] == m: return route.abort()
        pg.sent.append((m, route.request.post_data_buffer or b''))
        route.fulfill(status=200, content_type='application/json', body='{"ok":true,"result":{}}')

    def sb(route):
        if not pg.net['supabase']: return route.abort()
        pg.uploads.append((route.request.url, route.request.post_data_buffer or b''))
        route.fulfill(status=200, content_type='application/json', headers={'access-control-allow-origin': '*'}, body='{"Key":"k"}')

    pg.route('https://api.telegram.org/**', tg)
    pg.route('https://*.supabase.co/**', sb)
    if cdn == 'blocked': pg.route(CDN, lambda r: r.abort())
    if cdn == 'hangs': pg.route(CDN, lambda r: None)
    if goto:
        pg.goto(BASE, wait_until='commit' if cdn == 'hangs' else 'load')
        pg.wait_for_timeout(500)
    return pg


def screen(pg): return pg.evaluate("document.querySelector('.screen.active')?.id")
def on(pg, id, t=15000):
    pg.wait_for_function(f"document.querySelector('.screen.active').id === '{id}'", timeout=t)
    pg.wait_for_function('performance.now() >= _tapsFrom')  # a new screen ignores taps for a moment


def start(pg, layout):
    pg.evaluate(f"document.querySelector('.layout-card[data-layout=\"{layout}\"]').click()")
    pg.click('.start-btn'); on(pg, 'camera'); pg.wait_for_timeout(600)


def capture(pg):
    pg.click('#shutter'); on(pg, 'preview', 45000)
    pg.wait_for_function('!!compositeDataUrl')


def go_save(pg):
    pg.click('#preview .btn-warm[onclick="continueFlow()"]'); on(pg, 'gif-screen')


def wait(pg, cond, secs):
    for _ in range(int(secs * 5)):
        if cond(): return True
        pg.wait_for_timeout(200)
    return cond()


def fast(pg): pg.evaluate("countdownSecs = 1; 0")
def methods(pg): return [m for m, _ in pg.sent]


def jpeg_in(body):
    from PIL import Image
    i = body.find(b'\xff\xd8\xff')
    return Image.open(io.BytesIO(body[i:])).convert('RGB') if i >= 0 else None


with sync_playwright() as p:
    b = launch(p)

    # ── Venue internet ────────────────────────────────────────────────
    @scenario('NET1 outside script host hangs: booth still opens')
    def _():
        pg = page_for(cdn='hangs')
        pg.wait_for_timeout(5000)
        r = pg.evaluate("({ ready: typeof startBooth === 'function', home: !!document.querySelector('.start-btn') && document.querySelector('.start-btn').getBoundingClientRect().height > 0 })")
        check('NET1 outside script host hangs: booth still opens', r['ready'] and r['home'], json.dumps(r))

    @scenario('NET2 outside script hosts blocked: QR codes and GIF still made')
    def _():
        pg = page_for(cdn='blocked'); fast(pg)
        start(pg, 'double'); capture(pg); go_save(pg)
        gif = wait(pg, lambda: pg.evaluate('!!gifUrl'), 12)
        pg.click('#get-photos-btn'); pg.wait_for_timeout(4000)
        qr = pg.evaluate("['qr-photo','qr-gif'].map(i => !!document.querySelector('#' + i + ' canvas'))")
        tg = wait(pg, lambda: 'sendAnimation' in methods(pg), 8)
        check('NET2 outside script hosts blocked: QR codes and GIF still made', gif and all(qr) and tg, f'gif={gif} qr={qr} telegram={methods(pg)}')

    @scenario('NET3 iPad refreshed with no internet: booth still opens and shoots')
    def _():
        pg = page_for(sw=True)
        pg.wait_for_timeout(4000)
        App.down = True
        ok, detail = False, ''
        try:
            pg.reload(wait_until='load', timeout=15000); pg.wait_for_timeout(500); fast(pg)
            start(pg, 'double'); capture(pg); go_save(pg)
            ok = wait(pg, lambda: pg.evaluate('!!gifUrl'), 12); detail = 'full session works offline'
        except Exception as e: detail = str(e).splitlines()[0][:110]
        check('NET3 iPad refreshed with no internet: booth still opens and shoots', ok, detail)

    @scenario('NET4 update published: a refresh with internet gets the new version')
    def _():
        pg = page_for(sw=True); pg.wait_for_timeout(3000)
        real = App.do_GET
        def patched(self):
            if self.path.split('?')[0] in ('/', '/index.html'):
                data = open(os.path.join(ROOT, 'index.html'), 'rb').read().replace(b'<title>PNG Booth</title>', b'<title>NEW VERSION</title>')
                self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
            else: real(self)
        App.do_GET = patched
        try:
            pg.reload(wait_until='load'); t = pg.title()
        finally: App.do_GET = real
        check('NET4 update published: a refresh with internet gets the new version', t == 'NEW VERSION', t)

    @scenario('NET5 guest upload fails, Wi-Fi returns: QR appears by itself')
    def _():
        pg = page_for(); fast(pg)
        pg.net['supabase'] = False
        start(pg, 'single'); capture(pg); go_save(pg); pg.click('#get-photos-btn')
        pg.wait_for_function("/retry/i.test(document.getElementById('qr-photo').textContent)", timeout=20000)
        pg.net['supabase'] = True
        pg.evaluate("window.dispatchEvent(new Event('online'))")
        ok = wait(pg, lambda: pg.evaluate("!!document.querySelector('#qr-photo canvas')"), 12)
        check('NET5 guest upload fails, Wi-Fi returns: QR appears by itself', ok)

    @scenario('NET6 Wi-Fi down, guest leaves: photo still joins the event download later')
    def _():
        pg = page_for(); fast(pg)
        pg.net['supabase'] = False
        start(pg, 'single'); capture(pg); go_save(pg); pg.wait_for_timeout(5000)
        pg.evaluate('goHome()'); pg.wait_for_timeout(500)
        pg.reload(wait_until='load')
        pg.net['supabase'] = True
        pg.evaluate("window.dispatchEvent(new Event('online'))")
        ok = wait(pg, lambda: pg.evaluate('_event.files.length') == 1, 20)
        check('NET6 Wi-Fi down, guest leaves: photo still joins the event download later', ok, f"listed={pg.evaluate('_event.files.length')} uploads={len(pg.uploads)}")

    # ── Telegram queue ────────────────────────────────────────────────
    @scenario('TG1 one file that will not send does not block the rest')
    def _():
        pg = page_for()
        pg.net['tg_refuse'] = 'sendVideo'
        pg.evaluate("_tgArchive(new Blob(['v'.repeat(999)], {type:'video/mp4'}), 'sendVideo', 'video', '', 'video')"); pg.wait_for_timeout(500)
        pg.evaluate("_tgArchive(new Blob(['p'.repeat(999)], {type:'image/jpeg'}), 'sendDocument', 'photo', '', 'single')")
        ok = wait(pg, lambda: 'sendDocument' in methods(pg), 15)
        pg.net['tg_refuse'] = None
        both = wait(pg, lambda: 'sendVideo' in methods(pg), 70)
        check('TG1 one file that will not send does not block the rest', ok and both, f'photo sent={ok}, video after recovery={both}')

    @scenario('TG2 iPad storage connection dropped (iPadOS does this after sleep): files still send')
    def _():
        pg = page_for()
        pg.evaluate("(typeof _outboxIds === 'function' ? _outboxIds : _outboxAll)()")
        pg.evaluate("(async () => { (await (typeof _dbs === 'object' ? _dbs.pngbooth : _outboxDb)).close(); })()")
        pg.evaluate("_tgArchive(new Blob(['p'.repeat(999)], {type:'image/jpeg'}), 'sendDocument', 'photo', '', 'single')")
        ok = wait(pg, lambda: 'sendDocument' in methods(pg), 15)
        check('TG2 iPad storage connection dropped (iPadOS does this after sleep): files still send', ok)

    @scenario('TG3 guest leaves while the print version renders: archived photo is complete')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'strip')
        pg.evaluate("{ const real = loadImg; window.loadImg = src => new Promise(r => setTimeout(r, 700)).then(() => real(src)); 0 }")
        pg.click('#shutter'); on(pg, 'preview', 45000); pg.wait_for_function('!!compositeDataUrl', timeout=20000)
        go_save(pg); pg.wait_for_timeout(300)
        pg.click('#gif-screen .home-btn'); pg.click('#ask-yes')
        wait(pg, lambda: 'sendDocument' in methods(pg), 20)
        im = next((jpeg_in(d) for m, d in pg.sent if m == 'sendDocument'), None)
        blank = None
        if im:
            w, h = im.size
            blank = [i + 1 for i in range(3) if all(abs(a - c) < 6 for a, c in zip(im.getpixel((w // 2, int(h * (i + .5) / 3))), (253, 240, 222)))]
        check('TG3 guest leaves while the print version renders: archived photo is complete', im is not None and not blank, f'size={im.size if im else None} blank slots={blank}')

    # ── iPad camera ───────────────────────────────────────────────────
    @scenario('CAM1 camera never answers: Start works again, no endless Starting camera')
    def _():
        pg = page_for()
        pg.evaluate("window.__gum = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); navigator.mediaDevices.getUserMedia = () => new Promise(() => {}); 0")
        pg.click('.start-btn'); pg.wait_for_timeout(17000)
        st = pg.evaluate("({ disabled: document.querySelector('.start-btn').disabled, busy: _startingBooth })")
        pg.evaluate("navigator.mediaDevices.getUserMedia = window.__gum; 0")
        ok = False
        if not st['disabled']:
            pg.click('.start-btn'); on(pg, 'camera'); ok = True
        check('CAM1 camera never answers: Start works again, no endless Starting camera', ok, json.dumps(st))

    @scenario('CAM2 preview playback never confirms: camera screen still opens')
    def _():
        pg = page_for()
        pg.evaluate("{ const v = document.getElementById('video'); const real = v.play.bind(v); v.play = () => { real(); return new Promise(() => {}); }; 0 }")
        pg.click('.start-btn'); pg.wait_for_timeout(8000)
        check('CAM2 preview playback never confirms: camera screen still opens', screen(pg) == 'camera', screen(pg))

    @scenario('CAM3 camera drops out before the shot: it reconnects, photos are live')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'double')
        pg.evaluate("stream.getVideoTracks()[0].stop(); 0")
        pg.wait_for_timeout(500)
        pg.click('#shutter'); on(pg, 'preview', 45000)
        r = pg.evaluate("({ n: photos.length, same: photos[0] === photos[1] })")
        check('CAM3 camera drops out before the shot: it reconnects, photos are live', r['n'] == 2 and not r['same'], json.dumps(r))

    @scenario('CAM4 iPad slept on the camera screen: camera is back when it wakes')
    def _():
        pg = page_for(); start(pg, 'single')
        pg.evaluate("""{ Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__h }); Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => window.__h ? 'hidden' : 'visible' });
          window.__h = true; document.dispatchEvent(new Event('visibilitychange')); stream.getVideoTracks()[0].stop(); window.__h = false; document.dispatchEvent(new Event('visibilitychange')); 0 }""")
        ok = wait(pg, lambda: pg.evaluate("!!stream && stream.getVideoTracks()[0].readyState === 'live' && document.querySelector('.screen.active').id === 'camera'"), 8)
        check('CAM4 iPad slept on the camera screen: camera is back when it wakes', ok)

    @scenario('CAM5 a shot fails mid-session: guest is not stuck')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'double')
        pg.evaluate("{ const real = snap; let n = 0; window.snap = () => { if (++n === 1) throw new Error('camera glitch'); return real(); }; 0 }")
        pg.click('#shutter'); pg.wait_for_timeout(6000)
        st = pg.evaluate("({ screen: document.querySelector('.screen.active').id, busy, overlay: document.getElementById('countdown').classList.contains('show'), n: photos.length })")
        ok = st['screen'] == 'preview' and st['n'] == 2 or (not st['busy'] and not st['overlay'])
        check('CAM5 a shot fails mid-session: guest is not stuck', ok, json.dumps(st))

    @scenario('CAM6 tapping another layout while the camera starts: session stays intact')
    def _():
        pg = page_for(); fast(pg)
        pg.evaluate("{ const g = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); navigator.mediaDevices.getUserMedia = c => new Promise(r => setTimeout(r, 6000)).then(() => g(c)); 0 }")
        pg.evaluate("document.querySelector('.layout-card[data-layout=double]').click()")
        pg.click('.start-btn'); pg.wait_for_timeout(300)
        pg.evaluate("document.querySelector('.layout-card[data-layout=video]').click()")
        on(pg, 'camera'); pg.wait_for_timeout(500)
        st = pg.evaluate("({ layout, shutter: getComputedStyle(document.getElementById('shutter')).display !== 'none', rec: getComputedStyle(document.getElementById('rec-btn')).display !== 'none' })")
        ok = (st['layout'] == 'video') == st['rec'] and st['shutter'] != st['rec']
        check('CAM6 tapping another layout while the camera starts: session stays intact', ok, json.dumps(st))

    @scenario('CAM7 double tap on retake: camera is fully released afterwards')
    def _():
        pg = page_for("""
          window.__tracks = []; const g = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = async c => { const s = await g(c); window.__tracks.push(...s.getTracks()); return s; };""")
        fast(pg); start(pg, 'double'); capture(pg)
        pg.evaluate("{ const t = document.querySelectorAll('.retake-thumb')[0]; t.click(); t.click(); 0 }")
        on(pg, 'camera'); pg.wait_for_timeout(1200)
        pg.evaluate('goHome()'); pg.wait_for_timeout(500)
        live = pg.evaluate("window.__tracks.filter(t => t.readyState === 'live').length")
        check('CAM7 double tap on retake: camera is fully released afterwards', live == 0, f'cameras still on: {live}')

    @scenario('REC1 video recorder refuses to start: message shown, next try records')
    def _():
        pg = page_for("localStorage.setItem('hb_vid_dur', '5');")
        fast(pg); start(pg, 'video')
        pg.evaluate("{ const R = MediaRecorder; let n = 0; window.MediaRecorder = class extends R { constructor(...a) { if (++n === 1) throw new DOMException('not supported', 'NotSupportedError'); super(...a); } }; 0 }")
        pg.click('#rec-btn'); pg.wait_for_timeout(2500)  # 1 second countdown first
        st = pg.evaluate("({ told: document.getElementById('toast').classList.contains('show'), loop: !!_recAnimId })")
        pg.click('#rec-btn'); pg.wait_for_timeout(2500)
        rec = pg.evaluate("_mediaRecorder && _mediaRecorder.state")
        check('REC1 video recorder refuses to start: message shown, next try records', st['told'] and not st['loop'] and rec == 'recording', json.dumps({**st, 'second try': rec}))

    # ── Saved settings ────────────────────────────────────────────────
    @scenario('SET1 damaged saved settings: booth opens and shoots')
    def _():
        keys = "['hb_custom_stickers','hb_sticker_emojis','hb_custom_filters','hb_overlays','hb_stock_enabled','hb_event','hb_filter_visibility','hb_enabled_layouts','hb_features','hb_layout_sizes_v2','hb_vid_dur','hb_vid_w','hb_vid_h','hb_logo_scale']"
        bad = {}
        for v in ['{broken', '{"a":1}', '5', 'null', '"text"', '[]']:
            pg = page_for(f"if (!sessionStorage.getItem('t')) {{ sessionStorage.setItem('t', 1); {keys}.forEach(k => localStorage.setItem(k, {json.dumps(v)})); }}")
            try:
                fast(pg); start(pg, 'single'); capture(pg); go_save(pg); pg.click('#get-photos-btn')
                pg.wait_for_function("!!document.querySelector('#qr-photo canvas')", timeout=8000)
                if pg.errors: bad[v] = pg.errors[0][:70]
            except Exception as e: bad[v] = (pg.errors or [str(e).splitlines()[0]])[0][:70]
            pg.context.close()
        check('SET1 damaged saved settings: booth opens and shoots', not bad, json.dumps(bad) if bad else '6 kinds of damage')

    @scenario('SET2 settings storage full: event download list survives a refresh')
    def _():
        pg = page_for(); fast(pg)
        pg.evaluate("{ let s = 'x'.repeat(1 << 20), i = 0; while (s.length) { try { localStorage.setItem('fill' + i++, s); } catch { s = s.slice(0, s.length >> 1); } } 0 }")
        start(pg, 'single'); capture(pg); go_save(pg)
        wait(pg, lambda: pg.evaluate('_event.files.length') == 1, 10)
        pg.wait_for_timeout(500)
        pg.reload(wait_until='load'); pg.wait_for_timeout(1500)
        n = pg.evaluate('_event.files.length')
        check('SET2 settings storage full: event download list survives a refresh', n == 1, f'files listed after refresh: {n}')

    @scenario('SET3 iPad is told to keep booth data, and the screen stays awake')
    def _():
        pg = page_for("""
          window.__asked = []; const st = navigator.storage; if (st) st.persist = async () => { window.__asked.push('persist'); return true; };
          Object.defineProperty(navigator, 'wakeLock', { value: { request: async t => { window.__asked.push('wake:' + t); return new EventTarget(); } } });""")
        start(pg, 'single'); pg.wait_for_timeout(300)
        a = pg.evaluate('window.__asked')
        check('SET3 iPad is told to keep booth data, and the screen stays awake', 'persist' in a and 'wake:screen' in a, json.dumps(a))

    # ── A long event day ──────────────────────────────────────────────
    @scenario('DAY1 40 guests in a row: memory stays flat')
    def _():
        pg = page_for("""
          window.__urls = new Set(); const c = URL.createObjectURL.bind(URL), r = URL.revokeObjectURL.bind(URL);
          URL.createObjectURL = o => { const u = c(o); window.__urls.add(u); return u; }; URL.revokeObjectURL = u => { window.__urls.delete(u); r(u); };""")
        fast(pg); pg.evaluate("window.sleep = ms => new Promise(r => setTimeout(r, 10)); 0")
        cdp = pg.context.new_cdp_session(pg)
        def mem():
            pg.wait_for_timeout(1500); cdp.send('HeapProfiler.collectGarbage'); cdp.send('HeapProfiler.collectGarbage')
            return pg.evaluate("({ mb: Math.round(performance.memory.usedJSHeapSize / 1048576), nodes: document.querySelectorAll('*').length, urls: window.__urls.size })")
        marks = []
        for i in range(40):
            pg.evaluate("document.querySelector('.layout-card[data-layout=strip]').click()"); pg.click('.start-btn'); on(pg, 'camera')
            pg.click('#shutter'); on(pg, 'preview', 45000); pg.wait_for_function('!!compositeDataUrl')
            go_save(pg); pg.wait_for_function('!!gifUrl && !gifWorking', timeout=30000)
            pg.click('#get-photos-btn'); pg.wait_for_function("document.querySelectorAll('#qr-box canvas').length === 2", timeout=20000)
            on(pg, 'thankyou'); pg.click('#thankyou .btn-warm'); on(pg, 'home')
            if i in (4, 39): marks.append(mem())
        sent = wait(pg, lambda: len(pg.sent) >= 80, 60)
        kinds = {m: methods(pg).count(m) for m in set(methods(pg))}
        left = pg.evaluate("indexedDB ? new Promise(r => { const q = indexedDB.open('pngbooth'); q.onsuccess = () => { const c = q.result.transaction('tg-outbox').objectStore('tg-outbox').count(); c.onsuccess = () => r(c.result); }; }) : 0")
        a, z = marks
        ok = z['mb'] - a['mb'] < 25 and z['nodes'] - a['nodes'] < 30 and z['urls'] - a['urls'] < 4 and sent and not pg.errors
        check('DAY1 40 guests in a row: memory stays flat', ok, f'after 5: {a}, after 40: {z}, telegram {len(pg.sent)}/80 {kinds} still queued {left}, errors {pg.errors[:1]}')

    @scenario('TG4 guest taps Continue before the photo is drawn: it is still saved and archived')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'strip')
        pg.evaluate("{ const real = loadImg; window.loadImg = src => new Promise(r => setTimeout(r, 1500)).then(() => real(src)); 0 }")
        pg.click('#shutter'); on(pg, 'preview', 45000)
        pg.click('#preview .btn-warm[onclick="continueFlow()"]'); on(pg, 'gif-screen')
        shown = wait(pg, lambda: pg.evaluate("document.getElementById('export-img').naturalWidth > 0"), 15)
        tg = wait(pg, lambda: 'sendDocument' in methods(pg), 15)
        check('TG4 guest taps Continue before the photo is drawn: it is still saved and archived', shown and tg, f'photo shown={shown} archived={tg}')

    @scenario('TG5 guest picks a filter and taps Continue at once: saved photo has that filter')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'double'); capture(pg); pg.wait_for_timeout(2500)
        pg.evaluate("{ const real = loadImg; window.loadImg = src => new Promise(r => setTimeout(r, 300)).then(() => real(src)); 0 }")
        pg.evaluate("setFilter('bw'); continueFlow(); 0"); on(pg, 'gif-screen')
        wait(pg, lambda: any('.jpg' in u for u, _ in pg.uploads) and 'sendDocument' in methods(pg), 20)
        def color(body):
            im = jpeg_in(body); w, h = im.size
            return max(max(px) - min(px) for px in (im.getpixel((int(w * x), int(h * y))) for x in (.2, .4, .6, .8) for y in (.12, .25, .38, .62, .75, .88)))
        got = {'guest': next((color(d) for u, d in pg.uploads if '.jpg' in u), None), 'telegram': next((color(d) for m, d in pg.sent if m == 'sendDocument'), None)}
        check('TG5 guest picks a filter and taps Continue at once: saved photo has that filter', all(v is not None and v < 40 for v in got.values()), f'most color left in the black-and-white photo: {got}')

    @scenario('PRIV1 Mirror tapped just before leaving: next guest never sees the last photos')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'strip'); capture(pg)
        pg.evaluate("togglePreviewMirror(); goHome(); startBooth(); 0"); on(pg, 'camera'); pg.wait_for_timeout(2500)
        n, label = pg.evaluate("[photos.length, document.getElementById('preview-mirror-label').textContent]")
        check('PRIV1 Mirror tapped just before leaving: next guest never sees the last photos', n == 0 and label == 'Mirror', f'old photos in the new session: {n}, button says: {label}')

    @scenario('GIF1 older iPad, guest already left: archived GIF keeps its filter')
    def _():
        import subprocess, tempfile
        pg = page_for(); fast(pg)
        pg.evaluate("{ const real = _loadMediabunny; window._loadMediabunny = async () => { const mb = await real(); return new Proxy(mb, { get: (t, k) => k === 'canEncodeVideo' ? async () => false : t[k] }); }; 0 }")
        start(pg, 'double'); capture(pg)
        pg.evaluate("setFilter('bw'); 0"); pg.wait_for_timeout(1500); go_save(pg)
        pg.wait_for_function('!!gifUrl', timeout=20000); pg.evaluate('startOver()')
        wait(pg, lambda: any('.mp4' in u for u, _ in pg.uploads), 20)
        body = next((d for u, d in pg.uploads if '.mp4' in u), b'')
        with tempfile.NamedTemporaryFile(suffix='.mp4') as f:
            f.write(body); f.flush()
            raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', f.name, '-vf', 'scale=16:12', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True).stdout
        color = max((max(raw[i:i+3]) - min(raw[i:i+3]) for i in range(0, len(raw) - 2, 3)), default=None)
        check('GIF1 older iPad, guest already left: archived GIF keeps its filter', color is not None and color < 40, f'most color left in the black-and-white video: {color}')

    @scenario('TG6 files queued by the previous version still go out after the update')
    def _():
        pg = page_for(goto=False)
        pg.goto(BASE + 'icon.svg')
        pg.evaluate("""new Promise((ok, no) => { const q = indexedDB.open('pngbooth', 1); q.onerror = no;
          q.onupgradeneeded = () => q.result.createObjectStore('tg-outbox', { keyPath: 'id', autoIncrement: true });
          q.onsuccess = () => { const t = q.result.transaction('tg-outbox', 'readwrite');
            t.objectStore('tg-outbox').put({ method: 'sendDocument', blob: new Blob(['old-version-file'], { type: 'image/jpeg' }), filename: 'old.jpg', caption: 'old', tries: 1 });
            t.oncomplete = () => { q.result.close(); ok(); }; }; })""")
        pg.goto(BASE, wait_until='load')
        ok = wait(pg, lambda: any(b'old-version-file' in d for _, d in pg.sent), 12)
        check('TG6 files queued by the previous version still go out after the update', ok)

    @scenario('REC2 camera lost while recording: guest keeps what was filmed')
    def _():
        pg = page_for("localStorage.setItem('hb_vid_dur', '20');")
        fast(pg); start(pg, 'video'); pg.click('#rec-btn'); pg.wait_for_function("_mediaRecorder && _mediaRecorder.state === 'recording'"); pg.wait_for_timeout(2500)
        pg.evaluate("{ const t = stream.getVideoTracks()[0]; t.stop(); t.dispatchEvent(new Event('ended')); 0 }")
        try: on(pg, 'video-preview', 8000); ok = pg.evaluate('_recordedBlob.size') > 10000
        except Exception: ok = False
        check('REC2 camera lost while recording: guest keeps what was filmed', ok, screen(pg))

    @scenario('EDIT1 stickers added right away: final photo is still print size, with the sticker')
    def _():
        pg = page_for(); fast(pg)
        start(pg, 'strip')
        pg.evaluate("{ const real = loadImg; window.loadImg = src => new Promise(r => setTimeout(r, 250)).then(() => real(src)); 0 }")
        pg.click('#shutter'); on(pg, 'preview', 45000); pg.wait_for_function('!!compositeDataUrl')
        pg.evaluate('openEditor(); 0'); on(pg, 'editor-screen')
        pg.evaluate("{ const c = document.getElementById('editor-canvas'); const x = c.getContext('2d'); window.drawEditor = () => { x.drawImage(_editorBgImg, 0, 0); x.fillStyle = '#ff00ff'; x.fillRect(0, 0, c.width / 4, c.height / 20); }; editorAddSticker('⭐'); editorSave(); 0 }")
        pg.wait_for_timeout(3000)
        r = pg.evaluate("(async () => { const i = await loadImg(compositeDataUrl); const c = document.createElement('canvas'); c.width = i.width; c.height = i.height; const x = c.getContext('2d'); x.drawImage(i, 0, 0); return { size: i.width + 'x' + i.height, sticker: [...x.getImageData(5, 5, 1, 1).data].slice(0, 3).join() === '255,0,255' }; })()")
        check('EDIT1 stickers added right away: final photo is still print size, with the sticker', r == {'size': '600x1800', 'sticker': True}, json.dumps(r))

    # ── Guest phone: save.html ────────────────────────────────────────
    @scenario('SAVE1 phone with weak signal: the Download button is usable, the page never dead-ends')
    def _():
        out = {}
        for name, ua in (('android', 'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 Chrome/126.0 Mobile Safari/537.36'), ('iphone', 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1')):
            ctx = b.new_context(viewport={'width': 390, 'height': 844}, user_agent=ua)
            pg = ctx.new_page(); pg.route('https://*.supabase.co/**', lambda r: None)  # never answers
            if name == 'iphone': pg.clock.install()
            pg.goto(BASE + 'save.html?t=gif&f=2026-12-18/a8fd4f9d-32b4-4e10-8de9-67dc5b0d8446.mp4', wait_until='commit'); pg.wait_for_selector('#save')
            if name == 'iphone': pg.clock.run_for(60000)
            pg.wait_for_timeout(1500)
            out[name] = pg.evaluate("({ off: document.getElementById('save').disabled, text: document.getElementById('save').textContent })")
            ctx.close()
        check('SAVE1 phone with weak signal: the Download button is usable, the page never dead-ends', not any(v['off'] for v in out.values()), json.dumps(out))

    @scenario('DAY2 photo memory (canvases) is handed back after each guest')
    def _():
        pg = page_for("""
          window.__cv = []; const real = document.createElement.bind(document);
          document.createElement = (t, ...a) => { const el = real(t, ...a); if (String(t).toLowerCase() === 'canvas') window.__cv.push(el); return el; };""")
        fast(pg); start(pg, 'strip4'); capture(pg); go_save(pg)
        pg.wait_for_function('!!gifUrl && !gifWorking', timeout=30000); wait(pg, lambda: len(pg.sent) == 2 and len(pg.uploads) == 2, 20)
        pg.evaluate('startOver()'); pg.wait_for_timeout(500)
        mb = pg.evaluate("Math.round(window.__cv.filter(c => !c.isConnected).reduce((n, c) => n + c.width * c.height * 4, 0) / 1048576)")
        check('DAY2 photo memory (canvases) is handed back after each guest', mb <= 1, f'{mb} MB of canvases left behind per guest, waiting for clean-up')

    b.close()

ok = sum(1 for r in results if r[1])
print(f'\n{ok}/{len(results)} passed')
sys.exit(0 if ok == len(results) else 1)
