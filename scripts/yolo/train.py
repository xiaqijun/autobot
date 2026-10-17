"""训练"窗口检测"模型（ultralytics YOLO，**CPU 就够**）。

    uv run python scripts/yolo/train.py                 # 默认 100 轮
    uv run python scripts/yolo/train.py --epochs 200
    uv run python scripts/yolo/train.py --model yolov8n.pt

数据要从 ``ui_profiles/yolo/{images,labels}`` 来（collect.py 采、label.py 标）✓
本脚本会按固定规则切出训练/验证集，放到 ``ui_profiles/yolo/dataset/`` ✓。

为什么把平移增强调得很大（translate=0.4）
-----------------------------------------
我们的样本**布局几乎一模一样**（窗口都摆在同一处）—— 模型很容易"背下坐标" ✗：

    "总览永远在 (1400,170)" —— 这种"知识"看着很准，**一挪窗口就废** ✗✗

而我们要的恰恰是"不写死坐标" ✓。所以把平移/缩放增强拉大，
逼它**去认窗口长什么样**（边框、标题栏、内部纹理）✓ —— 那才是能用的鲁棒 ✓。
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
YOLO_DIR = _HERE.parent.parent / "ui_profiles" / "yolo"

CLASSES = ["scanner", "warpwin", "local", "spawn", "friendly", "safespot", "drones",
           "prod"]
"""1 扫描器 / 2 跃迁窗口 / 3 本地(Local) / 4 刷怪(总览) / 5 友军(总览)
6 安全点 / 7 无人机 / 8 生产（= 残骸来源 ✓ 加在最后，老样本标签不废 ✓）。"""

VAL_EVERY = 5
"""每 5 张抽 1 张当验证集。"""


def build_dataset() -> Path:
    """把 images/labels 切好 -> dataset/{images,labels}/{train,val} + data.yaml"""
    src_img, src_lab = YOLO_DIR / "images", YOLO_DIR / "labels"
    imgs = sorted(p for p in src_img.glob("*.png"))
    if not imgs:
        raise SystemExit(f"{src_img} 里没图 —— 先跑 collect.py")
    dst = YOLO_DIR / "dataset"
    if dst.exists():
        shutil.rmtree(dst)
    for split in ("train", "val"):
        (dst / "images" / split).mkdir(parents=True, exist_ok=True)
        (dst / "labels" / split).mkdir(parents=True, exist_ok=True)
    n_train = n_val = 0
    val_idx = set(range(VAL_EVERY - 1, len(imgs), VAL_EVERY))
    if not val_idx and len(imgs) > 1:
        # 图少的时候上面一条会**一张都抽不出来** ✗ -> ultralytics 直接报错
        # （"Error loading data from .../images/val"）。至少留 1 张给验证。
        val_idx = {len(imgs) - 1}
    if len(imgs) == 1:
        val_idx = {0}                    # 只有一张：训练/验证都用它（只为跑通）
    for i, p in enumerate(imgs):
        split = "val" if i in val_idx else "train"
        shutil.copy2(p, dst / "images" / split / p.name)
        lp = src_lab / f"{p.stem}.txt"
        if lp.exists():                      # 没标的当负样本（教它"这儿没有窗口"✓）
            shutil.copy2(lp, dst / "labels" / split / lp.name)
        if split == "val":
            n_val += 1
        else:
            n_train += 1
    yaml_path = dst / "data.yaml"
    yaml_path.write_text(
        f"path: {dst.as_posix()}\ntrain: images/train\nval: images/val\n"
        f"names:\n" + "".join(f"  {i}: {c}\n" for i, c in enumerate(CLASSES)),
        encoding="utf-8")
    print(f"数据集：train {n_train} 张 / val {n_val} 张"
          f"（负样本也算，别浪费 ✓）")
    return yaml_path


def main() -> int:
    ap = argparse.ArgumentParser(description="训练窗口检测模型")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--imgsz", type=int, default=960,
                    help="输入尺寸（总览窗口比较宽，960 比默认 640 稳）")
    ap.add_argument("--model", default="yolo11n.pt", help="预训练权重（会从网上下 ✓）")
    ap.add_argument("--batch", type=int, default=4, help="CPU 上小批次更稳")
    ap.add_argument("--name", default="win", help="这次训练的名字")
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()

    data = build_dataset()

    from ultralytics import YOLO

    model = YOLO(args.model)
    model.train(
        data=str(data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        workers=2,
        # ---- 增强：为了"不背坐标"（见文件头）----
        translate=0.4,
        scale=0.5,
        fliplr=0.0,        # 左右翻会造出"镜像 UI"，EVE 里不存在，别喂 ✗
        hsv_h=0.01,
        hsv_s=0.30,
        hsv_v=0.30,
        mosaic=1.0,
        # ---- 输出 ----
        project=str(YOLO_DIR / "runs"),
        name=args.name,
        exist_ok=True,
        plots=True,
    )
    best = YOLO_DIR / "runs" / args.name / "weights" / "best.pt"
    print(f"\n模型：{best}")
    print(f"下一步：uv run python scripts/yolo/detect.py --model \"{best}\"")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
