"""Offline YuNet face and YOLOX plate detection with periodic re-detection."""
from pathlib import Path
import cv2, numpy as np, json, uuid, math

MODELS=Path(__file__).resolve().parent/'runtime'/'models'
FACE=MODELS/'face_detection_yunet_2023mar.onnx'
PLATE=MODELS/'plate_yolox_tiny_640.onnx'
MAX_ZONES=36

def available():return FACE.is_file() and PLATE.is_file()

def overlap(a,b):
    x=max(a[0],b[0]);y=max(a[1],b[1]);r=min(a[0]+a[2],b[0]+b[2]);bottom=min(a[1]+a[3],b[1]+b[3])
    intersection=max(0,r-x)*max(0,bottom-y)
    return intersection/max(1,a[2]*a[3]+b[2]*b[3]-intersection)

class Detector:
    def __init__(self):
        if not available():raise ValueError('Faltan los modelos de detección automática.')
        self.face=cv2.FaceDetectorYN.create(str(FACE),'',(640,640),.60,.3,5000)
        self.plate=cv2.dnn.readNetFromONNX(str(PLATE))
    def detect(self,frame):
        h,w=frame.shape[:2];results=[]
        self.face.setInputSize((w,h));_,faces=self.face.detect(frame)
        if faces is not None:
            for row in faces:
                x,y,bw,bh=map(float,row[:4]);x=max(0,x);y=max(0,y);bw=min(w-x,bw);bh=min(h-y,bh)
                if bw>=8 and bh>=8:results.append(dict(kind='face',box=(x,y,bw,bh),score=float(row[-1])))
        scale=min(640/w,640/h);nw,nh=round(w*scale),round(h*scale);px,py=(640-nw)//2,(640-nh)//2
        padded=np.full((640,640,3),114,np.uint8)
        padded[py:py+nh,px:px+nw]=cv2.cvtColor(cv2.resize(frame,(nw,nh)),cv2.COLOR_BGR2RGB)
        self.plate.setInput(np.ascontiguousarray(padded.transpose(2,0,1)[None],dtype=np.float32))
        output=self.plate.forward()[0];scores=output[:,4]*output[:,5]
        boxes=[];confidence=[]
        for row,score in zip(output[scores>=.28],scores[scores>=.28]):
            cx,cy,bw,bh=map(float,row[:4]);x=max(0,(cx-bw/2-px)/scale);y=max(0,(cy-bh/2-py)/scale)
            right=min(w,(cx+bw/2-px)/scale);bottom=min(h,(cy+bh/2-py)/scale)
            if right-x>=6 and bottom-y>=4:boxes.append((x,y,right-x,bottom-y));confidence.append(float(score))
        if boxes:
            for index in np.asarray(cv2.dnn.NMSBoxes(boxes,confidence,.28,.45)).reshape(-1):
                results.append(dict(kind='plate',box=boxes[int(index)],score=confidence[int(index)]))
        return sorted(results,key=lambda r:r['score'],reverse=True)

