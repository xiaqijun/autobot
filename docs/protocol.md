# JDKEY 自动键盘鼠标 —— 通信协议（逆向）

本文是从官方 `AutoKeyBoard.dll`（x64/x86，2019-08-06 版）反汇编得到的**完整通信协议**。
据此可以在任意语言/平台上自行实现驱动，无需官方 DLL。

逆向证据见 [`reverse-engineering.md`](reverse-engineering.md)。

---

## 1. 设备识别

| 项 | 值 |
| --- | --- |
| VendorID | `0x16C0` |
| ProductID | `0x0900` |
| 厂商字符串 | `JDKEY.CN` |
| 产品字符串 | `AutoKeyBoard` |
| 设备类型 | USB 复合设备，对外暴露 3 个 HID 顶层集合 |
| 控制通道 | **接口 1**（`usage_page=0xFFA0`、`usage=0x00A2`），64 字节 Output 报文，无 Report ID |

### 1.1 三个接口（实测枚举结果）

| # | 接口 | usage_page | usage | 名称 | 用途 |
| --- | --- | --- | --- | --- | --- |
| 0 | MI_00 Col01 | `0x0001` | `0x0006` | `...\KBD` | 键盘（Output 只有 1 字节 LED 报文） |
| 1 | MI_00 Col02 | `0x0001` | `0x0002` | — | 鼠标（只有 Input） |
| 2 | **MI_01** | **`0xFFA0`** | **`0x00A2`** | — | **控制通道（64 字节 Output）** |

接口 2 的报文描述符（HID descriptor 片段）：

```
06 A0 FF        Usage Page (0xFFA0)          ; 供应商自定义
09 A2           Usage (0xA2)
A1 01           Collection (Application)
  09 A6           Usage (0xA6)
  15 81 25 7F     Logical Min/Max (-127 .. 127)
  75 08 95 40     Report Size 8, Report Count 64
  91 02           Output (Data,Var,Abs)      ; ← 64 字节输出报文，无 Report ID
  09 A3 ... B1 02 Feature (1 字节)
  09 A4 ... B1 02 Feature (63 字节)
C0              End Collection
```

**实测**：只有接口 2 接受 65 字节写入；向接口 0/1 写同样内容会直接失败。
所以自实现时必须按 `usage_page=0xFFA0 && usage=0x00A2` 挑选接口，
而不能像官方 DLL 那样「取第一个 VID/PID 匹配的接口」。

### 1.2 官方 DLL 的打开流程

（`JDKey_OpenKM` → 内部 `OpenKM(vid, pid, &handle)`，反汇编还原）

```
HidD_GetHidGuid(&hidGuid)
hDevInfo = SetupDiGetClassDevsA(&hidGuid, NULL, NULL, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)  // 0x12
for i in 0 .. 31:
    SetupDiEnumDeviceInterfaces(hDevInfo, NULL, &hidGuid, i, &did)
    SetupDiGetDeviceInterfaceDetailA(...)      // 先探测长度，再取路径（缓冲 4096 字节）
    h = CreateFileA(path, GENERIC_READ|GENERIC_WRITE, FILE_SHARE_READ|FILE_SHARE_WRITE,
                    NULL, OPEN_EXISTING, 0, 0)
    HidD_GetAttributes(h, &attr{Size=12})
    if attr.VendorID == 0x16C0 && attr.ProductID == 0x0900:
        handle = h; return TRUE
    CloseHandle(h)
return FALSE
```

要点：

- 匹配条件**只有 VID + PID**，不校验接口号、不校验字符串、不校验 Usage Page。
  （所以不同系统的枚举顺序不同时，官方 DLL 有可能挑到写不进去的键盘集合而失败。）
- 打开失败时全局句柄保持 `INVALID_HANDLE_VALUE (-1)`；
  `JDKey_KeyBoard` / `JDKey_Mouse` 在句柄为 -1 时直接返回 `FALSE`，不会误写。
- 若 VID/PID 不匹配，`JDKey_OpenKM()` 返回 `FALSE`（官方示例会弹「打开设备失败!」）。

---

## 2. 报文格式

所有命令都用 `WriteFile` 向设备写入**固定 65 字节**：

- 第 1 字节 = `0x00`：HID Report ID。设备**不使用 Report ID**，所以此处为占位 0。
- 其后 64 字节为 HID 输出报文本体，未用到的字节填 `0`。

> 键盘和鼠标共用同一套 64 字节报文体，靠**报文体第 1 字节**区分类型：
> `0x02` 表示鼠标，其余合法值表示键盘的 `mode`（`0x01/0x03/0x04/0x05`，永远不等于 0x02）。

