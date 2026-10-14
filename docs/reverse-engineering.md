# 逆向过程与证据

对象：`vendor/JDKEY_DK_190806/API/{x64,x86}/AutoKeyBoard.dll`（2019-08-06 构建）。
结论协议见 [`protocol.md`](protocol.md)，本文件只记录「怎么得出」和「如何自证」。

逆向只用了静态分析（读 PE 结构 + 手写脚本扫机器码），没有运行 DLL、没有连接设备。

---

## 1. 工具与方法

设备上没有任何反调试/加壳，DLL 是 49 KB 的普通 MSVC 产物，直接静态读即可。

| 步骤 | 做法 |
| --- | --- |
| 解包 | `tools/7z.exe x DK_JDKEY_AUTO_KEYBOARD_MOUSE_190806.rar`（`7za` 精简版不含 RAR 解码器，必须用完整版 7z） |
| 导入表 | 脚本解析 PE 的 Import Directory，列出 DLL 依赖和 IAT 的 RVA |
| 导出表 | 解析 Export Directory，拿到 4 个导出函数的 RVA |
| 定位调用 | 在 `.text` 中扫 `FF 15 disp32`（x64 `call qword ptr [rip+disp]`），算出目标 RVA，与 IAT 比对 |
| 反汇编 | 用 PowerShell 按 RVA 十六进制转储 + 手工解码（未用外部反汇编器） |
| 常量定位 | 全文件扫描 32 位小端值 `0x16C0` / `0x0900`，在 x86/x64 中交叉验证 |

---

## 2. 关键事实与证据

### 2.1 导出函数

```
JDKey_OpenKM     ord=3  rva=0x1230
JDKey_KeyBoard   ord=1  rva=0x1260
JDKey_Mouse      ord=2  rva=0x1380
JDKey_CloseKM    ord=0  rva=0x1440
```

### 2.2 只是 HID 设备（导入表证据）

x64 导入表中与此设备相关的只有：

```
HidD_GetHidGuid                     (HID.DLL)
HidD_GetAttributes                  (HID.DLL)
SetupDiGetClassDevsA                (SETUPAPI.dll)
SetupDiEnumDeviceInterfaces         (SETUPAPI.dll)
SetupDiGetDeviceInterfaceDetailA    (SETUPAPI.dll)
CreateFileA / WriteFile / CloseHandle (KERNEL32.dll)
```

→ 结论：**通过 SetupAPI 枚举 HID 设备接口，`CreateFileA` 打开，`WriteFile` 写报文**。
没有任何自定义驱动、IOCTL 或 USB 原始访问。

### 2.3 VID / PID

**x64 的 `JDKey_OpenKM`（RVA 0x1230）**：

```
1230: 48 83 EC 28              sub  rsp, 28h
1234: 4C 8D 05 C5 9D 00 00     lea  r8, [g_h]          ; 0x123B + 0x9DC5 = 0xB000
123B: 66 BA 00 09              mov  dx, 0900h          ; ProductID
123F: 66 B9 C0 16              mov  cx, 16C0h          ; VendorID
1243: E8 C8 FD FF FF           call OpenKM_Internal    ; 0x1248 - 0x238 = 0x1010
1248: 33 C9                    xor  ecx, ecx
124A: 85 C0                    test eax, eax
124C: 0F 95 C1                 setnz cl
1250: 8B C1                    mov  eax, ecx
1252: 48 83 C4 28              add  rsp, 28h
1256: C3                       ret
```

**x86 的 `JDKey_OpenKM`（文件偏移 0x1190）**：

```
1190: 68 30 70 00 10           push 10007030h          ; &g_h
1195: 68 00 09 00 00           push 0900h              ; ProductID
119A: 68 C0 16 00 00           push 16C0h              ; VendorID
119F: E8 6C FE FF FF           call OpenKM_Internal
11A4: 83 C4 0C                 add  esp, 0Ch
11A7: F7 D8 1B C0 F7 D8       neg/sbb/neg             ; 归一化成 0/1
11AC: C3                       ret
```

两版一致：**VendorID = `0x16C0`，ProductID = `0x0900`**。

### 2.4 枚举与匹配（内部函数 RVA 0x1010）

解码要点（`[rsp+0x44]` = `HIDD_ATTRIBUTES.VendorID`，`[rsp+0x46]` = `ProductID`）：