def scan(asset):
    """Analyze throughout the clip; return actual motion paths ready for export."""
    engine=Detector();cap=cv2.VideoCapture(str(asset['preview']))
    zones=[];active=[];overflow=False;frame_index=0
    fps=cap.get(cv2.CAP_PROP_FPS) or 25;duration=asset['info']['duration']
    # Examine every decoded frame, including late arrivals and brief appearances.
    sample_step=1;detect_step=1
    last_detect=-detect_step
    def make_tracker(frame,box):
        x,y,bw,bh=box;h,w=frame.shape[:2]
        rx=max(0,min(w-8,int(x)));ry=max(0,min(h-8,int(y)))
        roi=(rx,ry,max(8,min(w-rx,int(bw))),max(8,min(h-ry,int(bh))))
        tracker=cv2.TrackerKCF_create();tracker.init(frame,roi);return tracker
    def add_point(z,t,box,confirmed):
        x,y,bw,bh=box;pad=.18 if z['kind']=='face' else .15
        left=max(0,(x-bw*pad)/w);top=max(0,(y-bh*pad)/h)
        right=min(1,(x+bw*(1+pad))/w);bottom=min(1,(y+bh*(1+pad))/h)
        p=dict(t=round(t,4),x=left,y=top,w=right-left,h=bottom-top,ok=bool(confirmed))
        if z['points'] and abs(z['points'][-1]['t']-t)<.001:z['points'][-1]=p
        else:z['points'].append(p)
        if confirmed:z['last_good']=t
    try:
        while True:
            ok,frame=cap.read()
            if not ok:break
            index=frame_index;frame_index+=1
            if index%sample_step:continue
            t=min(duration,index/fps);ih,iw=frame.shape[:2];factor=min(1,960/iw)
            w,h=round(iw*factor),round(ih*factor);frame=cv2.resize(frame,(w,h))
            for z in list(active):
                success,box=z['tracker'].update(frame)
                if success and box[2]>=4 and box[3]>=4:
                    x,y,bw,bh=box;success=x>=0 and y>=0 and x+bw<=w and y+bh<=h
                if success:z['box']=box
                add_point(z,t,z['box'],success)
                z['tracking_ok']=bool(success)
            if index-last_detect>=detect_step:
                detections=engine.detect(frame);last_detect=index;used=set()
                for d in detections:
                    candidates=[z for z in active if z['id'] not in used and z['kind']==d['kind']]
                    match=max(candidates,key=lambda z:overlap(z['box'],d['box']),default=None)
                    if match and overlap(match['box'],d['box'])<.15:match=None
                    if match is None:
                        if len(zones)>=MAX_ZONES:overflow=True;continue
                        match=dict(id=uuid.uuid4().hex,kind=d['kind'],box=d['box'],score=d['score'],start=t,last_good=t,last_detection=t,points=[],tracking_ok=True)
                        zones.append(match);active.append(match)
                    used.add(match['id']);match['box']=d['box'];match['score']=max(match['score'],d['score']);match['last_detection']=t
                    if 'tracker' not in match or t-match.get('last_reset',-1)>.4:
                        match['tracker']=make_tracker(frame,d['box']);match['last_reset']=t
                    match['tracking_ok']=True
                    add_point(match,t,d['box'],True)
            for z in list(active):
                # A detector correction prevents sustained tracker drift. A missed
                # detection is held briefly; unresolved spans are explicitly flagged.
                if not z['tracking_ok'] and t-z['last_detection']>.9:
                    z['end']=min(duration,t+.1);active.remove(z)
            asset['analysisProgress']=min(99,round(t/duration*100));asset['stage']='Detectando rostros y matrículas'
        for z in active:z['end']=duration
        masks=[];face_count=plate_count=0
        for z in zones:
            if not z['points']:continue
            end=z.get('end',duration);points=z['points']
            if points[-1]['t']<end:points.append({**points[-1],'t':end})
            gaps=[];gap=None
            for p in points:
                if not p['ok'] and gap is None:gap=p['t']
                if p['ok'] and gap is not None:
                    if p['t']-gap>=.25:gaps.append([gap,p['t']])
                    gap=None
            if gap is not None and end-gap>=.25:gaps.append([gap,end])
            ranges=[[max(0,z['start']-.12),end]]
            track=dict(id=z['id'],asset=asset['id'],points=points,lost=gaps,start=z['start'],method='Detection + KCF',activeRanges=ranges,status='ready')
            (asset['folder']/('track-'+z['id']+'.json')).write_text(json.dumps(track),encoding='utf-8')
            masks.append({**{k:points[0][k] for k in ('x','y','w','h')},'kind':z['kind'],'track':z['id'],'points':points,'lost':gaps,'activeRanges':ranges,'automatic':True,'score':round(z['score'],3),'time':z['start']})
            if z['kind']=='face':face_count+=1
            else:plate_count+=1
        result=dict(status='ready',faces=face_count,plates=plate_count,masks=masks,overflow=overflow,scannedDuration=duration,modelFaces='YuNet',modelPlates='YOLOX-tiny')
        (asset['folder']/'detection.json').write_text(json.dumps(result),encoding='utf-8')
        asset['analysisProgress']=100
        return result
    finally:cap.release()
