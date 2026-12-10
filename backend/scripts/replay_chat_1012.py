"""Chạy lại 3 đoạn chat quảng cáo 10/12 (K1 chọn mẫu trắng, K2 bấm 2 nút, K3 = khách cũ Phú Gym "hay mặc xl").
    cd backend && python scripts/replay_chat_1012.py [--real]"""
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("sim", Path(__file__).resolve().parent / "simulate_customers.py")
sim = importlib.util.module_from_spec(spec); spec.loader.exec_module(sim)
real = "--real" in sys.argv
QC = "[META]Chào Khách 1, bạn đang tìm mẫu áo thun Basketball nào ạ?"
CHATS = [
 ("K1 1012 trắng hỏi lại mẫu", [QC, "[QC]⏎Giá bao nhiêu", "Chất liệu vải thế nào shop", "Cho mình xem ảnh thật áo nhé",
   "Mẩu này còn ko", "1m86 85 kg", "Láy mẩu trắng đó cho mình nhé",
   "45 nguyễn trãi phường 2 quận 5 tp hcm 0901234567", "Mẩu trắng đó shop⏎Bóng rổ", "Trắng, trắng, trắng"]),
 ("K2 1012 bấm 2 nút", [QC, "[QC]⏎Tư vấn size cho mình⏎Giá bao nhiêu"]),
 ("K3 1012 hay mặc xl", ["Nay có mẫu áo nào mới k e", "80 kg", "Bt a hay maecj xl"]),
 ("K1b 1012 địa chỉ trước rồi nói mẫu", [QC, "[QC]⏎Giá bao nhiêu", "Cho mình xem ảnh thật áo nhé", "1m86 85 kg",
   "45 nguyễn trãi phường 2 quận 5 tp hcm 0901234567", "Mẩu trắng đó shop⏎Bóng rổ"]),
 ("K3b 1012 80kg hỏi XL", ["Giá bao nhiêu", "80 kg", "a mặc xl được ko", "lấy xl nha"]),
]
out = sim.simulate(real, CHATS)
for title, turns in out:
    print("=====", title)
    for i, (u, bots, imgs) in enumerate(turns, 1):
        print("KHÁCH:", u)
        for b in bots: print("   BOT:", b.replace("\n", " / "))
        if imgs: print("   ẢNH:", len(imgs), [x.rsplit('/',1)[-1] for x in imgs])
print("NÚT:", {k: v for k, v in sim.BUTTONS.items()})
