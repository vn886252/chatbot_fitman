import sys,time,json
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\ao_trang'); sys.path.insert(0,r'F:\project fitman\marketing')
import blog_agent as b, blog_images as bi
L=open(O/'log.txt','a',encoding='utf-8')
def log(*a): s=time.strftime('%H:%M:%S ')+' '.join(map(str,a)); print(s,flush=True); L.write(s+'\n'); L.flush()
org=bi.build_prompt_text
def spy(*a,**k): r=org(*a,**k); L.write(r+'\n\n'); return r
bi.build_prompt_text=spy
d=json.loads(Path(r'F:\project fitman\marketing\blog_drafts\8b07fa8c79\draft.json').read_text(encoding='utf-8'))
c5=next(c for c in d['cands'] if c['n']==5); scene=d['article']['images'][c5['scene']]['scene']
p,v=b._product_views(d,'B2'); log('mau',p['id'],'mau ao',v.get('color'),'ao sang?',bi.is_light_shirt(v)); log('canh',scene)
base=bi.config; P=base()['front_poses']
cuoi=next(x for x in P if x.startswith('laughing at something')); keo=next(x for x in P if x.startswith('pulling the hem'))
S1,S2=31415926535,27182818284
jobs=[('A_cach_cu',{'light_shirt_prompt':'','light_shirt_ref_scale':1},cuoi,S1),('B_chi_cau_moi',{'light_shirt_ref_scale':1},cuoi,S1),('C_mac_dinh_moi',{},cuoi,S1),('D_mac_dinh_moi_keo_gau',{},keo,S2)]
for f,ch,pose,seed in jobs:
    bi.config=lambda ch=ch:{**base(),**ch}; t=time.time()
    try: r,_=bi.render(p,scene,'front',v,seed,pose=pose)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/(f+'.jpg')).write_bytes(b.to_blog_jpeg(r)); log(f,ch,'seed',seed,round(time.time()-t),'s')
log('XONG')
