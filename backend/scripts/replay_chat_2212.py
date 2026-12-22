"""Chạy lại chat thật 22/12 (khách vào từ quảng cáo, gửi 2 ảnh mẫu rồi "Đặt 2 mẫu này size a nha shop" + "S"):
bot từng nhắn liền 3 tin ("em kiểm tra mẫu này", "cao nặng bao nhiêu", "2 áo anh lấy mẫu số mấy"). Chạy các cách
tin có thể tới (cùng lúc, ảnh trước chữ sau, "S" tách riêng).
    cd backend && python scripts/replay_chat_2212.py [--real]"""
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("sim", Path(__file__).resolve().parent / "simulate_customers.py")
sim = importlib.util.module_from_spec(spec); spec.loader.exec_module(sim)
real = "--real" in sys.argv
META = "[META]Chào Khách 1! Chúng tôi có thể giúp gì cho bạn?"
CHATS = [
 ("2212 cùng lúc", [META, "[QC] ⏎ [ẢNH] ⏎ [ẢNH] ⏎ Đặt 2 mẫu này size a nha shop ⏎ S", "Dạ"]),
 ("2212 S tách riêng", [META, "[QC] ⏎ [ẢNH] ⏎ [ẢNH] ⏎ Đặt 2 mẫu này size a nha shop", "S"]),
 ("2212 ảnh trước, chữ sau", [META, "[QC] ⏎ [ẢNH] ⏎ [ẢNH]", "Đặt 2 mẫu này size a nha shop ⏎ S"]),
 ("2212 từng tin một", [META, "[QC] ⏎ [ẢNH] ⏎ [ẢNH]", "Đặt 2 mẫu này size a nha shop", "S", "Dạ"]),
]
if __name__ == "__main__":
    out = sim.simulate(real, CHATS)
    for idx, (title, turns) in enumerate(out, 1):
        print("=====", title)
        for i, (u, bots, imgs) in enumerate(turns, 1):
            print("KHÁCH:", u)
            for b in bots: print("   BOT" + (" AI" if (idx, i) in sim.AI_TURNS else "") + ":", b.replace("\n", " / "))
            if imgs: print("   ẢNH:", [x.rsplit('/', 1)[-1] for x in imgs])
            if sim.ALERTS.get((idx, i)): print("   TELEGRAM:", sim.ALERTS[(idx, i)])
