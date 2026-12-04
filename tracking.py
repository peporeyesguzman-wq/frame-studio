"""Local CSRT tracking of user-selected regions, with explicit loss reporting."""
import json, math
from pathlib import Path
import cv2

cv2.setNumThreads(2)

def at(points,t):
    if t<=points[0]['t']:return points[0]
    if t>=points[-1]['t']:return points[-1]
    import bisect
    i=bisect.bisect_right([p['t'] for p in points],t)-1
    a,b=points[i],points[i+1];mix=(t-a['t'])/max(.001,b['t']-a['t'])
    return {**a,**{k:a[k]+(b[k]-a[k])*mix for k in ('x','y','w','h')}}

def follow(job,asset,mask):
    cap=cv2.VideoCapture(str(asset['preview']))
    try:
        fps=cap.get(cv2.CAP_PROP_FPS) or 25
        start=float(mask.get('time',0));duration=asset['info']['duration']
        if not math.isfinite(start) or not 0<=start<duration:raise ValueError('Tiempo inicial inválido.')
        cap.set(cv2.CAP_PROP_POS_MSEC,start*1000)
        ok,frame=cap.read()
        if not ok:raise ValueError('No se pudo leer el fotograma inicial.')
        original_h,original_w=frame.shape[:2];scale=min(1,640/original_w)
        w,h=round(original_w*scale),round(original_h*scale)
        frame=cv2.resize(frame,(w,h))
        box=tuple(int(float(mask[k])*dim) for k,dim in zip(('x','y','w','h'),(w,h,w,h)))
        x,y,bw,bh=box
        if bw<8 or bh<8 or x<0 or y<0 or x+bw>w or y+bh>h:raise ValueError('Dibuja una zona de al menos 8 píxeles dentro de la imagen.')
        tracker=cv2.TrackerCSRT_create();tracker.init(frame,box)
        template=cv2.cvtColor(frame[y:y+bh,x:x+bw],cv2.COLOR_BGR2GRAY)
        previous=mask.get('_previous')
        points=[p for p in previous['points'] if p['t']<start] if previous else []
        lost=[[a,min(b,start)] for a,b in previous['lost'] if a<start] if previous else []
        last=box;step=max(1,round(fps/10));index=0
        if start>.05 and not previous:lost.append([0,round(start,3)])
        lost_start=None
        def point(t,box,good):
            x,y,bw,bh=box
            pad=.12
            left=max(0,(x-bw*pad)/w);top=max(0,(y-bh*pad)/h)
            right=min(1,(x+bw*(1+pad))/w);bottom=min(1,(y+bh*(1+pad))/h)
            return dict(t=round(t,4),x=left,y=top,w=right-left,h=bottom-top,ok=bool(good))
        points.append(point(start,box,True))
        while True:
            if job.get('cancel'):raise ValueError('Seguimiento cancelado.')
            ok,frame=cap.read()
            if not ok:break
            index+=1
            if index%step:continue
            t=min(duration,start+index/fps);frame=cv2.resize(frame,(w,h))
            success,box=tracker.update(frame)
            if success:
                bx,by,bw2,bh2=box
                success=bool(bw2>=4 and bh2>=4 and bx>=0 and by>=0 and bx+bw2<=w and by+bh2<=h)
            if not success:
                # Reacquire only with a strong template match; low confidence stays flagged.
                gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
                match=cv2.matchTemplate(gray,template,cv2.TM_CCOEFF_NORMED)
                _,score,_,location=cv2.minMaxLoc(match)
                if score>=.85:
                    box=(*location,bw,bh);tracker=cv2.TrackerCSRT_create();tracker.init(frame,box);success=True
            if success:
                last=box
                if lost_start is not None:lost.append([round(lost_start,3),round(t,3)]);lost_start=None
            elif lost_start is None:lost_start=t
            points.append(point(t,last,success))
            job['progress']=min(99,round((t-start)/max(.01,duration-start)*100))
        if lost_start is not None:lost.append([round(lost_start,3),round(duration,3)])
        if points[-1]['t']<duration:points.append({**points[-1],'t':duration})
        result=dict(id=job['id'],asset=asset['id'],points=points,lost=lost,start=start,method='CSRT',status='ready')
        dest=asset['folder']/('track-'+job['id']+'.json');dest.write_text(json.dumps(result),encoding='utf-8')
        job.update(status='ready',progress=100,points=points,lost=lost,method='CSRT')
    except Exception as e:job.update(status='cancelled' if job.get('cancel') else 'error',error=str(e))
    finally:cap.release()