### 2.1 键盘报文

```
偏移(整体)  偏移(本体)  值              说明
   0           -        0x00            Report ID 占位
   1           0        mode            模式，见 §3
   2           1        modifiers       修饰键位掩码，见 §4
   3           2        0x00            保留（HID 标准里也是 reserved）
   4           3        key1            HID Usage ID，见 §6
   5           4        key2
   6           5        key3
   7           6        key4
   8           7        key5
   9           8        key6
  10..64       -        0x00            填充
```

- 一次最多 6 个普通键（`key1..key6`），最多同时按下 6 键，与官方说明一致。
- 键位为 **USB HID Keyboard Usage ID**（`a`=4、`Enter`=40、`F1`=58 …），
  与 `AutoKeyBoard.h` 里的 `KEY_xxx` 宏一一对应，完整表见 §6。
- 未使用的键位填 `0`（`0` 是 HID 里的 "No Event"）。

### 2.2 鼠标报文

```
偏移(整体)  偏移(本体)  值              说明
   0           -        0x00            Report ID 占位
   1           0        0x02            类型 = 鼠标（固定）
   2           1        buttons         按键状态位掩码，见 §5
   3           2        dx               int8，正=右移，负=左移
   4           3        dy               int8，正=下移，负=上移
   5           4        int8            滚轮：+1 = 向上滚一格，-1 = 向下（见下方说明）
   6..64       -        0x00            填充
```

- `dx`/`dy` 是**相对位移**，单位由系统鼠标加速决定（受指针速度设置影响）。
- `buttons` 是**状态**而不是瞬时事件：本报文写入什么状态，设备就保持什么状态。
- 官方 `JDKey_Mouse(BYTE flag, int x, int y)` 只取 `x`/`y` 的**低 8 位**再当有符号数使用，
  因此实际有效范围是 `-128 ~ +127`，`+128` 会被解释成 `-128`。

---

## 3. 键盘模式（mode）

官方头文件定义 4 个 `MODE_*`，DLL 把它们**重映射**成设备真正接收的值：

| 官方宏 | DLL 内部值 | 传进报文的 mode | 行为 |
| --- | --- | --- | --- |
| `MODE_NORMAL` (0) | 0 | `0x03` | 正常：按键 100ms 后自动弹起 |
| `MODE_FAST` (1) | 1 | `0x04` | 快速：按键 10ms 后自动弹起 |
| `MODE_HUMAN` (2) | 2 | `0x01` | 人手：模拟人手按键的先后顺序 |
| `MODE_NAKED` (3) | 3 | `0x05` | 全控：按键不会自动弹起 |

> 注意映射是错位的：传 `0` 得到 `3`，传 `2` 得到 `1`。直接写 HID 时填右列的值。
>
> 传非法的 mode（>3）时官方 DLL 直接返回 `FALSE`，不发送。

`MODE_NAKED` 的用法（推住不放 / 人工控制时长）：

```c
JDKey_KeyBoard(MODE_NAKED, 0, KEY_a, 0,0,0,0,0);   // 按下 a，保持
Sleep(800);
JDKey_KeyBoard(MODE_NAKED, 0, 0, 0,0,0,0,0);       // 全 0 报文 = 全部弹起
```

---

## 4. 键盘修饰键位掩码（modifiers）

| bit | 值 | 键 |
| --- | --- | --- |
| 0 | `0x01` | 左 Ctrl |
| 1 | `0x02` | 左 Shift |
| 2 | `0x04` | 左 Alt |
| 3 | `0x08` | 左 GUI（Windows 键） |
| 4 | `0x10` | 右 Ctrl |
| 5 | `0x20` | 右 Shift |
| 6 | `0x40` | 右 Alt |
| 7 | `0x80` | 右 GUI |

可组合，如 `Ctrl+Shift+Esc` → `0x01 | 0x02` + `KEY_ESC`。

---

## 5. 鼠标按键位掩码（buttons）

| bit | 值 | 键 |
| --- | --- | --- |
| 0 | `0x01` | 左键 |
| 1 | `0x02` | 右键 |
| 2 | `0x04` | 中键 |

示例：按下左键 → `buttons=0x01, dx=0, dy=0`；松开 → `buttons=0x00, dx=0, dy=0`。

### bit 3 以上**不是侧键** ✗（2026-10-20 实测）

标准 HID 鼠标里 `1<<3` / `1<<4` 是 X1（后退）/ X2（前进），**这个设备没有** ✗：

