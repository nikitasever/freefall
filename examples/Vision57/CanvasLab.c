#define UNICODE
#include <windows.h>
static int state=0;
static COLORREF colors[]={RGB(29,82,160),RGB(151,38,124),RGB(21,119,78)};
static void rect(HDC dc,int x,int y,int w,int h,COLORREF c){
    RECT r={x,y,x+w,y+h}; HBRUSH b=CreateSolidBrush(c);
    FillRect(dc,&r,b);DeleteObject(b);
}
static void draw(HWND win,HDC dc){
    RECT r;GetClientRect(win,&r);FillRect(dc,&r,(HBRUSH)(COLOR_WINDOW+1));
    int x=20+state*58;
    rect(dc,x,28,48,36,colors[state]);
    rect(dc,x+5,33,8,26,RGB(255,255,255));
    rect(dc,x+17,33,25,6,RGB(255,230,102));
    rect(dc,x+17,44,12+state*5,9,RGB(233,246,255));
    const WCHAR *labels[]={L"Start",L"Tools",L"Preview"};
    TextOutW(dc,x,76,labels[state],lstrlenW(labels[state]));
}
static LRESULT CALLBACK proc(HWND h,UINT m,WPARAM w,LPARAM l){
    switch(m){
    case WM_PAINT:{PAINTSTRUCT p;HDC dc=BeginPaint(h,&p);draw(h,dc);EndPaint(h,&p);return 0;}
    case WM_PRINTCLIENT:case WM_PRINT:draw(h,(HDC)w);return 0;
    case WM_COMMAND:
        if(LOWORD(w)==101)state=1;
        if(LOWORD(w)==102 && state==1)state=2;
        if(LOWORD(w)==103)state=0;
        InvalidateRect(h,NULL,TRUE);UpdateWindow(h);return 0;
    case WM_DESTROY:PostQuitMessage(0);return 0;
    }
    return DefWindowProc(h,m,w,l);
}
int WINAPI WinMain(HINSTANCE i,HINSTANCE old,LPSTR args,int show){
    SetProcessDPIAware();
    WNDCLASS c={0}; c.lpfnWndProc=proc;c.hInstance=i;c.lpszClassName=L"CanvasLab57";
    c.hCursor=LoadCursor(NULL,IDC_ARROW);
    if(!RegisterClass(&c))return 1;
    HMENU menu=CreateMenu(),view=CreatePopupMenu();
    AppendMenu(view,MF_STRING,101,L"Tools");AppendMenu(view,MF_STRING,102,L"Preview");
    AppendMenu(view,MF_STRING,103,L"Reset");AppendMenu(menu,MF_POPUP,(UINT_PTR)view,L"View");
    HWND h=CreateWindow(c.lpszClassName,L"Canvas Lab 57",WS_OVERLAPPEDWINDOW,CW_USEDEFAULT,CW_USEDEFAULT,420,245,NULL,menu,i,NULL);
    if(!h)return 2;
    ShowWindow(h,SW_SHOWNOACTIVATE);
    MSG msg;while(GetMessage(&msg,NULL,0,0)>0){TranslateMessage(&msg);DispatchMessage(&msg);}return 0;
}
