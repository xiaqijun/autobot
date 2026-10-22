# EVE AutoPilot 技术细节（静态 + 运行证据解剖）

> 研究对象：`D:\github\Autopilot`（EVE AutoPilot / EvEAutoPilot，商业授权软件）
> 方法：**静态解剖 exe/dll + 配置全量统计 + 运行时日志分析 + 官方手册文本抽取**
> 所有结论都标了证据来源；**没证据的地方明确写"未证实"**。
> 证据文件都在同目录：`exe-strings.txt` / `yaml-schema.txt` / `log-states.txt` /
> `bot-templates.txt` / `（必读1）安装与界面设置启动.txt` / `（必读2）常规刷怪手册.txt` /
> `（选读）跳0+简单锁定射击.txt`。

---

## 0. 一页摘要

| 维度 | 结论 | 证据 |
|---|---|---|
| 形态 | Windows x64 原生加载器（PE32+，170.9 MB），内含 **.NET（WPF）** 托管程序 | PE 头 / `mscoree`×224、`coreclr`×16、`PresentationFramework`×530 |
| 保护 | **`.CLR_UEF` 节 + `Confuser` 特征**，161 MB **overlay**（加密/压缩的托管程序集与资源） | 节表 / 字符串 |
| 视觉 | **截屏 + YOLOv7 推理 + 像素采样 + 文本解析**，不读游戏内存（无行为证据） | `CopyFromScreen`/`BitBlt`/`PrintWindow`/`DwmGetWindowAttribute`；`yolov7_amd64_released.dll`（加密 blob）；日志 `(99,100,100) 0.63` |
| 输入 | `SendInput` + `SetCursorPos`（+`BlockInput` 可锁用户输入） | 字符串 ×7 / ×5 / ×3 |
| 配置 | **YAML，134 个键，YamlDotNet 13.7.1 解析** | `yaml-schema.txt`、`YamlDotNet`×96 |
| 架构 | 主窗 `FormMain.Timer0_Tick → UpdateBots()`；每个客户端一个 `SerialExecutor` worker，单 tick ≈ 300 ms | `app.log` 栈、`SerialExecutor-*.log` |
| 多开 | **串联（Serial）/ 并行（Parallel）** 两种模式，串联"同一时间只有一个号在动"，降封号概率但**吃单核**、延迟上升 | `（必读1）` PDF |
| 走位 | 5 种 `AnchorType`：`Orbitentity` / `ORBITWRECK` / `FOLLOWDRONE` / `nomove` / `Keepatrange`，另有 `GuiderAnchorType: KEEPATRANGENPC` | YAML |
| 界面 | **一键 `Sync Setting` 改写游戏 UI/总览/快捷键**；窗口必须**最大化、不可最小化** | PDF、`总览\pve.yaml` |

---

## 1. 程序形态与保护

### 1.1 PE 解剖（`EvEAutoPilot.exe`）

```
PE32+  machine=0x8664（x64）  节数=10  大小=170.9 MB  overlay=161.1 MB
  .text      vsize 0x62189c     ← 原生加载器代码
  .CLR_UEF   vsize 0xdd         ← **.NET Reactor 家族的保护特征**
  .rdata / .data / .pdata / .didat / _RDATA / .rsrc / .reloc
CLR 数据目录 = (0,0)            ← 不是"直接可运行的托管 exe"，而是**宿主**
BSJB（.NET 元数据根）出现 458 次  ← 托管元数据确实在里面
保护壳特征命中：Confuser ×4，.CLR_UEF ×2
```

**读法**：外层是**原生 x64 加载器**，真正的托管程序集（WPF 界面 + 业务逻辑）被**加密/压缩**地放在 161 MB 的 overlay 里，运行时解密加载 —— 所以静态扫描**看不到类名**，只有运行时异常栈里能看到 `EAP.FormMain.UpdateBots()`。

### 1.2 加载器导入表（458 个导入函数，节选）

