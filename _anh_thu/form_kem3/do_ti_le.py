import cv2,numpy as np,os
T='F:/project fitman/_blog_thu/'; S='C:/Users/cholo/AppData/Local/Temp/claude/s/550603996864/scratchpad/'
N=['form_kem3/B2_X','form_kem3/B2_Y','form_kem2/B2_truoc_di_bo','form_kem3/R9_X','form_kem3/R9_Y','form_kem2/R9_truoc','form_kem3/R4_X','form_kem3/R4_Y','form_kem/2_ao_rong_nguoi_to','size_moi/B1_truoc_1','size_moi/R4_truoc_1','size_moi/R9_truoc_1','size_moi/R9_truoc_2']
a,c_=600/436,600/485
BX=[(213,95,185,a),(217,88,178,a),(214,88,175,a),(216,73,148,a),(214,73,148,a),(211,68,145,a),(216,61,155,a),(217,61,155,a),(217,61,155,a),(240,95,185,c_),(245,75,185,c_),(248,85,205,c_),(250,88,200,c_)]
tiles=[]
for k,(cx0,y0,y1,z) in zip(N,BX):
    im=cv2.imdecode(np.fromfile(T+k+'.jpg',np.uint8),1); im=cv2.resize(im,(600,750)); g=cv2.cvtColor(im,6)
    y=int(y0*z); h=int((y1-y0)*z); w=int(h*.9); x=int(cx0*z-w/2); cx=x+w//2
    m=np.full(im.shape[:2],2,np.uint8)
    m[y+h+h//2:, max(0,cx-int(.75*w)):cx+int(.75*w)]=1; m[y+h//8:y+int(.9*h),x+w//6:x+w-w//6]=1; m[:, :10]=0; m[:,-10:]=0; m[:max(5,y-h//2),:]=0
    m[max(0,y-h//2):y+h, :max(0,x-w//2)]=0; m[max(0,y-h//2):y+h, x+w+w//2:]=0
    cv2.grabCut(im,m,None,np.zeros((1,65)),np.zeros((1,65)),7,cv2.GC_INIT_WITH_MASK); fg=((m==1)|(m==3)).astype(np.uint8)
    fg=cv2.morphologyEx(fg,cv2.MORPH_OPEN,np.ones((5,5),np.uint8))
    def run(r):
        a=fg[r]; 
        if not a[cx]: return 0,cx,cx
        l=cx
        while l>0 and a[l-1]: l-=1
        q=cx
        while q<599 and a[q+1]: q+=1
        return q-l,l,q
    hd=max((run(r)+(r,) for r in range(y+h//4,y+int(.7*h))))
    neck=min((run(r)+(r,) for r in range(y+int(.95*h),y+int(1.4*h)) if run(r)[0]>20))
    sr=min(749,neck[3]+int(.75*h)); sh=run(sr)+(sr,)
    print(f'{k:32s} dau {hd[0]:3d} vai {sh[0]:3d} vai/dau {sh[0]/max(1,hd[0]):.2f}')
    o=im.copy(); o[fg==0]=o[fg==0]//2
    for q in (hd,neck,sh): cv2.line(o,(q[1],q[3]),(q[2],q[3]),(0,0,255),3)
    tiles.append(cv2.resize(o,(280,350)))
while len(tiles)<14: tiles.append(np.zeros_like(tiles[0]))
cv2.imencode('.jpg',np.vstack([np.hstack(tiles[:7]),np.hstack(tiles[7:14])]))[1].tofile(S+'do.jpg')
