"""FRAME STUDIO: local-only Windows video workstation, Python standard library."""
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from concurrent.futures import ThreadPoolExecutor
import argparse, json, math, mimetypes, os, secrets, shutil, subprocess, threading, time, uuid, webbrowser, sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
try:
    import tracking
except ImportError:
    tracking=None
try:
    import autodetect
except ImportError:
    autodetect=None
DATA = ROOT / 'projects'
DATA.mkdir(exist_ok=True)
TOOLS = ROOT / 'runtime' / 'ffmpeg'
FFMPEG = str(TOOLS / 'ffmpeg.exe') if (TOOLS / 'ffmpeg.exe').exists() else shutil.which('ffmpeg')
FFPROBE = str(TOOLS / 'ffprobe.exe') if (TOOLS / 'ffprobe.exe').exists() else shutil.which('ffprobe')
ASSETS, JOBS = {}, {}
TRACKS={}
POOL = ThreadPoolExecutor(max_workers=2)
RENDER_LOCK = threading.Lock()
TOKEN = secrets.token_urlsafe(32)
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
MAX_UPLOAD = 1024 * 1024 * 1024

def run(args, timeout=120):
    p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, creationflags=NO_WINDOW,cwd=ROOT)
    if p.returncode:
        raise ValueError(p.stderr.decode('utf-8', 'replace')[-1600:] or 'FFmpeg no pudo procesar el video.')
    return p.stdout