```
KERNEL32 (198)  VirtualAlloc/VirtualProtect/MapViewOfFileEx/SuspendThread/
                GetThreadContext/RtlCaptureContext/RtlInstallFunctionTableCallback/
                AddVectoredExceptionHandler/WerRegisterRuntimeExceptionModule …
                ← 典型 **CoreCLR 宿主** + 动态代码/解壳所需
ADVAPI32 (20)   RegGetValueW / OpenProcessToken / AdjustTokenPrivileges / EventRegister …（提权、事件日志）
ole32 (18)      CoInitializeEx / CoCreateInstance 系 …（COM）
OLEAUT32 (28)   按序号导入（自动化类型库）
USER32 (2)      LoadStringW / MessageBoxW  ← 加载器自己只用这两个（弹错误框）
SHELL32 (1)     ShellExecuteW
CRT             约 180 个（stdio/math/string/heap …）
```

**注意**：加载器**不导入** GDI32/User32 的抓屏与输入 API —— 抓屏、点击都在**托管层**
（`System.Drawing` 的 `CopyFromScreen`、`GDI32` 的 `BitBlt` 等 P/Invoke，运行时再加载）。

### 1.3 托管层的能力清单（overlay 里的 UTF-8 元数据字符串，实测出现次数）

| 类别 | 字符串（次数） |
|---|---|
| 抓屏/窗口 | `GetClientRect`(11) `BitBlt`(11) `GetWindowRect`(9) `ClientToScreen`(9) `EnumWindows`(9) `IsWindowVisible`(9) `ReleaseDC`(9) `SetForegroundWindow`(8) `CreateCompatibleDC`(7) `FindWindow`(6) `GetForegroundWindow`(6) `ShowWindow`(17) `GetDC`(13) `WindowFromPoint`(12) `PrintWindow`(3) `CopyFromScreen`(1) `DwmGetWindowAttribute`(1) |
| 输入 | `SendInput`(7) `SetCursorPos`(5) `GetCursorPos`(13) **`BlockInput`**(3) `ResetKeyboardUsingSendInput`(1) |
| 绘图/图像 | `System.Drawing`(1270) `Bitmap`(1012) `GdiPlus`(22) |
| 托管栈 | `System.Windows`(7818) `PresentationFramework`(530) `mscoree`(224) `coreclr`(16) |
| 配置 | `YamlDotNet`(96) —— 反向查版本 **13.7.1.0** |
| 内存/进程 | `OpenProcess`(22) **`ReadProcessMemory`(3)** **`WriteProcessMemory`(2)** `VirtualQueryEx`(1) |
| 状态词 | `RESET`(65) `anchor`(34) `navigate`(34) `Bookmark`(17) `NOMOVE`(7) `Warp`(6) `warp`(2) |

> ⚠️ **诚实标注**：`ReadProcessMemory/WriteProcessMemory/VirtualQueryEx` 确实出现在文件里，
> 但**没有任何行为证据**表明它读的是 EVE 进程（可能是反调试、进程枚举、或第三方库自带）。
> 反证：所有"看不到"的日志（`no ship ui`）和手册要求（总览必须显示、窗口不能最小化）都指向**看界面**。
> 结论：**主识别链路 = 视觉/截图**；`ReadProcessMemory` 用途**未证实**。

### 1.4 伴生文件

