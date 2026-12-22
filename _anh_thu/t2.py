from gen import *
from PIL import Image
D=Path(sys.argv[1])
Image.open('F:/comfyui/ComfyUI_windows_portable/ComfyUI/input/host_character.jpg').convert('RGB').crop((250,10,760,690)).save(D/'face.png')
Image.open(P/'img_00147_.png').convert('RGB').crop((330,300,1230,1230)).save(D/'logo.png')
face=up(D/'face.png','blog_face.png'); logo=up(D/'logo.png','blog_b1_logo.png'); front=up(P/'img_00102_.png','blog_b1_front.png'); back=up(P/'11.png','blog_b1_back.png')
CAM="Unedited candid photo taken on a phone by a friend, natural available light, deep focus, true-to-life colors, slight sensor noise."
BODY="Real human skin with visible pores, fine arm and leg hair, slight uneven tan and natural veins; natural proportions, relaxed posture."
FIT="The T-shirt is loose and boxy with dropped shoulders and elbow-length sleeves, thick cotton with real wrinkles and folds."
HEAD="The whole head is inside the frame with clear empty space above the hair."
FR="He wears the black T-shirt from <image2>: one small round orange basketball logo on the left chest exactly as in <image3>, with the text BASKETBALL LEAGUE CHAMPIONSHIP around it; the rest of the front is plain black."
BK="He wears the black T-shirt from <image1> with its large orange four-panel basketball print and the words BASKETBALL CHAMPIONSHIP on the back."
E=f"A real photograph of the man from <image1>, waist up, facing the camera with a faint relaxed smile, on an outdoor neighborhood basketball court in Vietnam with a hoop, a chain-link fence and trees behind him, soft morning daylight. {HEAD} {FR} {FIT} {BODY} {CAM}"
F=f"A real photograph of a young Vietnamese gym-goer with short black hair seen from behind, framed from mid-thigh up, standing on an outdoor neighborhood basketball court looking toward the hoop, a basketball under one arm, soft morning daylight. {HEAD} {BK} Plain black shorts. {FIT} {BODY} {CAM}"
G=f"A real photograph of the man from <image1> sitting on a concrete bench beside a neighborhood basketball court in Vietnam, elbows on his knees, a basketball between worn white sneakers, looking at the camera, bright overcast daylight, trees behind. Full body in frame. {HEAD} {FR} Plain beige knee-length shorts, white crew socks. {FIT} {BODY} {CAM}"
H=f"A real photograph of a young Vietnamese man with short black hair seen from behind in a small bright neighborhood gym, framed from mid-thigh up, resting between sets with a towel in one hand, daylight from a window. {HEAD} {BK} Plain grey shorts. {FIT} {BODY} {CAM}"
run([('E',graph([face,front,logo],E,21,1536,1920)),('F',graph([back],F,22,1536,1920)),('G',graph([face,front,logo],G,23,1536,1920)),('H',graph([back],H,24,1536,1920))])
