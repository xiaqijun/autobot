# 交接文档（2026-10-20 收尾）

> 给下一个会话的你和 AI 看 ✓ —— 照着"0. 开场三步"就能接上 ✓。
> 代码以工作树为准（最新提交 `17521f4` 之后可能还有小改动 ✓）。

---

## 0. 开场三步 ✓

```powershell
# ① 面板在不在（非 0 = 活着 ✓；当前会话最后是 3213694）
uv run python -c "import ctypes; u=ctypes.windll.user32; print(u.FindWindowW(None, 'EVE ' + '\u673a\u5668\u4eba\u5ba2\u6237\u7aef'))"

# ② 测试基线（应当 340 passed, 1 skipped）
uv run pytest -q

# ③ 看日志尾巴（远程排障入口）
Get-Content ui_profiles\yolo\panel_log.txt -Encoding UTF8 | Select-Object -Last 60
```

面板没开就按第 7 节的命令起 ✓。**同一时刻只能有一个程序占用 JDKey 设备** ✗。

---

## 1. 项目目标 / 硬约束

- **客户端 + 可插拔流程**的 EVE 刷怪机器人：硬件 HID（JDKey）+ 纯视觉（OCR / 像素）+ 拟人化 ✓
- 能读文字一律读文字（菜单项 / 总览行 / HUD 状态）✓ 不写死菜单坐标 ✗
- **一个进程只开一个客户端** ✓（一设备一实例 ✗）
- 危险动作默认弹确认 ✓
- 跃迁要"百分百正确率"：宁报警失败，绝不假装成功 ✗
- 用户口径（跨会话有效）：
  - 跃迁距离 **50 km**（菜单没有 60 ✗）
  - 打完判据：刷怪窗**连续空 20 秒** = 刷完 ✓
  - 无人机空闲 -> 主动锁定 + 派机 ✓；**在环绕就不做别的** ✓
  - 跑路：收机键按一下就走、**不等无人机** ✗；优先安全点 -> 友军建筑 -> **跃迁窗建筑** ✓
  - 落地判据：HUD 距离/速度（见第 4 节 ✓）
  - 锁定成功：看**右上角锁定图标**的文字 ✓

---

## 2. 代码地图（重要文件）

| 文件 | 作用 |
| --- | --- |
| `src/autobot/client.py` | **全部能力**：认窗、抓帧、OCR、HUD、菜单点击、跃迁/落地/环绕/锁定/无人机/跑路/watch |
| `src/autobot/flows/rat.py` | 刷怪主循环（①~⑧，含 tick 补锁 / 20 秒完检 / 跑路） |
| `src/autobot/winfind.py` | **认窗（主）**：边框色 + 标题文字 ✓ 零训练 ✓（含 ANCHORS，含 hostile ✓） |
| `src/autobot/screen_profile.py` | **通用界面档案**（v1，坐标归一化 ✓ 角色一份 ✓） |
| `src/autobot/window_detect.py` | **旧 YOLO 认窗**（运行时已不用 ✗ 只留给脚本 ✓） |
| `src/autobot/jdkey.py` | JDKey HID 协议（键盘/鼠标/修饰键；全松） |
| `src/autobot/roster.py` | 行点击（单击 / Ctrl+单击 / Shift+单击；时序铁律） |
| `src/autobot/human.py` | 拟人轨迹/按键；修饰键 finally 全松 |
| `scripts/gui.py` | 图形面板（预检 / 跑一轮 / 跑路 / 环绕 / 日志落盘） |
| `scripts/settings.py` | **全部配置**（键位/阈值/区域/时长；当前值见第 8 节） |
| `scripts/test_operation.py` | 操作稳定性 + 速度测试（**默认不动鼠标** ✓ `--click` 才测点击） |
| `ui_profiles/profiles/<角色>.json` | 该角色的界面档案（自动生成 ✓ gitignore ✓） |
| `ui_profiles/yolo/panel_log.txt` | 面板逐行日志（排障第一入口 ✓） |
| `docs/flow.md` | 流程文档（与代码同步 ✓） |

---

## 3. 最近这轮改了什么（按时间倒序）

