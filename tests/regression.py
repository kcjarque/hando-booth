"""Booth regression suite — one check per bug fixed in PRODUCTION_REVIEW.md.

Drives the real app in Chromium with a fake camera + microphone. Telegram
and Supabase are mocked at the network layer (nothing is sent). Google Drive
was removed in v6.3; old Drive settings stay in localStorage and any request
to it is logged so the tests can prove nothing goes there.

Run (static server on :3003 serving this folder):
    python3 -m http.server 3003 &
    python3 tests/regression.py [base_url]
    python3 tests/regression.py [base_url] 1/4    # one of four parts, to run side by side

Needs: pip install playwright && playwright install chromium
"""
import glob
import json
import re
import sys
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:3003/'
FAKE_MEDIA = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']
PORTRAIT, LANDSCAPE = (820, 1180), (1180, 820)
PART, PARTS = map(int, (sys.argv[2] if len(sys.argv) > 2 else '1/1').split('/'))
results = []
_n = 0



def mp4_info(data):
    """Top-level boxes + ffprobe codecs for an MP4 byte string."""
    import struct, subprocess, tempfile
    boxes, i = [], 0
    while i + 8 <= len(data):
        size, typ = struct.unpack('>I4s', data[i:i + 8])
        if size == 1: size = struct.unpack('>Q', data[i + 8:i + 16])[0]
        if size < 8: break
        boxes.append(typ.decode('latin1')); i += size
    with tempfile.NamedTemporaryFile(suffix='.mp4') as f:
        f.write(data); f.flush()
        r = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type,codec_name', '-of', 'json', f.name], capture_output=True, text=True)
    streams = {st['codec_type']: st['codec_name'] for st in json.loads(r.stdout or '{}').get('streams', [])}
    return {'boxes': boxes, 'streams': streams}


def mp4_ok(data, audio):
    info = mp4_info(data); b = info['boxes']
    good = 'moof' not in b and 'moov' in b and 'mdat' in b and b.index('moov') < b.index('mdat') and info['streams'].get('video') == 'h264'
    return good and (info['streams'].get('audio') == 'aac' if audio else True)


def scenario(name):
    global _n
    _n += 1
    mine = _n % PARTS == PART % PARTS
    def wrap(fn):
        if not mine: return fn
        try:
            fn()
        except Exception as e:
            check(name + ' (crashed)', False, str(e).splitlines()[0][:160])
        return fn
    return wrap


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))
    print(('PASS ' if ok else 'FAIL ') + name + (f' — {detail}' if detail else ''))


def launch(p):
    # Full Chromium in new-headless mode: the default headless shell has no
    # microphone, which makes getUserMedia({audio:true}) hang forever.
    exes = glob.glob('/Users/*/Library/Caches/ms-playwright/chromium-*/chrome-mac*/*.app/Contents/MacOS/*')
    kw = {'executable_path': sorted(exes)[-1]} if exes else {}
    return p.chromium.launch(args=['--headless=new'] + FAKE_MEDIA, **kw)


def new_page(browser, size=PORTRAIT, uploads=None, camera=True):
    ctx = browser.new_context(viewport={'width': size[0], 'height': size[1]},
                              permissions=['camera', 'microphone'] if camera else [],
                              service_workers='block')  # the offline copy would bypass the mocks
    ctx.add_init_script("""
      localStorage.setItem('hb_tg_bot_token', '123456:TEST');
      localStorage.setItem('hb_tg_chat_id', '-100123');
      localStorage.setItem('hb_gdrive_url', 'https://script.google.com/macros/s/TEST/exec');
      localStorage.setItem('hb_gdrive_token', 'test');
      localStorage.setItem('hb_countdown', '3');
    """)
    ctx.set_default_timeout(15000)
    page = ctx.new_page()
    page.dialogs = []
    page.on('dialog', lambda d: (page.dialogs.append(d.message), d.dismiss()))
    page.errors = []
    page.on('pageerror', lambda e: page.errors.append(str(e)))
    log = uploads if uploads is not None else []

    def tg(route):
        url = route.request.url
        method = url.rsplit('/', 1)[-1].split('?')[0]
        if method != 'getFile':
            log.append('telegram:' + method)
            page.tg_bodies.append((method, route.request.post_data_buffer or b''))
        body = {'ok': True, 'result': {'file_path': 'x/file.jpg'}} if method == 'getFile' else \
               {'ok': True, 'result': {'document': {'file_id': 'D'}, 'animation': {'file_id': 'A'}, 'video': {'file_id': 'V'}}}
        route.fulfill(status=200, content_type='application/json', body=json.dumps(body))

    def drive(route):
        data = json.loads(route.request.post_data or '{}')
        log.append('drive:%s:%d' % (data.get('mimeType'), len(data.get('fileData', ''))))
        route.fulfill(status=200, content_type='application/json', body='{"ok":true,"fileName":"f","folder":"d"}')

    def supabase(route):
        req = route.request
        ext = req.url.rsplit('.', 1)[-1]
        if page.sb['fail'] > 0:
            page.sb['fail'] -= 1
            log.append('supabase-fail:' + ext)
            route.fulfill(status=500, content_type='application/json', body='{"error":"test outage"}')
            return
        log.append('supabase:%s:%s:%s' % (req.method, ext, req.headers.get('content-type', '')))
        page.files.append((ext, req.post_data_buffer or b''))
        route.fulfill(status=200, content_type='application/json', body='{"Key":"k"}')

    sb_state = page.sb = {'fail': 0}
    page.files = []
    page.tg_bodies = []

    def app_html(route):
        resp = route.fetch()
        html = resp.text()
        # Always point at a fake project — tests must never write to the real bucket
        html = re.sub(r"const SUPABASE_URL\s*=\s*'[^']*';", "const SUPABASE_URL = 'https://test.supabase.co';", html)
        html = re.sub(r"const SUPABASE_ANON_KEY\s*=\s*'[^']*';", "const SUPABASE_ANON_KEY = 'anon-test-key';", html)
        route.fulfill(response=resp, body=html, headers={**resp.headers, 'content-type': 'text/html'})

    page.route(BASE, app_html)
    page.add_init_script("""
      window.__qr = [];
      Object.defineProperty(window, 'QRCode', { configurable: true,
        set(v) { const W = function (el, o) { window.__qr.push(typeof o === 'string' ? o : o.text); return new v(el, o); };
                 // qrcode.js attaches methods/constants via the global after this runs
                 W.CorrectLevel = v.CorrectLevel;
                 W.prototype = v.prototype; Object.defineProperty(window, 'QRCode', { value: W, writable: true, configurable: true }); },
        get() { return undefined; } });
    """)
    page.route('https://api.telegram.org/**', tg)
    page.route('https://script.google.com/**', drive)
    page.route('https://*.supabase.co/**', supabase)
    page.goto(BASE, wait_until='load')
    page.wait_for_timeout(500)
    return page


def screen(page):
    return page.evaluate("document.querySelector('.screen.active').id")


def start(page, layout):
    page.evaluate(f"document.querySelector('.layout-card[data-layout=\"{layout}\"]').click()")
    page.click('.start-btn')
    page.wait_for_function("document.querySelector('.screen.active').id === 'camera'", timeout=15000)
    page.wait_for_timeout(700)


def capture(page):
    page.click('#shutter')
    page.wait_for_function("document.querySelector('.screen.active').id === 'preview'", timeout=40000)
    page.wait_for_function("!!compositeDataUrl", timeout=15000)
    page.wait_for_timeout(500)  # the booth ignores taps in a screen's first 450 ms


def record(page, ms):
    page.locator('#rec-btn').click(force=True)
    page.wait_for_function("_mediaRecorder && _mediaRecorder.state === 'recording'", timeout=15000)  # after 3-2-1
    page.wait_for_timeout(ms)


def to_save_screen(page):
    page.click('#preview .btn-warm[onclick="continueFlow()"]')
    page.wait_for_function("document.querySelector('.screen.active').id === 'gif-screen'")
    page.wait_for_function("photos.length < 2 || (!!gifUrl && !gifWorking)", timeout=30000)  # one photo: no GIF
    page.wait_for_timeout(1200)


def in_view(page, selector):
    return page.evaluate(f"""(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
      return r.top >= 0 && r.bottom <= innerHeight && r.height > 0; }})()""")


