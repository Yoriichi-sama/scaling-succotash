"""CPU screening for WAN clips. Not a semantic/3D architectural verifier.
Thresholds are provisional; calibrate using labelled real architectural clips.
"""
import math
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageOps

REVISION = 'wan-screen-v1'
POLICY = dict(min_tracks=24, min_inlier_ratio=.65, min_coverage_cells=5,
              min_displacement=.009, max_displacement=.30, min_motion_cells=5,
              max_opening_mae=.12, max_seam_mae=.055, max_step=.055,
              max_p95_residual=.035, max_reverse_fraction=.45)


def prepare_image(source, destination, max_pixels=832*480):
    """Fit full image to a multiple-of-32 canvas; never crop or stretch.
    Small edge padding avoids black bars. Extreme aspect ratios need review.
    """
    with Image.open(source) as raw:
        if raw.width * raw.height > 40_000_000:
            raise ValueError('Source image exceeds 40 megapixels')
        im = ImageOps.exif_transpose(raw).convert('RGBA')
    w,h = im.size
    if min(w,h)<128 or not .25 <= w/h <= 4:
        raise ValueError('Source must be at least 128 px on both axes and aspect ratio between 1:4 and 4:1')
    bg=Image.new('RGBA',im.size,(255,255,255,255)); bg.alpha_composite(im); im=bg.convert('RGB')
    scale=min(math.sqrt(max_pixels/(w*h)), 1024/max(w,h))
    # Floor canvas dimensions before fitting so the pixel budget is respected.
    cw=max(32,int(w*scale)//32*32); ch=max(32,int(h*scale)//32*32)
    fit=min(cw/w,ch/h)
    nw=max(1,round(w*fit)); nh=max(1,round(h*fit))
    im=im.resize((nw,nh),Image.Resampling.LANCZOS)
    arr=np.asarray(im); x=(cw-nw)//2; y=(ch-nh)//2
    arr=np.pad(arr,((y,ch-nh-y),(x,cw-nw-x),(0,0)),mode='edge')
    destination=Path(destination); destination.parent.mkdir(parents=True,exist_ok=True)
    part=destination.with_suffix('.part.png'); Image.fromarray(arr).save(part); part.replace(destination)
    return {'width':cw,'height':ch,'original_size':[w,h],'content_box':[x,y,nw,nh],
            'padding_fraction':1-nw*nh/(cw*ch),'method':'aspect-fit-edge-pad-v1'}


def _samples(path, count=17):
    cap=cv2.VideoCapture(str(path))
    try:
        n=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if n<2 or n>10000: raise ValueError('Invalid frame count for screening')
        indices=np.unique(np.linspace(0,n-1,min(n,count)).round().astype(int))
        frames=[]
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES,int(idx)); ok,frame=cap.read()
            if not ok: raise ValueError(f'Cannot decode frame {idx}')
            h,w=frame.shape[:2]; s=min(1,640/max(w,h))
            frames.append(cv2.resize(frame,(round(w*s),round(h*s)),interpolation=cv2.INTER_AREA))
        return frames
    finally: cap.release()


def _mae(a,b):
    if a.shape!=b.shape: return 1.0
    return float(np.abs(a.astype(np.float32)-b.astype(np.float32)).mean()/255)


def opening_and_seam(left,right,source=None):
    a=_samples(left,2)[0]; b=_samples(right,2)[0]
    seam=_mae(a,b); reasons=[]
    if seam>POLICY['max_seam_mae']: reasons.append('independent center frames disagree')
    report={'center_mae':seam}
    if source is not None:
        with Image.open(source) as im:
            ref=cv2.cvtColor(np.asarray(im.convert('RGB')),cv2.COLOR_RGB2BGR)
        ref=cv2.resize(ref,(a.shape[1],a.shape[0]),interpolation=cv2.INTER_AREA)
        report.update(left_opening_mae=_mae(a,ref),right_opening_mae=_mae(b,ref))
        if max(report['left_opening_mae'],report['right_opening_mae'])>POLICY['max_opening_mae']:
            reasons.append('opening frame differs from selected image')
    return {**report,'status':'FAILED' if reasons else 'PASSED','reasons':reasons}


