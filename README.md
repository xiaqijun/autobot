# autobot

基于 **九鼎 JDKEY 自动键盘鼠标（Auto Keyboard & Mouse）** 的自动化控制库与命令行工具。

设备是一个 USB 接口的 HID 设备，被电脑识别为**普通键盘/鼠标**，按键与移动实际由程序控制，
用于自动化测试、无人值守操作等场景（对系统是标准 HID，免驱）。

> **本项目不依赖官方 `AutoKeyBoard.dll`。** 官方 DLL 的通信协议已完整逆向，
> 由 `src/autobot/jdkey.py` 直接写 HID 输出报文实现。协议细节见
> [`docs/protocol.md`](docs/protocol.md)，实测验证见 [`docs/verification.md`](docs/verification.md)。

---

## 快速开始

需要 [uv](https://docs.astral.sh/uv/)（已在本机安装于 `%USERPROFILE%\.local\bin`）。

```powershell
uv sync                  # 创建虚拟环境并装依赖
uv run autobot info      # 查看设备接口，确认控制通道
```

> 控制 EVE 的用法见 [`docs/flow.md`](docs/flow.md)：
> `uv run python scripts/gui.py`（图形面板 ✓）或 `uv run python scripts/bot.py --check`（命令行预检 ✓）。

### 命令行

```powershell
uv run autobot key a                      # 按一次 a
uv run autobot key a --shift              # Shift+A
uv run autobot key enter --hold 0.5       # 按住 Enter 半秒
uv run autobot text "Hello world"         # 输入一段文本
uv run autobot text "Hello world" -H      # 拟人打字（间隔不等、偶发停顿）
uv run autobot hotkey ctrl shift esc      # 同时按下多个键
uv run autobot move 50 -20                # 相对移动鼠标
uv run autobot move 300 150 -H            # 拟人轨迹移动
uv run autobot moveto 960 540             # 绝对定位（闭环，误差 ≤2px）
uv run autobot moveto 960 540 -H          # 拟人接近（容差放宽）
uv run autobot click right --count 2      # 右键双击
uv run autobot click left -H              # 拟人点击
uv run autobot press left                 # 按住左键不放
uv run autobot release                    # 松开所有鼠标键和键盘键
```

### 作为库使用

```python
import random
from autobot import JDKeyDevice, Mode, Modifier, MouseButton
from autobot.human import HumanProfile

with JDKeyDevice() as km:
    # ── 直接控制（快、准）
    km.press("a", modifiers=Modifier.LSHIFT)      # Shift+A
    km.type_text("hello123")
    km.move(120, 0)                               # 相对移动（开环，超过 ±127 自动拆分）
    km.move_to(960, 540)                          # 绝对定位（闭环，误差 ≤2px）
    km.click(MouseButton.LEFT)

    # ── 拟人化操作（像人，不追求精准）
    rng = random.Random()                         # 用同一个随机源可复现
    km.move_human(400, -200, rng=rng)             # 弯曲轨迹 + 变速 + 抖动
    km.move_to_human(960, 540, rng=rng)           # 拟人接近 + 小幅修正
    km.click_human(rng=rng)                       # 停顿、随机按住时长
    km.type_human("hello world", rng=rng)         # 击键间隔不等、偶发停顿

    # 或整体调参
    km.type_human("lorem ipsum", profile=HumanProfile(speed=1.4, typo_prob=0.03))
```

---

## 协议速查

设备：`VID 0x16C0` / `PID 0x0900`，厂商串 `JDKEY.CN`，产品串 `AutoKeyBoard`。

对外暴露 3 个 HID 顶层集合，**控制通道是其中的接口 1**：

| 接口 | usage_page / usage | 作用 |
| --- | --- | --- |
| MI_00 Col01 | `0x0001` / `0x0006` | 键盘（系统看到的那把键盘） |
| MI_00 Col02 | `0x0001` / `0x0002` | 鼠标（系统看到的那只鼠标） |
| **MI_01** | **`0xFFA0` / `0x00A2`** | **控制通道：64 字节 Output 报文，无 Report ID** |

所有命令都写往控制通道，共 **65 字节**（1 字节 Report ID 占位 `0x00` + 64 字节报文体）：

```
键盘报文体:  [ mode, modifiers, 0x00, k1, k2, k3, k4, k5, k6, 0x00 × 55 ]
鼠标报文体:  [ 0x02, buttons, dx(int8), dy(int8), 0x00, 0x00 × 59 ]
```

报文体首字节是类型判别：`0x02` 是鼠标，其余是键盘的 mode。

mode 与官方 `MODE_*` 宏是**错位映射**的（官方 DLL 内部做了转换）：

| 官方宏 | 设备实际值 | 行为 |
| --- | --- | --- |
| `MODE_NORMAL` (0) | `0x03` | 100ms 后自动弹起 |
| `MODE_FAST` (1) | `0x04` | 10ms 后自动弹起 |
| `MODE_HUMAN` (2) | `0x01` | 模拟人手按键顺序 |
| `MODE_NAKED` (3) | `0x05` | 不自动弹起，需显式弹起 |

---

## 踩坑清单

- **鼠标位移受 Windows 指针加速放大**：报文里的位移 ≠ 屏幕像素。
  实测「指针速度 10/20 + 加速开」时，发送 40px 实际走了 57px，发送 300px 实际走了 743px。
  **开环定位（`move()`）不可能做到像素级准确**；要精确落点请用 **`move_to()`**（闭环，
  实测 1px 容差下 10/10 达标、平均 97ms）。
- **鼠标的 `dx`/`dy` 是 int8**：只有 `-128 ~ +127`。`+128` 会被当成 `-128`。
  `JDKeyDevice.move()` 已自动拆分，但 `mouse()` 是裸接口，不做保护。
- **鼠标按键是状态保持的**：按下后不再次发送就不会弹起，务必配对调用。
- **键盘按键时长由 mode 决定**，不是由调用方决定；要精确控制时长用 `Mode.MANUAL` +
  `key_up()`。
- **只写了键盘/鼠标两个集合的话会失败**：必须挑 `usage_page=0xFFA0 && usage=0x00A2` 的接口，
  实测向键盘/鼠标集合写 65 字节直接返回失败。
- **没有滚轮 API**：报文体第 5 字节官方恒为 0，协议上留了位置但未验证。
- **没有回读**：设备只收不发，无法查询按键是否真的生效。
- 官方 DLL 内部是**单个全局句柄、非线程安全**；本库每个 `JDKeyDevice` 各自持有一个句柄，
  但同一设备同一时刻仍只应有一个实例。

---

## 仓库结构

```
autobot/
├─ README.md
├─ pyproject.toml                     uv 工程定义
├─ src/autobot/
│  ├─ __init__.py                     对外导出
│  ├─ jdkey.py                        驱动核心：报文构造 + 设备打开 + 键鼠 API
│  ├─ human.py                        拟人化模型：轨迹规划、节奏、打字
│  ├─ cursor.py                       光标位置读取（闭环定位用，Windows）
│  ├─ cli.py                          命令行工具
│  └─ client / ocr / vision / window / window_detect / actions / scanner / tint / hud …
│                                     EVE 客户端层（窗口识别 / OCR / 键鼠编排 ✓ 见 docs/flow.md §十）
├─ tests/                             309 项（协议层 + 客户端表面，不需要设备）
├─ scripts/
│  ├─ selftest.py                     真机功能自测（会真的动鼠标按键盘）
│  ├─ gui.py                          图形客户端（面板 —— 控制 EVE 用）
│  ├─ bot.py                          命令行客户端（流程入口）
│  └─ yolo/                           窗口识别：采样本 / 打标签 / 训练 / 验证
│     （老探针脚本已在 2026-10-17 清理，git 历史里有）
├─ docs/
│  ├─ protocol.md                     ★ 完整通信协议（逆向所得）
│  ├─ reverse-engineering.md          逆向过程与证据（RVA、机器码、自证方法）
│  └─ verification.md                 真机实测报告
├─ include/
│  └─ jdkey_hid.h                     不依赖官方 DLL 的干净 C 头文件
├─ vendor/
│  ├─ DK_JDKEY_AUTO_KEYBOARD_MOUSE_190806.rar   官方 DK 原包
│  └─ JDKEY_DK_190806/                          解包后的官方 SDK
└─ tools/
   └─ 7z.exe / 7z.dll                 便携 7-Zip，用于解 .rar（本地工具，未入库）
```

> 「官方 SDK 原包」和「解包副本」内容重复，属于有意保留（保证仓库离线自包含）。
> `tools/` 下的 7-Zip 是第三方工具，已在 `.gitignore` 排除；需要时按 `docs/reverse-engineering.md` 末尾的方式自己获取。

---

## 测试

```powershell
uv run pytest -q                          # 单元测试（309 ✓），不需要设备
uv run python scripts/selftest.py         # 真机自测（13 项，需插着设备）
uv run autobot info                       # 查看设备接口与报文描述符
```

`selftest.py` 会真的移动鼠标、按键，并让测试窗口抢焦点；结束后会把光标移回原位。