| 文件 | 大小 | 说明 |
|---|---|---|
| `yolov7_amd64_released.dll` | 256 KB | **不是 PE**（首字节 `f4 75 0e 63…`）→ 加密/压缩的 blob，运行时由加载器解密后 P/Invoke 使用（YOLOv7 推理） |
| `Google.ProtoBuf.dll` | 18.6 MB | 序列化（日志/配置/通信） |
| `wpfgfx_cor3.dll` `PresentationNative_cor3.dll` `PenImc_cor3.dll` `D3DCompiler_47_cor3.dll` | 0.15~4.7 MB | **WPF / CoreCLR 原生依赖**（证明托管栈是 .NET Core 3.x+ 的 WPF） |
| `vcruntime140_cor3.dll` | | VC 运行库 |
| `w_*.mp3` | 10 KB ×10 | 报警音：`hostile`/`blue`/`dc`(掉线)/`officer`(出官员)/`boss`/`ess`/`squadron`… |
| `botTemplates\*.yaml` | 62~109 B | **机器人逻辑模板**（见 §10） |
| `settings\` | 6 个 | 全局设置 |
| `logs\` | 83 个（最大 18.6 MB） | 每角色一份运行日志 + 一个 `SerialExecutor` 调度日志 |

---

## 2. 运行时架构

### 2.1 主循环（`app.log` 的异常栈 + `SerialExecutor-*.log`）

```
at EAP.FormMain.UpdateBots()
at EAP.FormMain.Timer0_Tick(Object sender, EventArgs e)
```
- **`FormMain` 一个 WinForms/WPF 定时器**驱动；每次 Tick 调 `UpdateBots()` 遍历所有受管客户端
- 实际执行走 **`SerialExecutor`**（串行执行器）：`SerialExecutor initiated with 1 worker(s)`，
  每客户端任务 300~320 ms 一次：
  ```
  Worker 2 run bot EVE - Marathonia Vex started 083255 (delay 2612750ms)
  Worker 2 run bot EVE - Marathonia Vex finished in 317ms
  ```
  `delay` 在 16.5 MB 调度日志里出现 **140,933 次** = 每个任务的节流参数
- 一个进程管多开：日志里同时有 `Marathonia Vex / Wex / Xex` 三个客户端

### 2.2 串联 / 并行模式（`（必读1）安装与界面设置启动.pdf` 原文）

> 此为是否开启**串联模式**（同一时间只有一个号在操作，理论上会降低封号概率，但也会增加损船风险）
> 开启串联模式后**吃单核 CPU**，如果你的 CPU 单核过于垃圾，并且开了很多号，ticket（操作延迟）时间会变很长，
> 如右侧图 **Serial 4** 意思为 4 开，**969 意味着延迟有 1 秒**。一般控制在 **2000** 内问题都不大。
> 切换模式要**手动删掉一个 Mode 文件**（`SerialMode` / `ParallelMode`）后重启。

**这是很值得抄的架构决策**：多开时"同一时刻只让一个号动"，既省 CPU 竞争又降检测风险。

---

## 3. 识别层（它怎么"看"屏幕）

### 3.1 三种观察手段

1. **截图**：`CopyFromScreen`（.NET `Graphics.CopyFromScreen`）+ `BitBlt`/`CreateCompatibleDC`/`GetDC`
   （GDI 抓取）+ `PrintWindow`/`DwmGetWindowAttribute`（拿未裁剪窗口画面）。`Bitmap` 出现 1012 次。
2. **YOLOv7 推理**：`yolov7_amd64_released.dll`（加密），日志里每行开头的**置信度**
   （`0.63`、`0.64`）就是检测输出。
3. **文本/像素**：日志每行开头 `(99, 100, 100)` / `(100, 100, 100)` 是**采样的像素颜色**
   （RGB/BGR 三元组），用来判 UI 状态（如"格子里有没有东西"）。

### 3.2 日志格式（每 tick 一行，分析行为的金矿）

```
(99, 100, 100) 0.63 / HOSTILE / RESET / 0 / retreat:1 rat:0 warp:0 loot:0 / 0 / 0 / 0
no ship ui / HIDING / RESET / 0 / retreat:-1 rat:0 warp:0 loot:0 / 0 / 196 / 0.086
```

拆解：`像素色 / 置信度 / 主状态 / 次状态 / 计数 / 递增计数器(retreat,rat,warp,loot,navigate) / …`

- 主状态词：`HOSTILE`（本地有敌对）、`HIDING`（躲着）、`RESET`（重置走位）、`NOMOVE`（当前走位策略）
- 其它日志行：`wait for hostile to leave`、`no ship ui`（看不到飞船 UI = 被遮挡/最小化/在空间站）
- 计数器：`update / retreat / rat / warp / loot / navigate`（增量式，如 `navigate:110` = 导航次数）
- 状态词统计（18.6 MB 样本）：`NOMOVE` 8772 次 —— 与配置 `AnchorType: nomove` 对应 ✓

### 3.3 文本解析（本地窗 + 声望）

日志里逐字打出本地频道内容：
```
Zaracob Von-
Iona Gonemion-Pilot is in your Capsuleer corporation
MStrike-Pilot has No Standing.
Nine -L-Pilot is in your alliance
```
→ 与 `HostileTags: [Terrible,Bad,No,Neutral]`、`BlueTags: [Good,Excellent]` 配合判敌友
（`Standing`/`corporation`/`alliance` 都在文字里，说明是**读文本 + 关键字匹配**，不是读内存声望）。

### 3.4 前置要求（同 PDF，说明它依赖界面的程度）

- **窗口模式最大化，不可以最小化**；界面元素必须**可见且可点击**
- 本地频道**除 Local 不得叠加其它频道**（否则识别不到本地）
- 总览 `PVE` 箭头**朝下**、`PVE/ENTITY/WRECK` 建议 name 箭头**朝上**（ENTITY 显示不全则走位会错）
- **位标 3 必须放屏幕上方**，否则"有可能错位导致跃迁失败"
- 首次进入低安/跳桥的**弹框要预先屏蔽**、钱包要激活跳桥付费（否则右键被挡）

---

### 3.5 菜单是怎么"识别"的 —— **它根本不识别菜单** ✗

**实测字符串命中（exe 内 UTF-8）**：

| 中文串 | 次数 | | 中文串 | 次数 |
|---|---|---|---|---|
| `跃迁` | **0** | | `菜单` | 38 |
| `总览` | **0** | | `右键` | 5 |
| `环绕` | **0** | | `偏移` | 11 |
| `设置终点` | **0** | | `坐标` | 11 |
| `保存地点` | **0** | | `停靠` | 10 |
| `锁定目标` | **0** | | `距离` | 8 |

游戏菜单里的字（跃迁/环绕/设置终点/保存地点/锁定目标）**一个都没有** ✓
→ 它**不做菜单 OCR**，而是：

1. **能用命令的全走快捷键**：`settings\core_user_.dat` 里存的是 **EVE 自己的命令名**——
   `CmdDronesEngage` / `CmdDronesReturnToBay` / `CmdReconnectToDrones` / `CmdRefreshProbeScan` /
   `CmdCreateBookmark` / `OpenInventory` / `CmdSelectNextTarget` / `CmdShowItemInfo` /
   `CmdLaunchAllFighters` / `CmdRecallSelectedFightersToTubes` / `CmdToggleSolarSystemMap` …
   （这些就是 EVE"快捷键设置"里的命令 id ✓）
2. **没有命令的动作才右键 + 按坐标点**：跃迁距离、环绕、停靠、保存地点这些**只在右键菜单里**，
   它就按 **固定偏移 / 固定序号** 点。

**为什么它敢用坐标点** —— 因为它把界面**变成了自己认识的样子**：

3. **`Sync Setting` 直接改写 EVE 客户端自己的设置文件**
   （`settings\core_char_.dat` / `core_user_.dat` 是 **protobuf**，里面全是 EVE 原生键：
   `defaultTypeOrbitDist`（默认环绕距离）、`defaultTypeKeepAtRangeDist`、
   `overviewScroll2`、`SortHeadersSettings2`、`probescannerwindow_resultScrollList`、
   `chatchannels`、`bookmarks`、`localLocations`、`targetOrigin`、`slotOrder` …）
   → 总览列/排序/滚动位置、快捷键、UI 布局、**默认环绕距离**全被它写好 ✓
4. 配置里的距离档也正好是菜单的**固定顺序**：
   `DefaultWarpToAnomDistanceKM: 0/10/20/30/50/100`（EVE 跃迁子菜单的档位 ✓）、
   `EntityToAnchor` 的 `500 m/1,000/2,500/5,000/7,500/10 km/15/20/25/30 km`（环绕子菜单档位 ✓）
   → 序号 × 行高 + 起点偏移 = 点击坐标。

**手册里那些看着"莫名其妙"的要求，其实就是坐标点击的前置条件**：
窗口必须最大化且不可最小化、框 1–7 不得被遮盖、**导航区必须无遮挡"可以右键"**、
**位标 3 必须放屏幕上方**（原文："否则有可能错位导致跃迁失败"）、弹框必须预先屏蔽。

> 综述：**它的"识别"= 一次性的界面固定（改游戏设置文件）+ 运行时的坐标点击**，
> 没有菜单 OCR，也没有菜单模板匹配。快 ✓ 但换分辨率/UI 缩放/窗口位置就会崩 ✗。

## 4. 动作层（它怎么"动"）

| 手段 | 证据 |
|---|---|
| `SendInput`（键鼠注入） | 字符串 ×7 |
| `SetCursorPos` + `GetCursorPos` | ×5 / ×13（先对位再点） |
| `WindowFromPoint` | ×12 —— **点之前确认那个坐标上是哪个窗口**（防挡住/点错窗） |
| `BlockInput` | ×3 —— 可以**临时锁死用户的键鼠** |
| `ResetKeyboardUsingSendInput` | ×1 —— 异常恢复时"松开所有键"（跟我们 `release_all` 同一个坑！） |
| 键位全部来自配置 | `KeyLaunchDrones: u` / `KeyRecallDrones: i` / `KeyDronesEngage: g` / `KeyReconnectDrones: t` / `KeyInventory: c` / `KeyMakeBookmark: b` / `KeyNextTarget: n` |

**鼠标归属校验**（PDF 原文）：
> 4.确保鼠标位置正确（重要）有三种方法（不在正确位置会导致不会操作）
> 方法一：点击 **Control Mouse For Me**，会自行牵引鼠标；
> 方法二：将鼠标保持在**红色边框内**（红框在边缘位置），否则会出现不操作的情况

→ 它要求"鼠标必须在指定区域"，本质是**多开时靠鼠标位置区分操作哪个客户端**。

---

## 5. 配置系统

- 格式：**YAML**，`YamlDotNet 13.7.1.0` 解析
- 规模：`56 个 yaml / 134 个不同的键`（完整清单见 `yaml-schema.txt`，含每个键的中文注解）
- 组织方式：
  - 每个"角色/时段"一个 yaml（如 `0700伊什塔.yaml`、`1800毒蜥群.yaml`、`2330炸鱼.yaml`）
  - 顶部有 `versionConfig: 221122`（配置版本号）
  - `BotType` 决定**用哪套机器人逻辑**（55 次出现）：`RatAnomSub`（潜艇刷异常）、`RatAnomCarrier`（航母）、`RatOfficerSub`（刷官员）、`BotLogic0Jump`（跳 0）、`BotLogicAlert`（纯预警）、`BotLogicDPS`…
  - `GroupName` + `GroupSize` + `CoopMode` = **多号联动**（"yst 挂在门口，死角放航母，yst 规避联动航母规避"）

### 5.1 关键键（精选 + 中文注解原文）

```yaml
# —— 跳什么、跳多远 ——
AnomsToRun: [Haven, Forsaken Hub@20]   # 刷什么异常；@20 = 这类异常单独跳 20
DefaultWarpToAnomDistanceKM: 50        # 默认跃迁距离 0 10 20 30 50 100
AnomOrder: nearest                     # first / last / nearest
ValidNPCRangeM: 150000                 # 怪物超过 150KM 就会跳走
AvoidGasHavens: true                   # 规避大避难（星云避难）