```
1045: 49 C7 00 FF FF FF FF   mov qword [r8], -1              ; *handle = INVALID_HANDLE_VALUE
104C: call HidD_GetHidGuid
1061: call SetupDiGetClassDevsA(guid, NULL, NULL, 0x12)     ; PRESENT | DEVICEINTERFACE
      ; rax == -1 → 写回 -1 并 return 0
10B8: call SetupDiEnumDeviceInterfaces(hDevInfo, NULL, &guid, i, &did)   ; i = 0..31
10E3: call SetupDiGetDeviceInterfaceDetailA(...)             ; 探长度
10F3: cmp ebx, 1000h / ja next
1109: call memset(buf, 0, 0x1000)
113B: call SetupDiGetDeviceInterfaceDetailA(...)             ; 取路径
1158: mov r8d, 3                 ; FILE_SHARE_READ|WRITE
115C: mov edx, 0C0000000h        ; GENERIC_READ|WRITE
1166: mov dword [rsp+20h], 3     ; OPEN_EXISTING
116E: call CreateFileA
118B: mov dword [rsp+40h], 12    ; HIDD_ATTRIBUTES.Size = 12
119C: call HidD_GetAttributes
11AE: cmp word [rsp+44h], r12w   ; == VendorID ?
11B4: jnz → CloseHandle + next
11B6: cmp word [rsp+46h], bp     ; == ProductID ?
11BB: jz  → mov [r13], rbx; mov eax,1; ret
11C0: call CloseHandle           ; 不匹配就关掉继续
11C8: add edi,1 / cmp edi,20h / jl 10A1
```

→ 匹配条件只有 VID+PID；最多枚举 32 个接口。

### 2.5 键盘报文（RVA 0x1260）

```
1279: cmp qword [g_h], -1        ; 未打开 → 返回 FALSE
1287: test cl, cl                ; cl = mode（第 1 个参数）
1289..12B3:                      ; 模式映射
      0 → [rsp+38h] = 03h
      1 → [rsp+38h] = 04h
      2 → [rsp+38h] = 01h
      3 → [rsp+38h] = 05h
      其它 → 0x1363 返回 FALSE
12C0: mov [rsp+39h], dl          ; flag（第 2 个参数）→ 报文体[1]
12C4: mov [rsp+3Bh], r8b         ; key1 → 报文体[3]
12FE: mov [rsp+3Ch], r9b         ; key2 → 报文体[4]
12C8/12D8/12E6/1305:             ; key3/4/5/6（第 5~8 个参数，来自栈）
      → [rsp+3Dh]/[rsp+3Eh]/[rsp+3Fh]/[rsp+40h]
12F9: mov byte [rsp+3Ah], 0      ; 报文体[2] = 0
1309: call memset([rsp+50h], 0, 80h)
1318: mov rax, [rcx]             ; 复制 8 字节报文体 → [rsp+51h]
1327: movzx eax, byte [rcx+8]    ; 第 9 字节
1338: mov [r11+8], al            ; → [rsp+59h]
132B: mov rcx, [g_h]
1332: mov r8d, 41h               ; 65 字节
1345: call WriteFile
```

报文体（`[rsp+38h]` 起 9 字节）→ 写到 `[rsp+50h]+1`，而 `[rsp+50h]` 已被 memset 为 0：

```
写入字节序：[ 00 | mode | flag | 00 | k1 | k2 | k3 | k4 | k5 | k6 | 0000… ]  共 65
索引：         0    1      2      3    4    5    6    7    8    9
```

→ 证实：**首字节 0 是 Report ID 占位，报文体 = `[mode, modifiers, 0, k1..k6]`**。

### 2.6 鼠标报文（RVA 0x1380）

```
1399: cmp qword [g_h], -1        ; 未打开 → 返回 FALSE
13BD: mov [rsp+31h], cl          ; flag   → 报文体[1]
13C1: mov [rsp+32h], dl          ; x 低字节 → 报文体[2]
13C5: mov [rsp+33h], r8b         ; y 低字节 → 报文体[3]
13D7: mov byte [rsp+30h], 2      ; 报文体[0] = 0x02（类型：鼠标）
13DC: mov byte [rsp+34h], 0      ; 报文体[4] = 0（滚轮恒 0）
13E1: call memset([rsp+40h], 0, 80h)
13F5: mov eax, [rcx]             ; 复制 5 字节 → [rsp+41h]
1405: movzx eax, byte [rcx+4]    ; [r11+4]
13FC: mov r8d, 41h               ; 65 字节
141D: call WriteFile
```