1. **操作测试安全化**：`test_operation.py` 默认**不动键鼠** ✓；`--click` 才有真实点击（5 秒倒计时 + 靶场确认 ✓）。
2. **操作完整测试**：HID 修饰键/全松/点击靶场（坐标 + Ctrl 位 + 延迟）/机器人读取速度阈值/异常安全 ✓ 报告落盘 ✓。
3. **JDKey 实测**：设备正常 ✓；修饰键按下后**系统状态 ~50-100ms 才更新** ✗ -> Ctrl+单击按后等待提到 **160~300ms** ✓。
4. **速度 OCR 修**：OCR 会把 `201 m/s` 拆成 `201` + `1m/s` ✗，拼起来变 2011 ✗ -> 改**按几何位置取数字块** ✓（`parse_speed_items`，回归测试 ✓）。
5. **跃迁通道 ≠ 落地**：HUD `距跃迁通道终点距离：6km` 说明还在通道里 ✗ -> 通道内**不判落地** ✓（否则放无人机/右键全被游戏吃掉 ✗）。
6. **放无人机带确认**：按完看无人机窗 ✓ 太空 0 架 -> 0.6 秒后补按一次 ✓ 两次不行明确报警 ✗。
7. **运行时彻底移除 YOLO**：认窗 = **边框+标题** ✓（`winfind`）；YOLO 只在训练/旧脚本 ✓。
8. **认窗 3 秒**：边框 0.19s + 标题拼图一次 OCR 2.8s ✓ 实测 8/8（含敌对窗 ✓）。
9. **通用界面档案**：`ui_profiles/profiles/<角色名>.json` ✓ 归一化坐标 ✓ 换分辨率自动缩放 ✓ 预检自动写 ✓。
10. **锁定成功 = 右上角图标文字对得上** ✓（对不上 6 秒内重看；再兜底看无人机「战斗中」✓）。
11. **跑路三级**：安全点 -> 友军窗建筑 -> **跃迁窗建筑** ✓（星门跳过、贴脸的跳过 ✓）。
12. **全松写进关键路径**：跃迁前 / 跑路前 / 锁定后 `release_all()`（连发两遍 ✓）。

---

## 4. 关键机制（下个会话改代码前必读）

### 4.1 认窗（`BotClient.windows()`）
- **主**：`winfind.find_boxes`（边框色 `(36,35,34)` + 内部底色 `(12,11,10)` ✓）-> 洞 = 窗口 ✓
- **命名**：每个框切标题行（上沿 42px ✓）拼一张图 **一次 OCR** ✓ -> ANCHORS 匹配
  - ANCHORS 含 `hostile` ✓：找到敌对窗会写进 `profile.regions["hostile"]` ✓
- 认不到的类：**档案坐标** ✓ -> `windows.json` 老兜底 ✓
- 缓存：`self._windows`；`_win_box` 只对**核心窗**（scanner/local/spawn）每 20 秒尝试重认 ✓
- 性能：~3 秒/轮 ✓（不在热路径 ✓）；面板启动一次预检即可 ✓

### 4.2 界面档案（`screen_profile.py`）
- 路径：`ui_profiles/profiles/<角色名>.json` ✓ 角色名来自窗口标题 `EVE - <角色>` ✓
- 存**比例** ✓（0~1）-> 取用时乘当前画面尺寸 ✓
- `windows`（8 类）+ `regions`（hud_state / hud_speed / lock_icon / hostile）✓
- 预检时：现场认到的窗口 + `settings` 里的固定区域一起写档案 ✓
- **不要**把模块改名叫 `profile.py` ✗（会和标准库冲突，torch 子进程直接崩 ✗ —— 已踩过 ✓）

### 4.3 HUD 读法
- 状态区：`settings.环绕中区域 (860,720,1080,810)` ✓ 放大 1.5 倍 ✓ 带像素差分缓存 ✓
  - 原文实测：`跃迁引擎启动距跃迁通道终点距离：5.39au` / `环绕中皮特篡夺者*-60km` ✓
  - `parse_hud_distance` 只认 `距离：X（au|km|m）` ✓（轨道目标那行没有"距离"字样 ✗ 不会误读 ✓）
- 速度区：`settings.速度区域 (930,970,1000,1000)` ✓ 70×30 ✓ 0.7 秒 ✓ 缓存 ✓
  - 解析必须用 `parse_speed_items`（几何 ✓）—— 别拼字符串 ✗
