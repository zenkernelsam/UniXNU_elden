"""Reconstruct session-bound GOP readbacks only after all rows and CRC32 match."""
import argparse,base64,hashlib,json,re,struct,zlib
from pathlib import Path
from PIL import Image

# v94 and later retain up to twelve previews, including five after input.
# This bounds IDs only; session, complete rows and CRC still qualify each image.
MAX_PREVIEW_ID=12

def _decode_segment(data,session,max_preview_id=MAX_PREVIEW_ID):
    frames={}
    # Status responses use a separate USB reply path and may land between two
    # chunks of a log row. Remove only the complete, session-bound control frame;
    # joined pixel bytes must still satisfy every row length and the whole CRC.
    text=data.decode('ascii',errors='replace')
    status=r'\r?\nELDEN STATUS v1 session='+re.escape(session)+r'(?: [a-z_]+=[a-z0-9-]+)+\r?\n'
    text=re.sub(status,'',text)
    # Explicit command acknowledgements share the same reply endpoint and
    # can also split a pixel row. Remove only complete matching-session ACKs;
    # row extents and the complete image CRC still have to validate.
    ack=r'\r?\nELDEN ACK (?:HOME|TAP_SETTINGS|SWIPE_UP|TAP|SWIPE|FRAME|FRAME_HD|FRAME_ROI|FASTBOOT|CHARGE) session='+re.escape(session)+r'[^\r\n]*\r?\n'
    text=re.sub(ack,'',text)
    err_reply=r'\r?\nELDEN ERR [^\r\n]+\r?\n'
    text=re.sub(err_reply,'',text)
    if not text.endswith('\n'):
        text=text.rsplit('\n',1)[0] if '\n' in text else ''
    for line in text.splitlines():
        m=re.fullmatch(r'ELDEN_FRAME_BEGIN session=([0-9a-f]{16}) id=(\d+) source=(\d+) width=238 height=380 format=rgb565le',line)
        if m:
            token,ident,source=m.groups();ident=int(ident)
            if token!=session:raise ValueError('Preview session mismatch')
            if not 1<=ident<=max_preview_id or ident in frames:raise ValueError('Duplicate or unexpected frame')
            frames[ident]=dict(session=token,source_frame=int(source),rows={},end=None)
            continue
        m=re.fullmatch(r'ELDEN_FRAME_ROW id=(\d+) y=(\d+) hex=([0-9a-f]+)',line)
        if m:
            ident,y,hexdata=m.groups();ident=int(ident);y=int(y)
            if ident not in frames or not 0<=y<380:raise ValueError('Row without frame or invalid coordinate')
            f=frames[ident]
            if y in f['rows'] or f['end'] is not None:raise ValueError('Duplicate or late row')
            row=bytes.fromhex(hexdata)
            if len(row)!=476:raise ValueError('Invalid row width')
            f['rows'][y]=row;continue
        m=re.fullmatch(r'ELDEN_FRAME_END id=(\d+) crc32=([0-9a-f]{8}) bytes=180880',line)
        if m:
            ident,crc=m.groups();ident=int(ident)
            if ident not in frames or frames[ident]['end'] is not None:raise ValueError('Unexpected trailer')
            frames[ident]['end']=int(crc,16)
    output=[]
    for ident,f in sorted(frames.items()):
        if f['end'] is None or len(f['rows'])!=380:
            continue # A live capture may not have reached its trailer yet.
        raw=b''.join(f['rows'][y] for y in range(380))
        if zlib.crc32(raw)!=f['end']:raise ValueError('Preview CRC32 mismatch')
        output.append((ident,f,raw))
    return output

def decode(data,session,discontinuities=(),max_preview_id=MAX_PREVIEW_ID):
    offsets=list(discontinuities)
    if any(type(x) is not int or x<0 or x>len(data) for x in offsets) or offsets!=sorted(offsets):
        raise ValueError('Invalid capture discontinuities')
    if not offsets:return _decode_segment(data,session,max_preview_id=max_preview_id)
    boundaries=[0,*sorted(set(offsets)),len(data)];result=[];seen=set()
    for i,(start,end) in enumerate(zip(boundaries,boundaries[1:])):
        part=data[start:end]
        if i:
            # Never join a lost USB fragment to another row/header. A frame
            # must begin and finish within one continuous transport segment.
            begin=re.search(rb'(?m)^ELDEN_FRAME_BEGIN ',part)
            if begin is None:continue
            part=part[begin.start():]
        for frame in _decode_segment(part,session,max_preview_id=max_preview_id):
            if frame[0] in seen:raise ValueError('Repeated frame across transport segments')
            seen.add(frame[0]);result.append(frame)
    return result