def probe(path):
    data = json.loads(run([FFPROBE, '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], 30))
    v = next((s for s in data['streams'] if s['codec_type'] == 'video'), None)
    if not v: raise ValueError('El archivo no contiene video.')
    duration = float(data.get('format', {}).get('duration') or v.get('duration') or 0)
    if not math.isfinite(duration) or not 0 < duration <= 120.05:
        raise ValueError('Carga un video de hasta 120 segundos.')
    w, h = int(v['width']), int(v['height'])
    rotation = float(v.get('tags', {}).get('rotate', 0))
    for side in v.get('side_data_list', []): rotation = float(side.get('rotation', rotation))
    if round(rotation) % 180: w, h = h, w
    rate = v.get('avg_frame_rate', '0/1').split('/')
    fps = float(rate[0]) / float(rate[1]) if float(rate[1]) else 25
    if not math.isfinite(fps) or fps <= 0: fps = 25
    return dict(width=w, height=h, duration=duration, fps=fps, codec=v.get('codec_name', ''),
                hdr=v.get('color_transfer') in ('smpte2084', 'arib-std-b67'),
                transfer=v.get('color_transfer', 'sin especificar'),
                audio=any(s['codec_type'] == 'audio' for s in data['streams']))

def number(s, key, default, low, high):
    n = float(s.get(key, default))
    if not math.isfinite(n) or not low <= n <= high: raise ValueError('Ajuste inválido: ' + key)
    return n

def load_track(a,mask):
    tid=mask.get('track')
    if not tid:return None
    if not isinstance(tid,str) or len(tid)!=32 or any(c not in '0123456789abcdef' for c in tid):raise ValueError('Seguimiento inválido.')
    path=a['folder']/('track-'+tid+'.json')
    if not path.exists():raise ValueError('El seguimiento no está disponible. Vuelve a analizar la zona.')
    return json.loads(path.read_text(encoding='utf-8'))

def filters(a, s, preview=False):
    info = a['info']; w, h = info['width'], info['height']
    f = []
    if info['hdr']:
        f += ['zscale=t=linear:npl=100', 'format=gbrpf32le', 'zscale=p=bt709', 'tonemap=tonemap=hable:desat=0', 'zscale=t=bt709:m=bt709:r=tv', 'format=yuv420p']
    masks = s.get('masks', [])
    if not isinstance(masks, list) or len(masks) > 36: raise ValueError('Máximo 36 máscaras.')
    mode=s.get('privacyMode','block')
    if mode not in ('blur','mosaic','block'):raise ValueError('Tipo de censura inválido.')
    intensity=number(s,'intensity',75,20,100)
    # All mask modes use the same source coordinates in preview and export.
    for m in masks:
        if m.get('kind','face')=='face' and not s.get('protectFace',True):continue
        if m.get('kind')=='plate' and not s.get('protectPlate',True):continue
        track=load_track(a,m)
        ranges=track.get('activeRanges') if track else None
        if ranges and preview and not any(start<=float(s.get('time',0))<=end for start,end in ranges):continue
        enabled=":enable='"+'+'.join(f'between(t,{start:.4f},{end:.4f})' for start,end in ranges)+"'" if ranges and not preview else ''
        if track:
            if not preview and track['lost'] and not s.get('confirmTrackingGaps',False):raise ValueError('Hay tramos sin seguimiento confirmado. Corrige las zonas o confirma su revisión antes de exportar.')
            m={**m,**tracking.at(track['points'],float(s.get('time',0)))}
        x = number(m,'x',0,0,1); y = number(m,'y',0,0,1)
        mw = number(m,'w',0,0.001,1); mh = number(m,'h',0,0.001,1)
        if x+mw > 1.001 or y+mh > 1.001: raise ValueError('Máscara fuera de imagen.')
        idx=len(f)
        # A constant patch size avoids filter reinitialization; its center follows the track.
        if track and not preview:
            mw=max(p['w'] for p in track['points']);mh=max(p['h'] for p in track['points'])
            pw=min(w,max(2,int(mw*w)//2*2));ph=min(h,max(2,int(mh*h)//2*2))
            def coords(p):return (int(max(0,min(w-pw,(p['x']+p['w']/2)*w-pw/2)))//2*2,int(max(0,min(h-ph,(p['y']+p['h']/2)*h-ph/2)))//2*2)
            px,py=coords(track['points'][0]);commands=[]
            rate=min(30,float(s.get('fps',25)))
            for n in range(math.ceil(info['duration']*rate)):
                t=n/rate;xx,yy=coords(tracking.at(track['points'],t))
                changes=f'drawbox@cover{idx} x {xx},drawbox@cover{idx} y {yy}' if mode=='block' else f'crop@zone{idx} x {xx},crop@zone{idx} y {yy},overlay@cover{idx} x {xx},overlay@cover{idx} y {yy}'
                commands.append(f'{t:.6f} {changes};')
            script=a['folder']/('cmd-'+uuid.uuid4().hex+'.txt');script.write_text('\n'.join(commands),encoding='ascii')
            f.append('sendcmd=f='+script.relative_to(ROOT).as_posix())
            if mode=='block':f.append(f'drawbox@cover{idx}=x={px}:y={py}:w={pw}:h={ph}:color=black:t=fill'+enabled)
            else:
                effect=f'gblur=sigma={3+intensity*.6}:steps=3' if mode=='blur' else f'scale={max(1,int(pw/(4+intensity*.4)))}:{max(1,int(ph/(4+intensity*.4)))},scale={pw}:{ph}:flags=neighbor'
                f.append(f'split[base{idx}][zone{idx}];[zone{idx}]crop@zone{idx}={pw}:{ph}:{px}:{py},{effect}[mask{idx}];[base{idx}][mask{idx}]overlay@cover{idx}={px}:{py}:shortest=1'+enabled)
        elif mode=='block':f.append(f'drawbox=x=iw*{x}:y=ih*{y}:w=iw*{mw}:h=ih*{mh}:color=black:t=fill')
        else:
            px=min(w-2,max(0,int(x*w)//2*2));py=min(h-2,max(0,int(y*h)//2*2))
            pw=min(w-px,max(2,int(mw*w)//2*2));ph=min(h-py,max(2,int(mh*h)//2*2))
            effect=f'gblur=sigma={3+intensity*.6}:steps=3' if mode=='blur' else f'scale={max(1,int(pw/(4+intensity*.4)))}:{max(1,int(ph/(4+intensity*.4)))},scale={pw}:{ph}:flags=neighbor'
            f.append(f'split[base{idx}][zone{idx}];[zone{idx}]crop={pw}:{ph}:{px}:{py},{effect}[mask{idx}];[base{idx}][mask{idx}]overlay={px}:{py}:shortest=1')
    zoom = number(s, 'zoom', 1, 1, 12.5)
    fmt = s.get('format', 'original')
    ratio = {'wide':16/9, 'vertical':9/16, 'square':1, 'original':w/h}.get(fmt)
    if ratio is None: raise ValueError('Formato inválido.')
    cw = min(w/zoom, h/zoom*ratio); ch = cw/ratio
    cw = max(2, int(cw)//2*2); ch = max(2, int(ch)//2*2)
    cx = number(s,'centerX',0.5,0,1); cy = number(s,'centerY',0.5,0,1)
    x = round(max(0, min(w-cw, w*cx-cw/2)))//2*2
    y = round(max(0, min(h-ch, h*cy-ch/2)))//2*2
    if zoom > 1 or fmt != 'original': f.append(f'crop={cw}:{ch}:{x}:{y}')
    exposure = number(s,'exposure',0,-2,2)
    contrast = number(s,'contrast',100,50,150)/100
    saturation = number(s,'saturation',100,0,180)/100
    if exposure: f.append(f'colorchannelmixer=rr={2**exposure}:gg={2**exposure}:bb={2**exposure}')
    f.append(f'eq=contrast={contrast}:saturation={saturation}')
    noise = number(s,'noise',0,0,100)
    if noise: f.append(f'hqdn3d={noise/20}:{noise/25}:{noise/15}:{noise/20}')
    sharp = number(s,'sharp',0,0,100)
    if sharp: f.append(f'unsharp=5:5:{sharp/75}:5:5:0')
    size = s.get('size','1080')
    if size not in ('720','1080','original'): raise ValueError('Resolución inválida.')
    limit = 720 if preview else (int(size) if size != 'original' else None)
    if limit:
        # Fit within the selected delivery canvas without distorting or padding.
        ow, oh = ((limit*16/9, limit) if ratio >= 1 else (limit, limit*16/9))
        f.append(f'scale={int(ow)//2*2}:{int(oh)//2*2}:force_original_aspect_ratio=decrease:force_divisible_by=2')
    else: f.append('scale=trunc(iw/2)*2:trunc(ih/2)*2')
    f += ['setsar=1', 'format=yuv420p']
    return ','.join(f)

def detect_asset(a):
    a.update(stage='Detectando rostros y matrículas',analysisProgress=0)
    try:
        if not autodetect or not autodetect.available():raise ValueError('Faltan modelos de detección automática en runtime/models.')
        a['detection']=autodetect.scan(a)
    except Exception as e:a['detection']=dict(status='error',error=str(e),masks=[])
    a.update(status='ready',stage='Listo')

def prepare(a):
    try:
        src = a['source']; dest = a['folder']/'preview.mp4'
        a['info'] = probe(src)
        vf = filters(a, {'format':'original','size':'720'}, True)
        run([FFMPEG,'-y','-v','error','-i',str(src),'-map','0:v:0','-map','0:a?', '-vf',vf,
             '-c:v','libx264','-preset','veryfast','-crf','23','-c:a','aac','-b:a','128k',
             '-movflags','+faststart',str(dest)], 600)
        try:
            count=10/a['info']['duration']
            run([FFMPEG,'-y','-v','error','-i',str(dest),'-vf',f'fps={count},scale=160:90:force_original_aspect_ratio=decrease,pad=160:90:(ow-iw)/2:(oh-ih)/2,tile=10x1','-frames:v','1',str(a['folder']/'strip.jpg')],60)
            if a['info']['audio']:run([FFMPEG,'-y','-v','error','-i',str(dest),'-filter_complex','[0:a]aformat=channel_layouts=mono,showwavespic=s=1400x70:colors=0xad8139','-frames:v','1',str(a['folder']/'wave.png')],60)
        except Exception:pass
        a.update(preview=dest)
        detect_asset(a)
        (a['folder']/'asset.json').write_text(json.dumps({'id':a['id'],'name':a['name'],'source':src.name,'info':a['info']}),encoding='utf-8')
    except Exception as e:
        a.update(status='error', error=str(e))
        a['source'].unlink(missing_ok=True)

def render(job, a, s):
    dest = a['folder']/(job['id']+'.mp4')
    proc = None
    try:
        vf = filters(a, s)
        fps = str(int(number(s,'fps',25,24,60)))
        args=[FFMPEG,'-y','-v','error','-i',str(a['source']),'-map','0:v:0']
        if s.get('audio',True): args += ['-map','0:a?']
        args += ['-vf',vf,'-r',fps,'-c:v','libx264','-preset','fast','-crf','19','-c:a','aac','-b:a','192k',
                 '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',
                 '-movflags','+faststart','-progress','pipe:1','-nostats',str(dest)]
        log = a['folder']/(job['id']+'.log')
        with log.open('wb') as err:
            proc = subprocess.Popen(args,stdout=subprocess.PIPE,stderr=err,creationflags=NO_WINDOW,cwd=ROOT)
            job['process']=proc
            if job.get('cancel'): proc.terminate()
            for line in iter(proc.stdout.readline,b''):
                if line.startswith(b'out_time_us='):
                    try: job['progress']=min(99,round(int(line.split(b'=')[1])/1e6/a['info']['duration']*100))
                    except ValueError: pass
            code=proc.wait()
        if job.get('cancel'): raise ValueError('Exportación cancelada.')
        if code: raise ValueError(log.read_text(encoding='utf-8',errors='replace')[-1500:])
        result=probe(dest)
        job.update(status='ready',progress=100,path=dest,result=result)
    except Exception as e:
        job.update(status='cancelled' if job.get('cancel') else 'error',error=str(e))
        dest.unlink(missing_ok=True)
    finally:
        job.pop('process',None)
        if proc and proc.poll() is None: proc.kill();proc.wait()
        RENDER_LOCK.release()

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*args): pass
    def json(self,data,status=200):
        body=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
    def file(self,path,download=False):
        size=path.stat().st_size;start,end=0,size-1;partial=False
        header=self.headers.get('Range','')
        if header:
            import re
            m=re.fullmatch(r'bytes=(\d*)-(\d*)',header)
            if not m: self.send_error(416);return
            if m[1]: start=int(m[1]);end=min(end,int(m[2])) if m[2] else end
            else: start=max(0,size-int(m[2] or 0))
            if start>end or start>=size:self.send_error(416);return
            partial=True
        self.send_response(206 if partial else 200)
        self.send_header('Content-Type',mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
        self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1))
        self.send_header('X-Content-Type-Options','nosniff')
        if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        if download:self.send_header('Content-Disposition','attachment; filename="FRAME_STUDIO_export.mp4"')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(start);left=end-start+1
            while left:
                chunk=f.read(min(left,256*1024))
                if not chunk:break
                self.wfile.write(chunk);left-=len(chunk)
    def do_GET(self):
        try:
            url=urlsplit(self.path);path=url.path
            if path=='/api/health':return self.json(dict(app='FRAME STUDIO',ready=bool(FFMPEG and FFPROBE),tracking=bool(tracking),autoDetection=bool(autodetect and autodetect.available()),token=TOKEN,maxDuration=120))
            if path.startswith('/api/track/'):
                j=TRACKS.get(path.rsplit('/',1)[1])
                if not j:return self.json({'error':'Seguimiento no encontrado.'},404)
                return self.json(j)
            if path.startswith('/api/asset/'):
                a=ASSETS.get(path.rsplit('/',1)[1])
                if not a:return self.json({'error':'Video no encontrado.'},404)
                return self.json({k:v for k,v in a.items() if k in ('id','name','status','info','error','detection','stage','analysisProgress')})
            if path.startswith('/api/job/'):
                j=JOBS.get(path.rsplit('/',1)[1])
                if not j:return self.json({'error':'Exportación no encontrada.'},404)
                return self.json({k:v for k,v in j.items() if k not in ('path','process')})
            if path.startswith('/media/'):
                a=ASSETS.get(path.rsplit('/',1)[1])
                if not a or a['status']!='ready':return self.json({'error':'Video no disponible.'},404)
                return self.file(a['preview'])
            if path.startswith('/strip/') or path.startswith('/wave/'):
                a=ASSETS.get(path.rsplit('/',1)[1]);name='strip.jpg' if path.startswith('/strip/') else 'wave.png'
                if not a or not (a['folder']/name).is_file():return self.json({'error':'Vista no disponible.'},404)
                return self.file(a['folder']/name)
            if path.startswith('/download/'):
                j=JOBS.get(path.rsplit('/',1)[1])
                if not j or j['status']!='ready':return self.json({'error':'Archivo no disponible.'},404)
                return self.file(j['path'],True)
            static={'/':'index.html','/app.js':'app.js','/style.css':'style.css'}
            if path in static:return self.file(ROOT/'web'/static[path])
            return self.json({'error':'No encontrado.'},404)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.json({'error':str(e)},400)
    def do_POST(self):
        try:
            origin=self.headers.get('Origin')
            if self.headers.get('X-Frame-Token')!=TOKEN or (origin and origin not in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}')):
                self.close_connection=True;return self.json({'error':'Solicitud local no autorizada.'},403)
            length=int(self.headers.get('Content-Length','0'))
            if length<=0 or length>MAX_UPLOAD:
                self.close_connection=True;return self.json({'error':'Archivo vacío o superior a 1 GB.'},413)
            path=urlsplit(self.path).path
            if path=='/api/upload':
                if not FFMPEG or not FFPROBE: raise ValueError('Falta FFmpeg. Ejecuta INICIAR.bat.')
                name=self.headers.get('X-File-Name','video.mp4')
                from urllib.parse import unquote
                name=Path(unquote(name)).name
                ext=Path(name).suffix.lower()
                if ext not in ('.mp4','.mov','.mkv','.webm','.avi','.mxf','.m4v'):raise ValueError('Formato no compatible.')
                uid=uuid.uuid4().hex;folder=DATA/uid;folder.mkdir();src=folder/('original'+ext)
                with src.open('wb') as f:
                    remaining=length
                    while remaining:
                        chunk=self.rfile.read(min(1024*1024,remaining))
                        if not chunk:raise ValueError('Carga interrumpida.')
                        f.write(chunk);remaining-=len(chunk)
                a=dict(id=uid,name=name,folder=folder,source=src,status='preparing');ASSETS[uid]=a
                POOL.submit(prepare,a);return self.json({'id':uid},202)
            if length>65536:raise ValueError('Solicitud demasiado grande.')
            s=json.loads(self.rfile.read(length))
            if path=='/api/detect':
                a=ASSETS.get(s.get('asset'))
                if not a or a['status']!='ready':raise ValueError('Carga un video y espera a que termine el análisis.')
                a.update(status='preparing',stage='Detectando rostros y matrículas',analysisProgress=0)
                POOL.submit(detect_asset,a);return self.json({'id':a['id']},202)
            if path=='/api/correction':
                a=ASSETS.get(s.get('asset'))
                if not a or a['status']!='ready':raise ValueError('Carga un video primero.')
                tid=s.get('track');record=load_track(a,{'track':tid})
                if not record:raise ValueError('La zona necesita un seguimiento antes de corregir un fotograma.')
                t=number(s,'time',0,0,a['info']['duration']);radius=number(s,'radius',.5,.015,5)
                box={key:number(s,key,0,0,1) for key in ('x','y','w','h')}
                if box['w']<=0 or box['h']<=0 or box['x']+box['w']>1.001 or box['y']+box['h']>1.001:raise ValueError('Zona fuera de la imagen.')
                original=record.setdefault('basePoints',record['points'])
                edits=[e for e in record.get('corrections',[]) if abs(e['t']-t)>.01]
                edits.append(dict(t=t,radius=radius,**box));edits.sort(key=lambda e:e['t'])
                if len(edits)>100:raise ValueError('Máximo 100 correcciones por zona.')
                times={p['t'] for p in original}
                for e in edits:
                    times.update([max(0,e['t']-e['radius']),e['t'],min(a['info']['duration'],e['t']+e['radius'])])
                points=[]
                for moment in sorted(times):
                    point=dict(tracking.at(original,moment));point['t']=moment
                    nearby=[e for e in edits if abs(e['t']-moment)<=e['radius']]
                    if nearby:
                        e=min(nearby,key=lambda e:abs(e['t']-moment));base=tracking.at(original,e['t'])
                        factor=max(0,1-abs(moment-e['t'])/e['radius'])
                        for key in ('x','y','w','h'):point[key]+=factor*(e[key]-base[key])
                        point['x']=max(0,min(.999,point['x']));point['y']=max(0,min(.999,point['y']))
                        point['w']=max(.001,min(1-point['x'],point['w']));point['h']=max(.001,min(1-point['y'],point['h']))
                    points.append(point)
                ranges=record.get('activeRanges')
                if ranges:
                    ranges.append([max(0,t-radius),min(a['info']['duration'],t+radius)])
                    merged=[]
                    for start,end in sorted(ranges):
                        if merged and start<=merged[-1][1]:merged[-1][1]=max(end,merged[-1][1])
                        else:merged.append([start,end])
                    record['activeRanges']=merged
                record.update(points=points,corrections=edits)
                (a['folder']/('track-'+tid+'.json')).write_text(json.dumps(record),encoding='utf-8')
                return self.json({k:v for k,v in record.items() if k!='basePoints'})
            if path=='/api/track':
                if not tracking:raise ValueError('Falta OpenCV en el motor local.')
                a=ASSETS.get(s.get('asset'))
                if not a or a['status']!='ready':raise ValueError('Carga un video primero.')
                m=s.get('mask',{})
                for key in ('x','y','w','h'):number(m,key,0,0,1)
                previous=load_track(a,m)
                if previous:m={**m,'_previous':previous}
                if any(j['status']=='tracking' for j in TRACKS.values()):return self.json({'error':'Espera a que termine el seguimiento actual.'},409)
                uid=uuid.uuid4().hex;j=dict(id=uid,status='tracking',progress=0,asset=a['id']);TRACKS[uid]=j
                POOL.submit(tracking.follow,j,a,m);return self.json({'id':uid},202)
            if path=='/api/preview':
                a=ASSETS.get(s.get('asset'))
                if not a or a['status']!='ready':raise ValueError('Carga un video primero.')
                t=number(s,'time',0,0,max(0,a['info']['duration']-.001))
                vf=filters(a,s,True)
                body=run([FFMPEG,'-v','error','-ss',str(t),'-i',str(a['source']),'-vf',vf,'-frames:v','1','-f','image2pipe','-vcodec','mjpeg','-q:v','3','pipe:1'],60)
                if not body:raise ValueError('No se pudo leer este fotograma.')
                self.send_response(200);self.send_header('Content-Type','image/jpeg');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
            if path=='/api/export':
                a=ASSETS.get(s.get('asset'))
                if not a or a['status']!='ready':raise ValueError('Carga un video primero.')
                filters(a,s)
                if not RENDER_LOCK.acquire(False):return self.json({'error':'Ya hay una exportación en curso.'},409)
                uid=uuid.uuid4().hex;j=dict(id=uid,status='rendering',progress=0);JOBS[uid]=j
                POOL.submit(render,j,a,s);return self.json({'id':uid},202)
            if path.startswith('/api/cancel/'):
                j=JOBS.get(path.rsplit('/',1)[1])
                if not j:raise ValueError('Exportación no encontrada.')
                if j['status']=='rendering':
                    j['cancel']=True
                    proc=j.get('process')
                    if proc and proc.poll() is None:proc.terminate()
                return self.json({'ok':True})
            return self.json({'error':'No encontrado.'},404)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:
            self.close_connection=True;self.json({'error':str(e)},400)

def restore():
    for p in DATA.glob('*/asset.json'):
        try:
            meta=json.loads(p.read_text(encoding='utf-8'));folder=p.parent
            if not (folder/meta['source']).is_file() or not (folder/'preview.mp4').is_file():continue
            a=dict(id=meta['id'],name=meta['name'],info=meta['info'],folder=folder,source=folder/meta['source'],preview=folder/'preview.mp4',status='ready')
            if (folder/'detection.json').is_file():a['detection']=json.loads((folder/'detection.json').read_text(encoding='utf-8'))
            ASSETS[meta['id']]=a
        except (ValueError,KeyError,OSError):pass

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8010);parser.add_argument('--no-browser',action='store_true');args=parser.parse_args()
    restore()
    try: server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    except OSError:
        print(f'El puerto {args.port} está ocupado. Si FRAME STUDIO ya está abierto, usa http://127.0.0.1:{args.port}');raise SystemExit(1)
    print(f'FRAME STUDIO listo: http://127.0.0.1:{args.port}',flush=True)
    if not args.no_browser:webbrowser.open(f'http://127.0.0.1:{args.port}')
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        server.server_close()
        for j in JOBS.values():
            proc=j.get('process')
            if proc and proc.poll() is None:j['cancel']=True;proc.terminate()
