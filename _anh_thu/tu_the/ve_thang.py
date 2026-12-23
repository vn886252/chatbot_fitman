import sys,time,random
from pathlib import Path
O=Path(r'F:\project fitman\_blog_thu\tu_the'); sys.path.insert(0,str(O/'marketing'))
from dotenv import load_dotenv; load_dotenv(r'F:\project fitman\marketing\.env'); load_dotenv(r'F:\project fitman\.env')
import os; os.environ['BLOG_GIT_DIR']=r'F:\project fitman\_blog_repo'
import blog_agent as b, blog_images as bi
assert 'tu_the' in bi.__file__ and 'tu_the' in b.__file__
L=open(O/'log2.txt','a',encoding='utf-8')
def log(*a): s=time.strftime('%H:%M:%S ')+' '.join(map(str,a)); print(s,flush=True); L.write(s+'\n'); L.flush()
_o=bi.build_prompt_text
def spy(*a,**k): r=org(*a,**k); L.write(r+'\n\n'); return r
bi.build_prompt_text=spy
import shutil; shutil.copy(O/'mat_thang.jpg',O/'marketing/assets/fitman_model/mat_thang.jpg')
bi.DEFAULT_CONFIG['model_image']='assets/fitman_model/mat_thang.jpg'
def org(scene,side,views,cfg,host=False,logo=False,pose=''):
    r=_o(scene,side,views,cfg,host=host,logo=logo,pose='')
    i=r.index('Setting: '); return r[:i].replace('A real photograph,','A candid real photograph,')+f'He is {pose}. His head position and gaze follow this action, not <image1>. '+r[i:]

p=b._find('B1',b.load_catalog()); v=bi.find_views(p,b._site_root()/'static',b.is_back_print(p)); log(v['front']['path'])
for i,(s,n) in enumerate([('front',1),('front',3),('front',7)]):
    seed=random.randint(1,10**14); t=time.time(); f=f"{'truoc' if s=='front' else 'sau'}_thang_v{n}.jpg"
    try: r,_=bi.render(p,b.FIX_SCENES[i%3][0],s,v,seed,variant=n)
    except Exception as e: log(f,'LOI',repr(e)[:300]); continue
    (O/f).write_bytes(b.to_blog_jpeg(r)); log(f,'canh',i%3,'seed',seed,round(time.time()-t),'s')
log('XONG')
