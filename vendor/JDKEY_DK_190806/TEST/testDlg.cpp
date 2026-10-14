// testDlg.cpp : implementation file
//

#include "stdafx.h"
#include "test.h"
#include "testDlg.h"
#include "AutoKeyBoard.h"

#ifdef _DEBUG
#define new DEBUG_NEW
#undef THIS_FILE
static char THIS_FILE[] = __FILE__;
#endif

static UINT  WriteDataThread(LPVOID pParam);


HMODULE hDll;
//==============================================================
/////////////////////////////////////////////////////////////////////////////
// CTestDlg dialog

CTestDlg::CTestDlg(CWnd* pParent /*=NULL*/)
	: CDialog(CTestDlg::IDD, pParent)
{
	//{{AFX_DATA_INIT(CTestDlg)
		// NOTE: the ClassWizard will add member initialization here
	//}}AFX_DATA_INIT
	// Note that LoadIcon does not require a subsequent DestroyIcon in Win32
	m_hIcon = AfxGetApp()->LoadIcon(IDR_MAINFRAME);
}

void CTestDlg::DoDataExchange(CDataExchange* pDX)
{
	CDialog::DoDataExchange(pDX);
	//{{AFX_DATA_MAP(CTestDlg)
	DDX_Control(pDX, IDC_BUTTON1, m_BTN_1);
	DDX_Control(pDX, IDC_EDIT1, m_EDIT_1);
	//}}AFX_DATA_MAP
}

BEGIN_MESSAGE_MAP(CTestDlg, CDialog)
	//{{AFX_MSG_MAP(CTestDlg)
	ON_WM_PAINT()
	ON_WM_QUERYDRAGICON()
	ON_BN_CLICKED(IDC_BUTTON1, OnButton1)
	ON_BN_CLICKED(IDC_BUTTON2, OnButton2)
	//}}AFX_MSG_MAP
END_MESSAGE_MAP()

/////////////////////////////////////////////////////////////////////////////
// CTestDlg message handlers

BOOL CTestDlg::OnInitDialog()
{
	CDialog::OnInitDialog();

	// Set the icon for this dialog.  The framework does this automatically
	//  when the application's main window is not a dialog
	SetIcon(m_hIcon, TRUE);			// Set big icon
	SetIcon(m_hIcon, FALSE);		// Set small icon
	
	// ===============

	//
	return TRUE;  // return TRUE  unless you set the focus to a control
}

// If you add a minimize button to your dialog, you will need the code below
//  to draw the icon.  For MFC applications using the document/view model,
//  this is automatically done for you by the framework.

void CTestDlg::OnPaint() 
{
	if (IsIconic())
	{
		CPaintDC dc(this); // device context for painting

		SendMessage(WM_ICONERASEBKGND, (WPARAM) dc.GetSafeHdc(), 0);

		// Center icon in client rectangle
		int cxIcon = GetSystemMetrics(SM_CXICON);
		int cyIcon = GetSystemMetrics(SM_CYICON);
		CRect rect;
		GetClientRect(&rect);
		int x = (rect.Width() - cxIcon + 1) / 2;
		int y = (rect.Height() - cyIcon + 1) / 2;

		// Draw the icon
		dc.DrawIcon(x, y, m_hIcon);
	}
	else
	{
		CDialog::OnPaint();
	}
}

// The system calls this to obtain the cursor to display while the user drags
//  the minimized window.
HCURSOR CTestDlg::OnQueryDragIcon()
{
	return (HCURSOR) m_hIcon;
}


UINT  WriteDataThread(LPVOID pParam)
{
    CTestDlg * p = (CTestDlg *)pParam;
	//
	return p->WriteDataThread();
}

UINT CTestDlg::WriteDataThread()
{
	BYTE  mode;
	//
	//mode = MODE_NORMAL;
	mode = MODE_FAST;
	//mode = MODE_HUMAN;
	//键盘测试
	JDKey_KeyBoard(mode, FLAG_SHIFT_LEFT, KEY_a, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, 0, KEY_b, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, FLAG_SHIFT_LEFT, KEY_c, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, 0, KEY_d, 0, 0, 0, 0, 0);
    JDKey_KeyBoard(mode, 0, KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6);
	//JDKey_KeyBoard(0, KEY_F1, 0, 0, 0, 0, 0);
    
	//======naked键盘测试======
	/*
	mode = MODE_NAKED;
	//
    JDKey_KeyBoard(mode, FLAG_SHIFT_LEFT, KEY_a, 0, 0, 0, 0, 0);
    JDKey_KeyBoard(mode, 0, 0, 0, 0, 0, 0, 0);    //弹起
	JDKey_KeyBoard(mode, 0, KEY_b, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, 0, 0, 0, 0, 0, 0, 0);    //弹起
	JDKey_KeyBoard(mode, FLAG_SHIFT_LEFT, KEY_c, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, 0, 0, 0, 0, 0, 0, 0);    //弹起
	JDKey_KeyBoard(mode, 0, KEY_d, 0, 0, 0, 0, 0);
	JDKey_KeyBoard(mode, 0, 0, 0, 0, 0, 0, 0);    //弹起
    JDKey_KeyBoard(mode, 0, KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6);
	JDKey_KeyBoard(mode, 0, 0, 0, 0, 0, 0, 0);    //弹起
	*/
	//=====================

	//鼠标测试
    JDKey_Mouse(0, 20, 0);    //向右20
	Sleep(100);
    JDKey_Mouse(0, 0, -20);   //向上20
	Sleep(100);
	JDKey_Mouse(0, -40, 0);   //向左40
	Sleep(100);
	JDKey_Mouse(0, 0,  40);   //向下40
	Sleep(100);
	JDKey_Mouse(0, 100,  0);  //向右40
	Sleep(100);
	JDKey_Mouse(0, 0,  -27);  //向上27, 把鼠标移到"测试按钮"上
	//
	JDKey_Mouse(FLAG_MOUSE_LEFT, 0, 0); //按下鼠标左键
	JDKey_Mouse(0, 0, 0);               //释放鼠标左键
	//
	JDKey_CloseKM(); //关闭自动键鼠
	//
	m_BTN_1.EnableWindow(TRUE);
	//
	return 0;
}

void CTestDlg::OnButton1() 
{
	// ==============
	if(JDKey_OpenKM())
	{
		m_BTN_1.EnableWindow(FALSE);
		//EDIT获得焦点,用于接收键盘输入
	    m_EDIT_1.SetFocus();
		//
		//开启发送数据线程
	    AfxBeginThread(::WriteDataThread, (LPVOID)this);	
	}
	else
	{
        AfxMessageBox("打开设备失败!");
	}
	
}


void CTestDlg::OnButton2() 
{
	// =================
	MessageBox("OK", "测试", MB_OK);
	
}