* 厂商头文件 `vendor/.../AutoKeyBoard.h` 只定义了 `FLAG_MOUSE_LEFT/RIGHT/CENTER` 三个 ✓
* 挂 **低级鼠标钩子**（`WH_MOUSE_LL`）实测：发 `1<<3` / `1<<4` **抓不到任何
  `WM_XBUTTON` 事件** ✗（对照组 `1<<0/1/2` 都能抓到 `WM_*BUTTONDOWN/UP` ✓）
* 更坑：发这些高位会**蹦出莫名其妙的左键事件** ✗（发 `1<<3` 冒出"左键按下" ✓、
  发 `1<<4` 冒出"左键弹起" ✓）—— 固件不认 = 未定义行为 ✓

**结论：buttons 只填 0~7** ✓（`0x07` = 三键同按）。

---

## 6. 键码表（HID Keyboard Usage ID）

与 `vendor/JDKEY_DK_190806/API/AutoKeyBoard.h` 中 `KEY_xxx` 宏完全一致。

### 字母 / 数字

| 键 | 码 | 键 | 码 | 键 | 码 |
| --- | --- | --- | --- | --- | --- |
| a/A | 4 | j/J | 13 | s/S | 22 |
| b/B | 5 | k/K | 14 | t/T | 23 |
| c/C | 6 | l/L | 15 | u/U | 24 |
| d/D | 7 | m/M | 16 | v/V | 25 |
| e/E | 8 | n/N | 17 | w/W | 26 |
| f/F | 9 | o/O | 18 | x/X | 27 |
| g/G | 10 | p/P | 19 | y/Y | 28 |
| h/H | 11 | q/Q | 20 | z/Z | 29 |
| i/I | 12 | r/R | 21 | | |

| 键 | 码 | 键 | 码 |
| --- | --- | --- | --- |
| 1/! | 30 | 6/^ | 35 |
| 2/@ | 31 | 7/& | 36 |
| 3/# | 32 | 8/* | 37 |
| 4/$ | 33 | 9/( | 38 |
| 5/% | 34 | 0/) | 39 |

> 上档符号（`!@#$…`）和字母大写需要配合 `Shift` 修饰位。

### 编辑 / 控制键

| 键 | 宏 | 码 | 键 | 宏 | 码 |
| --- | --- | --- | --- | --- | --- |
| Enter | `KEY_ENTER` | 40 | Insert | `KEY_Insert` | 73 |
| Esc | `KEY_ESC` | 41 | Home | `KEY_Home` | 74 |
| Backspace | `KEY_BACKSPACE` | 42 | PageUp | `KEY_PageUp` | 75 |
| Tab | `KEY_TAB` | 43 | Delete | `KEY_Delete` | 76 |
| Space | `KEY_SPACE` | 44 | End | `KEY_End` | 77 |
| `-` `_` | `KEY_DASHES` | 45 | PageDown | `KEY_PageDown` | 78 |
| `=` `+` | `KEY_EQUAL` | 46 | → | `KEY_RightArrow` | 79 |
| `[` `{` | `KEY_LEFT_BR` | 47 | ← | `KEY_LeftArrow` | 80 |
| `]` `}` | `KEY_RIGHT_BR` | 48 | ↓ | `KEY_DownArrow` | 81 |
| `\` `|` | `KEY_BACKSLASH` | 49 | ↑ | `KEY_UpArrow` | 82 |
| `;` `:` | `KEY_FENHAO` | 51 | CapsLock | `KEY_CAPSLK` | 57 |
| `'` `"` | `KEY_MAOHAO` | 52 | PrintScreen | `KEY_PrtSc` | 70 |
| `` ` `` `~` | `KEY_DUNHAO` | 53 | ScrollLock | `KEY_ScrLK` | 71 |
| `,` `<` | `KEY_DOUHAO` | 54 | Pause | `KEY_Pause` | 72 |
| `.` `>` | `KEY_DIAN` | 55 | | | |
| `/` `?` | `KEY_SLASH` | 56 | | | |

> 码 50（Keyboard Non-US `#`/`~`）官方未定义，`AutoKeyBoard.h` 中被注释掉了。

### 功能键

| 键 | 码 | 键 | 码 | 键 | 码 |
| --- | --- | --- | --- | --- | --- |
| F1 | 58 | F5 | 62 | F9 | 66 |
| F2 | 59 | F6 | 63 | F10 | 67 |
| F3 | 60 | F7 | 64 | F11 | 68 |
| F4 | 61 | F8 | 65 | F12 | 69 |

### 小键盘

