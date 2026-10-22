"""画刷怪流程图（生成 docs/flow-main.png / docs/flow-fight.png ）

图**不是手绘的**  —— 每个框都对着代码里的实际分支写 ：
    ``autobot/flows/rat.py``  一轮的 ①~⑧（含 ④.4 友军占点 ）
    ``autobot/client.py``     pick_anomaly / warp_to_anomaly / wait_landing /
                              watch / escape / launch_drones / lock_and_attack

重新生成::

    uv run python docs/draw_flow.py
"""

from __future__ import annotations

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.font_manager as fm  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch, Polygon  # noqa: E402

# ---------------- 字体（中文 ） ----------------

for _p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/msyh.ttf",
           "C:/Windows/Fonts/simhei.ttf"):
    if os.path.exists(_p):
        fm.fontManager.addfont(_p)
        _cjk = fm.FontProperties(fname=_p).get_name()
        # 雅黑里没有 ▶ /  / ← 这些符号  —— 用回退链补上（matplotlib ≥ 3.6 ）
        plt.rcParams["font.family"] = "sans-serif"
        plt.rcParams["font.sans-serif"] = [_cjk, "Segoe UI Symbol", "DejaVu Sans"]
        break
plt.rcParams["axes.unicode_minus"] = False

INK = "#24292f"
GREY = "#6b7280"
WARN = "#bf3989"
BOX = "#f6f8fa"
MAIN = "#ddf4ff"
HOT = "#fff1e5"
BAD = "#ffe9e9"
GOOD = "#e8f7ee"
FAR = "#fdf4ff"


def box(ax, cx, cy, w, h, text, *, fc=BOX, ec=INK, fs=10.0, bold=False, lw=1.4):
    ax.add_patch(FancyBboxPatch((cx - w / 2, cy - h / 2), w, h,
                                boxstyle="round,pad=0.25,rounding_size=1.6",
                                linewidth=lw, edgecolor=ec, facecolor=fc, zorder=2))
    ax.text(cx, cy, text, ha="center", va="center", fontsize=fs, color=INK,
            zorder=3, linespacing=1.6,
            fontweight="bold" if bold else "normal")


def diamond(ax, cx, cy, w, h, text, *, fc="#fff8e6", ec=INK, fs=9.5):
    ax.add_patch(Polygon([(cx, cy + h / 2), (cx + w / 2, cy),
                          (cx, cy - h / 2), (cx - w / 2, cy)],
                         closed=True, facecolor=fc, edgecolor=ec,
                         linewidth=1.4, zorder=2))
    ax.text(cx, cy, text, ha="center", va="center", fontsize=fs, color=INK,
            zorder=3, linespacing=1.4)


def arrow(ax, p1, p2, *, color=INK, label="", lpos=None, fs=8.5, lcolor=None, lw=1.4):
    ax.annotate("", xy=p2, xytext=p1,
                arrowprops=dict(arrowstyle="-|>", lw=lw, color=color,
                                shrinkA=0, shrinkB=0, mutation_scale=13), zorder=1)
    if label:
        lx, ly = lpos if lpos else ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
        ax.text(lx, ly, label, ha="center", va="center", fontsize=fs,
                color=lcolor or GREY, zorder=4,
                bbox=dict(boxstyle="round,pad=0.16", fc="white", ec="none"))


class Flow:
    """竖向流水号 —— 自动把上一个框的底接到下一个框的顶 """

    def __init__(self, ax, cx, w, *, top: float, gap: float = 5.0):
        self.ax, self.cx, self.w = ax, cx, w
        self.y = top
        self.gap = gap
        self.prev_bottom: float | None = None

    def _height(self, text: str, h: float | None) -> float:
        if h is not None:
            return h
        return 5.2 + 4.6 * (text.count("\n") + 1)

    def box(self, text, *, h=None, fc=BOX, fs=10.0, bold=False):
        h = self._height(text, h)
        cy = self.y - h / 2
        box(self.ax, self.cx, cy, self.w, h, text, fc=fc, fs=fs, bold=bold)
        if self.prev_bottom is not None:
            arrow(self.ax, (self.cx, self.prev_bottom), (self.cx, cy + h / 2))
        self.prev_bottom = cy - h / 2
        self.y = self.prev_bottom - self.gap
        return cy

    def diamond(self, text, *, w=42.0, h=11.5, fs=9.5):
        cy = self.y - h / 2
        diamond(self.ax, self.cx, cy, w, h, text, fs=fs)
        if self.prev_bottom is not None:
            arrow(self.ax, (self.cx, self.prev_bottom), (self.cx, cy + h / 2))
        self.prev_bottom = cy - h / 2
        self.y = self.prev_bottom - self.gap
        return cy

    def side(self, cy, text, *, w, dx, fc=BAD, fs=9.2, label="否"):
        """从 (cx, cy) 横着接一个出口框 （在右边 dx 处 ）"""
        cx2 = self.cx + dx
        box(self.ax, cx2, cy, w, 10.0, text, fc=fc, fs=fs)
        arrow(self.ax, (self.cx + 21.0, cy), (cx2 - w / 2, cy), label=label,
              lpos=(self.cx + 26.0, cy + 2.7), lcolor=WARN)

    def down_label(self, text):
        """在最后那条竖箭头上标个字 （"是" / "没人" ）"""
        ax = self.ax
        ax.text(self.cx + 2.2, self.prev_bottom - 2.6, text,
                ha="left", va="center", fontsize=8.5, color=GREY, zorder=4)


