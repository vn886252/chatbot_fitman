from gen import *
D=Path(sys.argv[1])
face='blog_face.png'; logo='blog_b1_logo.png'; front='blog_b1_front.png'; back='blog_b1_back.png'
R="Edit <image1>: keep this exact man, face, hair, moustache and goatee, and change only the photo's lighting and surroundings. He is outdoors in open shade on a bright overcast day, lit by soft even skylight, neutral white balance, normal exposure, no dark vignette, no studio contrast. Plain light grey concrete wall behind him. Neutral relaxed expression. Ordinary phone photo."
run([('face_relit',graph([face],R,30,1024,1280,steps=30))])
relit=up(D/'face_relit.png','blog_face_relit.png')
LIGHT="Shot on location in one single exposure: the man and the background share the same soft overcast skylight from above, the same white balance and the same contrast. Soft shadow under his chin, in the shirt folds and under the sleeves; a soft contact shadow where he touches the ground or objects; light bounced from the pale concrete fills his legs and arms. No studio light, no rim light, no cutout edges."
CAM="Ordinary phone snapshot at eye level by a friend, everything from the man to the fence reasonably in focus, slightly flat true-to-life colors, mild sensor noise."
BODY="Real skin with pores, fine arm and leg hair, slightly uneven tan; natural proportions."
FIT="The T-shirt is loose and boxy with dropped shoulders and elbow-length sleeves, thick cotton with real wrinkles."
FR="He wears the black T-shirt from <image2>: one small round orange basketball logo on the left chest exactly as in <image3>, the rest of the front plain black."
BK="He wears the black T-shirt from <image1> with its large orange four-panel basketball print and the words BASKETBALL CHAMPIONSHIP on the back; the shirt is lit by the scene, slightly faded dark grey-black in the skylight."
PL="on an old concrete neighborhood basketball court in Vietnam, with a chain-link fence, trees and low houses behind him"
I=f"A real photograph of the man from <image1> leaning back against the pole of a basketball hoop {PL}, thighs-up framing, looking at the camera, one hand holding a basketball at his side. The whole head is inside the frame with space above. {FR} Beige knee-length shorts. {LIGHT} {FIT} {BODY} {CAM}"
K=f"A real photograph of a young Vietnamese man with short black hair seen from behind, standing {PL}, thighs-up framing, one hand resting on the fence. The whole head is inside the frame with space above. {BK} Beige knee-length shorts. {LIGHT} {FIT} {BODY} {CAM}"
run([('I_oldface',graph([face,front,logo],I,31,1536,1920)),('J_relit',graph([relit,front,logo],I,31,1536,1920)),('K_back',graph([back],K,31,1536,1920))])
# hoa anh sang bang chinh model goc, khong LoRA
j=up(D/'J_relit.png','blog_j.png')
g=graph([j],"An ordinary phone photograph of this scene, natural overcast daylight, consistent light on the man and the background.",32,1536,1920)
g['r9']={'class_type':'LoadImage','inputs':{'image':j}}; g['6']={'class_type':'VAEEncode','inputs':{'pixels':['r9',0],'vae':['3',0]}}; g['7']['inputs']['denoise']=0.35
run([('L_harmonize',g)])
