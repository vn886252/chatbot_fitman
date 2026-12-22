import requests,uuid,time,sys,json
from pathlib import Path
C='http://127.0.0.1:8188'; OUT=Path(sys.argv[1]); P=Path('F:/project fitman/products/b1b2')
def up(p,n):
    r=requests.post(C+'/upload/image',files={'image':(n,open(p,'rb'),'image/png')},data={'overwrite':'true'}); r.raise_for_status(); return r.json()['name']
def graph(refs,prompt,seed,w,h,steps=40,cache='auto',prefix='BlogTest/t'):
    g={'1':{'class_type':'UNETLoader','inputs':{'unet_name':'qwen_image_2.1_int8_convrot.safetensors','weight_dtype':'default'}},
    '2':{'class_type':'CLIPLoader','inputs':{'clip_name':'qwen3vl_8b_int8_convrot.safetensors','type':'qwen_image','device':'default'}},
    '3':{'class_type':'VAELoader','inputs':{'vae_name':'qwen_image_2.1_vae_bf16.safetensors'}},
    '4':{'class_type':'QwenImage21Cache','inputs':{'model':['1',0],'device':cache,'dtype':'default'}},
    '5':{'class_type':'TextEncodeQwenImage21','inputs':{'clip':['2',0],'prompt':prompt,'negative_prompt':'','resolution':1024,'vae':['3',0]}},
    '6':{'class_type':'EmptyLatentImage','inputs':{'width':w,'height':h,'batch_size':1}},
    '7':{'class_type':'KSampler','inputs':{'seed':seed,'steps':steps,'cfg':1.0,'sampler_name':'euler','scheduler':'simple','denoise':1,'model':['4',0],'positive':['5',0],'negative':['5',1],'latent_image':['6',0]}},
    '8':{'class_type':'VAEDecode','inputs':{'samples':['7',0],'vae':['3',0]}},
    '9':{'class_type':'SaveImage','inputs':{'images':['8',0],'filename_prefix':prefix}}}
    for i,n in enumerate(refs,1):
        g[f'r{i}']={'class_type':'LoadImage','inputs':{'image':n}}; g['5']['inputs'][f'images.image_{i}']=[f'r{i}',0]
    return g
def run(jobs):
    ids=[]
    for name,g in jobs:
        r=requests.post(C+'/prompt',json={'prompt':g,'client_id':uuid.uuid4().hex})
        if r.status_code!=200: print(name,r.text[:800]); continue
        ids.append((name,r.json()['prompt_id']))
    t=time.time()
    for name,i in ids:
        while True:
            h=requests.get(f'{C}/history/{i}').json().get(i)
            if h: break
            time.sleep(2)
        im=h.get('outputs',{}).get('9',{}).get('images')
        if not im: print(name,'ERR',json.dumps(h.get('status'))[:900]); continue
        b=requests.get(C+'/view',params=im[0]).content; (OUT/f'{name}.png').write_bytes(b); print(name,round(time.time()-t),'s',flush=True)