# =====================================================================
# 图 1：一轮刷怪
# =====================================================================

def draw_main(path: Path) -> None:
    fig, ax = plt.subplots(figsize=(11.5, 18.0))
    ax.set_xlim(0, 140)
    ax.set_ylim(0, 215)
    ax.axis("off")

    f = Flow(ax, cx=46.0, w=60.0, top=208.0, gap=5.0)

    f.box("开始：第 N 轮（rat）", fc=MAIN, bold=True)
    f.box("第 0 步：初始化（一个会话只做一次）\n认窗 + 开主动防御装备", h=11.0, fc=HOT)
    f.box("读扫描器（OCR，不动键鼠）\n挑最近的「废弃古斯塔斯老巢」\n"
          "跳过刚被人占过的站（冷却 10 分钟）", h=14.0)
    d = f.diamond("有可跳的目标？")
    f.side(d, "重扫 / 等 60 秒再读\n这轮跳过（睡 10 秒）←", w=44.0, dx=58.0)

    f.box("单击那一行 → 右键\n读文字点「跃迁至 »」→ 子菜单「50 km 内」\n"
          "（距离必须正好相等；没有这一项就绝不乱点）", h=14.0)
    d = f.diamond("点到了吗？")
    f.side(d, "报警：没点到\n← 回主循环（skipped）", w=44.0, dx=58.0)

    f.box("途中：开防御装备\n（先看状态，已经开着的不按）", h=10.0, fc=HOT)
    f.box("等落地（上限 45 秒；还在跃迁就自动加时）\n"
          "距离 ≤ 50 km ／ 速度 ≤ 50 m/s 连续两次 ／ AU/s → m/s\n"
          "跃迁通道内不算落地", h=14.0, fc=MAIN)
    d = f.diamond("落地了吗？")
    f.side(d, "红名 / 敌对总览有人 → 跑路\n船一直没动 → 报警 no_warp\n← 回主循环",
           w=46.0, dx=59.0)

    f.box("④.4 落地第一件事：读「友军」窗\n"
          "有行 + 距离 ≤ 100 km + 不是星门 = 有人在", h=12.0, fc=GOOD)
    d = f.diamond("有人占着吗？")
    f.side(d, "隔 1 秒复查（防总览残影）\n仍有人 → 拉黑该站 600 秒\n"
              "当场换下一个站（最多 3 个）", w=46.0, dx=59.0, label="是")
    f.down_label("没人")

    f.box("放无人机（Shift+F）\n看窗确认：0 架 → 0.6 秒后补按一次\n两次都不行 → 报警",
          h=13.0)
    f.box("读刷怪窗（现场重读）→ 锁定第一只 + F\n确认：右上角图标名字对得上", h=11.0)
    f.box("环绕（有残骸绕残骸，否则绕第一只怪）", h=7.5)
    f.box("开攻击装备（settings 里配了才开）", h=7.5)
    f.box("打怪内循环（图 2 左）\n上限 900 秒；刷怪窗连续空 15 秒 = 提前收工",
          h=11.5, fc=MAIN)
    f.box("收无人机（Shift+R，只按一下，不等回舱）", h=7.5)
    f.box("这一轮 done  →  ← 下一轮", fc=MAIN, bold=True)

    ax.set_title("图 1　刷怪主流程（一轮）　—　以 2026-10-20 代码为准",
                 fontsize=16, color=INK, pad=16, fontweight="bold")

    # 画完才知道总高度 ✓ —— 按实际内容裁（不然底下几个框会被切掉 ✗）
    low = f.prev_bottom - 4.0
    ax.set_ylim(low, 214.0)
    fig.set_size_inches(11.5, 11.5 * (214.0 - low) / 140.0)
    fig.savefig(path, dpi=165, facecolor="white",
                bbox_inches="tight", pad_inches=0.22)
    plt.close(fig)


