import sys,time,random
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\size_moi'); sys.path.insert(0,r'F:\project fitman\marketing')
import blog_agent as b, blog_images as bi
L=open(O/'log.txt','a',encoding='utf-8')
def log(*a): s=time.strftime('%H:%M:%S ')+' '.join(map(str,a)); print(s,flush=True); L.write(s+'\n'); L.flush()
org=bi.build_prompt_text
def spy(*a,**k): r=org(*a,**k); L.write(r+'\n\n'); return r
bi.build_prompt_text=spy
c=b.load_catalog(); V={}
for m in ('B1','R4','R9'): p=b._find(m,c); V[m]=(p,bi.find_views(p,b._site_root()/'static',b.is_back_print(p)))
jobs=[('B1','front',1,0),('R4','front',1,1),('R9','front',1,2),('B1','front',2,3),('R4','front',2,4),('R9','front',2,5),('B1','back',1,0),('R9','back',1,1)]
for i,(m,s,k,n) in enumerate(jobs):
    seed=random.randint(1,10**14); t=time.time(); f=f"{m}_{'truoc' if s=='front' else 'sau'}_{k}.jpg"
    try: r,_=bi.render(V[m][0],b.FIX_SCENES[i%3][0],s,V[m][1],seed,variant=n)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/f).write_bytes(b.to_blog_jpeg(r)); log(f,'variant',n,'canh',i%3,'seed',seed,round(time.time()-t),'s')
log('XONG')