def assess_camera_motion(path, direction=None):
    """Track central distributed features across the clip; reject static/local motion.
    Image-space motion sign is diagnostic only: a centered orbit can have mixed flow.
    """
    reasons=[]
    try:
        frames=_samples(path)
        gray=[cv2.cvtColor(f,cv2.COLOR_BGR2GRAY) for f in frames]
        h,w=gray[0].shape; diag=math.hypot(w,h)
        mask=np.zeros((h,w),np.uint8); mask[int(.12*h):int(.88*h),int(.16*w):int(.84*w)]=255
        points=cv2.goodFeaturesToTrack(gray[0],maxCorners=650,qualityLevel=.008,minDistance=4,mask=mask)
        if points is None or len(points)<POLICY['min_tracks']:
            return {'status':'FAILED','reasons':['insufficient central texture for motion screening'],'revision':REVISION}
        start=points.reshape(-1,2); live=start.copy(); valid=np.ones(len(start),bool)
        positions=[live.copy()]
        for a,b in zip(gray,gray[1:]):
            nxt,ok,_=cv2.calcOpticalFlowPyrLK(a,b,live.reshape(-1,1,2),None,winSize=(21,21),maxLevel=3)
            if nxt is None: raise ValueError('feature tracking failed')
            back,back_ok,_=cv2.calcOpticalFlowPyrLK(b,a,nxt,None,winSize=(21,21),maxLevel=3)
            if back is None: raise ValueError('reverse feature tracking failed')
            new=nxt.reshape(-1,2); valid &= (ok.ravel()>0)&(back_ok.ravel()>0)&(np.linalg.norm(back.reshape(-1,2)-live,axis=1)<1.5)&np.isfinite(new).all(axis=1)
            live=np.where(np.isfinite(new),new,live); positions.append(live.copy())
        p,q=start[valid],live[valid]
        if len(p)<POLICY['min_tracks']: return {'status':'FAILED','reasons':['insufficient persistent features'],'revision':REVISION,'tracks':int(len(p))}
        matrix,inliers=cv2.estimateAffinePartial2D(p,q,method=cv2.RANSAC,ransacReprojThreshold=max(1.5,.008*diag))
        if matrix is None or inliers is None: raise ValueError('no robust global transform')
        inside=inliers.ravel().astype(bool); ratio=float(inside.mean()); p2,q2=p[inside],q[inside]
        if len(p2)<3: raise ValueError('insufficient transform inliers')
        cell=lambda xy: np.clip((xy/[w,h]*[4,3]).astype(int),0,[3,2])
        coverage=len(np.unique(cell(p2),axis=0))
        movement=np.linalg.norm(q2-p2,axis=1)/diag
        motion_cells=len(np.unique(cell(p2[movement>=POLICY['min_displacement']]),axis=0))
        predicted=p@matrix[:,:2].T+matrix[:,2]; residual=float(np.quantile(np.linalg.norm(q-predicted,axis=1)/diag,.95))
        displacement=float(np.median(movement)); dx=float(np.median(q2[:,0]-p2[:,0])/w)
        series=np.stack(positions)[:,valid][:,inside]
        steps=np.median(np.linalg.norm(np.diff(series,axis=0),axis=2),axis=1)/diag
        # Compare successive motion to the net per-feature motion; flag backtracking.
        vectors=np.diff(series,axis=0); net=series[-1]-series[0]
        progress=np.median(np.sum(vectors*net[None,:,:],axis=2),axis=1)
        reverse_fraction=float(np.mean(progress<-.25))
        checks=[(ratio<POLICY['min_inlier_ratio'],'incoherent global transform'),(coverage<POLICY['min_coverage_cells'],'poor spatial feature coverage'),
                (displacement<POLICY['min_displacement'] or motion_cells<POLICY['min_motion_cells'],'static or localized motion'),
                (displacement>POLICY['max_displacement'],'excessive displacement'),(float(steps.max())>POLICY['max_step'],'abrupt motion or cut'),
                (residual>POLICY['max_p95_residual'],'large nonrigid residual'),(reverse_fraction>POLICY['max_reverse_fraction'],'outward motion backtracks')]
        reasons=[msg for failed,msg in checks if failed]
        return {'status':'FAILED' if reasons else 'PASSED','revision':REVISION,'reasons':reasons,'tracks':int(len(p)),
                'inlier_ratio':ratio,'coverage_cells':coverage,'motion_cells':motion_cells,'displacement':displacement,
                'image_dx':dx,'requested_direction':direction,'max_sample_step':float(steps.max()),'p95_residual':residual,
                'reverse_fraction':reverse_fraction,'semantic_geometry':'UNVERIFIED','material_identity':'UNVERIFIED',
                'camera_pose_direction':'UNVERIFIED'}
    except (ValueError,cv2.error,OverflowError) as exc:
        return {'status':'FAILED','revision':REVISION,'reasons':[str(exc)]}


def final_screen(path, leg_frames):
    """Sample final boundaries; check for central jump or endpoint mismatch."""
    frames=_samples(path,5)
    if len(frames)!=5: return {'status':'FAILED','reasons':['missing final boundary frames']}
    center=max(_mae(frames[0],frames[2]),_mae(frames[0],frames[4]))
    separation=_mae(frames[1],frames[3]); reasons=[]
    if center>POLICY['max_seam_mae']: reasons.append('final center discontinuity')
    if separation<.012: reasons.append('left and right endpoints visually indistinguishable')
    return {'status':'FAILED' if reasons else 'PASSED','reasons':reasons,'center_mae':center,'endpoint_mae':separation}