# =====================================================================
# 图 2：打怪内循环 + 跑路三级
# =====================================================================

def draw_fight(path: Path) -> None:
    fig, ax = plt.subplots(figsize=(14.0, 8.2))
    ax.set_xlim(0, 156)
    ax.set_ylim(0, 96)
    ax.axis("off")

    # ---------------- 左：打怪内循环 ----------------
    box(ax, 40.0, 89.0, 76.0, 8.0, "打怪内循环（watch）", fc=MAIN, bold=True, fs=11.5)
    ax.text(40.0, 82.2, "期间一直在做：", ha="center", va="center",
            fontsize=9.5, color=GREY)

    rows = [
        ("每 1 秒", "本地出现红名？", "→ 立刻跑路", BAD),
        ("每 5 秒", "「敌对」总览有人？", "→ 立刻跑路", BAD),
        ("每 60 秒", "防御装备掉了？", "→ 报警 + 自动重开", HOT),
        ("每 6 秒", "无人机闲着？不在环绕？", "→ 派机 / 重新环绕", GOOD),
        ("一直看", "刷怪窗连续空 15 秒？", "→ 当刷完，收工", MAIN),
    ]
    y = 73.0
    for every, cond, act, fc in rows:
        box(ax, 8.0, y, 14.0, 8.5, every, fc="#f3f4f6", fs=9.5)
        box(ax, 36.0, y, 40.0, 8.5, cond, fc=fc, fs=9.8)
        box(ax, 72.0, y, 28.0, 8.5, act, fc=fc, fs=9.2)
        arrow(ax, (15.0, y), (16.0, y), lw=1.2)
        arrow(ax, (56.0, y), (58.0, y), lw=1.2)
        y -= 10.0

    ax.text(40.0, 22.0,
            "「上空窗 15 秒」是打完的主判据；900 秒只是兜底 \n"
            "跑路只按一次收机键 —— 不等无人机回舱 ",
            ha="center", va="center", fontsize=9.5, color=GREY, linespacing=1.7)

    # ---------------- 右：跑路三级 ----------------
    R = 118.0
    box(ax, R, 89.0, 62.0, 8.0, "跑路 escape（危险时 / 落地见人时）",
        fc=BAD, bold=True, fs=11)
    box(ax, R, 79.0, 62.0, 7.5, "收无人机（按一下）+ 全松两遍", fc=HOT, fs=9.8)

    lv = [
        ("①", "「安全点」窗：读文字挑最靠下那一行\n右键 → 读文字点「跃迁至 0 m 内」"),
        ("②", "「友军」窗：最近的那一栋（星门跳过）"),
        ("③", "「跃迁」窗：最近的建筑\n（星门跳过；贴脸的 < 1000 km 也跳过）"),
    ]
    y = 66.0
    for tag, txt in lv:
        box(ax, R, y, 62.0, 11.0, f"{tag}　{txt}", fc=BOX, fs=9.2)
        arrow(ax, (R, y + 5.5 + 2.0), (R, y + 5.5), lw=1.3)
        y -= 13.0

    box(ax, R, 26.0, 62.0, 11.0,
        "每一级点完都要看到真起跳\n（跃迁字样 / 速度 AU/s）\n不行 → 换下一级",
        fc=GOOD, fs=9.2)
    arrow(ax, (R, 40.0), (R, 31.5))
    box(ax, R, 12.0, 62.0, 9.5, "三级都不行 → 报警「手动跳」\n← 回主循环", fc=BAD, fs=9.5)
    arrow(ax, (R, 20.5), (R, 16.8))

    ax.set_title("图 2　打怪内循环　与　跑路三级",
                 fontsize=16, color=INK, pad=14, fontweight="bold")
    fig.savefig(path, dpi=165, facecolor="white",
                bbox_inches="tight", pad_inches=0.22)
    plt.close(fig)


def main() -> int:
    out = Path(__file__).resolve().parent
    draw_main(out / "flow-main.png")
    draw_fight(out / "flow-fight.png")
    print("写好了：")
    print(f"  {out / 'flow-main.png'}")
    print(f"  {out / 'flow-fight.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