- 单位模板：`hud_speed` 第一次 OCR 到 `m/s` / `au/s` 会存模板 ✓ -> `speed_unit_fast()` 纯像素比对 ≈1ms ✓
- 读数缓存：状态/速度/敌对/无人机/锁定图标/刷怪都有差分缓存 ✓ 没变 **0ms** ✓

### 4.4 跃迁 + 等落地（`warp_to_anomaly` / `_verify_warp` / `wait_landing`）
- 点行（单击）-> 右键 -> **读文字点「跃迁至 ▶」-> 子菜单「50 km内」** ✓（距离必须正好相等 ✗）
- 验证：**HUD 瞄 ≤5 秒** ✓ 看到跃迁字样/AU/s 就过 ✓；没看到也**不阻塞** ✓（交给落地检测 ✓）
  - 以前死等扫描器要 42 秒 ✗ 已删 ✓
- `wait_landing(timeout, assume_warping=True)`：
  - **通道内不算落地** ✓：状态里有「跃迁通道」/速度 AU/s -> 继续等 ✓
  - 落地判据（谁先满足用谁）：距离 `距离：X` ≤ `落地距离阈值_km`(50) ✓ / 速度 m/s ≤ `落地速度阈值`(50) **连续两次** ✓ / 单位 AU/s→m/s（≈1ms ✓）
  - 兜底：≥15 秒且已停稳也算 ✓；45 秒上限，还在跃迁自动 +15 秒（硬上限 +90 ✓）
  - 一直没动 -> 返回 `"no_warp"` -> flow 报警跳过这轮 ✗（不假装成功 ✓）
- 落地后的顺序（`rat.py`）：**立刻放无人机** ✓ -> 锁定+派机 ✓ -> 环绕 ✓ -> 攻击装备 ✓

### 4.5 锁定（`lock_and_attack`）
- 方式：`settings.锁定快捷键` 配了 -> 单击选中 + 按键 ✓；没配 -> **Ctrl+单击** ✓（Ctrl 只在点击瞬间按住 ✓）
- 然后**等右上角锁定图标**变成目标名（`name_keys` ✓，最多 6 秒 ✓）-> 按 `无人机攻击`("f") ✓
- 确认：图标对得上 ✓ 或无人机窗「战斗中」✓；否则日志报警 ✗、下一轮补锁 ✓
- 行框必须**现场重读**（`spawn_rows(fresh=True)` ✓）—— 总览按距离重排，缓存的框会锁错 ✗

### 4.6 无人机
- `drones_status()`：太空架数 + 文字状态（`空闲` / `战斗中` ✓）+ 红标占比兜底 ✓ 缓存 ✓
- 放机 `launch_drones()`：按完看窗 ✓ 0 架 -> 补按一次 ✓
- tick（每 6 秒）：攻击中 -> 不打扰 ✓；空闲 -> 锁第一只 + F ✓；8 秒内不重复 ✓
- 收机 `recall_drones()`：只按一下 ✓（跑路不等回舱 ✓）

### 4.7 跑路（`escape`）
- 先 `recall_drones()` + `release_all()` ✓（不等 ✓）
- ① 安全点窗（读文字挑最靠下的「安全点…」行 ✓）
- ② 友军窗最近建筑（星门跳过 ✓）
- ③ **跃迁窗最近建筑**（星门跳过 ✓，<1000km 跳过 ✓）
- 每级：右键 -> 读文字点「跃迁至（0m)」✓ -> 确认（跃迁字样 / AU/s ✓）
- 触发源：本地红名（1 秒 ✓）/ 敌对总览窗有行（5 秒 ✓，区域来自档案或 `settings.敌对视窗区域`）

### 4.8 安全
- 修饰键一律 `finally` 松开 ✓；关键动作前 `release_all()`（两遍 ✓）
- 关面板 = 全松 ✓；应急 `uv run autobot release`（面板必须先关 ✓）
- 菜单关闭用**点空白**（`settings.空白点`）✓，绝不用 Esc ✗（EVE 会弹系统菜单 ✗）
- PowerShell/中文：见第 7 节引号与编码坑 ✓

---

## 5. 当前状态（2026-10-20 凌晨）

