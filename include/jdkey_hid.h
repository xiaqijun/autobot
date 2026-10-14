/*
 * jdkey_hid.h —— JDKEY 自动键盘鼠标（VID 0x16C0 / PID 0x0900）直连 HID 头文件
 *
 * 不依赖官方 AutoKeyBoard.dll。按下述报文格式，用任意 HID 库打开设备后
 * 写入 65 字节即可控制键鼠。
 *
 * 协议细节与逆向证据见 docs/protocol.md、docs/reverse-engineering.md
 *
 * 用法（以官方 DLL 的思路对照）：
 *   官方 JDKey_OpenKM()            <-> 按 VID/PID 打开 HID 设备接口
 *   官方 JDKey_KeyBoard(...)       <-> 发 JDKEY_KB_REPORT
 *   官方 JDKey_Mouse(...)          <-> 发 JDKEY_MOUSE_REPORT
 *   官方 JDKey_CloseKM()           <-> 关闭句柄
 */
#ifndef JDKEY_HID_H
#define JDKEY_HID_H

#include <stdint.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---------------------------------------------------------------- 设备标识 */

#define JDKEY_VID               0x16C0u
#define JDKEY_PID               0x0900u

/* 每次写出的总长度：1 字节 Report ID 占位 + 64 字节报文体 */
#define JDKEY_REPORT_ID         0x00
#define JDKEY_BODY_SIZE         64
#define JDKEY_WRITE_SIZE        (1 + JDKEY_BODY_SIZE)     /* 65 */

/* ------------------------------------------------------------ 键盘模式 mode */

/* 注意：这是「设备真正接收」的值，不是官方 AutoKeyBoard.h 里的 MODE_* 宏。
 * 官方宏 -> 设备值的映射（官方 DLL 内部完成）：
 *   MODE_NORMAL (0) -> JDKEY_MODE_AUTO_100MS (0x03)
 *   MODE_FAST   (1) -> JDKEY_MODE_AUTO_10MS  (0x04)
 *   MODE_HUMAN  (2) -> JDKEY_MODE_HUMAN      (0x01)
 *   MODE_NAKED  (3) -> JDKEY_MODE_MANUAL     (0x05)
 */
#define JDKEY_MODE_HUMAN        0x01    /* 模拟人手按键的先后顺序          */
#define JDKEY_MODE_AUTO_100MS   0x03    /* 按键 100ms 后自动弹起           */
#define JDKEY_MODE_AUTO_10MS    0x04    /* 按键 10ms 后自动弹起            */
#define JDKEY_MODE_MANUAL       0x05    /* 不自动弹起，全 0 报文才弹起     */

/* 鼠标报文的类型判别字节（报文体第 0 字节） */
#define JDKEY_TYPE_MOUSE        0x02

/* ------------------------------------------------------- 键盘修饰键 flag */

#define JDKEY_MOD_LCTRL         (1u << 0)
#define JDKEY_MOD_LSHIFT        (1u << 1)
#define JDKEY_MOD_LALT          (1u << 2)
#define JDKEY_MOD_LGUI          (1u << 3)   /* Windows 键 */
#define JDKEY_MOD_RCTRL         (1u << 4)
#define JDKEY_MOD_RSHIFT        (1u << 5)
#define JDKEY_MOD_RALT          (1u << 6)
#define JDKEY_MOD_RGUI          (1u << 7)

/* ------------------------------------------------------------ 鼠标按键 flag */

#define JDKEY_BTN_LEFT          (1u << 0)
#define JDKEY_BTN_RIGHT         (1u << 1)
#define JDKEY_BTN_MIDDLE        (1u << 2)

/* ------------------------------------------------- 报文结构（各 64 字节体） */

#pragma pack(push, 1)

/* 键盘报文体 */
typedef struct {
    uint8_t mode;           /* JDKEY_MODE_*                                   */
    uint8_t modifiers;      /* JDKEY_MOD_* 位或                              */
    uint8_t reserved;       /* 固定 0x00                                     */
    uint8_t keys[6];        /* HID Usage ID，未用填 0x00，最多 6 键同按       */
    uint8_t pad[64 - 9];
} jdkey_kb_report;

/* 鼠标报文体 */
typedef struct {
    uint8_t type;           /* 固定 JDKEY_TYPE_MOUSE (0x02)                   */
    uint8_t buttons;        /* JDKEY_BTN_* 位或，状态保持                     */
    uint8_t dx;             /* int8，正=右，负=左                             */
    uint8_t dy;             /* int8，正=下，负=上                             */
    uint8_t wheel;          /* 官方 DLL 恒填 0；协议未定义                      */
    uint8_t pad[64 - 5];
} jdkey_mouse_report;

#pragma pack(pop)

#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 201112L
_Static_assert(sizeof(jdkey_kb_report) == JDKEY_BODY_SIZE, "kb report must be 64 bytes");
_Static_assert(sizeof(jdkey_mouse_report) == JDKEY_BODY_SIZE, "mouse report must be 64 bytes");
#endif

/* ------------------------------------------------------------- 报文构造 */

/*
 * 把报文体封装成可直接写给设备的 65 字节缓冲。
 *   out     : 至少 JDKEY_WRITE_SIZE 字节
 *   body    : JDKEY_BODY_SIZE 字节的报文体
 */
