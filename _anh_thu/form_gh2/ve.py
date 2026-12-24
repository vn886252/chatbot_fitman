import sys,time,json,types
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\form_gh2'); M=Path(r'F:\project fitman\marketing')
sys.path.insert(0,str(M))
# nạp blog_images.py của thư mục thử, nhưng đường dẫn ảnh/cấu hình vẫn tính theo marketing
bi=types.ModuleType('blog_images'); bi.__file__=str(M/'blog_images.py'); sys.modules['blog_images']=bi
exec(compile((O/'blog_images.py').read_text(encoding='utf-8'),str(O/'blog_images.py'),'exec'),bi.__dict__)
import blog_agent as b
L=open(O/'log.txt','a',encoding='utf-8')
def log(*a): s=time.strftime('%H:%M:%S ')+' '.join(map(str,a)); print(s,flush=True); L.write(s+'\n'); L.flush()
org=bi.build_prompt_text
def spy(*a,**k): r=org(*a,**k); L.write(r+'\n\n'); return r
bi.build_prompt_text=spy
d=json.loads((M/'blog_drafts/8b07fa8c79/draft.json').read_text(encoding='utf-8')); sc=[i['scene'] for i in d['article']['images']]
c=b.load_catalog(); P=bi.config()['front_poses']; Q=bi.config()['back_poses']
g=lambda L,s: next(x for x in L if x.startswith(s))
log('build:',bi.config()['build_prompt'])
S1,S2=31415926535,27182818284
base=bi.config
goc={'fit_prompt':"The T-shirt is loose and boxy with dropped shoulders and elbow-length sleeves, thick cotton with real wrinkles."}
keo=g(P,'pulling the hem'); dung=g(P,'standing relaxed')
for f,m,side,pose,seed,s,ch in (('R4_goc_dung','R4','front',dung,S2,sc[0],goc),('R4_vua_keo_gau','R4','front',keo,S2,sc[1],{}),('R9_vua_dung','R9','front',dung,S1,sc[2%len(sc)],{}),('B1_sau_vua','B1','back',g(Q,'standing still'),S2,sc[1],{})):
    p=b._find(m,c); v=bi.find_views(p,b._site_root()/'static',b.is_back_print(p)); t=time.time()
    bi.config=lambda ch=ch:{**base(),**ch}
    try: r,_=bi.render(p,s,side,v,seed,pose=pose)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/(f+'.jpg')).write_bytes(b.to_blog_jpeg(r)); log(f,'seed',seed,round(time.time()-t),'s')
log('XONG')