| 键 | 宏 | 码 | 键 | 宏 | 码 |
| --- | --- | --- | --- | --- | --- |
| NumLock | `KEYPAD_NumLock` | 83 | 4 | `KEYPAD_4` | 92 |
| `/` | `KEYPAD_BACKSLASH` | 84 | 5 | `KEYPAD_5` | 93 |
| `*` | `KEYPAD_XINHAO` | 85 | 6 | `KEYPAD_6` | 94 |
| `-` | `KEYPAD_SUB` | 86 | 7 | `KEYPAD_7` | 95 |
| `+` | `KEYPAD_ADD` | 87 | 8 | `KEYPAD_8` | 96 |
| Enter | `KEYPAD_ENTER` | 88 | 9 | `KEYPAD_9` | 97 |
| 1 | `KEYPAD_1` | 89 | 0 | `KEYPAD_0` | 98 |
| 2 | `KEYPAD_2` | 90 | `.` | `KEYPAD_DIAN` | 99 |
| 3 | `KEYPAD_3` | 91 | | | |

### 扩展功能键

| 键 | 宏 | 码 |
| --- | --- | --- |
| Power | `KEY_POWER` | 102 |
| Help | `KEY_HELP` | 117 |
| Mute | `KEY_MUTE` | 127 |
| Volume Up | `KEY_VOLUME_UP` | 128 |
| Volume Down | `KEY_VOLUME_DOWN` | 129 |

---

## 7. 参考实现（伪代码）

```python
# 需要 hidapi；enumerate(0x16C0, 0x0900) 拿到设备后
def send(dev, payload64: bytes):
    assert len(payload64) == 64
    dev.write(b"\x00" + payload64)          # 前导 0x00 = Report ID 占位

MODE = {0: 0x03, 1: 0x04, 2: 0x01, 3: 0x05}          # NORMAL/FAST/HUMAN/NAKED

def keyboard(dev, mode=1, mods=0, keys=()):
    ks = list(keys)[:6] + [0] * (6 - len(keys))
    send(dev, bytes([MODE[mode], mods, 0x00, *ks] + [0] * 54))

def mouse(dev, buttons=0, dx=0, dy=0):
    dx &= 0xFF; dy &= 0xFF                            # 低 8 位，有符号
    dx = dx - 256 if dx > 127 else dx
    dy = dy - 256 if dy > 127 else dy
    send(dev, bytes([0x02, buttons, dx & 0xFF, dy & 0xFF, 0x00] + [0] * 58))
```

对应的官方调用：

| 官方 API | 等价报文 |
| --- | --- |
| `JDKey_OpenKM()` | 按 VID/PID 打开 HID 设备接口 |
| `JDKey_KeyBoard(mode, flag, k1..k6)` | 键盘报文 |
| `JDKey_Mouse(flag, x, y)` | 鼠标报文 |
| `JDKey_CloseKM()` | 关闭句柄 |

---

## 8. 已知限制

- **滚轮已实机验证可用**（原先记的是"未验证"）。官方 DLL 里那一字节恒填 0，
  但设备固件是认的：

  | 写入字节 | 有符号解释 | 效果 |
  | --- | --- | --- |
  | `0x01` | +1 | 向上滚 **1 格** |
  | `0xFF` | −1 | 向下滚 **1 格** |
  | `0x04` | +4 | 向上滚 4 格（单次报文可带多格） |

  **1 单位 = 1 格 = 标准鼠标的 120 delta**（用 Tk 探针收 ``WM_MOUSEWHEEL`` 量的）。
  单次报文最多 ±127 格，超过要自己拆成多条 ——
  ``JDKeyDevice.scroll()`` 已经处理了。

  验证脚本当年是 ``scripts/test_wheel.py`` / ``test_scroll.py``（**已清理** ✗ ——
  git 历史 ``13cd566~1`` 里在 ✓）；现在的滚动回归有单元测试钉住：
  ``tests/test_mouse_buttons.py`` ✓。
- **无绝对坐标**：只能相对移动，要定位需自行读光标位置再算差值。
- **无回读**：只能写，不能查询设备状态（如按键是否真的生效）。
- **无按下/弹起分离**：键盘靠 `mode` + 超时控制时长，或 `MODE_NAKED` 手动弹起。
- **鼠标按键状态保持**：忘记松开会导致按键一直按住，注意配对按/放。
- `+128` 会被解释为 `-128`：移动量务必落在 `-128 ~ +127`。
- 设备没有官方提供的序列号/唯一 ID，多台同时接入时只能靠接口顺序区分。