- 面板：运行中 ✓（最后 hwnd `3213694`，重启后 hwnd 会变 ✓）
- 游戏：**已关闭**（最后一轮日志在 02:34 左右，之后没开 ✓）
- 测试：`340 passed, 1 skipped` ✓
- 档案：`ui_profiles/profiles/danzifeidudu1.json` ✓（自动生成）
- 工作树：干净（仅运行期产物被 gitignore ✓）
- **还没跑过**的完整链路（等游戏开了验）：
  1. 新落地判据（通道内不判 ✓）-> 落地 -> **放机确认**
  2. 锁定图标确认 + F -> 「战斗中」
  3. 环绕（残骸/怪）-> 打 -> 20 秒空窗收工
  4. 跑路三级（特别是 ③ 跃迁窗建筑）

---

## 6. 已知问题 / 下一步（优先级）

1. **空站循环** ✗（观察到）：扫描器一直把最近的 `NMD-768` 排第一，但它可能已经空 ✗ ->
   落地后「刷怪窗」空、20 秒收工 -> 下一轮还选它 ✗。
   **建议**：给"落地后刷怪窗一直空"的站加**拉黑 10 分钟** ✓（下一轮选别的 ✓）。
2. **安全点窗现在没开** ✗ -> 跑路① 用不了 ✓（②③ 兜底 ✓）；想快就把窗一直开着 ✓。
3. **操作测试**：本会话环境有置顶窗口挡着 ✗ + 控制台会"吃掉"修饰键状态 ✗ ->
   点击靶场/读取速度被跳过 ✓。**请在你自己桌面上跑一次** ✓：
   ```powershell
   uv run python scripts/test_operation.py --click
   ```
   （先关面板 ✓，游戏关掉/最小化 ✓；5 秒倒计时后才会动鼠标 ✓）
4. `settings.攻击装备`、`settings.重扫热键` 仍是空 ✗ —— 用户给键位后填 ✓
   - 攻击装备空 = 开打时跳过 ✓；重扫空 = 没目标时只等待 ✓
5. YOLO 训练线保留但不参与运行 ✓；`ui_profiles/yolo/runs/win10` 是现役模型（不用管 ✓）。
   以后想更"通用"可加：多尺寸样本 + 空窗样本再训一次 ✓（非必需 ✓）。
6. `scripts/test_operation.py` 的修饰键计数在控制台里仅供参考 ✓；
   **真正的判据是 C3/C4 的点击事件 state**（Ctrl/Shift 位 ✓）。
7. 速度单位模板只在**进程内**学习 ✓（重启面板后第一次跃迁会重新学 ✓）—— 可接受 ✓。

---

## 7. 常用命令 / 环境坑

### 启动 / 重启面板（必须 detached + 最小化 ✓）

```powershell
$env:Path = "$env:USERPROFILE\.local\bin;C:\Users\xiaqi\.local\PortableGit\cmd;$env:Path"
chcp 65001 > $null
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location "D:\github\autobot"
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like '*gui.py*' -or $_.CommandLine -like '*ocr_worker*' -or $_.CommandLine -like '*--serve*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 1
Start-Process -FilePath "uv" -ArgumentList "run","python","-u","scripts\gui.py" -WorkingDirectory "D:\github\autobot" -WindowStyle Minimized
Start-Sleep -Seconds 6
uv run python -c "import ctypes; u=ctypes.windll.user32; print('hwnd =', u.FindWindowW(None, 'EVE ' + '\u673a\u5668\u4eba\u5ba2\u6237\u7aef'))"
```

### 其它

| 命令 | 用途 |
| --- | --- |
| `uv run pytest -q` | 全套单测（340+ ✓） |
| `uv run autobot release` | 全松（面板先关 ✓） |
| `uv run autobot info` | 列 JDKey HID 接口 |
| `uv run python scripts/test_operation.py [--click]` | 操作稳定性 + 速度（默认不动键鼠 ✓） |
| `uv run python scripts/test_screengrab.py` | 抓屏现场验证（旧工具 ✓） |

### 排障看哪里

```
ui_profiles/yolo/panel_log.txt        逐行日志（先看这个 ✓）
ui_profiles/yolo/menu_shot_*.png      菜单读不出时的现场图（每会话前 6 次 ✓）
ui_profiles/yolo/menu_ocr_*.txt       同上 + OCR 原文
ui_profiles/yolo/hud_timeout_*.png    落地判据没读到时的 HUD 裁图 ✓
ui_profiles/op_test_*.txt             操作测试报告 ✓
```

