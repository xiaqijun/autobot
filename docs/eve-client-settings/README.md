# EVE 客户端设置存档（本机真机导出的那一份）

来源：`C:\Users\xiaqi\AppData\Local\CCP\EVE\e_eve_tq_tranquility`

这份是**机器人当前对着跑的那套界面设置**（用户 2026-10-22 让存档的一份 ✓）——
以后换机器、重装、或者坐标又对不上时，拿它对照就能知道「当初窗口摆在哪、开过什么窗」。

## 里面是什么

| 文件 | 是什么 |
| --- | --- |
| `settings_Default/core_char_2124780916.dat` | **这个角色**的客户端设置（窗口布局、总览列宽、标签页位置…） |
| `settings_Default/core_user_33937661.dat` | **账号级**设置（比角色级更基础的那一层） |
| `settings_Default/core_public__.yaml` | 公共设置（画质/全局开关之类，纯文本 ✓） |
| `settings_Default/prefs.ini` | 启动偏好（服务器/语言等） |
| `settings_Default/core_char__.dat` / `core_user__.dat` | 上面两个的"默认值"副本 ✓ |
| `settings_Default.zip` | EVE 自己打的一个打包副本 ✓（原样带过来 ✓） |

## 没带过来的东西（故意的）

同目录下的 **`cache/`** ✗ —— 3341 个文件、44 MB，全是可再生的东西：
浏览器缓存图片（`cache/Browser/Img/*.PNG`）、联盟 logo、`MachoNet` 的 RPC 缓存等 ✓。
它跟界面布局无关 ✓，而且每次登录都会自己重写 ✓，放 git 里只会把仓库撑大 ✗。

要重建那份缓存：正常登录一次 EVE 就会自己生成 ✓。

## 怎么用

1. **换机器**：把 `settings_Default/` 覆盖到新机器的
   `%LOCALAPPDATA%\CCP\EVE\e_eve_tq_tranquility\`（先关游戏 ✓ 覆盖前备份旧的一份 ✓）
2. **只对窗口坐标**：看 `docs/handover.md` 的「实测区域」那张表 ✓（那才是机器人真正依赖的数字 ✓）
3. **对不上时**：先跑 `uv run python scripts/peek_overview.py` / `peek_wrecks.py` 现场量一遍 ✓，
   再回来改 `scripts/settings.py` 里的区域 ✓

> 注意：这些 `.dat` 是二进制，Git 看不出内容差异 ✓；里面有角色 ID 之类的东西 ✓
> —— 仓库是**私有**的，别改成公开 ✗。