# —— 走位（核心）——
AnchorType: Orbitentity                # Orbitentity / ORBITWRECK / FOLLOWDRONE / nomove / Keepatrange
EntityToAnchor: [Pirate@5,000 m, Chemical]   # 环绕哪个实体、多远（500m/1k/2.5k/5k/7.5k/10k/15k/20k/25k/30k）
AnchorSpeed: 50                        # 速度 > 50 才算走位成功，否则**重走位**
ReAnchorPeriod: 2147483647             # 重新走位的间隔（防"第一次锚点选得不好"）
OrbitFirstWreck: false                 # 是否环绕第一个残骸（默认 false）
GuiderAnchorType: KEEPATRANGENPC       # 引导号：与 NPC 保持距离
ChaseNpcDistanceM: 100000              # 追怪距离
GuiderSkipAnchorNpcDistanceM: 8000

# —— 无人机 ——
NumDrones: 5 / MaxDroneIdleTicks: 2 / WaitForDronesToReturn / RecallDronesUnderAttack
RecallDronesOnWaveEnd: true            # 新一波收放无人机
NewWaveDelta: 5                        # 刷怪窗一次多 5 个 = 新一波
SecondsBeforeRelaunchDrones: 5
DronesEngageNames: [P]                 # 只打这些名字（空 = 全打）

