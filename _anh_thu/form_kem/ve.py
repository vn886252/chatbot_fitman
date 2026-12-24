import sys,time,json
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\form_kem'); sys.path.insert(0,r'F:\project fitman\marketing')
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
c=b.load_catalog(); r4=b._find('R4',c); vr4=bi.find_views(r4,b._site_root()/'static',b.is_back_print(r4))
log('R4 mau',vr4.get('color'),bi.is_light_shirt(vr4))
sc0=d['article']['images'][0]['scene']; dung=next(x for x in P if x.startswith('standing relaxed'))
ngh=next(x for x in P if x.startswith('walking toward'))
rong=("The T-shirt is clearly oversized on him, one size too big, streetwear fit: very wide boxy body that hangs straight and loose "
 "from the chest without touching his waist, with a wide gap of air at both sides, shoulder seams dropped well down onto "
 "his upper arms, wide roomy sleeves reaching his elbows, hem below the hips; thick heavy cotton with real wrinkles. Follow <image2> "
 "only for the color, fabric and chest print, not for how tight it sits.")
nguoi=("a big solid gym-trained build, about 175 cm tall and 85 kg: broad shoulders, thick chest, thick arms, wide upper body, "
 "flat stomach, not a competition bodybuilder")
tile=("Realistic adult proportions: a normal-sized head for his body, a normal neck, broad shoulders a bit over three head-widths wide.")
jobs=[('1_ao_rong',{'fit_prompt':rong},dung,S2),('2_ao_rong_nguoi_to',{'fit_prompt':rong,'build_prompt':nguoi,'proportion_prompt':tile},dung,S2),
('3_ao_rong_nguoi_to_di_bo',{'fit_prompt':rong,'build_prompt':nguoi,'proportion_prompt':tile},ngh,S1)]
for f,ch,pose,seed in jobs:
    bi.config=lambda ch=ch:{**base(),**ch}; t=time.time()
    try: r,_=bi.render(r4,sc0,'front',vr4,seed,pose=pose)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/(f+'.jpg')).write_bytes(b.to_blog_jpeg(r)); log(f,'seed',seed,round(time.time()-t),'s')
log('XONG')
