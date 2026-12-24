import sys,time,json
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\ao_trang2'); sys.path.insert(0,r'F:\project fitman\marketing')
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
import importlib.util
def cu(path):
    s=importlib.util.spec_from_file_location('cu',path); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); return m.config()['light_shirt_prompt']
old=cu(r'C:/Users/cholo/AppData/Local/Temp/claude/s/550603996864/scratchpad/blog_images_c.py')
c=b.load_catalog(); r4=b._find('R4',c); vr4=bi.find_views(r4,b._site_root()/'static',b.is_back_print(r4))
log('R4 mau',vr4.get('color'),bi.is_light_shirt(vr4))
sc0=d['article']['images'][0]['scene']; dung=next(x for x in P if x.startswith('standing relaxed'))
jobs=[('G_chi_cau_moi',{'light_shirt_scene':''},cuoi,S1,p,v,scene),('H_chi_nang_xien',{'light_shirt_prompt':old},cuoi,S1,p,v,scene),('GH_ca_hai',{},cuoi,S1,p,v,scene),('GH2_ca_hai_keo_gau',{},keo,S2,p,v,scene),('R4_kem',{},dung,S2,r4,vr4,sc0)]
for f,ch,pose,seed,pr,vw,sc in jobs:
    bi.config=lambda ch=ch:{**base(),**ch}; t=time.time()
    try: r,_=bi.render(pr,sc,'front',vw,seed,pose=pose)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/(f+'.jpg')).write_bytes(b.to_blog_jpeg(r)); log(f,list(ch),'seed',seed,round(time.time()-t),'s')
log('XONG')
