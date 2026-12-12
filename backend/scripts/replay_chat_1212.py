"""Chạy lại chat khách Khanh An 12/12 (đã đổi số nhà, SĐT): xin giá, 1m8 82kg, áo trắng, địa chỉ kiểu mới
"phường Đức Nhuận" + dặn giao giờ hành chính, xin ảnh thực tế, gửi lại ảnh áo B2 của shop.
    cd backend && python scripts/replay_chat_1212.py [--real]"""
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("sim", Path(__file__).resolve().parent / "simulate_customers.py")
sim = importlib.util.module_from_spec(spec); spec.loader.exec_module(sim)
real = "--real" in sys.argv
CHATS = [
 ("K 1212 Khanh An", ["Xin giá đi b", "Tư vấn mình size cho 1m8 82kg thích mặc thoải mái", "Trắng b",
   "12 phan đăng lưu phường đức nhuận ⏎ 0901234567", "Sang tuần giao h hành chính giùm mình nha b ⏎ Tp hcm",
   "Cho mình xin ảnh thực tế đi b", "[ẢNH] ⏎ Đây b", "Đây b ⏎ Ảnh b gửi đó", "Gửi ảnh thực tế đi b"]),
 ("K 1212b feedback", ["Giá bao nhiêu", "1m75 70kg", "có feedback không shop", "cho xin ít feedback khách mặc đi",
   "áo này khách mặc review sao b"]),
]
out = sim.simulate(real, CHATS)
for idx, (title, turns) in enumerate(out, 1):
    print("=====", title)
    for i, (u, bots, imgs) in enumerate(turns, 1):
        print("KHÁCH:", u)
        for b in bots: print("   BOT" + (" AI" if (idx, i) in sim.AI_TURNS else "") + ":", b.replace("\n", " / "))
        if imgs: print("   ẢNH:", len(imgs), [x.rsplit('/',1)[-1] for x in imgs])
        if sim.ALERTS.get((idx, i)): print("   TELEGRAM:", sim.ALERTS[(idx, i)])