with sync_playwright() as p:
    b = launch(p)

    @scenario('C3 — home screen fits iPad portrait + landscape')
    def _():
        for size in (PORTRAIT, LANDSCAPE, (1024, 768)):
            pg = new_page(b, size)
            r = pg.evaluate("""() => ({ logo: document.querySelector('.logo-wrap').getBoundingClientRect().top,
                                         start: document.querySelector('.start-btn').getBoundingClientRect().bottom })""")
            check(f'home fits {size[0]}x{size[1]}', r['logo'] >= 0 and r['start'] <= size[1], json.dumps(r))
            pg.context.close()


    @scenario('C4 — leaving mid-countdown stops the session')
    def _():
        pg = new_page(b)
        start(pg, 'strip')
        pg.click('#shutter'); pg.wait_for_timeout(1200)
        pg.click('#camera .icon-btn')
        pg.wait_for_timeout(9000)
        st = pg.evaluate("({ s: document.querySelector('.screen.active').id, cd: document.getElementById('countdown').classList.contains('show'), n: photos.length })")
        check('X mid-countdown: stays home, no ghost photos', st == {'s': 'home', 'cd': False, 'n': 0}, json.dumps(st))
        pg.context.close()


    @scenario('H7 — retake one photo, close camera, Retake All -> full new set')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg)
        pg.evaluate("document.querySelectorAll('.retake-thumb')[2].click()")
        pg.wait_for_function("document.querySelector('.screen.active').id === 'camera'"); pg.wait_for_timeout(600)
        pg.click('#camera .icon-btn'); pg.wait_for_timeout(600)
        back = screen(pg)
        pg.click('#preview .btn-ghost[onclick="retake()"]'); pg.click('#ask-yes')  # Retake All
        pg.wait_for_function("document.querySelector('.screen.active').id === 'camera'"); pg.wait_for_timeout(600)
        capture(pg)
        filled = pg.evaluate("photos.filter(Boolean).length + '/' + photos.length")
        check('retake -> X -> Retake All gives 3 new photos', back == 'preview' and filled == '3/3', f'back={back} photos={filled}')
        pg.context.close()


    @scenario('H1 — Back/Continue does not re-upload; a real change uploads once more')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'strip'); capture(pg); to_save_screen(pg)
        for _ in range(40):  # photo + GIF, guest link + Telegram
            if len(ups) >= 4: break
            pg.wait_for_timeout(500)
        first = list(ups)
        for _ in range(2):
            pg.click('#gif-screen .btn-ghost[onclick="backToPreview()"]'); pg.wait_for_timeout(600)
            pg.click('#preview .btn-warm[onclick="continueFlow()"]'); pg.wait_for_timeout(2500)
        after_back = list(ups)
        check('Back/Continue x2 adds no uploads', len(after_back) == len(first), f'{len(first)} -> {len(after_back)}: {after_back}')
        pg.click('#gif-screen .btn-ghost[onclick="backToPreview()"]'); pg.wait_for_timeout(600)
        pg.evaluate("setFilter('bw')"); pg.wait_for_timeout(2500)
        to_save_screen(pg)
        for _ in range(40):
            if len(ups) >= len(after_back) + 4: break
            pg.wait_for_timeout(500)
        pg.wait_for_timeout(1000)
        added = ups[len(after_back):]
        check('changed filter uploads the new photo + GIF once', len(added) == len(first), f'{added}')
        check('nothing is sent to Google Drive (removed)', not any(u.startswith('drive') for u in ups), str(ups))
        check('save screen primary action visible (portrait)', in_view(pg, '#gif-screen .btn-warm[onclick="doGetQR()"]'))
        pg.context.close()


    @scenario('H6 — primary actions visible without scrolling, landscape')
    def _():
        pg = new_page(b, LANDSCAPE)
        start(pg, 'strip4'); capture(pg)
        check('preview Continue visible (landscape)', in_view(pg, '#preview .btn-warm[onclick="continueFlow()"]'))
        pg.context.close()


    @scenario('H2 — reload on the save screen starts a fresh guest')
    def _():
        pg = new_page(b)
        start(pg, 'single'); capture(pg); to_save_screen(pg)
        pg.reload(); pg.wait_for_timeout(1200)
        st = pg.evaluate("({ s: document.querySelector('.screen.active').id, n: photos.length })")
        check('reload returns to a clean home screen', st == {'s': 'home', 'n': 0}, json.dumps(st))
        pg.context.close()


    @scenario('H3 + C5 — video frame matches recording; double-tap stop is ignored')
    def _():
        pg = new_page(b, LANDSCAPE)
        start(pg, 'video')
        ratio = pg.evaluate("""(() => { const r = document.querySelector('.cam-crop-guide').getBoundingClientRect();
          return { guide: +(r.width / r.height).toFixed(3), target: +(vidWidth / vidHeight).toFixed(3) }; })()""")
        check('video frame guide matches recording ratio', abs(ratio['guide'] - ratio['target']) < 0.02, json.dumps(ratio))
        record(pg, 2000)
        pg.evaluate("document.getElementById('rec-btn').click(); document.getElementById('rec-btn').click();")
        pg.wait_for_function("document.querySelector('.screen.active').id === 'video-preview'", timeout=15000)
        blob1 = pg.evaluate("_recordedBlob && _recordedBlob.size")
        pg.wait_for_timeout(12000)
        st = pg.evaluate("({ rec: _mediaRecorder && _mediaRecorder.state, s: document.querySelector('.screen.active').id, same: (_recordedBlob && _recordedBlob.size) === %d })" % (blob1 or -1))
        check('double-tap stop: no hidden 2nd recording', st == {'rec': 'inactive', 's': 'video-preview', 'same': True}, json.dumps(st))
        pg.context.close()


    @scenario('C4 (video) — leaving mid-recording does not jump to a preview later')
    def _():
        pg = new_page(b)
        start(pg, 'video')
        record(pg, 1500)
        pg.click('#camera .icon-btn')
        pg.wait_for_timeout(12000)
        check('X mid-recording: stays home', screen(pg) == 'home', screen(pg))
        pg.context.close()


    @scenario('M3 — camera denied: stay on home, Start button usable again')
    def _():
        ctx = b.new_context(viewport={'width': PORTRAIT[0], 'height': PORTRAIT[1]})
        pg = ctx.new_page(); dialogs = []
        pg.on('dialog', lambda d: (dialogs.append(d.message), d.dismiss()))
        pg.add_init_script("navigator.mediaDevices.getUserMedia = () => Promise.reject(Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' }));")
        pg.goto(BASE); pg.wait_for_timeout(500)
        pg.click('.start-btn'); pg.wait_for_timeout(1500)
        st = pg.evaluate("({ s: document.querySelector('.screen.active').id, disabled: document.querySelector('.start-btn').disabled, label: document.querySelector('.start-btn').textContent.trim(), notice: document.getElementById('toast').classList.contains('show') ? document.getElementById('toast').textContent.slice(0, 40) : '' })")
        check('camera denied: stays home with in-app guidance (no browser pop-up)', st['s'] == 'home' and not st['disabled'] and 'Start' in st['label'] and 'Camera' in st['notice'] and not dialogs, json.dumps(st))
        ctx.close()


    @scenario('C1/C2 — guest QR codes use permanent Supabase links, uploaded once')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'strip'); capture(pg); to_save_screen(pg)
        pg.wait_for_timeout(2500)
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]')
        pg.wait_for_function("document.querySelectorAll('#qr-photo canvas, #qr-gif canvas').length === 2", timeout=30000)
        qr = pg.evaluate('window.__qr')
        save_photo = re.compile(re.escape(BASE.rstrip('/') + '/save.html?t=photo&f=') + r'\d{4}-\d{2}-\d{2}/[0-9a-f-]{36}\.jpg$')
        save_gif = re.compile(re.escape(BASE.rstrip('/') + '/save.html?t=gif&f=') + r'\d{4}-\d{2}-\d{2}/[0-9a-f-]{36}\.mp4$')
        check('photo and GIF QR codes open the save page for their Supabase files', len(qr) == 2 and save_photo.match(qr[0]) and save_gif.match(qr[1]), str(qr))
        check('no QR contains a Telegram URL or token', not any('telegram' in u or '/bot' in u for u in qr), str(qr))
        sb = [u for u in ups if u.startswith('supabase')]
        check('one guest-link upload each for photo and GIF', sorted(x.split(':')[2] for x in sb) == ['jpg', 'mp4'], str(sb))
        gifmp4 = [b for e, b in pg.files if e == 'mp4']
        check('GIF video is a regular H.264 MP4 (not fragmented, moov first)', gifmp4 and mp4_ok(gifmp4[0], audio=False), mp4_info(gifmp4[0]) if gifmp4 else 'none')
        anim = [b for m, b in pg.tg_bodies if m == 'sendAnimation']
        if anim:
            import subprocess, tempfile
            part = anim[0].split(b'name="animation"', 1)[1]
            head, rest = part.split(b'\r\n\r\n', 1)
            data = rest.split(b'\r\n--', 1)[0]
            with tempfile.NamedTemporaryFile(suffix='.mp4') as f:
                f.write(data); f.flush()
                wh = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,width,height', '-of', 'csv=p=0', f.name], capture_output=True, text=True).stdout.strip()
            long_edge = pg.evaluate("(async () => { const i = await loadImg(photos[0]); return Math.min(1080, Math.max(i.naturalWidth, i.naturalHeight)); })()")
            dims = [int(x) for x in wh.split(',')[1:3]] if wh.count(',') == 2 else [0, 0]
            check('Telegram GIF is HD: H.264 at full photo resolution, not the 360 px preview',
                  b'video/mp4' in head and wh.startswith('h264') and abs(max(dims) - long_edge) <= 2 and max(dims) > 360, f'{wh} (photo long edge {long_edge})')
        check('Telegram GIF caption says the speed', anim and b'Medium speed (0.5 s per photo)' in anim[0], anim[0].split(b'name="caption"')[-1].split(b'\r\n--')[0].decode('utf-8', 'replace').strip() if anim else 'no sendAnimation')
        check('QR codes fully on screen (portrait)', all(in_view(pg, sel) for sel in ('#qr-photo', '#qr-gif')))
        pg.set_viewport_size({'width': LANDSCAPE[0], 'height': LANDSCAPE[1]}); pg.wait_for_timeout(400)
        check('QR codes fully on screen (landscape)', all(in_view(pg, sel) for sel in ('#qr-photo', '#qr-gif')))
        pg.set_viewport_size({'width': PORTRAIT[0], 'height': PORTRAIT[1]}); pg.wait_for_timeout(400)
        pg.click('#thankyou .btn-ghost[onclick="showScreen(\'gif-screen\')"]'); pg.wait_for_timeout(600)  # Back to save screen
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]'); pg.wait_for_timeout(2500)
        sb2 = [u for u in ups if u.startswith('supabase')]
        check('Get Photo again reuses the same links', len(sb2) == len(sb) and pg.evaluate('window.__qr.slice(-2)') == qr, str(sb2))
        pg.context.close()

    @scenario('C1 — failed guest upload shows Retry, and Retry recovers')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'single'); capture(pg)
        pg.sb['fail'] = 99  # outage while the photo uploads in the background
        to_save_screen(pg)
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]')
        pg.wait_for_selector('#qr-photo button', timeout=60000)
        label = pg.inner_text('#qr-photo button')
        pg.sb['fail'] = 0
        pg.click('#qr-photo button')
        pg.wait_for_function("!!document.querySelector('#qr-photo canvas')", timeout=30000)
        check('upload failure -> "tap to retry" -> QR', 'retry' in label.lower() and pg.evaluate('window.__qr').__len__() >= 1, label)
        pg.context.close()

    @scenario('C1 — video QR uses a Supabase link; archive still sent')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'video')
        record(pg, 2000)
        pg.locator('#rec-btn').click(force=True)
        pg.wait_for_function("document.querySelector('.screen.active').id === 'video-preview'", timeout=15000)
        pg.wait_for_function("window.__qr.length >= 1 && !!document.querySelector('#video-qr canvas')", timeout=30000)
        pg.wait_for_timeout(1500)
        qr = pg.evaluate('window.__qr')
        vids = [u for u in ups if u.startswith('supabase')]
        check('video QR fully on screen', in_view(pg, '#video-qr'))
        vids = [b for e, b in pg.files if e == 'mp4']
        check('recorded video re-packaged as a regular MP4 with audio (Instagram / Messenger)', vids and mp4_ok(vids[0], audio=True), mp4_info(vids[0]) if vids else 'none')
        check('video QR opens the save page for its Supabase file', len(qr) == 1 and re.match(re.escape(BASE.rstrip('/') + '/save.html?t=video&f=') + r'\d{4}-\d{2}-\d{2}/[0-9a-f-]{36}\.(mp4|webm)$', qr[0]), str(qr))
        check('video archived to Telegram once, guest link once, nothing to Google Drive', len(vids) == 1 and sum(u.startswith('telegram:sendVideo') or u.startswith('telegram:sendDocument') for u in ups) == 1 and not any(u.startswith('drive') for u in ups), str(ups))
        pg.context.close()

    @scenario('Feedback — save screen shows photo + GIF together with GIF speed; no print on QR screen')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg); to_save_screen(pg)
        both = all(in_view(pg, sel) for sel in ('#export-panel', '#gif-panel'))
        speed = pg.evaluate("getComputedStyle(document.getElementById('gif-controls')).display !== 'none'") and in_view(pg, '#gif-controls .delay-row')
        check('photo and GIF on one screen, GIF speed visible', both and speed, f'both={both} speed={speed}')
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]'); pg.wait_for_timeout(800)
        check('no Print button on "Enjoy your photo"', pg.evaluate("![...document.querySelectorAll('#thankyou button')].some(b => /print/i.test(b.textContent))"))
        pg.context.close()

    @scenario('Feedback — Looking good: hint text and filtered retake thumbnails')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg); pg.wait_for_timeout(800)
        check('hint reads "Tap a photo to retake"', pg.evaluate("document.getElementById('retake-hint').textContent") == 'Tap a photo to retake')
        pg.evaluate("setFilter('bw')"); pg.wait_for_timeout(1500)
        gray = pg.evaluate("""(async () => { const im = document.querySelector('#retake-strip .retake-thumb img'); await im.decode();
          const c = document.createElement('canvas'); c.width = 40; c.height = 30; const x = c.getContext('2d'); x.drawImage(im, 0, 0, 40, 30);
          const d = x.getImageData(0, 0, 40, 30).data; let diff = 0; for (let i = 0; i < d.length; i += 4) diff += Math.abs(d[i] - d[i + 1]) + Math.abs(d[i + 1] - d[i + 2]);
          return diff / (d.length / 4); })()""")
        check('retake thumbnails show the chosen filter (B&W → grey)', gray < 6, f'avg channel spread {gray:.1f}')
        pg.evaluate("setFilter('none')"); pg.wait_for_timeout(800)
        check('back to None restores the original thumbnails', pg.evaluate("[...document.querySelectorAll('#retake-strip .retake-thumb img')].every((im, i) => im.src === photos[i])"))
        pg.context.close()

    @scenario('Feedback — frames: none hidden, one used automatically, several shown')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg); pg.wait_for_timeout(600)
        check('several frames → Frame picker shown', pg.evaluate("getComputedStyle(document.getElementById('frame-section')).display !== 'none'"))
        pg.evaluate("STOCK_OVERLAYS.forEach((o, i) => o.enabled = i === 0); overlays = []; saveStockEnabled(); showPreviewScreen()"); pg.wait_for_timeout(800)
        one = pg.evaluate("({ hidden: getComputedStyle(document.getElementById('frame-section')).display === 'none', used: activeOverlay && activeOverlay.id })")
        check('one frame → used automatically, no picker', one['hidden'] and one['used'] == pg.evaluate("STOCK_OVERLAYS[0].id"), json.dumps(one))
        pg.evaluate("STOCK_OVERLAYS.forEach(o => o.enabled = false); saveStockEnabled(); showPreviewScreen()"); pg.wait_for_timeout(800)
        none = pg.evaluate("({ hidden: getComputedStyle(document.getElementById('frame-section')).display === 'none', used: activeOverlay })")
        check('no frames → Frame section hidden', none['hidden'] and none['used'] is None, json.dumps(none))
        pg.evaluate("BUILTIN_FILTERS.forEach(f => f.id !== 'none' && setFilterVisible(f.id, false))"); pg.wait_for_timeout(600)
        check('no filters to choose → Filter section hidden', pg.evaluate("getComputedStyle(document.getElementById('filter-section')).display === 'none'"))
        pg.context.close()

    @scenario('Feedback — custom logo can go bigger')
    def _():
        pg = new_page(b)
        check('logo size slider goes to 300%', pg.evaluate("document.getElementById('logo-size-slider').max") == '300')
        pg.context.close()
        # A small square logo file must grow with the slider, and 300% must still fit the screen
        for size in (PORTRAIT, LANDSCAPE, (1024, 768)):
            pg = new_page(b, size)
            r = pg.evaluate("""async () => {
              const c = document.createElement('canvas'); c.width = c.height = 200;
              c.getContext('2d').fillRect(0, 0, 200, 200); applyHomeLogo(c.toDataURL());
              const img = document.querySelector('.logo-wrap img'); await img.decode();
              const at = async pct => { setLogoScale(pct); await new Promise(r => requestAnimationFrame(r)); return img.getBoundingClientRect(); };
              const a = await at(100), b = await at(300), home = document.getElementById('home');
              return { w100: Math.round(a.width), w300: Math.round(b.width), left: b.left, right: b.right, vw: innerWidth,
                       start: document.querySelector('.start-btn').getBoundingClientRect().bottom, scroll: home.scrollHeight - home.clientHeight };
            }""")
            check(f'custom logo 300% bigger and fits {size[0]}x{size[1]}',
                  r['w300'] > r['w100'] * 1.2 and r['left'] >= 0 and r['right'] <= r['vw'] and r['start'] <= size[1] and r['scroll'] <= 0, json.dumps(r))
            pg.context.close()

    @scenario('Feedback — home never scrolls, whatever layouts are on')
    def _():
        for size in (PORTRAIT, LANDSCAPE, (820, 1070), (744, 1023), (1133, 634)):  # last three: Safari's bars showing
            pg = new_page(b, size)
            r = pg.evaluate("""async () => {
              const c = document.createElement('canvas'); c.width = 900; c.height = 300;
              c.getContext('2d').fillRect(0, 0, 900, 300); applyHomeLogo(c.toDataURL());
              await document.querySelector('.logo-wrap img').decode();
              const box = s => document.querySelector(s).getBoundingClientRect(), home = document.getElementById('home'), bad = [];
              let one;
              for (const pct of [100, 300]) for (let n = 1; n <= ALL_LAYOUTS.length; n++) {
                _enabledLayouts = ALL_LAYOUTS.slice(0, n); applyEnabledLayouts(); setLogoScale(pct);
                await new Promise(r => requestAnimationFrame(r));
                const cards = [...document.querySelectorAll('.layout-card')].filter(c => c.style.display !== 'none');
                const low = Math.max(...cards.map(c => c.getBoundingClientRect().bottom));
                const spills = cards.some(c => c.lastElementChild.getBoundingClientRect().bottom > c.getBoundingClientRect().bottom || c.firstElementChild.getBoundingClientRect().top < c.getBoundingClientRect().top);
                if (home.scrollHeight > home.clientHeight || box('.logo-wrap').top < 0 || box('.start-btn').bottom > innerHeight || low > box('.start-btn').top || spills) bad.push(n + ' layouts, logo ' + pct + '%');
                if (n === 1) one = cards[0].getBoundingClientRect().width / innerWidth;
              }
              return { bad, one: +one.toFixed(2) };
            }""")
            check(f'home fits with 1 to 7 layouts on, {size[0]}x{size[1]}', not r['bad'] and r['one'] < 0.55, json.dumps(r))
            pg.context.close()

    @scenario('v6.3 — sound and Start survive a stuck iPad audio context')
    def _():
        import base64, io, struct, wave
        buf = io.BytesIO(); w = wave.open(buf, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(b''.join(struct.pack('<h', 8000 if (i // 20) % 2 else -8000) for i in range(11025))); w.close()
        wav = 'data:audio/wav;base64,' + base64.b64encode(buf.getvalue()).decode()
        # iOS after a screen lock / another app: the context reports 'suspended' (or 'running'
        # with a frozen clock) and resume() never settles. A fresh context works.
        stick = """(mode) => {
          window.__stuck = new WeakSet([_audioCtx]); window.__played = [];
          const st = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'state').get;
          const ct = Object.getOwnPropertyDescriptor(BaseAudioContext.prototype, 'currentTime').get;
          Object.defineProperty(BaseAudioContext.prototype, 'state', { configurable: true, get() { return __stuck.has(this) ? (mode === 'silent' ? 'running' : 'suspended') : st.call(this); } });
          Object.defineProperty(BaseAudioContext.prototype, 'currentTime', { configurable: true, get() { return __stuck.has(this) ? 1.25 : ct.call(this); } });
          const res = AudioContext.prototype.resume; AudioContext.prototype.resume = function () { return __stuck.has(this) ? new Promise(() => {}) : res.call(this); };
          [AudioBufferSourceNode, OscillatorNode].forEach(C => { const s0 = C.prototype.start;
            C.prototype.start = function (...a) { __played.push(__stuck.has(this.context) ? 'stuck' : st.call(this.context)); return s0.apply(this, a); }; });
          const t = document.createElement('button'); t.id = 'tst'; t.onclick = () => previewSound();
          t.style.cssText = 'position:fixed;top:0;left:0;z-index:99999;width:120px;height:60px'; document.body.appendChild(t);
        }"""
        for case in ('start', 'suspended', 'silent'):
            pg = new_page(b)
            pg.evaluate("w => { localStorage.setItem('hb_sound_preset', 'custom'); localStorage.setItem('hb_sound_custom', w); }", wav)
            pg.reload(); pg.wait_for_timeout(500)
            pg.mouse.click(5, 5); pg.wait_for_timeout(500)        # first tap: audio on, sound decoded
            pg.evaluate(stick, case); pg.wait_for_timeout(4500 if case == 'silent' else 1200)
            if case == 'start':
                pg.evaluate("_customSoundBuffer = null; 0")       # iOS replaced the context: decode again
                pg.evaluate("document.querySelector('.layout-card[data-layout=\"strip\"]').click()")
                pg.click('.start-btn'); pg.wait_for_timeout(3000)
                check('stuck audio: Start still opens the camera', screen(pg) == 'camera', screen(pg))
            else:
                pg.click('#tst'); pg.wait_for_timeout(800)
                played = pg.evaluate('__played')
                check(f'stuck audio ({case}): Preview sound plays on a working context', played and 'stuck' not in played and played[-1] == 'running', str(played))
            pg.context.close()
        # Healthy audio is not rebuilt on every tap
        pg = new_page(b)
        pg.mouse.click(5, 5); pg.wait_for_timeout(600)
        first = pg.evaluate('_audioCtx')
        pg.evaluate("window.__ctx0 = _audioCtx; 0")
        for _ in range(3):
            pg.wait_for_timeout(2500); pg.mouse.click(5, 5)
        check('healthy audio context is kept across taps', pg.evaluate("_audioCtx === __ctx0 && _audioCtx.state === 'running'"))
        pg.context.close()

    @scenario('v6.3 — sticker editor Back returns to Looking good')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg)
        pg.click('#preview-edit-btn'); pg.wait_for_function("document.querySelector('.screen.active').id === 'editor-screen'")
        pg.evaluate("editorAddSticker('⭐'); 0"); pg.wait_for_timeout(500)  # taps on a new screen count after 0.45 s
        pg.click('#editor-screen .home-btn[onclick="closeEditor()"]'); pg.wait_for_timeout(600)
        check('Back from Add stickers goes to Looking good', screen(pg) == 'preview', screen(pg))
        pg.context.close()

    @scenario('v6.3 — single photo: no GIF anywhere')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'single'); capture(pg)
        pg.click('#preview .btn-warm[onclick="continueFlow()"]')
        pg.wait_for_function("document.querySelector('.screen.active').id === 'gif-screen'"); pg.wait_for_timeout(2500)
        r = pg.evaluate("""() => ({ gifPanel: !!document.getElementById('gif-panel').offsetParent,
                                    speed: !!document.getElementById('gif-controls').offsetParent,
                                    photo: !!document.getElementById('export-panel').offsetParent,
                                    sub: document.getElementById('gif-screen-sub').textContent })""")
        check('single: save screen shows only the photo', r['photo'] and not r['gifPanel'] and not r['speed'] and 'GIF' not in r['sub'], str(r))
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]')
        pg.wait_for_function("window.__qr.length >= 1", timeout=30000); pg.wait_for_timeout(1500)
        qr = pg.evaluate('window.__qr')
        check('single: one QR, no GIF made or uploaded', len(qr) == 1 and qr[0].endswith('.jpg') and not any('sendAnimation' in u or ':mp4:' in u for u in ups), f'{qr} {ups}')
        pg.context.close()
        # Strip still gets its GIF
        pg = new_page(b)
        start(pg, 'strip'); capture(pg); to_save_screen(pg)
        check('strip: GIF still shown', pg.evaluate("!!document.getElementById('gif-panel').offsetParent && !document.getElementById('gif-screen').classList.contains('no-gif')"))
        pg.context.close()

    @scenario('v6.3 — admin adds and removes sticker emojis')
    def _():
        pg = new_page(b)
        pg.evaluate("""() => { const i = document.getElementById('admin-emoji-input'); i.value = '🎂 hi 🌸👨‍👩‍👧🇵🇭 ❤️'; addStickerEmojis(); removeStickerEmoji(0); }""")
        lst = pg.evaluate('_stickerEmojis')
        check('typed emojis added whole (family, flag), text and duplicates skipped, × removes',
              lst[-4:] == ['🎂', '🌸', '👨‍👩‍👧', '🇵🇭'] and '❤️' not in lst and 'h' not in lst and len(lst) == 15, str(lst))
        pg.reload(); pg.wait_for_timeout(400)
        start(pg, 'strip'); capture(pg)
        pg.click('#preview-edit-btn'); pg.wait_for_function("document.querySelector('.screen.active').id === 'editor-screen'")
        bar = pg.evaluate("[...document.querySelectorAll('#sticker-bar .sticker-btn:not(.custom-sticker-btn)')].map(b => b.textContent)")
        check('editor sticker bar uses the saved emoji list after reload', bar == lst, str(bar))
        check('admin has no Google Drive settings', pg.evaluate("!document.getElementById('admin-panel').textContent.includes('Google Drive') && !document.getElementById('gdrive-url')"))
        pg.context.close()

    def tg_methods(pg):
        return [m for m, _ in pg.tg_bodies]

    def wait_tg(pg, want, secs=40):
        for _ in range(secs * 2):
            if all(m in tg_methods(pg) for m in want): return True
            pg.wait_for_timeout(500)
        return False

    @scenario('v6.5 — Telegram outbox: Start over, outages, rate limits and reloads lose nothing')
    def _():
        # Guest taps Start over right after Get my photos (the GIF used to be lost)
        pg = new_page(b)
        pg.evaluate("setEventName('Santos Wedding'); 0")
        start(pg, 'strip'); capture(pg)
        pg.click('#preview .btn-warm[onclick="continueFlow()"]')
        pg.wait_for_function("document.querySelector('.screen.active').id === 'gif-screen'"); pg.wait_for_timeout(500)
        pg.click('#gif-screen .btn-warm[onclick="doGetQR()"]'); pg.wait_for_timeout(1700)
        pg.click('#thankyou .btn-warm[onclick="nextGuest()"]'); pg.wait_for_timeout(200)
        if pg.is_visible('#ask-yes'): pg.click('#ask-yes')  # a code was still loading
        check('Start over right away: photo and GIF still reach Telegram', wait_tg(pg, ['sendDocument', 'sendAnimation']), str(tg_methods(pg)))
        doc = next(body for m, body in pg.tg_bodies if m == 'sendDocument')
        check('event name on the caption and file name', b'Santos Wedding' in doc and b'filename="Santos-Wedding-' in doc, doc.split(b'name="caption"')[-1].split(b'\r\n--')[0].decode('utf-8', 'replace').strip())
        pg.context.close()

        # Telegram unreachable; the page is reloaded before it comes back
        pg = new_page(b)
        state = {'down': True}
        def flaky(route):
            if state['down']: route.abort('internetdisconnected'); return
            m = route.request.url.rsplit('/', 1)[-1]
            pg.tg_bodies.append((m, route.request.post_data_buffer or b''))
            route.fulfill(status=200, content_type='application/json', body='{"ok":true,"result":{}}')
        pg.unroute('https://api.telegram.org/**'); pg.route('https://api.telegram.org/**', flaky)
        start(pg, 'strip'); capture(pg); to_save_screen(pg); pg.wait_for_timeout(3000)
        waiting = pg.evaluate('_outboxIds().then(i => i.length)')
        pg.reload(); pg.wait_for_timeout(500)
        state['down'] = False
        check(f'Telegram down: {waiting} files wait on the iPad, survive a reload, then send', waiting == 2 and wait_tg(pg, ['sendDocument', 'sendAnimation'], 20), str(tg_methods(pg)))
        check('outbox empty once sent', pg.evaluate('_outboxIds().then(i => i.length)') == 0)
        pg.context.close()

        # Rate limited for a few seconds (Telegram 429 with retry_after)
        pg = new_page(b)
        import time as _t
        until = {'t': 0}
        def limited(route):
            if _t.time() < until['t']:
                route.fulfill(status=429, content_type='application/json', body='{"ok":false,"error_code":429,"description":"Too Many Requests: retry after 2","parameters":{"retry_after":2}}'); return
            pg.tg_bodies.append((route.request.url.rsplit('/', 1)[-1], b''))
            route.fulfill(status=200, content_type='application/json', body='{"ok":true,"result":{}}')
        pg.unroute('https://api.telegram.org/**'); pg.route('https://api.telegram.org/**', limited)
        start(pg, 'strip'); until['t'] = _t.time() + 5; capture(pg); to_save_screen(pg)
        check('rate limited: waits as Telegram asks, then sends', wait_tg(pg, ['sendDocument', 'sendAnimation'], 30), str(tg_methods(pg)))
        pg.context.close()

    @scenario('v6.5 — event download: one ZIP for the whole event')
    def _():
        import io, zipfile
        pg = new_page(b)
        pg.evaluate("setEventName('Santos Wedding'); 0")
        start(pg, 'strip'); capture(pg); to_save_screen(pg)
        pg.wait_for_function("_event.files.length >= 2", timeout=30000)
        files = pg.evaluate('_event.files.map(f => f.k)')
        check('event lists every guest file from this iPad', files == ['photo', 'gif'], str(files))
        pg.evaluate("sendEventDownload()")
        wait_tg(pg, ['sendDocument'])
        docs = [body for m, body in pg.tg_bodies if m == 'sendDocument' and b'Santos-Wedding-download.html' in body]
        check('download file sent to Telegram', len(docs) == 1)
        html = docs[0][docs[0].index(b'<!doctype'):docs[0].index(b'</html>') + 7].decode() if docs else ''
        dl = pg.context.new_page()
        served = {}
        def sb(route):
            ext = route.request.url.split('?')[0].rsplit('.', 1)[-1]
            served[ext] = served.get(ext, 0) + 1
            route.fulfill(status=200, content_type='video/mp4' if ext == 'mp4' else 'image/jpeg', body=b'x' * 64)
        dl.route('https://test.supabase.co/**', sb)
        dl.set_content(html, wait_until='load')
        dl.wait_for_function("typeof JSZip !== 'undefined'", timeout=20000)
        with dl.expect_download(timeout=30000) as d:
            dl.click('#all')
        names = sorted(n for n in zipfile.ZipFile(io.BytesIO(open(d.value.path(), 'rb').read())).namelist() if not n.endswith('/'))
        check('Download all gives one ZIP with Photos/ and GIFs/', names == ['Santos-Wedding/GIFs/GIF-001.mp4', 'Santos-Wedding/Photos/Photo-001.jpg'], str(names))
        pg.evaluate("startNewEvent()"); pg.click('#ask-yes')
        check('Start a new event clears the list', pg.evaluate('_event.files.length') == 0 and pg.evaluate('_event.name') == '')
        pg.context.close()

    @scenario('v6.5 — guest save page: iPhone Save to Photos, Android download')
    def _():
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile(suffix='.mp4') as f:
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=orange:s=160x120:d=1', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', f.name], check=True)
            clip = open(f.name, 'rb').read()
        path = '2026-12-18/0df83587-e686-405e-b216-197da12cad56.mp4'
        live = 'https://wdzsjgwhhohxlrzxojgq.supabase.co/storage/v1/object/public/booth/'
        for device, kind in (('iPhone 13', 'gif'), ('Pixel 7', 'video')):
            ctx = b.new_context(**p.devices[device])
            ctx.add_init_script("navigator.canShare = () => true; navigator.share = async d => { window.__shared = d.files.map(f => [f.name, f.type, f.size]); };")
            pg = ctx.new_page()
            asked = []
            def sb(route):
                asked.append(route.request.url)
                route.fulfill(status=200, content_type='video/mp4', body=clip)
            pg.route(live + '**', sb)
            pg.goto(BASE.rstrip('/') + f'/save.html?t={kind}&f={path}')
            pg.wait_for_function("!document.getElementById('save').disabled", timeout=15000)
            label = pg.inner_text('#save')
            if device.startswith('iPhone'):
                pg.click('#save'); pg.wait_for_timeout(600)
                shared = pg.evaluate('window.__shared')
                check('iPhone: Save to Photos opens the share sheet with the video file', label == 'Save to Photos' and shared and shared[0][:2] == ['PNG-Booth-GIF-2026-12-18.mp4', 'video/mp4'] and shared[0][2] == len(clip), f'{label} {shared}')
            else:
                pg.click('#save'); pg.wait_for_timeout(800)
                check('Android: Download fetches the file as an attachment', label == 'Download' and any('?download=PNG-Booth-Video-2026-12-18.mp4' in u for u in asked), f'{label} {asked}')
            ctx.close()
        pg = b.new_page()
        pg.goto(BASE.rstrip('/') + '/save.html?t=gif&f=../../secret.mp4')
        check('save page refuses links outside the booth bucket', "doesn’t work" in pg.inner_text('h1') and pg.locator('#save').count() == 0, pg.inner_text('h1'))
        pg.close()

    def asked(pg):
        return pg.evaluate("document.getElementById('ask-modal').style.display !== 'none' && document.getElementById('ask-title').textContent")

    @scenario('v6.8 — photo, stickers and QR screens fit the iPad, both directions')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg)
        fits = """sel => { const s = document.querySelector('.screen.active'), out = [];
          for (const e of s.querySelectorAll(sel)) { if (!e.offsetParent) continue; const r = e.getBoundingClientRect();
            const at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            if (r.top < 0 || r.bottom > innerHeight + 1 || r.left < 0 || r.right > innerWidth + 1 || !(at === e || e.contains(at) || at?.contains(e))) out.push((e.id || e.textContent.trim() || e.className).slice(0, 20)); }
          if (s.scrollHeight > s.clientHeight + 1) out.push('scrolls ' + (s.scrollHeight - s.clientHeight)); return out; }"""
        sizes = [(820, 1180), (1180, 820), (744, 1133), (1133, 744), (1032, 1376), (1376, 1032), (1024, 768)]
        def every(sel):
            bad = {}
            for w, h in sizes:
                pg.set_viewport_size({'width': w, 'height': h}); pg.wait_for_timeout(250)
                miss = pg.evaluate(fits, sel)
                if miss: bad[f'{w}x{h}'] = miss
            return bad
        bad = every('.fpill:nth-child(-n+4), .retake-thumb, #retake-hint, #preview-edit-btn, #preview-mirror-btn, .btn-warm, .btn-ghost, #composite-img')
        check('Looking good: photo, filters, retake photos and buttons on one screen', not bad, json.dumps(bad))
        keep, sizes = sizes, [(1180, 820), (1133, 744), (1376, 1032), (1024, 768), (1024, 690)]
        bad = every('.fpill, .ov-item'); sizes = keep
        check('sideways, every filter and frame shows, also with Safari’s bars', not bad, json.dumps(bad))
        pg.click('#preview-edit-btn'); pg.wait_for_function("document.querySelector('.screen.active').id === 'editor-screen'")
        bad = every('#editor-canvas, .sticker-btn, .btn-warm, .btn-ghost')
        check('Add stickers: photo, every sticker, Undo and Save on one screen', not bad, json.dumps(bad))
        pg.click('#editor-screen .btn-warm'); pg.wait_for_function("document.querySelector('.screen.active').id === 'gif-screen'"); pg.wait_for_timeout(600)
        pg.click('#get-photos-btn'); pg.wait_for_function("document.querySelectorAll('#thankyou canvas').length >= 2", timeout=30000)
        bad = every('#qr-photo, #qr-gif, .btn-warm, .btn-ghost, #ty-img')
        check('QR screen: both codes and the buttons on one screen', not bad, json.dumps(bad))
        pg.context.close()

    @scenario('v6.8 — nothing throws the photos away without asking')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg)
        pg.click('#preview .home-btn'); q1 = asked(pg); pg.click('#ask-no'); pg.wait_for_timeout(600)
        kept = pg.evaluate("photos.filter(Boolean).length") == 3 and screen(pg) == 'preview'
        pg.click('#preview .btn-ghost[onclick="retake()"]'); q2 = asked(pg); pg.click('#ask-no')
        check('house icon and Retake all ask first, and No keeps the photos', q1 and q2 and kept and screen(pg) == 'preview', f'{q1} / {q2}')
        # The second tap of a double tap on the answer lands on the screen behind it
        pg.wait_for_timeout(500); pg.evaluate("retake()"); pg.wait_for_timeout(200); f = pg.evaluate("activeFilter")
        pg.evaluate("document.getElementById('ask-no').click(); document.querySelectorAll('.fpill')[3].click()"); pg.wait_for_timeout(200)
        same = pg.evaluate("activeFilter") == f; pg.wait_for_timeout(500); pg.evaluate("document.querySelectorAll('.fpill')[3].click()")
        check('double tap on an answer does not press what is behind it', same and pg.evaluate("activeFilter") != f, f'{f} {same}')
        # Retake all with a camera that fails: the photos are still there
        pg.evaluate("window.__gum = navigator.mediaDevices.getUserMedia; stopStream(); navigator.mediaDevices.getUserMedia = () => Promise.reject(Object.assign(new Error('busy'), { name: 'NotReadableError' })); 0")
        pg.click('#preview .btn-ghost[onclick="retake()"]'); pg.click('#ask-yes'); pg.wait_for_timeout(2500)
        check('Retake all with a failing camera keeps the photos', pg.evaluate("photos.filter(Boolean).length") == 3 and screen(pg) == 'preview', screen(pg))
        free = pg.evaluate("(() => { const c = document.querySelector('#preview .btn-warm[onclick=\"continueFlow()\"]'), r = c.getBoundingClientRect(); return document.getElementById('toast').classList.contains('show') && c.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); })()")
        check('the camera message does not cover Continue', free)
        # Continue while the camera is still opening for Retake all
        pg.evaluate("navigator.mediaDevices.getUserMedia = c => new Promise(r => { window.__open = r; }).then(() => window.__gum.call(navigator.mediaDevices, c)); 0")
        pg.click('#preview .btn-ghost[onclick="retake()"]'); pg.click('#ask-yes'); pg.wait_for_timeout(500); pg.evaluate("document.querySelector('#preview .btn-warm[onclick=\"continueFlow()\"]').click()"); pg.wait_for_timeout(300); a = screen(pg); pg.evaluate("__open(); 0")
        pg.wait_for_function("document.querySelector('.screen.active').id === 'camera'"); pg.wait_for_timeout(700)
        check('Continue while the camera opens does nothing; the new photos can be taken', a == 'preview' and screen(pg) == 'camera', f'{a} {screen(pg)}')
        capture(pg)
        # Start over while the code is still loading: the guest would leave with nothing
        pg.evaluate("window.__put = _sbPut; _sbPut = () => new Promise(() => {}); 0")
        to_save_screen(pg); pg.evaluate("document.getElementById('get-photos-btn').click()"); pg.wait_for_function("document.querySelector('.screen.active').id === 'thankyou'"); pg.wait_for_timeout(1700)
        pg.click('#thankyou .btn-warm'); q = asked(pg); hint = pg.evaluate("[...document.querySelectorAll('#thankyou .qr-cap')].map(e => getComputedStyle(e).visibility)"); pg.click('#ask-no'); pg.wait_for_timeout(600)
        check('Start over asks while the code is still loading', q == 'Leave without the code?' and screen(pg) == 'thankyou' and set(hint) == {'hidden'}, f'{q} {hint}')
        pg.evaluate("_sbPut = window.__put; 0"); pg.click('#thankyou .btn-ghost'); pg.wait_for_timeout(700)
        # A double tap on Get my photos must not land on Start over
        box = pg.locator('#get-photos-btn').bounding_box()
        x, y = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
        pg.mouse.click(x, y); pg.wait_for_timeout(400); pg.mouse.click(x, y); pg.wait_for_timeout(500)
        check('double tap on Get my photos stays on the QR codes', screen(pg) == 'thankyou' and pg.evaluate("photos.length") == 3, screen(pg))
        # Walked away: asks, then goes back by itself
        pg.evaluate("_lastTouch = Date.now() - IDLE_MS - 1"); pg.wait_for_timeout(5600)
        q = asked(pg)
        pg.click('#ask-no'); pg.wait_for_timeout(200); stayed = screen(pg)
        pg.evaluate("_lastTouch = Date.now() - IDLE_MS - 1"); pg.wait_for_timeout(5600); pg.click('#ask-yes'); pg.wait_for_timeout(500)
        check('nobody there for 2 minutes: asks, then clears for the next guest', q == 'Still there?' and stayed == 'thankyou' and screen(pg) == 'home', f'{q} {stayed} {screen(pg)}')
        pg.context.close()

    @scenario('v6.8 — a guest walks away in the middle: the photos still reach the archive')
    def _():
        pg = new_page(b); sent = lambda: [m for m, _ in pg.tg_bodies if m != 'getFile']
        for where in ('question', 'stickers', 'retake'):
            start(pg, 'strip'); capture(pg); n = len(sent())
            if where == 'question': pg.click('#preview .home-btn'); pg.wait_for_timeout(200)
            if where == 'stickers': pg.click('#preview-edit-btn'); pg.wait_for_function("document.querySelector('.screen.active').id === 'editor-screen'"); pg.evaluate("editorAddSticker('⭐')")
            if where == 'retake': pg.locator('.retake-thumb').nth(1).click(); pg.wait_for_function("document.querySelector('.screen.active').id === 'camera'"); pg.wait_for_timeout(600)
            pg.evaluate("_lastTouch = Date.now() - IDLE_MS - 1"); pg.wait_for_timeout(5600); q = pg.inner_text('#ask-title'); pg.click('#ask-yes')
            try: pg.wait_for_function("document.querySelector('.screen.active').id === 'home'", timeout=15000)
            except Exception: pass
            for _ in range(60):
                if len(sent()) >= n + 2: break
                pg.wait_for_timeout(250)
            check(f'walked away ({where}): back to the start, photo and GIF archived', q == 'Still there?' and screen(pg) == 'home' and len(sent()) == n + 2, f'{q} {screen(pg)} {sent()[n:]}')
        pg.context.close()

    @scenario('v6.8 — double tap on a photo to retake keeps the camera on')
    def _():
        pg = new_page(b)
        start(pg, 'strip'); capture(pg)
        pg.evaluate("stopStream(); const t = document.querySelectorAll('.retake-thumb')[1]; t.click(); t.click(); 0")
        pg.wait_for_function("document.querySelector('.screen.active').id === 'camera'"); pg.wait_for_timeout(1500)
        live = pg.evaluate("!!stream && stream.getVideoTracks()[0].readyState")
        check('double tap on a retake photo: camera is live', live == 'live', str(live))
        pg.context.close()

    @scenario('v6.8 — stickers: own places, survive a new look, Undo, Mirror')
    def _():
        ups = []
        pg = new_page(b, uploads=ups)
        start(pg, 'strip'); capture(pg)
        edit = "document.querySelector('.screen.active').id === 'editor-screen'"
        pg.click('#preview-edit-btn'); pg.wait_for_function(edit); pg.wait_for_timeout(600)
        for i in range(3): pg.locator('#sticker-bar .sticker-btn').nth(i).click()
        spots = pg.evaluate("_editorItems.map(i => Math.round(i.x) + ',' + Math.round(i.y))")
        check('three stickers land in three places', len(set(spots)) == 3, str(spots))
        clash = pg.evaluate("""() => { const l = layout, it = _editorItems, un = _editorUndo; const out = {};
          for (const name of ['single', 'double', 'strip', 'mini', 'strip4', 'quad']) { layout = name; _applyActiveLayoutSizes(name); _editorItems = []; const g = layoutGeometry();
            const c = $('editor-canvas'); c.width = g.cw; c.height = g.ch; for (let i = 0; i < 6; i++) editorAddSticker('❤️');
            const over = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h, all = _editorItems;
            out[name] = all.some((a, i) => all.some((b, j) => j > i && over(a, b))) || all[0].y + all[0].h > g.positions[0].y + CELL_H * 0.45; }
          layout = l; _applyActiveLayoutSizes(l); _editorItems = it; _editorUndo = un; openEditorAgain(); return out; }""".replace('openEditorAgain();', "{ const g = layoutGeometry(); $('editor-canvas').width = g.cw; $('editor-canvas').height = g.ch; } _editorSel = 2; drawEditor();"))
        check('new stickers start in the upper corners of the photos, six never overlap', not any(clash.values()), json.dumps(clash))
        pg.evaluate("""() => { const c = document.getElementById('editor-canvas'), k = c.getBoundingClientRect().width / c.width, r = c.getBoundingClientRect();
          _editorSel = 1; drawEditor(); const x = _editorX(_editorItems[1]); window.__x = [r.left + x.x * k, r.top + x.y * k]; }""")
        x = pg.evaluate("window.__x")
        pg.mouse.click(*x); gone = pg.evaluate("_editorItems.length")
        pg.click('#editor-screen .btn-ghost'); back = pg.evaluate("_editorItems.map(i => Math.round(i.x) + ',' + Math.round(i.y))")
        check('× removes one, Undo brings that one back', gone == 2 and back == spots, f'{gone} {back}')
        pg.click('#editor-screen .btn-warm'); pg.wait_for_function("document.querySelector('.screen.active').id === 'gif-screen'"); pg.wait_for_timeout(600)
        pg.click('#gif-screen .btn-ghost[onclick="backToPreview()"]'); pg.wait_for_timeout(600)
        red = """async () => { await _hdComposite(); const i = await loadImg(await _hdComposite()), c = document.createElement('canvas'); c.width = i.width; c.height = i.height;
          const x = c.getContext('2d'); x.drawImage(i, 0, 0); const s = _stickers[0], d = x.getImageData(s.x + s.w / 2 - 4, s.y + s.h * 0.45, 8, 8).data; return [d[0], d[1], d[2]]; }"""
        before = pg.evaluate(red)
        pg.evaluate("setFilter('bw')"); pg.wait_for_timeout(2000); after = pg.evaluate(red)
        check('stickers survive a filter change, in full color', before == after and after[0] > 150 and after[1] < 90, f'{before} {after}')
        pos = pg.evaluate("_stickers[1].x"); pg.click('#preview-mirror-btn'); pg.wait_for_timeout(1500)
        moved = pg.evaluate("_stickers[1].x"); pg.click('#preview-mirror-btn'); pg.wait_for_timeout(1500)
        check('Mirror takes the stickers along', abs(moved - pos) > 5 and abs(pg.evaluate("_stickers[1].x") - pos) < 1, f'{pos} {moved}')
        shown = pg.evaluate("document.querySelector('.ov-item-thumb').style.background.includes(photos[0].slice(-60))")
        quad = pg.evaluate("""() => { const l = layout; layout = 'quad'; _applyActiveLayoutSizes(layout); const w = layoutGeometry(), g = _padL() + CELL_W + GAP / 2, at = x => { const m = _mirrorSticker({ x: x - 40, y: 0, w: 80, h: 80 }); return Math.round(m.x + 40); };
          const r = [Math.round(g), at(g), at(_padL() + 100), at(at(_padL() + 100)), Math.round(_padL() + 100), Math.round(_padL() + CELL_W - 100)]; layout = l; _applyActiveLayoutSizes(l); return r; }""")
        check('Mirror: frame buttons show the turned photo; in Quad a sticker in the middle stays, one on a face goes with it', shown and quad[0] == quad[1] and quad[2] == quad[5] and quad[3] == quad[4], f'{shown} {quad}')
        pg.click('#preview-edit-btn'); pg.wait_for_function(edit); pg.wait_for_timeout(600)
        check('opening the editor again: the stickers can still be moved', pg.evaluate("_editorItems.length") == 3)
        n = pg.evaluate("_compositeVersion"); pg.locator('#sticker-bar .sticker-btn').nth(3).click(); pg.click('#editor-screen .home-btn >> nth=0'); pg.wait_for_timeout(1500)
        check('Back from the stickers keeps a new sticker, on the photo too', screen(pg) == 'preview' and pg.evaluate("_stickers.length") == 4 and pg.evaluate("_compositeVersion") > n)
        pg.click('#preview-edit-btn'); pg.wait_for_function(edit); pg.wait_for_timeout(600)
        n = pg.evaluate("_compositeVersion"); pg.click('#editor-screen .btn-warm'); pg.wait_for_timeout(800)
        check('Save with nothing changed makes no new photo', pg.evaluate("_compositeVersion") == n)
        pg.context.close()
        pg = new_page(b); start(pg, 'strip'); capture(pg)
        check('a new guest starts without stickers; the Polaroid frame is only for Solo',
              pg.evaluate("_stickers.length") == 0 and not pg.evaluate("[...document.querySelectorAll('#preview .ov-item-label')].some(e => e.offsetParent && e.textContent === 'Polaroid')"))
        pg.context.close()

    @scenario('v6.8 — a recording with sound but no picture never gets a QR code')
    def _():
        pg = new_page(b)
        # The recorder gets the sound only, as when an iPad can't keep up
        pg.evaluate("{ const M = MediaRecorder; window.MediaRecorder = class extends M { constructor(s, o) { super(new MediaStream(s.getAudioTracks()), o); } }; } 0")
        start(pg, 'video')
        pg.locator('#rec-btn').click(force=True); pg.wait_for_function("_mediaRecorder && _mediaRecorder.state === 'recording'", timeout=15000); pg.wait_for_timeout(1500)
        size = pg.evaluate("new Promise(r => { _mediaRecorder.addEventListener('dataavailable', e => r(e.data.size)); stopRecording(); })")
        pg.wait_for_function("document.querySelector('.screen.active').id !== 'camera'", timeout=20000); pg.wait_for_timeout(300)
        said = pg.inner_text('#toast')
        check('no picture in the video: asks to record again, shows no code', size > 0 and screen(pg) == 'home' and 'without a picture' in said and not pg.evaluate("_recordedBlobUrl"), f'{size} bytes | {screen(pg)} | {said}')
        pg.context.close()

    @scenario('v6.8 — video: 3-2-1 first, stops when you leave, right size after turning the iPad')
    def _():
        pg = new_page(b)
        start(pg, 'video')
        pg.locator('#rec-btn').click(force=True); pg.wait_for_timeout(900)
        st = pg.evaluate("[document.getElementById('countdown').classList.contains('show'), _mediaRecorder ? _mediaRecorder.state : 'none']")
        check('a countdown shows before recording starts', st[0] and st[1] != 'recording', str(st))
        pg.wait_for_function("_mediaRecorder && _mediaRecorder.state === 'recording'", timeout=15000)
        pg.set_viewport_size({'width': 1180, 'height': 820}); pg.wait_for_timeout(700)
        box = pg.evaluate("(() => { const r = document.getElementById('video').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })()")
        check('turning the iPad fits the video view again', box == [1180, 664], str(box))
        pg.wait_for_timeout(1200); pg.evaluate("document.getElementById('rec-btn').click()")
        pg.wait_for_function("document.querySelector('.screen.active').id === 'video-preview'", timeout=15000); pg.wait_for_timeout(1500)
        playing = not pg.evaluate("document.getElementById('vid-playback').paused")
        pg.wait_for_function("document.querySelector('#video-qr canvas, #video-qr img')")
        v = pg.evaluate("(() => { const r = document.getElementById('vid-panel').getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })()")
        check('sideways, the finished video has no black bars', v[0] > 550 and abs(v[0] / v[1] - 16 / 9) < 0.02, str(v))
        pg.click('#video-preview .btn-warm'); pg.wait_for_timeout(600)
        check('Start over stops the video', playing and pg.evaluate("document.getElementById('vid-playback').paused") and not pg.evaluate("document.getElementById('vid-playback').getAttribute('src')"), f'was playing: {playing}')
        pg.context.close()

    @scenario('v6.8 — a slow video upload never shows on the next guest’s screen')
    def _():
        pg = new_page(b)
        r = pg.evaluate("""async () => {
          const wait = {}; _sbVideoLink = () => { const b = _recordedBlob; return new Promise(ok => wait[b.size] = () => ok('https://test/' + b.size)); };
          const one = new Blob(['1']), two = new Blob(['22']);
          _recordedBlob = one; _renderVideoQR(); _recordedBlob = two; _renderVideoQR();
          await new Promise(r => setTimeout(r, 50)); wait[1](); await new Promise(r => setTimeout(r, 100)); const early = window.__qr.slice();
          wait[2](); await new Promise(r => setTimeout(r, 100)); return [early, window.__qr]; }""")
        check('guest 1’s video QR is not drawn for guest 2', r[0] == [] and len(r[1]) == 1 and r[1][0].endswith('2'), str(r))
        pg.context.close()

    @scenario('v6.8 — custom sound: bad files refused, long ones capped, X stops it')
    def _():
        import io, struct, wave
        def tone(secs):
            buf = io.BytesIO(); w = wave.open(buf, 'wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
            w.writeframes(struct.pack('<h', 5000) * int(8000 * secs)); w.close(); return buf.getvalue()
        pg = new_page(b); pg.mouse.click(5, 5); pg.wait_for_timeout(300)
        toast = lambda: pg.evaluate("document.getElementById('toast').textContent")
        up = lambda name, data: (pg.set_input_files('#snd-upload input[type=file]', {'name': name, 'mimeType': 'audio/wav', 'buffer': data}), pg.wait_for_timeout(1200))
        up('ok.wav', tone(1)); good = pg.evaluate("localStorage.getItem('hb_sound_custom')")
        up('bad.wav', b'not a sound at all')
        check('a file that can’t be played is refused and the old sound stays', 'can’t be played' in toast() and good and pg.evaluate("localStorage.getItem('hb_sound_custom')") == good and pg.evaluate("!!_customSoundBuffer"), toast()[:60])
        up('long.wav', tone(14))
        check('a 14 second sound: says only the first 10 play', 'first 10' in toast(), toast()[:80])
        start(pg, 'strip'); pg.click('#shutter')
        pg.wait_for_function("!!_customSoundSource", timeout=15000); pg.wait_for_timeout(1200)
        seen = pg.evaluate("[document.getElementById('cd-label').textContent, getComputedStyle(document.getElementById('cd-num')).opacity]")
        pg.click('#camera .icon-btn'); pg.wait_for_timeout(500)
        check('while it plays the screen says Smile!, and X stops it', 'Smile' in seen[0] and pg.evaluate("_customSoundSource") is None and screen(pg) == 'home', str(seen))
        # X while the long sound plays before a video: the next guest can record right away
        start(pg, 'video'); pg.evaluate("document.getElementById('rec-btn').click()"); pg.wait_for_function("document.getElementById('cd-label').textContent === 'Smile!'", timeout=15000)
        pg.click('#camera .icon-btn'); pg.wait_for_timeout(600)
        start(pg, 'video'); pg.evaluate("document.getElementById('rec-btn').click()"); pg.wait_for_timeout(400)
        first = pg.evaluate("document.getElementById('countdown').classList.contains('show')")
        pg.wait_for_function("document.getElementById('cd-label').textContent === 'Smile!'", timeout=15000)
        check('X during a long sound does not block the next guest’s Record button', first and pg.evaluate("_recCounting"), str(first))
        pg.click('#camera .icon-btn'); pg.wait_for_timeout(600)
        pg.evaluate("removeCustomSound()")
        check('Remove this sound deletes it', pg.evaluate("localStorage.getItem('hb_sound_custom')") is None and pg.evaluate("_soundPreset") == 'default')
        pg.context.close()

    @scenario('v6.8 — print sizes: each layout keeps its own, one layout always stays on')
    def _():
        pg = new_page(b)
        r = pg.evaluate("""() => {
          adminTab('print'); switchLayoutTab('quad'); setPrintSize(3, 4); const quad = [_printW, _printH]; switchLayoutTab('strip'); const strip = [_printW, _printH];
          setPrintSize(0, 0); document.getElementById('ls-width-in').value = '40'; document.getElementById('ls-height-in').value = '5'; applyCustomPrintSize();
          return { quad, strip, custom: [_printW, _printH] }; }""")
        check('changing Quad leaves Strip 3 alone; sizes stop at 12 inches', r['quad'] == [3, 4] and r['strip'] != [3, 4] and r['custom'] == [12, 5], json.dumps(r))
        n = pg.evaluate("(() => { ALL_LAYOUTS.forEach(l => toggleLayout(l, false)); return _enabledLayouts.length; })()")
        check('the last layout can’t be switched off', n == 1, str(n))
        pg.context.close()

    @scenario('v6.8 — Admin look: exact button color, readable words, logo on every guest screen')
    def _():
        pg = new_page(b)
        r = pg.evaluate("""() => { const c = document.createElement('canvas'); c.width = 300; c.height = 100; c.getContext('2d').fillRect(0, 0, 300, 100);
          applyHomeLogo(c.toDataURL()); const css = () => { const s = getComputedStyle(document.querySelector('.start-btn')); return [s.backgroundColor, s.color]; };
          applyButtonColor('#FFEB3B'); const yellow = css(); applyButtonColor('#1A237E'); const navy = css();
          localStorage.setItem('hb_home_bg_type', 'color'); localStorage.setItem('hb_home_bg_value', '#101020'); applyHomeBg();
          return { yellow, navy, logos: document.querySelectorAll('.corner-logo img').length, dark: document.getElementById('home').classList.contains('on-dark') }; }""")
        logo = pg.evaluate("""() => { applyButtonColor('#FFFFFF'); const c = _hexToRgb(getComputedStyle(document.documentElement).getPropertyValue('--brand').trim()); localStorage.setItem('hb_btn_color', '#673ab7'); return c.r; }""")
        pg.reload(); pg.wait_for_timeout(700)
        pg.evaluate("renderAdminPanel()"); pg.wait_for_timeout(300); boxes = pg.input_value('.cpicker[data-key=hbtn] .cpicker-hex')
        px = pg.evaluate("""async () => { const c = document.createElement('canvas'); c.width = 2200; c.height = 2200; c.getContext('2d').fillRect(0, 0, 2200, 300);
          const file = new File([await new Promise(r => c.toBlob(r, 'image/png'))], 'a.png', { type: 'image/png' });
          const url = await new Promise(r => _readPicture(file, { max: 2000, mb: 30, type: 'image/jpeg' }, r)); const img = new Image(); img.src = url; await img.decode();
          const x = document.createElement('canvas').getContext('2d'); x.drawImage(img, 0, -1000); return [...x.getImageData(5, 5, 1, 1).data]; }""")
        said = pg.evaluate("""async () => { const say = window.notify; let said = ''; notify = m => { said = m; }; const dt = new DataTransfer(); dt.items.add(new File(['%PDF-1.4'], 'a.png', { type: 'image/png' }));
          const i = document.createElement('input'); i.type = 'file'; i.files = dt.files; filterFromPhoto(i); await new Promise(r => setTimeout(r, 500)); notify = say; return [said, document.getElementById('cf-editor').style.display]; }""")
        check('From photo: a file that is no picture gets a message, not an editor', 'not a picture' in said[0] and said[1] != 'block', str(said))
        wide = pg.evaluate("(() => { const out = {}; for (const n of ['strip', 'mini', 'quad']) { switchLayoutTab(n); for (const [k, v] of [['pad', 400], ['gap', 50], ['padL', 500], ['padT', 500]]) updateLayoutSize(k, v); layout = n; _applyActiveLayoutSizes(n); const g = layoutGeometry(); out[n] = [g.cw, g.ch, Math.round(_printW * PRINT_DPI), Math.round(_printH * PRINT_DPI), CELL_W, CELL_H]; } return out; })()")
        pg.evaluate("switchLayoutTab('strip'); resetLayoutSizes()"); q = pg.evaluate("document.getElementById('ask-title').textContent"); pg.evaluate("document.getElementById('ask-no').click()"); no = pg.evaluate("PAD_L")
        pg.evaluate("resetLayoutSizes(); document.getElementById('ask-yes').click()"); yes = pg.evaluate("PAD_L")
        check('Reset asks first, and No keeps the margins', q == 'Reset Strip 3?' and no and not yes, f'{q} {no} {yes}')
        check('the widest margins never make the page bigger than the paper', all(abs(v[0] - v[2]) <= 2 and abs(v[1] - v[3]) <= 2 and v[4] >= 100 and v[5] >= 100 for v in wide.values()), json.dumps(wide))
        check('a see-through background picture stays light, not black', px[0] > 240 and px[1] > 235, str(px))
        check('a white button color keeps the logo letters visible; Admin opens on the saved color', logo < 190 and boxes == '#673AB7', f'{logo} {boxes}')
        check('button color is the exact color picked, words stay readable', r['yellow'] == ['rgb(255, 235, 59)', 'rgb(29, 18, 4)'] and r['navy'] == ['rgb(26, 35, 126)', 'rgb(255, 255, 255)'], json.dumps(r))
        check('logo in the corner of the guest screens; light words on a dark home', r['logos'] >= 5 and r['dark'], json.dumps(r))
        full = pg.evaluate("""async () => { const set = Storage.prototype.setItem; Storage.prototype.setItem = function (k) { if (k === LS_KEY) throw new DOMException('full', 'QuotaExceededError'); return set.apply(this, arguments); };
          const ok = saveOverlays(); Storage.prototype.setItem = set; await new Promise(r => setTimeout(r, 300)); return [ok, document.getElementById('toast').textContent]; }""")
        check('storage full: a frame that was not saved is not shown as saved', full[0] is False and 'full' in full[1].lower(), str(full)[:120])
        pg.context.close()

    @scenario('v6.8 — two events never mix')
    def _():
        pg = new_page(b)
        pg.evaluate("setEventName('Santos Wedding'); _eventAdd({ kind: 'photo', event: _event.started }, 'https://test/1.jpg')"); pg.wait_for_timeout(300)
        pg.evaluate("_eventNameWas = 'Santos Wedding'; setEventName('Cruz Debut'); eventNameTyped()")
        q = asked(pg); pg.click('#ask-yes'); pg.wait_for_function("document.getElementById('ask-title').textContent === 'Start a new event?'")
        text = pg.inner_text('#ask-text'); pg.click('#ask-yes')
        st = pg.evaluate("[_event.name, _event.files.length]")
        check('a new name over an old event asks, then starts a clean list', q == 'Is this a new event?' and '1 file' in text and 'Santos Wedding' in text and st == ['Cruz Debut', 0], f'{q} | {text[:60]} | {st}')
        # The old name cleared first, then the new one typed
        pg.evaluate("_eventAdd({ kind: 'photo', event: _event.started }, 'https://test/2.jpg')"); pg.wait_for_timeout(200)
        pg.evaluate("document.getElementById('admin-saved').textContent = ''; _eventNameWas = 'Cruz Debut'; setEventName(''); eventNameTyped()"); said = pg.evaluate("document.getElementById('admin-saved').textContent")
        pg.evaluate("_eventNameWas = _event.name; setEventName('Reyes Party'); eventNameTyped()"); q = asked(pg); pg.click('#ask-yes')
        pg.wait_for_function("document.getElementById('ask-title').textContent === 'Start a new event?'"); pg.click('#ask-yes'); st = pg.evaluate("[_event.name, _event.files.length]")
        check('clearing the old name first asks too; Admin says Saved', q == 'Is this a new event?' and said == 'Saved' and st == ['Reyes Party', 0], f'{q} {said} {st}')
        # Name typed, then straight to the button (an iPad keeps the box active)
        pg.evaluate("_eventAdd({ kind: 'photo', event: _event.started }, 'https://test/3.jpg')"); pg.wait_for_timeout(200)
        pg.evaluate("renderAdminPanel(); openAdminForTest()".replace('openAdminForTest()', "document.getElementById('admin-modal').style.display = 'flex'; document.getElementById('admin-panel').style.display = 'block'; document.querySelector('.admin-tab[data-admin-tab=sharing]').click()"))
        pg.focus('#event-name'); pg.evaluate("setEventName('Lim Wedding'); startNewEvent()"); pg.wait_for_function("document.getElementById('ask-title').textContent === 'Start a new event?'")
        old = pg.inner_text('#ask-text'); pg.click('#ask-yes'); st = pg.evaluate("[_event.name, _event.files.length]"); pg.wait_for_timeout(600)
        check('name typed, then Start a new event: the name goes to the new event', 'Reyes Party' in old and st == ['Lim Wedding', 0], f'{old[:60]} {st}')
        # Nothing listed yet, but a photo is still uploading
        pg.evaluate("_outboxAdd({ kind: 'photo', event: _event.started, path: '2026-12-25/0df83587-e686-405e-b216-197da12cad56.jpg', contentType: 'image/jpeg', blob: new Blob(['x'], { type: 'image/jpeg' }) }, true)"); pg.wait_for_timeout(300)
        pg.evaluate("startNewEvent()"); q1 = pg.inner_text('#ask-text') if asked(pg) else ''; pg.click('#ask-no'); pg.wait_for_timeout(600)
        pg.evaluate("_eventNameWas = _event.name; setEventName('Uy Debut'); eventNameTyped()"); q2 = asked(pg)
        pg.reload(); pg.wait_for_timeout(500); kept = pg.evaluate("_event.name")
        check('files still uploading count too; a refresh during the question keeps the old name', 'still uploading' in q1 and q2 == 'Is this a new event?' and kept == 'Lim Wedding', f'{q1} | {q2} | {kept}')
        pg.evaluate("_eventAdd({ kind: 'photo', event: 1 }, 'https://test/late.jpg')"); pg.wait_for_timeout(200)
        check('a late upload from the old event stays out of the new one', pg.evaluate("_event.files.length") == 0)
        n = pg.evaluate("""async () => { await _eventAdd({ kind: 'photo', event: _event.started }, 'https://test/a.jpg');
          localStorage.setItem('hb_event', JSON.stringify({ ..._event, saved: _event.saved + 5, files: [..._event.files, { k: 'photo', u: 'https://test/tab2.jpg', t: 1 }] }));
          await _eventAdd({ kind: 'photo', event: _event.started }, 'https://test/b.jpg'); return _event.files.length; }""")
        check('files added in a second tab are kept', n == 3, str(n))
        pg.context.close()
        ctx = b.new_context(timezone_id='Asia/Manila', service_workers='block'); pg = ctx.new_page(); pg.goto(BASE)
        same = pg.evaluate("(() => { const d = new Date(), p = n => String(n).padStart(2, '0'); return _guestFile('photo', new Blob(['x']), 'image/jpeg', 'jpg').path.startsWith(`${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}/`); })()")
        check('files go in a folder with the iPad’s own date', same)
        ctx.close()

    @scenario('v6.8 — Telegram status tells the truth')
    def _():
        pg = new_page(b)
        line = lambda: pg.evaluate("document.getElementById('tg-outbox').textContent")
        pg.evaluate("localStorage.removeItem('hb_tg_chat_id'); TELEGRAM_CHAT_ID = ''; _tgOutboxStatus(0)"); off = line()
        pg.evaluate("TELEGRAM_CHAT_ID = '-100123'; 0")
        def answer(status, text):
            pg.unroute('https://api.telegram.org/**')
            pg.route('https://api.telegram.org/**', lambda route: route.fulfill(status=status, content_type='application/json', body=json.dumps({'ok': False, 'description': text})))
        send = "_outboxAdd({ method: 'sendDocument', field: 'document', filename: 'a.jpg', caption: '', blob: new Blob(['x'], { type: 'image/jpeg' }) })"
        answer(401, 'Unauthorized'); pg.evaluate(send); pg.wait_for_timeout(1500); token = line()
        answer(413, 'Request Entity Too Large'); pg.evaluate("_tgPumpNow()"); pg.wait_for_timeout(1500); lost = line()
        check('Telegram off, wrong token and too large each say so', 'not set up' in off and '1 file waiting' in token and 'Bot Token' in token and 'could not be sent' in lost, f'{off} | {token} | {lost}')
        pg.context.close()
        # Guest storage refuses files while the internet is fine
        pg = new_page(b); refuse = lambda route: route.fulfill(status=402, content_type='application/json', body='{"message":"exceeded"}')
        pg.route('https://*.supabase.co/**', refuse)
        pg.evaluate("_outboxAdd({ guest: true, kind: 'photo', event: 1, path: '2026-12-25/0df83587-e686-405e-b216-197da12cad56.jpg', contentType: 'image/jpeg', blob: new Blob(['x'], { type: 'image/jpeg' }) }).then(() => _tgPumpNow())"); pg.wait_for_timeout(1500)
        said = pg.evaluate("document.getElementById('tg-outbox').textContent"); pg.unroute('https://*.supabase.co/**', refuse); pg.evaluate("_tgPumpNow()"); pg.wait_for_timeout(1500)
        after = pg.evaluate("document.getElementById('tg-outbox').textContent")
        check('storage refusing files is named, not blamed on the internet', '1 file waiting' in said and 'error 402' in said and 'internet' not in said and after == 'Everything has been sent.', f'{said} | {after}')
        pg.context.close()
        # Chat ID emptied by accident: the copies wait and go out once it's back
        pg = new_page(b)
        pg.evaluate("TELEGRAM_CHAT_ID = ''; _tgArchive(new Blob(['x'], { type: 'image/jpeg' }), 'sendDocument', 'photo', '', 'single')"); pg.wait_for_timeout(1500)
        held = pg.evaluate("document.getElementById('tg-outbox').textContent"); none = len(pg.tg_bodies)
        pg.evaluate("TELEGRAM_CHAT_ID = '-100123'; _tgPumpNow()"); pg.wait_for_timeout(1500)
        check('Chat ID missing: copies wait on the iPad, and go out when it is back', none == 0 and '1 file waiting' in held and 'Chat ID is missing' in held and len(pg.tg_bodies) == 1, f'{held} {len(pg.tg_bodies)}')
        pg.context.close()
        # Storage down with a full evening waiting for it: the Telegram copies still go
        pg = new_page(b); pg.sb['fail'] = 10 ** 6
        pg.evaluate("""async () => { for (let i = 0; i < 12; i++) await _outboxTx('readwrite', s => s.add({ guest: true, kind: 'photo', contentType: 'image/jpeg', path: `2026-01-01/${i}.jpg`, buf: new ArrayBuffer(9), type: 'image/jpeg' }));
          await _outboxTx('readwrite', s => s.add({ method: 'sendDocument', field: 'document', filename: 'copy.jpg', caption: '', buf: new ArrayBuffer(9), type: 'image/jpeg' })); _tgPump(); }""")
        for _ in range(20):
            if pg.tg_bodies: break
            pg.wait_for_timeout(250)
        check('storage down: its waiting files do not hold up the Telegram copy', len(pg.tg_bodies) == 1, f'{len(pg.tg_bodies)} sent in 5 s')
        pg.context.close()

    @scenario('v6.8 — a guest file survives a refresh in the middle of its upload')
    def _():
        pg = new_page(b)
        hang = {'on': True}; got = []
        def slow(route):
            if hang['on']: return
            got.append(route.request.url); route.fulfill(status=200, content_type='application/json', body='{"Key":"k"}')
        pg.unroute('https://*.supabase.co/**'); pg.route('https://*.supabase.co/**', slow)
        start(pg, 'single'); capture(pg); to_save_screen(pg); pg.wait_for_timeout(1000)
        hang['on'] = False; pg.reload()
        for _ in range(40):
            if got and pg.evaluate("_event.files.length") >= 1: break
            pg.wait_for_timeout(500)
        check('photo still uploads after the refresh, and is in the event once', len(got) == 1 and pg.evaluate("_event.files.length") == 1 and pg.evaluate("_outboxIds().then(i => i.length)") == 0, str(got))
        pg.context.close()

    @scenario('v6.8 — phone page: photos too, storage trouble, foreign links')
    def _():
        import base64
        jpg = base64.b64decode('/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAAA//EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AN//Z')
        path = '2026-12-18/0df83587-e686-405e-b216-197da12cad56.jpg'
        ctx = b.new_context(**p.devices['iPhone 13'])
        ctx.add_init_script("navigator.canShare = () => true; navigator.share = async d => { window.__shared = d.files.map(f => [f.name, f.type]); };")
        pg = ctx.new_page(); state = {'status': 200}
        pg.route('https://*.supabase.co/**', lambda route: route.fulfill(status=state['status'], content_type='image/jpeg' if state['status'] == 200 else 'application/json', body=jpg if state['status'] == 200 else '{"error":"x"}'))
        url = BASE.rstrip('/') + '/save.html?t=photo&f=' + path
        pg.goto(url); pg.wait_for_function("!document.getElementById('save').disabled", timeout=15000)
        label, title, hint = pg.inner_text('#save'), pg.inner_text('h1'), pg.inner_text('#hint')
        pg.click('#save'); pg.wait_for_timeout(300)
        check('iPhone: the photo saves to Photos like the GIF and video', label == 'Save to Photos' and title == 'Your photo' and 'Save Image' in hint and pg.evaluate('window.__shared') == [['PNG-Booth-Photo-2026-12-18.jpg', 'image/jpeg']], f'{label} | {title} | {hint}')
        state['status'] = 503; pg.goto(url); pg.wait_for_function("document.getElementById('save').textContent === 'Try again'", timeout=15000)
        down = pg.inner_text('h1')
        state['status'] = 404; pg.goto(url); pg.wait_for_function("/available/.test(document.querySelector('h1').textContent)", timeout=15000)
        check('storage down says try again; a deleted file says it is gone', 'can’t load right now' in down and pg.inner_text('#hint') == '', down)
        state['status'] = 200; pg.goto(url.replace('t=photo', 't=video').replace('.jpg', '.webm')); pg.wait_for_function("getComputedStyle(document.getElementById('media')).display === 'none'", timeout=15000); pg.wait_for_function("!document.getElementById('save').disabled", timeout=15000); pg.wait_for_timeout(300)
        check('a video this phone cannot play can still be saved', pg.inner_text('#save') in ('Save to Photos', 'Download') and 'can’t' not in pg.inner_text('h1'), pg.inner_text('#save') + ' | ' + pg.inner_text('h1'))
        pg.goto(BASE + '?photo=' + 'https://evil.example/x.jpg'); pg.wait_for_function("location.pathname.endsWith('save.html')", timeout=10000)
        check('a link to someone else’s file is refused', 'doesn’t work' in pg.inner_text('h1'), pg.inner_text('h1'))
        ctx.close()

    @scenario('v6.8 — two tabs of the booth warn each other')
    def _():
        pg = new_page(b)
        two = pg.context.new_page(); two.goto(BASE); two.wait_for_timeout(800)
        texts = [t.evaluate("document.getElementById('toast').textContent") for t in (pg, two)]
        check('a second tab warns on both', all('two tabs' in t for t in texts), str(texts))
        pg.context.close()

    @scenario('H5 + M5 — brand and favicon')
    def _():
        pg = new_page(b)
        title = pg.title()
        visible_hando = pg.evaluate("document.body.innerText.toLowerCase().includes('hando')")
        icon = pg.request.get(BASE.rstrip('/') + '/icon.svg')
        touch = pg.request.get(BASE.rstrip('/') + '/apple-touch-icon.png')
        check('brand is PNG Booth everywhere guests look', title == 'PNG Booth' and not visible_hando, f'title={title} hando_visible={visible_hando}')
        check('favicon + apple-touch-icon load', icon.ok and 'svg' in icon.headers.get('content-type', '') and touch.ok and 'png' in touch.headers.get('content-type', ''))
        check('no uncaught page errors', not pg.errors, '; '.join(pg.errors))
        pg.context.close()


    b.close()

failed = [r for r in results if not r[1]]
print(f'\n{len(results) - len(failed)}/{len(results)} passed')
sys.exit(1 if failed else 0)