def _rle16_decode(comp, expected_bytes):
    out=bytearray()
    i=0; n=len(comp)
    while i<n:
        c=comp[i]; i+=1
        if c>=0x80:
            run=(c&0x7f)+2
            if i+2>n: raise ValueError('Truncated RLE16 run')
            px=comp[i:i+2]; i+=2
            out.extend(px*run)
        else:
            cnt=(c&0x7f)+1
            need=cnt*2
            if i+need>n: raise ValueError('Truncated RLE16 literal')
            out.extend(comp[i:i+need]); i+=need
    if len(out)!=expected_bytes:
        raise ValueError(f'RLE16 decoded size {len(out)} != expected {expected_bytes}')
    return bytes(out)

def _decode_v2_segment(data, session, max_preview_id=MAX_PREVIEW_ID):
    frames={}
    text=data.decode('ascii',errors='replace')
    status=r'\r?\nELDEN STATUS v1 session='+re.escape(session)+r'(?: [a-z_]+=[a-z0-9-]+)+\r?\n'
    text=re.sub(status,'',text)
    ack=r'\r?\nELDEN ACK (?:HOME|TAP_SETTINGS|SWIPE_UP|TAP|SWIPE|FRAME|FRAME_HD|FRAME_ROI|FASTBOOT|CHARGE) session='+re.escape(session)+r'[^\r\n]*\r?\n'
    text=re.sub(ack,'',text)
    err_reply=r'\r?\nELDEN ERR [^\r\n]+\r?\n'
    text=re.sub(err_reply,'',text)
    if not text.endswith('\n'):
        text=text.rsplit('\n',1)[0] if '\n' in text else ''
    for line in text.splitlines():
        m=re.fullmatch(r'ELDEN_FRAME2_BEGIN session=([0-9a-f]{16}) id=(\d+) source=(\d+) mode=(hd|roi) x=(\d+) y=(\d+) width=(\d+) height=(\d+) scale=(\d+) format=rgb565le codec=rle16b64',line)
        if m:
            token,ident,source,mode,x,y,w,h,scale=m.groups()
            ident=int(ident)
            if token!=session: raise ValueError('Preview2 session mismatch')
            if not 1<=ident<=max_preview_id or ident in frames: raise ValueError('Duplicate or unexpected frame2')
            frames[ident]=dict(session=token,source_frame=int(source),mode=mode,x=int(x),y=int(y),width=int(w),height=int(h),scale=int(scale),chunks={},end=None)
            continue
        m=re.fullmatch(r'ELDEN_FRAME2_CHUNK id=(\d+) seq=(\d+) b64=([A-Za-z0-9+/=]+)',line)
        if m:
            ident,seq,b64=m.groups(); ident=int(ident); seq=int(seq)
            if ident not in frames: raise ValueError('Chunk without frame2')
            f=frames[ident]
            if seq in f['chunks'] or f['end'] is not None: raise ValueError('Duplicate or late frame2 chunk')
            f['chunks'][seq]=base64.b64decode(b64,validate=True)
            continue
        m=re.fullmatch(r'ELDEN_FRAME2_END id=(\d+) seqs=(\d+) raw_bytes=(\d+) raw_crc32=([0-9a-f]{8}) comp_bytes=(\d+) comp_crc32=([0-9a-f]{8})',line)
        if m:
            ident,seqs,raw_b,raw_crc,comp_b,comp_crc=m.groups(); ident=int(ident)
            if ident not in frames or frames[ident]['end'] is not None: raise ValueError('Unexpected frame2 trailer')
            frames[ident]['end']=dict(seqs=int(seqs),raw_bytes=int(raw_b),raw_crc32=int(raw_crc,16),comp_bytes=int(comp_b),comp_crc32=int(comp_crc,16))
    output=[]
    for ident,f in sorted(frames.items()):
        if f['end'] is None: continue
        end=f['end']
        if len(f['chunks'])!=end['seqs'] or any(s not in f['chunks'] for s in range(end['seqs'])):
            raise ValueError(f'Missing frame2 chunks for id={ident}')
        comp=b''.join(f['chunks'][s] for s in range(end['seqs']))
        if len(comp)!=end['comp_bytes'] or (zlib.crc32(comp)&0xffffffff)!=end['comp_crc32']:
            raise ValueError(f'Frame2 comp CRC32/size mismatch for id={ident}')
        expected_raw=f['width']*f['height']*2
        if expected_raw!=end['raw_bytes']:
            raise ValueError(f'Frame2 raw_bytes mismatch for id={ident}')
        raw=_rle16_decode(comp,expected_raw)
        if (zlib.crc32(raw)&0xffffffff)!=end['raw_crc32']:
            raise ValueError(f'Frame2 raw CRC32 mismatch for id={ident}')
        output.append((ident,f,raw))
    return output

