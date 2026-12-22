from gen import *
import re
src=open('t3.py',encoding='utf-8').read()
v={}
for n in ('LIGHT','CAM','BODY','FIT','PL'): v[n]=re.search(rf'^{n}="(.*)"$',src,re.M).group(1)
front='blog_b1_front.png'; logo='blog_b1_logo.png'
FR="He wears the black T-shirt from <image1>: one small round orange basketball logo on the left chest exactly as in <image2>, with the text BASKETBALL LEAGUE CHAMPIONSHIP around it; the rest of the front plain black."
M=f"A real photograph of a Vietnamese man in his mid twenties with short black hair and an athletic but ordinary build, waist-up framing, standing {v['PL']}, looking slightly off camera with a small natural smile, a basketball held against his hip. The whole head is inside the frame with space above. {FR} {v['LIGHT']} {v['FIT']} {v['BODY']} {v['CAM']}"
FR3=FR.replace('<image2>','<image3>').replace('<image1>','<image2>')
N=f"A real photograph of the man from <image1>, new pose and new expression: waist-up framing, standing {v['PL']}, body turned three-quarters, head turned slightly to the side, laughing at a friend off camera, a basketball held against his hip. The whole head is inside the frame with space above. {FR3} {v['LIGHT']} {v['FIT']} {v['BODY']} {v['CAM']}"
run([('M_nohost',graph([front,logo],M,41,1536,1920)),('N_hostpose',graph(['blog_face_relit.png',front,logo],N,41,1536,1920))])
Path(sys.argv[1],'prompts4.txt').write_text(M+'\n\n'+N,encoding='utf-8')
