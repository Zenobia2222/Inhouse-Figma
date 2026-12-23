"""Shortlist shared sources by visual evidence before sending a compact contact sheet."""
from __future__ import annotations
from functools import lru_cache
import io,logging,re
import cv2
import numpy as np
from PIL import Image

from app.storage import get_nas_element_image_variant_path
from app.matching.source_match import unique_assets

log=logging.getLogger(__name__)


@lru_cache(maxsize=256)
def _describe(path,mtime_ns):
    # Descriptors are scoped to the actual asset path and mtime. No reference data is retained.
    with Image.open(path) as im:
        im.thumbnail((320,320))
        rgba=np.array(im.convert("RGBA"))
    if min(rgba.shape[:2])<8:
        return None,None,False
    a=rgba[:,:,3:4].astype(np.float32)/255
    pixels=rgba[:,:,:3]
    active=pixels[rgba[:,:,3]>40]
    sparse=bool(.015<float(a.mean())<.38 and np.mean(a>.95)<.15)
    if not active.size:
        return None,None,False
    gray=cv2.cvtColor((pixels*a+40*(1-a)).astype('uint8'),cv2.COLOR_RGB2GRAY)
    pts,desc=cv2.SIFT_create(150,contrastThreshold=.018).detectAndCompute(gray,None)
    # A compact color signature helps keep small glyphs and lights that have too few keypoints.
    colors=(active.astype(np.int32)//32)@np.array([64,8,1])
    hist=np.bincount(colors,minlength=512).astype('float32')
    hist/=hist.sum()
    return desc,hist,sparse


def shortlist(png,catalog):
    """Ranking affects visibility in the model's catalog, never binds an element by itself."""
    candidates=list(unique_assets(catalog or []))
    if len(candidates)<=24:
        return candidates
    try:
        with Image.open(io.BytesIO(png)) as im:
            im.thumbnail((1440,1440))
            rgb=np.asarray(im.convert('RGB'))
        ref=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
        _,scene=cv2.SIFT_create(2300,contrastThreshold=.02).detectAndCompute(ref,None)
        lut=(rgb.astype(np.int32)//32)@np.array([64,8,1])
        colors=np.bincount(lut.ravel(),minlength=512)
        common=np.minimum(1,colors/max(4,ref.size*.00008))
        matcher=cv2.BFMatcher()
        ranking=[]
        for el in candidates:
            h=el.get('image_hash') or ''
            weight=0.
            if re.fullmatch('[0-9a-f]{64}',h):
                try:
                    path=get_nas_element_image_variant_path(h,'thumb')
                    if path.suffix.lower()!='.svg':
                        desc,hist,sparse=_describe(path,path.stat().st_mtime_ns)
                        if hist is not None:
                            overlap=float(common@hist)
                            weight=overlap+(.65 if sparse and overlap>.35 else 0.)
                        if desc is not None and scene is not None and len(scene)>=2:
                            pairs=matcher.knnMatch(desc,scene,k=2)
                            votes=len({a.trainIdx for a,b in pairs if a.distance < .74*b.distance})
                            weight+=min(votes/4,4)
                except (OSError,ValueError,cv2.error):
                    log.debug("Asset unavailable for ranking",exc_info=True)
            ranking.append((-weight,h,str(el.get('id','')),el))
        return [a[-1] for a in sorted(ranking,key=lambda x:x[:3])[:60]]
    except (OSError,ValueError,cv2.error):
        log.warning("Visual ranking unavailable",exc_info=True)
        return candidates[:60]