def decode_v2(data,session,discontinuities=(),max_preview_id=MAX_PREVIEW_ID):
    offsets=list(discontinuities)
    if any(type(x) is not int or x<0 or x>len(data) for x in offsets) or offsets!=sorted(offsets):
        raise ValueError('Invalid capture discontinuities')
    if not offsets: return _decode_v2_segment(data,session,max_preview_id=max_preview_id)
    boundaries=[0,*sorted(set(offsets)),len(data)]; result=[]; seen=set()
    for i,(start,end) in enumerate(zip(boundaries,boundaries[1:])):
        part=data[start:end]
        if i:
            begin=re.search(rb'(?m)^ELDEN_FRAME2_BEGIN ',part)
            if begin is None: continue
            part=part[begin.start():]
        for frame in _decode_v2_segment(part,session,max_preview_id=max_preview_id):
            if frame[0] in seen: raise ValueError('Repeated frame2 across transport segments')
            seen.add(frame[0]); result.append(frame)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('log',type=Path)
    p.add_argument('--expect-session',required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--metadata',type=Path,help='logger JSON; defaults to the adjacent capture JSON when present')
    p.add_argument('--max-preview-id',type=int,default=MAX_PREVIEW_ID,help='maximum accepted preview id (use 64 for elden-ui-replay=1)')
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True);report=[]
    data=a.log.read_bytes();gaps=[]
    metadata=a.metadata or (a.log.with_suffix('.json') if a.log.with_suffix('.json').is_file() else None)
    if metadata:
        meta=json.loads(metadata.read_text())
        if meta.get('candidate_session')!=a.expect_session:raise ValueError('Metadata session differs')
        if meta.get('raw_sha256') and meta['raw_sha256']!=hashlib.sha256(data).hexdigest():raise ValueError('Metadata raw hash differs')
        gaps=[x['offset'] for x in meta.get('discontinuities',[])]
    for ident,frame,raw in decode(data,a.expect_session,gaps,max_preview_id=a.max_preview_id):
        image=Image.new('RGB',(238,380))
        image.putdata([(((v>>11)&31)*255//31,((v>>5)&63)*255//63,(v&31)*255//31) for v, in struct.iter_unpack('<H',raw)])
        path=a.output/f'frame-{ident}.png';image.save(path)
        image.resize((714,1140),Image.Resampling.NEAREST).save(a.output/f'frame-{ident}-3x.png')
        report.append(dict(id=ident,source_frame=frame['source_frame'],session=frame['session'],width=238,height=380,
            raw_sha256=hashlib.sha256(raw).hexdigest(),crc32=f"{frame['end']:08x}",all_rows_verified=True,image=str(path.resolve()),
            description='Read-only 1:8 sampled framebuffer; UI content still requires visual assessment'))
    for ident,frame,raw in decode_v2(data,a.expect_session,gaps,max_preview_id=a.max_preview_id):
        w,h=frame['width'],frame['height']
        image=Image.new('RGB',(w,h))
        image.putdata([(((v>>11)&31)*255//31,((v>>5)&63)*255//63,(v&31)*255//31) for v, in struct.iter_unpack('<H',raw)])
        if frame['mode']=='hd':
            fname=f"frame2-{ident}-hd{frame['scale']}.png"
        else:
            fname=f"frame2-{ident}-roi-{frame['x']}_{frame['y']}_{w}x{h}.png"
        path=a.output/fname; image.save(path)
        end=frame['end']
        report.append(dict(id=ident,version=2,mode=frame['mode'],x=frame['x'],y=frame['y'],width=w,height=h,scale=frame['scale'],
            source_frame=frame['source_frame'],session=frame['session'],raw_bytes=end['raw_bytes'],comp_bytes=end['comp_bytes'],
            ratio=round(end['comp_bytes']/end['raw_bytes'],4),raw_sha256=hashlib.sha256(raw).hexdigest(),
            raw_crc32=f"{end['raw_crc32']:08x}",comp_crc32=f"{end['comp_crc32']:08x}",all_rows_verified=True,image=str(path.resolve())))
    (a.output/'report.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8');print(json.dumps(report,indent=2))

if __name__=='__main__':main()