# —— 庇护/规避 ——
HostileTags: [Terrible,Bad,No,Neutral] # 本地出现这些声望就规避
TicksToWaitAfterHostileLeave: 600      # 敌对离开后再等 ~10 分钟
MaxCamperTicks / BadCamperNames        # 蹲子黑名单：来了就下线
RetreatOnNewsig: true                  # 本地刷新新信号直接休息（防新虫洞）
LowHPShield: 25 / LowHPArmor: 90       # 低血回位标点
SafeBookmark: 0 / RepBookmark: 1       # 安全点 / 维修点（**按 B 键改 label 名**）
AvoidBadSpawns: true / BadSpawns1: [Titan,Dreadnought,Carrier,Super]   # 旗舰波次不打
WarnOnBlue / BlueTags: [Good,Excellent]

# —— 拾取 / 做点 ——
LootBoss: false / BossName: 'Dread|Dark Blood|True|Sentient|Elite' / MinValueToLoot: 50000000
MakeBookmark: true / BMBoss: true / BookmarkTimeout: 70 / ManMakeBookmark: <角色名> / KeyMakeBookmark: b
DropMTU: false / CargoFullRatio: 0.8
```

### 5.2 航母/舰载机专用（另一套键位）

```yaml
NumSquadrons: 3 / WarpStablePoints: 20      # 小航 3 架 / 大航 5 架；稳定点数
KeyLaunchAllSquadrons: f / KeyRecallAllSquadrons: r / KeyReturnAndOrbitAllSquadrons: y
KeyNextTarget: n / KeyRecallSelectedSquadron: h
FightersFocusFire: true / UseRockets: false / HeavyFightersOrbitShip: false
DamagePecentOnRecall: 33                    # 单个舰载机掉 33% 血就召回
```

---

## 6. 走位策略（这是"环绕/锚点"问题的官方答案）

| `AnchorType` | 含义 | 备注 |
|---|---|---|
| `Orbitentity` | **环绕实体**（怪/建筑），距离由 `EntityToAnchor: [Pirate@5,000 m]` 指定 | **默认主流**：绕怪 1~5 km |
| `ORBITWRECK` | 环绕残骸 | 手册："Forsaken Rally Point（集会）**此需要**改变走位为环绕残骸" |
| `FOLLOWDRONE` | **跟随无人机** | 手册："刷官员会自动启动跟随无人机"；无人机追怪 → 船永远在怪堆 |
| `nomove` | 不动 | 电鱼/炸鱼用 |
| `Keepatrange` | 保持距离（游戏 E 键） | 另有 `KEEPATRANGENPC` 版 |

配套三条**自适应**机制（正是我们缺的）：
1. **`AnchorSpeed: 50`** —— 走位后**校验速度** > 50，否则判定"没走成"、**重走一次**
2. **`ReAnchorPeriod`** —— **定期重新走位**（注释："防止第一次走位环绕的残骸不好"）
3. **`EntityToAnchor` 为空时的降级链** —— 说明书："如果**没建筑**刷异常则会**自动启动环绕残骸逻辑**，刷官员会自动启动**跟随无人机**"

> 结论：主流做法 = **锚点优先选怪 / 其次残骸 / 再其次跟无人机**，并且**定期重锚 + 速度校验**。
> 我们之前"残骸优先"是反的；`OrbitFirstWreck: false` 在全部配置里**没有一份是 true**（2 处出现，均 false）。

---

## 7. 特殊机器人逻辑（`botTemplates`，三份模板全文）

```yaml
# BotLogic0Jump.yaml —— "跳 0"：右键总览里的黄门/跳桥 -> 设置终点 -> 起跳
targetBM: 0 safe
versionConfig: 221122
BotType: BotLogic0Jump

