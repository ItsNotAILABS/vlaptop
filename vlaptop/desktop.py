"""Local desktop body for the standalone host. Windows uses the real screen."""

from __future__ import annotations

import base64
import os
import subprocess
from typing import Any, Dict, Optional


class Desktop:
    """What the host can see and touch. Tests pass a fake."""

    def bounds(self) -> Dict[str, int]:
        raise NotImplementedError

    def capture(self, box: Dict[str, int], *, max_w: int) -> bytes:
        raise NotImplementedError

    def tap(self, x: int, y: int) -> None:
        raise NotImplementedError

    def write(self, text: str) -> None:
        raise NotImplementedError

    def click_name(self, name: str) -> Dict[str, Any]:
        raise NotImplementedError


class WindowsDesktop(Desktop):
    def bounds(self) -> Dict[str, int]:
        raw = _ps(
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
            "Write-Output ($b.X.ToString()+','+$b.Y.ToString()+','+$b.Width.ToString()+','+$b.Height.ToString())"
        )
        parts = [int(piece) for piece in raw.split(",")]
        return {"x": parts[0], "y": parts[1], "w": parts[2], "h": parts[3]}

    def capture(self, box: Dict[str, int], *, max_w: int) -> bytes:
        script = r"""
Add-Type -AssemblyName System.Drawing
$bmp = New-Object System.Drawing.Bitmap ([int]$env:VL_W), ([int]$env:VL_H)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen([int]$env:VL_X, [int]$env:VL_Y, 0, 0, $bmp.Size)
$max = [int]$env:VL_MAX
if ($bmp.Width -gt $max) {
  $nh = [Math]::Max(1, [int]($bmp.Height * ($max / [double]$bmp.Width)))
  $small = New-Object System.Drawing.Bitmap $bmp, $max, $nh
  $bmp.Dispose()
  $bmp = $small
}
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Jpeg)
[Console]::Out.Write([Convert]::ToBase64String($ms.ToArray()))
"""
        encoded = _ps(
            script,
            env={
                "VL_X": str(box["x"]),
                "VL_Y": str(box["y"]),
                "VL_W": str(box["w"]),
                "VL_H": str(box["h"]),
                "VL_MAX": str(max(1, int(max_w))),
            },
        )
        return base64.b64decode(encoded)

    def tap(self, x: int, y: int) -> None:
        import ctypes

        user = ctypes.windll.user32
        user.SetCursorPos(int(x), int(y))
        user.mouse_event(0x02, 0, 0, 0, 0)
        user.mouse_event(0x04, 0, 0, 0, 0)

    def write(self, text: str) -> None:
        _ps(
            "Add-Type -AssemblyName System.Windows.Forms; "
            "[System.Windows.Forms.SendKeys]::SendWait($env:VL_TEXT)",
            env={"VL_TEXT": text[:400]},
        )

    def click_name(self, name: str) -> Dict[str, Any]:
        safe = (name or "").replace("'", "''")[:120]
        script = (
            "Add-Type -AssemblyName UIAutomationClient; "
            "$root=[System.Windows.Automation.AutomationElement]::RootElement; "
            f"$cond=New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::NameProperty,'{safe}'); "
            "$el=$root.FindFirst([System.Windows.Automation.TreeScope]::Descendants,$cond); "
            "if(-not $el){'miss'; exit 1}; "
            "try { $el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); 'invoked:'+$el.Current.Name } "
            "catch { 'fail:'+$_.Exception.Message; exit 2 }"
        )
        try:
            detail = _ps(script)
        except RuntimeError as exc:
            return {"ok": False, "detail": str(exc)[:180]}
        return {"ok": not detail.startswith("miss") and not detail.startswith("fail"), "detail": detail[:180]}


def _ps(script: str, *, env: Optional[Dict[str, str]] = None) -> str:
    import os

    child_env = os.environ.copy()
    if env:
        child_env.update(env)
    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if os.name == "nt" else 0
    info = None
    if os.name == "nt":
        info = subprocess.STARTUPINFO()
        info.dwFlags |= int(getattr(subprocess, "STARTF_USESHOWWINDOW", 1))
        info.wShowWindow = 0
    run = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        env=child_env,
        timeout=20,
        creationflags=flags,
        startupinfo=info,
    )
    text = (run.stdout or b"").decode("utf-8", errors="replace").strip()
    if run.returncode != 0:
        err = (run.stderr or b"").decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or text or f"desktop command failed ({run.returncode})")
    return text