static inline void jdkey_wrap(const void *body, uint8_t *out)
{
    out[0] = JDKEY_REPORT_ID;
    memcpy(out + 1, body, JDKEY_BODY_SIZE);
}

/* 构造键盘报文（keys 中未使用的位置请填 0） */
static inline void jdkey_kb_make(uint8_t mode, uint8_t modifiers,
                                 uint8_t k1, uint8_t k2, uint8_t k3,
                                 uint8_t k4, uint8_t k5, uint8_t k6,
                                 uint8_t out[JDKEY_WRITE_SIZE])
{
    jdkey_kb_report r;
    memset(&r, 0, sizeof(r));
    r.mode      = mode;
    r.modifiers = modifiers;
    r.keys[0] = k1; r.keys[1] = k2; r.keys[2] = k3;
    r.keys[3] = k4; r.keys[4] = k5; r.keys[5] = k6;
    jdkey_wrap(&r, out);
}

/*
 * 构造鼠标报文。
 * dx/dy 会被截断为低 8 位（与官方 DLL 行为一致），有效范围 -128 ~ +127。
 */
static inline void jdkey_mouse_make(uint8_t buttons, int dx, int dy,
                                    uint8_t out[JDKEY_WRITE_SIZE])
{
    jdkey_mouse_report r;
    memset(&r, 0, sizeof(r));
    r.type    = JDKEY_TYPE_MOUSE;
    r.buttons = buttons;
    r.dx      = (uint8_t)(dx & 0xFF);
    r.dy      = (uint8_t)(dy & 0xFF);
    r.wheel   = 0x00;
    jdkey_wrap(&r, out);
}

/* --------------------------------------------------------- 键码（Usage ID） */

#define KEY_a              4
#define KEY_b              5
#define KEY_c              6
#define KEY_d              7
#define KEY_e              8
#define KEY_f              9
#define KEY_g             10
#define KEY_h             11
#define KEY_i             12
#define KEY_j             13
#define KEY_k             14
#define KEY_l             15
#define KEY_m             16
#define KEY_n             17
#define KEY_o             18
#define KEY_p             19
#define KEY_q             20
#define KEY_r             21
#define KEY_s             22
#define KEY_t             23
#define KEY_u             24
#define KEY_v             25
#define KEY_w             26
#define KEY_x             27
#define KEY_y             28
#define KEY_z             29
#define KEY_1             30
#define KEY_2             31
#define KEY_3             32
#define KEY_4             33
#define KEY_5             34
#define KEY_6             35
#define KEY_7             36
#define KEY_8             37
#define KEY_9             38
#define KEY_0             39
#define KEY_ENTER         40
#define KEY_ESC           41
#define KEY_BACKSPACE     42
#define KEY_TAB           43
#define KEY_SPACE         44
#define KEY_DASHES        45   /* - _ */
#define KEY_EQUAL         46   /* = + */
#define KEY_LEFT_BR       47   /* [ { */
#define KEY_RIGHT_BR      48   /* ] } */
#define KEY_BACKSLASH     49   /* \ | */
/* 50 = Keyboard Non-US # and ~，官方未定义 */
#define KEY_FENHAO        51   /* ; : */
#define KEY_MAOHAO        52   /* ' " */
#define KEY_DUNHAO        53   /* ` ~ */
#define KEY_DOUHAO        54   /* , < */
#define KEY_DIAN          55   /* . > */
#define KEY_SLASH         56   /* / ? */
#define KEY_CAPSLK        57
#define KEY_F1            58
#define KEY_F2            59
#define KEY_F3            60
#define KEY_F4            61
#define KEY_F5            62
#define KEY_F6            63
#define KEY_F7            64
#define KEY_F8            65
#define KEY_F9            66
#define KEY_F10           67
#define KEY_F11           68
#define KEY_F12           69
#define KEY_PrtSc         70
#define KEY_ScrLK         71
#define KEY_Pause         72
#define KEY_Insert        73
#define KEY_Home          74
#define KEY_PageUp        75
#define KEY_Delete        76
#define KEY_End           77
#define KEY_PageDown      78
#define KEY_RightArrow    79
#define KEY_LeftArrow     80
#define KEY_DownArrow     81
#define KEY_UpArrow       82

#define KEYPAD_NumLock    83
#define KEYPAD_BACKSLASH  84   /* / */
#define KEYPAD_XINHAO     85   /* * */
#define KEYPAD_SUB        86   /* - */
#define KEYPAD_ADD        87   /* + */
#define KEYPAD_ENTER      88
#define KEYPAD_1          89
#define KEYPAD_2          90
#define KEYPAD_3          91
#define KEYPAD_4          92
#define KEYPAD_5          93
#define KEYPAD_6          94
#define KEYPAD_7          95
#define KEYPAD_8          96
#define KEYPAD_9          97
#define KEYPAD_0          98
#define KEYPAD_DIAN       99   /* . */

#define KEY_POWER        102
#define KEY_HELP         117
#define KEY_MUTE         127
#define KEY_VOLUME_UP    128
#define KEY_VOLUME_DOWN  129

#ifdef __cplusplus
}
#endif

#endif /* JDKEY_HID_H */
