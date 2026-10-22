"""看一眼「异常点」「残骸」「怪」的距离 ✓ —— **只读，不动键鼠** ✓

回答的问题（用户 2026-10-21）："**看看能不能识别异常点附近的残骸**" ✓

结论：**能** ✓，但**参考值不能取扫描器那条** ✗ ——
用户 22:0x 指出："**异常信号列表中距离并不是实时刷新的**" ✓（那是扫描那一刻的快照 ✓）。
所以参考值改用**怪的中位距离** ✓：怪都绕着异常飞 ✓，而且**总览距离是实时的** ✓。

    uv run python scripts/peek_wrecks.py
    uv run python scripts/peek_wrecks.py --show       # 连截图一起存 ✓

只读提示：**不点击、不按键、不抢焦点** ✓（和 `peek_overview.py` 一个路子 ✓）。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE.parent / "src"))

import settings  # noqa: E402

from autobot import anomalies  # noqa: E402
from autobot.client import BotClient  # noqa: E402


def _km(text) -> float:
    return anomalies.distance_km(str(text))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="只读：异常/残骸/怪的距离 + 锚点判据")
    ap.add_argument("--show", action="store_true", help="把截图也存一份 ✓")
    a = ap.parse_args(argv)

    ref = float(getattr(settings, "默认跃迁距离_km", 50.0))
    src = "默认跃迁距离（还没读到当前点）"

    bot = BotClient.connect(settings)
    try:
        wins = bot.windows()
        print(f"认到 {len(wins)} 扇窗：{'、'.join(sorted(wins)) or '（一个都没）'}")
        try:
            print(f"速度单位：{bot.speed_unit_fast() or '读不出'}　"
                  f"环绕中：{bot.is_orbiting()}")
        except Exception as exc:
            print(f"（HUD 读不了：{exc}）")

        # ---- ① 异常离船多远 ✓（**用怪的中位距离** —— 扫描器那条是快照 ✗）----
        print("\n== 扫描器（异常，仅参考）==")
        try:
            for r in bot.read_anomalies():
                dist = str(r.get("距离", "") or "")
                near = "au" not in dist.lower()
                print(f"   {dist:>10}  {str(r.get('ID', '')):<8} "
                      f"{str(r.get('名字', ''))[:26]:<26}"
                      f"{'   <- 我在的点（**快照，不实时** ✗）' if near else ''}")
        except Exception as exc:
            print(f"   （读不到：{exc}）")
        print("   注意：这一列**不是实时刷新**的 ✗（快照 ✓）—— 只作参考 ✓"
              "\n   —— **挑残骸不看它** ✓（规则只有「绕最近的残骸 / 先绕怪」✓）")
        try:
            ref, src = bot.anomaly_km()
        except Exception as exc:
            ref, src = 50.0, f"（anomaly_km 失败：{exc}）"
        print(f"   -> 异常大概 **{ref:g}km**（{src}；只作参考 ✓）")

        # ---- ② 残骸：谁离异常近 ✓ ----
        print("\n== 残骸（prod） ==")
        wrecks = []
        try:
            wrecks = bot.prod_rows(fresh=True)
        except Exception as exc:
            print(f"   （读不到：{exc}）")
        for i, r in enumerate(wrecks):
            km = _km(r.get("距离", ""))
            print(f"   {i}. {str(r.get('距离', '?')):>10}  {str(r.get('文本', ''))[:34]}")
        if wrecks:
            # **规则就一条** ✓（用户 23:3x）：有残骸 -> 绕**最近的** ✓（不跟异常比 ✗）
            cand = sorted((_km(r["距离"]), r) for r in wrecks)
            cand = [c for c in cand if c[0] != float("inf")]
            if cand:
                from autobot.client import orbit_distance_km

                km0 = cand[0][0]
                if bool(getattr(settings, "环绕用菜单距离", False)):
                    floor = float(getattr(settings, "最小环绕距离_km", 10.0))
                    print(f"   -> 有 {len(cand)} 个残骸 => 绕最近的 **{km0:.0f}km** 那个 ✓，"
                          f"环绕距离 **{orbit_distance_km(km0, floor=floor):g}km** ✓"
                          f"（船与残骸的距离 ✓ 最少 {floor:g} ✓）")
                else:
                    print(f"   -> 有 {len(cand)} 个残骸 => 绕最近的 **{km0:.0f}km** 那个 ✓，"
                          f"环绕距离 **游戏默认** ✓（用户 01:5x：都按默认距离绕 ✓）")
        else:
            print("   -> 现在没残骸 => **先绕怪** ✓（游戏默认距离 ✓），"
                  "等出现第一个残骸再绕它 ✓")

        # ---- ③ 怪：锁定距离内有没有 ✓ ----
        print("\n== 怪（spawn） ==")
        try:
            rats = bot.spawn_rows(fresh=True)
        except Exception as exc:
            rats = []
            print(f"   （读不到：{exc}）")
        limit = float(getattr(settings, "锁定距离_km", 63.0))
        for i, r in enumerate(rats):
            km = _km(r.get("距离", ""))
            state = "锁得到 ✓" if km <= limit else "在锁定圈外 -> 主动环绕逼近 ✓"
            print(f"   {i}. {str(r.get('距离', '?')):>10}  {str(r.get('文本', ''))[:30]:<30}"
                  f" {state}")
        if not rats:
            print("   （空 / 「没有发现任何东西」）")

        if a.show:
            import cv2

            p = Path("ui_profiles/yolo/peek_wrecks.png")
            p.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(p), bot.grab())
            print(f"\n截图：{p}")
        return 0
    finally:
        bot.close()


if __name__ == "__main__":
    raise SystemExit(main())