class WindowsOwnerDesktop(WindowsDesktop):
    """Uncertified, opt-in Windows input lane for an explicitly approved process."""
    capabilities=("tap","move","drag","scroll","write")

    def __init__(self,approved_pid):
        if os.name != "nt":
            raise RuntimeError("Windows desktop only")
        import ctypes as c
        from ctypes import wintypes as w
        if type(approved_pid) is not int or approved_pid<=0 or approved_pid==os.getpid():
            raise ValueError("explicit target process required")
        self.c,self.w=c,w
        self.user=c.WinDLL("user32",use_last_error=True)
        self.kernel=c.WinDLL("kernel32",use_last_error=True)
        # Explicit pointer-width signatures avoid truncating HWND on 64-bit.
        class GUI(c.Structure):
            _fields_=[("cbSize",w.DWORD),("flags",w.DWORD)]+[(x,w.HWND) for x in
              ("hwndActive","hwndFocus","hwndCapture","hwndMenuOwner","hwndMoveSize","hwndCaret")]+[("rcCaret",w.RECT)]
        class Mouse(c.Structure):
            _fields_=[("dx",w.LONG),("dy",w.LONG),("mouseData",w.DWORD),("dwFlags",w.DWORD),("time",w.DWORD),("dwExtraInfo",c.c_size_t)]
        class Keyboard(c.Structure):
            _fields_=[("wVk",w.WORD),("wScan",w.WORD),("dwFlags",w.DWORD),("time",w.DWORD),("dwExtraInfo",c.c_size_t)]
        class Hardware(c.Structure):
            _fields_=[("uMsg",w.DWORD),("wParamL",w.WORD),("wParamH",w.WORD)]
        class Data(c.Union):
            _fields_=[("mi",Mouse),("ki",Keyboard),("hi",Hardware)]
        class Input(c.Structure):
            _fields_=[("type",w.DWORD),("data",Data)]
        self.GUI,self.Input,self.Mouse,self.Keyboard,self.Data=GUI,Input,Mouse,Keyboard,Data
        for name,args,restype in (
            ("GetForegroundWindow",[],w.HWND),("GetWindowThreadProcessId",[w.HWND,c.POINTER(w.DWORD)],w.DWORD),
            ("GetGUIThreadInfo",[w.DWORD,c.POINTER(GUI)],w.BOOL),("GetAncestor",[w.HWND,w.UINT],w.HWND),
            ("WindowFromPoint",[w.POINT],w.HWND),("IsWindowVisible",[w.HWND],w.BOOL),
            ("SetCursorPos",[c.c_int,c.c_int],w.BOOL),("GetCursorPos",[c.POINTER(w.POINT)],w.BOOL),
            ("SendInput",[w.UINT,c.POINTER(Input),c.c_int],w.UINT)):
            f=getattr(self.user,name);f.argtypes=args;f.restype=restype
        for name,args,restype in (
            ("OpenProcess",[w.DWORD,w.BOOL,w.DWORD],w.HANDLE),("CloseHandle",[w.HANDLE],w.BOOL),
            ("GetProcessTimes",[w.HANDLE]+[c.POINTER(w.FILETIME)]*4,w.BOOL)):
            f=getattr(self.kernel,name);f.argtypes=args;f.restype=restype
        if not self.user.SetProcessDPIAware() and not self.user.IsProcessDPIAware():
            raise RuntimeError("cannot establish DPI aware desktop coordinates")
        self.approved_pid=approved_pid
        self.approved_birth=self._process_birth(approved_pid)
        if self.approved_birth is None:
            raise RuntimeError("approved target process not available")

    def _process_birth(self,pid):
        c,w=self.c,self.w
        h=self.kernel.OpenProcess(0x1000,False,pid)
        if not h:
            return None
        try:
            times=[w.FILETIME() for _ in range(4)]
            if not self.kernel.GetProcessTimes(h,*(c.byref(t) for t in times)):
                return None
            return (times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
        finally:
            self.kernel.CloseHandle(h)

    def bounds(self):
        if not hasattr(self.user, "GetDpiForSystem") or self.user.GetDpiForSystem() != 96:
            raise RuntimeError("owner-local adapter requires primary display at 100% scaling")
        geom=super().bounds()
        if geom != {"x":0,"y":0,"w":self.user.GetSystemMetrics(0),"h":self.user.GetSystemMetrics(1)}:
            raise RuntimeError("primary desktop geometry mismatch")
        return geom

    def _window_owner(self,hwnd):
        pid=self.w.DWORD()
        thread=self.user.GetWindowThreadProcessId(hwnd,self.c.byref(pid))
        return int(thread),int(pid.value)

    def _snapshot(self,allow_capture=False):
        c,w=self.c,self.w
        fg=self.user.GetForegroundWindow()
        if not fg or not self.user.IsWindowVisible(fg):
            return None
        thread,pid=self._window_owner(fg)
        if not thread or pid!=self.approved_pid or self._process_birth(pid)!=self.approved_birth:
            return None
        info=self.GUI();info.cbSize=c.sizeof(self.GUI)
        if not self.user.GetGUIThreadInfo(thread,c.byref(info)):
            return None
        # Never target a menu, move/size loop, or externally held mouse capture.
        # hwndFocus may legitimately be null; such a state has no granted input.
        focus=info.hwndFocus
        if (info.hwndActive!=fg or not focus or info.hwndMenuOwner or info.hwndMoveSize
                or self.user.GetAncestor(focus,2)!=fg
                or self._window_owner(focus)[1]!=pid
                or info.flags & 0x1e):
            return None
        if info.hwndCapture and (not allow_capture or self.user.GetAncestor(info.hwndCapture,2)!=fg):
            return None
        if self.user.GetForegroundWindow()!=fg:
            return None
        return int(fg),int(focus),thread,pid,self.approved_birth

    def focus_identity(self):
        return self._snapshot()

    def _point_in_target(self,target,pt):
        hwnd=self.user.WindowFromPoint(self.w.POINT(*pt))
        return bool(hwnd and self.user.GetAncestor(hwnd,2)==target[0] and self._window_owner(hwnd)[1]==target[3])

    def target_allows(self,target,points):
        return target is not None and self._snapshot()==target and all(self._point_in_target(target,p) for p in points)

    def _guard(self,target,points,*,drag=False):
        current=self._snapshot(allow_capture=drag)
        same=bool(current and (current==target or drag and
                  current[0]==target[0] and current[2:]==target[2:]))
        if not same or not all(self._point_in_target(target,p) for p in points):
            raise RuntimeError("approved window or focus changed")

    def _move_bound(self,target,point,*,drag=False):
        self._guard(target,[point],drag=drag)
        if not self.user.SetCursorPos(*point):
            raise RuntimeError("SetCursorPos refused")
        current=self.w.POINT()
        if not self.user.GetCursorPos(self.c.byref(current)) or (current.x,current.y)!=point:
            raise RuntimeError("pointer lands outside verified coordinates")

    def _send(self,*events):
        data=(self.Input*len(events))(*events)
        if self.user.SendInput(len(events),data,self.c.sizeof(self.Input))!=len(events):
            raise RuntimeError("Windows did not accept full input packet")

    def _mouse(self,flags,data=0):
        value=self.Data(mi=self.Mouse(0,0,data&0xffffffff,flags,0,0))
        return self.Input(0,value)

    def _unicode(self,char,up=False):
        value=self.Data(ki=self.Keyboard(0,ord(char),0x4|(0x2 if up else 0),0,0))
        return self.Input(1,value)

    def perform_bound(self,target,action,points,lines,text):
        # Do not use asynchronous SendKeys or shell: validate the current
        # foreground/focus directly immediately before the native input.
        self._guard(target,points)
        if action=="write":
            for char in text:
                self._guard(target,[])
                try:
                    self._send(self._unicode(char),self._unicode(char,True))
                except RuntimeError:
                    # Best-effort release only; uncertain receipt still blocks retry.
                    try:self._send(self._unicode(char,True))
                    except RuntimeError:pass
                    raise
            return
        point=points[0]
        self._move_bound(target,point)
        if action=="move":
            return
        self._guard(target,[point])
        if action=="scroll":
            self._send(self._mouse(0x800,int(lines)*120))
            return
        if action=="tap":
            try:
                self._send(self._mouse(0x02),self._mouse(0x04))
            except RuntimeError:
                try:self._send(self._mouse(0x04))
                except RuntimeError:pass
                raise
            return
        if action=="drag":
            # Validate every segment before beginning and again at each move.
            x,y=point;x2,y2=points[1]
            path=[(round(x+(x2-x)*i/8),round(y+(y2-y)*i/8)) for i in range(1,9)]
            self._guard(target,path)
            try:
                self._send(self._mouse(0x02))
                import time
                for pt in path:
                    self._move_bound(target,pt,drag=True)
                    time.sleep(.02)
            finally:
                self._send(self._mouse(0x04))
            return
        raise ValueError("unknown bound action")