# BotLogicAlert.yaml —— 纯预警：只看本地，来红就报警，绝不动手
watchLocal: true
watchOverview: false
alertSound: w_hostile.mp3
BotType: BotLogicAlert

# 预警.yaml —— 同一套逻辑，改成只看总览
watchLocal: false
watchOverview: true
alertSound: w_hostile.mp3
BotType: BotLogicAlert
```

- 跳 0 的前置（手册原文）：**"确保导航这里无遮挡，可以右键。（否则不会启动）"**；
  总览必须显示黄门/跳桥、钱包已开跳桥付费、弹框已屏蔽
- 还有 `BotLogicDPS`（简单锁定射击，用于打远征：炮台放 F4，F5 放"开关式"主动装备）

---

## 8. 界面/总览是怎么"设"出来的

**`Sync Setting` 一键改写游戏配置**（PDF 原文）：

> 4. UI 一键设置：！确定你之前**登录过一次角色**！所有角色需要**进入游戏一次**（进入到空间站或太空的界面）！
> 否则不会产生替换文件！…进入游戏 → 进入角色 → 在太空或者空间站里下线 → 点击 **Sync Setting**
> 点击：是 **做点的快捷键会被设置成 B**（之前默认的是 CTRL+B）**最低画质快捷键：F9**

- 它直接把**总览配置 + 快捷键**写进游戏（`总览\pve.yaml` 22.5 KB 就是 **EVE 总览导出格式**：
  `userSettings / presets / overviewColumns / tabSetup / shipLabels / stateColorsNameList / backgroundOrder …`）
- 之后要求手动微调：
  - 窗口**可任意移动，但必须无遮挡**
  - **位标 3 放在屏幕上方**（否则跃迁错位失败）
  - `F1` 放推子、`F3-F4` 炮台、`F5-F8` 主动装备（"最好手动开一下装备再启动，出现过暴毙案例"）
  - 确保 `1-7` 号格子没被遮盖；`2` 内只放要刷的异常（右键 `Ignore Result` / `Ignore Other Results` 屏蔽）
  - `3` 内放安全点/低血恢复点/进站点，**大小写与配置一致**
  - `4` 内是环绕距离/保持距离（**游戏里设的距离**，配置里不设）
  - 框 3 的打开方式必须正确（"**在快捷键 L 里，点击右上角那个图标**"，否则识别不到安全点）
  - 安全点/维修点用 `B` 键打标记改名对齐 `SafeBookmark` / `RepBookmark`；站点改名对齐 `DockBM`

---

## 9. 与我们的 autobot 对照

| 环节 | AutoPilot | 我们（autobot） | 差距/建议 |
|---|---|---|---|
| 认窗 | 固定 UI 布局 + 像素/YOLO | **边框色 + 标题 OCR**（更通用） | 我们更强 ✓ |
| 读文字 | 本地窗文本（Standing 关键字） | RapidOCR（总览/扫描器/菜单） | 相当 ✓ |
| 目标检测 | **YOLOv7**（专用 dll） | 颜色掩码 + OCR | 它更强（可考虑轻量 YOLO 兜底） |
| 菜单操作 | **坐标点击**（不识别菜单 ✗ 靠 Sync Setting 固定 UI + 固定偏移/序号） | 右键 + **按文字认项/悬停子菜单**（比它细） | 取舍见 §3.5：它快但布局一变全废；我们慢 4~8 秒但免疫 |
| 走位 | `AnchorType` 5 种 + **AnchorSpeed 校验 + ReAnchorPeriod** | 单一路径（绕怪/残骸），**无速度校验、无重锚** | **建议补：速度校验 + 周期重锚** |
| 环绕锚点 | 默认怪（`Pirate@5km`） | 已改默认怪优先（`环绕优先残骸=False`） | 已对齐 ✓ |
| 打完判定 | `NewWaveDelta: 5` + 收放无人机 | 空窗 20 秒 + 周期复查 | **建议补 NewWaveDelta** |
| 规避旗舰波次 | `BadSpawns1: [Titan,Dread,Carrier,Super]` | 无 | **建议补** |
| 远怪换点 | `ValidNPCRangeM: 150000` | 无 | **建议补** |
| 多开调度 | **Serial/Parallel 模式** | 单号 | 暂不需要 |
| 弹框前置 | 要求预先屏蔽 | 我们 `is_clickable` 会拒绝并报错 | 相当（可加自动关弹框） |
| 输入 | `SendInput`（软注入）+`BlockInput` | **JDKey 硬件 HID**（更难检测） | 我们更强 ✓ |
| 恢复能力 | 无（重启即废） | **🔁 恢复**（现场有怪就接着刷） | 我们更强 ✓ |

### 可落地清单（按性价比）

- **P0**：`AnchorSpeed` 式**走位校验** —— 下完环绕指令后读 HUD 速度，< 50 m/s 视为失败并重下一次（我们已有 `is_orbiting()`，只差速度校验）
- **P0**：**周期重锚**（`ReAnchorPeriod` 等价物）—— 每 60 s 复查"当前锚点还合适吗"，不合适就重下令
- **P1**：`NewWaveDelta: 5` —— 用"刷怪窗一次多出 ≥5"判新一波，替代/辅助现在的空窗计时
- **P1**：`ValidNPCRangeM: 150000` —— 最近怪 > 150 km 就换点（省时间）
- **P1**：旗舰波次规避（`Titan/Dreadnought/Carrier/Super` 名字命中就换点/远离）
- **P2**：`Orbitentity` 的距离档位（1/2.5/5/10/15/20/25/30 km）做成我们的可选环绕半径
- **P2**：`Sync Setting` 思路 —— 把"总览列/箭头方向/快捷键"做成一次性自检，而不是靠人工

---

## 10. 未证实 / 存疑（避免过度解读）

1. `ReadProcessMemory` / `WriteProcessMemory` / `VirtualQueryEx` 出现在文件里，但**没有任何行为证据**证明读取 EVE 进程（可能是反调试/进程枚举/打包器自带）。**主链路是视觉**。
2. `yolov7_amd64_released.dll` 是加密 blob（非 PE），**看不到导出函数**，无法确认其 API 形状。
3. 主 exe 的托管程序集被 `.CLR_UEF`/`Confuser` 保护，**IL 不可静态反编译**；本文所有"内部结构"结论都来自**运行时日志 + 配置 + 手册**，不是反编译。
4. `BotType` 的**完整取值集合**未知（日志/配置里出现过的：`RatAnomSub`/`RatAnomCarrier`/`RatOfficerSub`/`BotLogic0Jump`/`BotLogicAlert`/`BotLogicDPS`）。
5. 它"识别异常点"的具体输入（总览 or 扫描器窗口）在配置里体现为 `AnomsToRun` + `AnomOrder`；手册提到"总览 2 内放你要刷的异常"，倾向**总览**，但未直接证实。

---

## 11. 证据文件索引（同目录）

| 文件 | 内容 |
|---|---|
| `exe-strings.txt` | exe 里各类 P/Invoke、托管栈、状态词的**出现次数** |
| `yaml-schema.txt` | **134 个配置键** + 出现次数 + 示例值（含厂家中文注解） |
| `log-states.txt` | 运行时日志的状态词、计数器、典型状态组合统计 |
| `bot-templates.txt` | `botTemplates` 三个模板的完整内容 |
| `（必读1）安装与界面设置启动.txt` | PDF 抽出的安装/界面/串联模式/一键 Sync 说明 |
| `（必读2）常规刷怪手册.txt` | 刷怪手册（界面设置、做点、异常屏蔽） |
| `（选读）跳0+简单锁定射击.txt` | 跳 0 与锁定射击的前置与用法 |