注意 `mov [rsp+32h], dl`：参数 `x` 是 `int`，但**只取低 8 位**写入报文——
这就是「范围 -128~+128」和 `+128` 变成 `-128` 的根因。

→ 证实：**鼠标报文体 = `[0x02, buttons, dx, dy, wheel]`**。

### 2.7 关闭（RVA 0x1440）

```
1440: sub rsp, 28h
1444: mov rcx, [g_h]
144B: cmp rcx, -1
144F: jz  跳过后关闭
1451: call CloseHandle
1456: mov qword [g_h], -1        ; 复位
1461: ret
```

且 `.data` 中 `g_h`（RVA 0xB000，文件偏移 0x9C00）初值实测为 `0xFFFFFFFFFFFFFFFF`：

```
section=.data file=0x9C00 qword=0xFFFFFFFFFFFFFFFF
```

→ 未 `OpenKM` 时调用 `JDKey_KeyBoard`/`JDKey_Mouse` 会安全地返回 `FALSE`，不会写到句柄 0。

### 2.8 键盘/鼠标共用一个报文体

报文体第 0 字节在键盘里是 mode（`0x01/0x03/0x04/0x05`），在鼠标里固定 `0x02`——

```
12AD: cmp cl, 3 / jnz FALSE      ; 键盘 mode 合法值只有 0..3，映射后是 {3,4,1,5}
13D7: mov byte [rsp+30h], 2      ; 鼠标固定 2
```

两者取值域不相交，这就是设备区分键鼠命令的判别位。

---

## 3. 自证方法（拿到设备后如何验证本文）

1. **VID/PID**：设备管理器 → 该 HID 设备 → 详细信息 → 硬件 ID，应含 `VID_16C0&PID_0900`。
   或 PowerShell：

   ```powershell
   Get-PnpDevice -PresentOnly | Where-Object InstanceId -match 'VID_16C0&PID_0900'
   ```

2. **报文格式**：用 `hidapi` 打开该设备，只写键盘报文 `00 04 00 00 04 00…`（FAST + 键 a），
   应在焦点窗口里打出一个 `a`。

3. **mode 自动弹起**：分别用 `0x03`（100ms）和 `0x04`（10ms）连发同一键，
   前者在记事本里更容易出现重复字符（弹起慢）。

4. **x/y 截断**：调 `JDKey_Mouse(0, 128, 0)` 与 `JDKey_Mouse(0, -128, 0)`，
   鼠标应向**同一方向**移动（因为 128 和 -128 的低 8 位相同）。

5. **按键状态保持**：`JDKey_Mouse(FLAG_MOUSE_LEFT,0,0)` 后不动，左键应保持按下
   （例如拖拽状态），直到发送 `JDKey_Mouse(0,0,0)`。

---

## 4. 复现逆向用的脚本要点

本次所有分析脚本都是临时 PowerShell，核心片段：

```powershell
# 1) 解析节表，RVA ↔ 文件偏移
# 2) 解析 Import Directory → IAT 名表 {函数名: IAT RVA}
# 3) 扫 .text 找 x64 间接调用
for ($i = $text.Raw; $i -lt $text.Raw + $text.RawSize - 6; $i++) {
    if ($b[$i] -eq 0xFF -and $b[$i+1] -eq 0x15) {
        $disp = [BitConverter]::ToInt32($b, $i + 2)
        $tgt  = (Off2Rva $i) + 6 + $disp          # 与 IAT 比对即可定位调用点
        if ($names.ContainsKey([int]$tgt)) { "call $($names[[int]$tgt]) @ 0x$('{0:X}' -f $i)" }
    }
}
# 4) 常量扫描：全文件找 0x16C0 / 0x0900 的 32 位小端出现位置
```

> 提示：`7za.exe`（7-Zip 精简版）**不支持 RAR**，必须用完整的 `7z.exe`。
> 从 <https://www.7-zip.org/download.html> 下载安装包后（或用 `7zsetup.exe` 静默安装），
> 把 `7z.exe` 和 `7z.dll` 放到 `tools/` 下即可（该目录已在 `.gitignore` 中，不会入库）。