### 编码 / 引号坑（踩过多次 ✓）

- PowerShell 跑 Python：先 `chcp 65001` + `[Console]::OutputEncoding=UTF8` + `PYTHONIOENCODING=utf-8` + `PYTHONUTF8=1` ✓
- **不要**用 stdin heredoc 传中文 Python 代码 ✗（会乱码 ✗）；用 write 工具写临时 `.py` 再 `uv run python 文件` ✓
- `git commit -m` 里别混嵌套引号 ✗（翻车两次 ✓）；消息简单点 ✓
- 杀面板：只杀 `gui.py` / `ocr_worker` / `--serve` 的 python 进程 ✓

### 抓帧 / OCR 性能基线（这台机 ✓）

```
grab（常驻抓帧）          ≈ 0 ms
HUD 状态/速度（缓存）      ≈ 0 ms（变了才 OCR ~1.4s）
红名检查（像素）          0~16 ms
敌对窗/无人机/锁定图标    0 ms（缓存；变了 ~0.7~1.9s）
边框+标题认窗              0.19s + 2.8s ≈ 3s（仅预检/重认 ✓）
菜单 OCR                  1.5~3s（决策点才跑 ✓）
```

---

## 8. 当前配置速查（`scripts/settings.py`）

### 键位

| 项 | 值 |
| --- | --- |
| 无人机攻击 | `f` |
| 放无人机 / 收无人机 | `shift+f` / `shift+r` |
| 防御装备 | `alt+f1`、`alt+f2` |
| 攻击装备 | **空**（待用户给） |
| 重扫热键 | **空**（待用户给） |
| 锁定快捷键 | **空**（空 = Ctrl+单击 ✓） |

### 阈值 / 时长

| 项 | 值 |
| --- | --- |
| 默认跃迁距离_km | 50.0（菜单没有 60 ✗） |
| 跃迁等待秒数（上限） | 45.0（还在跃迁自动 +15s/次，硬上限 +90s） |
| 落地距离阈值_km | 50.0 |
| 落地速度阈值 | 50.0（m/s 连续两次） |
| 红名检查间隔 | 1.0 秒 |
| 敌对检查间隔 | 5.0 秒 |
| 装备复查秒数 | 60.0 |
| 打怪秒数 | 900.0（兜底 ✓ 通常提前收 ✓） |
| 打完判据 | 刷怪窗连续空 20 秒（写死在 `rat.py` ✓） |

### 实测区域（当前布局，1920×1032 ✓）

| 区域 | 值 |
| --- | --- |
| 环绕中区域（HUD 状态） | (860, 720, 1080, 810) |
| 速度区域 | (930, 970, 1000, 1000) |
| 锁定图标区域 | (1540, 24, 1730, 230) |
| 敌对视窗区域 | (1271, 537, 1585, 766) |
| 扫描器 | (227, 23, 708, 504) |
| 跃迁窗口 | (1587, 308, 1906, 537) |
| 本地 | (43, 405, 227, 1032) |
| 刷怪 | (1587, 537, 1906, 766) |
| 友军 | (1587, 766, 1906, 1018) |
| 无人机 | (227, 700, 548, 969) |
| 生产（残骸） | (1272, 308, 1587, 537)（YOLO 已不用 ✓ 档案/边框规则为准 ✓） |
| 安全点 | 老坐标 (137,508,284,705)（**窗当前没开** ✗） |

> 挪窗后：进面板点一次【预检】= 重新认窗 + 写档案 ✓（约 3 秒 ✓）。

---

## 9. 会话结束前的自检清单 ✓

```
□ uv run pytest -q                     全绿（340+）
□ 面板 hwnd 非 0                       （重启命令见第 7 节）
□ git status --short                   只应有运行期产物（gitignore 已覆盖 ✓）
□ 工作区没有按住的修饰键               （关面板即全松 ✓）
□ 日志最后几行没有 ✗ 报警残留
```

祝下个会话顺利 ✓ —— 先把游戏开起来，跑一轮完整的，重点看：
**通道内不判落地 ✓ -> 落地秒放无人机 ✓ -> 右上角图标确认锁定 ✓ -> 20 秒空窗收工 ✓ -> 空站是否要拉黑 ✓**。
