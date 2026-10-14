/*
JDKEY AUTO_KEYBOARD_MOUSE API 接口库
*/

#ifndef  __JDKEY_AUTO_KEYBOARD_MOUSE_HEADER_H
#define  __JDKEY_AUTO_KEYBOARD_MOUSE_HEADER_H
	
//按键模式

#define MODE_NORMAL          0       //正常模式 (按键在100ms后自动弹起)
#define MODE_FAST            1       //快速模式 (按键在10ms后自动弹起)
#define MODE_HUMAN           2       //人手模式 (模拟人手按键的先后顺序)
#define MODE_NAKED           3       //全控模式 (按键不会自动弹起)

//======================================
//键盘相关特殊按键定义
#define FLAG_CONTROL_LEFT    (1<<0)   //左CTRL键
#define FLAG_SHIFT_LEFT      (1<<1)   //左SHIFT键
#define FLAG_ALT_LEFT        (1<<2)   //左ALT键
#define FLAG_GUI_LEFT        (1<<3)   //左GUI键 (Windows键)
#define FLAG_CONTROL_RIGHT   (1<<4)   //右CTRL键
#define FLAG_SHIFT_RIGHT     (1<<5)   //右SHIFT键
#define FLAG_ALT_RIGHT       (1<<6)   //右ALT键
#define FLAG_GUI_RIGHT       (1<<7)   //右GUI键

//鼠标相关按键定义
#define FLAG_MOUSE_LEFT      (1<<0)   //鼠标左键按下
#define FLAG_MOUSE_RIGHT     (1<<1)   //鼠标右键按下
#define FLAG_MOUSE_CENTER    (1<<2)   //鼠标中键按下

//======================================
//大键盘
#define KEY_a              4  //a_A
#define KEY_b              5  //b_B
#define KEY_c              6  //c_C
#define KEY_d              7  //d_D
#define KEY_e              8  //e_E
#define KEY_f              9  //f_F
#define KEY_g             10  //g_G
#define KEY_h             11  //h_H
#define KEY_i             12  //i_I
#define KEY_j             13  //j_J
#define KEY_k             14  //k_K
#define KEY_l             15  //l_L
#define KEY_m             16  //m_M
#define KEY_n             17  //n_N
#define KEY_o             18  //o_O
#define KEY_p             19  //p_P
#define KEY_q             20  //q_Q
#define KEY_r             21  //r_R
#define KEY_s             22  //s_S
#define KEY_t             23  //t_T
#define KEY_u             24  //u_U
#define KEY_v             25  //v_V
#define KEY_w             26  //w_W
#define KEY_x             27  //x_X
#define KEY_y             28  //y_Y
#define KEY_z             29  //z_Z
#define KEY_1             30  //1_!
#define KEY_2             31  //2_@
#define KEY_3             32  //3_#
#define KEY_4             33  //4_$
#define KEY_5             34  //5_%
#define KEY_6             35  //6_^
#define KEY_7             36  //7_&
#define KEY_8             37  //8_*
#define KEY_9             38  //9_(
#define KEY_0             39  //0_)
#define KEY_ENTER         40  //Enter
#define KEY_ESC           41  //Esc
#define KEY_BACKSPACE     42  //Backspace
#define KEY_TAB           43  //Tab
#define KEY_SPACE         44  //Space
#define KEY_DASHES        45  //-__
#define KEY_EQUAL         46  //=_+
#define KEY_LEFT_BR       47  //[_{
#define KEY_RIGHT_BR      48  //]_}
#define KEY_BACKSLASH     49  //\_|
//#define KEY_DUNHAO    50  //`_~   //Keyboard Non-US # and ~, 不知道是什么键
#define KEY_FENHAO        51  //;_:
#define KEY_MAOHAO        52  //'_"
#define KEY_DUNHAO        53  //`_~
#define KEY_DOUHAO        54  //,<
#define KEY_DIAN          55  //.>
#define KEY_SLASH         56  ///_?
#define KEY_CAPSLK        57  //caps lock
#define KEY_F1            58  //F1
#define KEY_F2            59  //F2
#define KEY_F3            60  //F3
#define KEY_F4            61  //F4
#define KEY_F5            62  //F5
#define KEY_F6            63  //F6
#define KEY_F7            64  //F7
#define KEY_F8            65  //F8
#define KEY_F9            66  //F9
#define KEY_F10           67  //F10
#define KEY_F11           68  //F11
#define KEY_F12           69  //F12
#define KEY_PrtSc         70  //PrintScreen
#define KEY_ScrLK         71  //Scroll Lock
#define KEY_Pause         72  //Pause
#define KEY_Insert        73  //Insert
#define KEY_Home          74  //Home
#define KEY_PageUp        75  //PageUp
#define KEY_Delete        76  //Delete
#define KEY_End           77  //End
#define KEY_PageDown      78  //PageDown
#define KEY_RightArrow    79 //RightArrow
#define KEY_LeftArrow     80 //LeftArrow
#define KEY_DownArrow     81 //DownArrow
#define KEY_UpArrow       82 //UpArrow

//小键盘
#define KEYPAD_NumLock    83 //NUM LOCK
#define KEYPAD_BACKSLASH  84 ///
#define KEYPAD_XINHAO     85 //*
#define KEYPAD_SUB        86 //-
#define KEYPAD_ADD        87 //+
#define KEYPAD_ENTER      88 //Enter
#define KEYPAD_1          89 //1
#define KEYPAD_2          90 //2
#define KEYPAD_3          91 //3
#define KEYPAD_4          92 //4
#define KEYPAD_5          93 //5
#define KEYPAD_6          94 //6 (6 and Right Arrow)
#define KEYPAD_7          95 //7 (7 and Home)
#define KEYPAD_8          96 //8 (8 and Up Arrow)
#define KEYPAD_9          97 //9 (9 and PageUp)
#define KEYPAD_0          98 //0 (0 and Insert)
#define KEYPAD_DIAN       99 //. (. and Delete)

//特殊键
#define KEY_POWER        102 //Power
#define KEY_HELP         117 //Help
#define KEY_MUTE         127 //Mute
#define KEY_VOLUME_UP    128 //Volume Up
#define KEY_VOLUME_DOWN  129 //Volume Down
	
//======================================
//打开自动键盘鼠标
//打开成功返回TRUE, 失败返回FALSE
BOOL WINAPI JDKey_OpenKM();

//发送键盘按键
//flag指示特殊键是否按下(CTRL, SHIFT, ALT等)
//支持一次按6个普通键, key1-key6
BOOL WINAPI JDKey_KeyBoard(BYTE mode, BYTE flag, BYTE key1, BYTE key2, BYTE key3, BYTE key4, BYTE key5, BYTE key6);

//移动鼠标
//flag指示鼠标的左中右三个按键是否按下
//x指示x轴移动量, 范围为(-128 ~ +128), 为正向右移,为负向左移
//y指示y轴移动量, 范围为(-128 ~ +128), 为正向下移,为负向上移
BOOL WINAPI JDKey_Mouse(BYTE flag, int  x, int y);

//关闭自动键盘鼠标
void WINAPI JDKey_CloseKM();
//======================================


#endif
