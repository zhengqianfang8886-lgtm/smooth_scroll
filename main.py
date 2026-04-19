import sys
import os
import math
import evdev
from evdev import ecodes, InputDevice, UInput
import threading
import time
import socket
from collections import deque

try:
    from Xlib import display, X
except ImportError:
    print("缺少依赖！请执行: pip install python-xlib")
    sys.exit(1)

from PyQt6.QtWidgets import (QApplication, QWidget, QVBoxLayout,
                             QLabel, QComboBox, QPushButton,
                             QSystemTrayIcon, QMenu)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QPixmap, QPainter, QColor

# ================= 参数 =================
WHEEL_TICK = 120
ACCEL_WINDOW_MS = 110
ACCEL_MAX_MULTIPLIER = 15.0

STEP_DT_THRESHOLD = 0.055
CONTINUOUS_WINDOW = 0.18
CONTINUOUS_COUNT = 3

# ==========================================
# 🪟 X11 鼠标悬停窗口监视器 (核心改变)
# ==========================================
class ActiveWindowMonitor:
    def __init__(self):
        self.current_window = 0 
        self.running = False

    def start(self):
        self.running = True
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def stop(self):
        self.running = False

    def get_window(self):
        return self.current_window

    def _poll_loop(self):
        print("\n=== [Debug] 环境诊断 ===", flush=True)
        print(f"当前执行 UID: {os.getuid()}", flush=True)
        if 'SUDO_USER' in os.environ:
            user = os.environ['SUDO_USER']
            if 'DISPLAY' not in os.environ:
                os.environ['DISPLAY'] = ':0'
            if 'XAUTHORITY' not in os.environ:
                auth_path = f'/home/{user}/.Xauthority'
                if os.path.exists(auth_path):
                    os.environ['XAUTHORITY'] = auth_path
                elif os.path.exists(f'/run/user/{os.getuid()}/gdm/Xauthority'):
                    os.environ['XAUTHORITY'] = f'/run/user/{os.getuid()}/gdm/Xauthority'

        try:
            d = display.Display()
            root = d.screen().root
            print("[Monitor] ✅ 成功连接到 X11 Server！", flush=True)
            print("[Monitor] 🎯 正在使用「鼠标悬停追踪(Hover)」防串窗策略！", flush=True)
        except Exception as e:
            print(f"[Monitor] ❌ 连接 X11 失败: {e}", flush=True)
            return

        last_printed_win = -1

        while self.running:
            try:
                # ⭐ 核心改变：直接查询鼠标指针当前所在的物理窗口
                pointer = root.query_pointer()
                child = pointer.child
                
                # 如果鼠标在一个子窗口上
                if child and child != X.NONE:
                    if hasattr(child, 'id'):
                        self.current_window = child.id
                    else:
                        self.current_window = int(child)
                else:
                    self.current_window = 0  # 鼠标在桌面背景上
            except Exception:
                self.current_window = 0
            
            # 只有当鼠标跨越窗口边界时才打印
            if self.current_window != last_printed_win:
                win_str = hex(self.current_window) if self.current_window else "0x0 (桌面)"
                print(f"[Monitor] 🖱️ 鼠标越界，划入新窗口 -> {win_str}", flush=True)
                last_printed_win = self.current_window

            time.sleep(0.02)  # 50Hz 轮询

# ==========================================
# 🌊 丝滑物理引擎 (带调试输出)
# ==========================================
class SmoothPhysics:
    def __init__(self, name, hi_code, fps=120.0):
        self.name = name
        self.hi_code = hi_code
        self.dt = 1.0 / fps

        self.target = 0.0
        self.current = 0.0
        self.accum = 0.0

        self.history = deque()
        self.momentum = 0.0
        
        self.owner_window = None

    def clear(self, reason=""):
        if self.owner_window is not None:
            win_str = hex(self.owner_window) if isinstance(self.owner_window, int) else "None"
            print(f"[{self.name}] 🛑 急刹车! 原因: {reason}", flush=True)

        self.target = 0.0
        self.current = 0.0
        self.accum = 0.0
        self.history.clear()
        self.momentum = 0.0
        self.owner_window = None

    def push(self, value, t, current_window):
        win_str = hex(current_window) if isinstance(current_window, int) else "None"

        if self.owner_window is None:
            self.owner_window = current_window
            print(f"[{self.name}] 🔗 开始滚动，绑定窗口: {win_str}", flush=True)
            
        elif current_window != self.owner_window:
            self.clear(f"防串窗保护触发 (鼠标已进入 {win_str})")
            self.owner_window = current_window
            print(f"[{self.name}] 🔗 重新绑定新窗口: {win_str}", flush=True)

        self.history.append((t, value))

        win = ACCEL_WINDOW_MS / 1000.0
        while self.history and (t - self.history[0][0]) > win:
            self.history.popleft()

        total = sum(abs(v) for _, v in self.history)

        if len(self.history) > 1:
            dt = t - self.history[0][0]
            rate = total / max(dt, 1e-5)
        else:
            rate = abs(value)

        norm = rate / 165.0
        smooth = 1.0 - math.exp(-1.5 * (norm ** 1.8))
        mid = 1.0 + (ACCEL_MAX_MULTIPLIER * 0.4 - 1.0) * smooth

        shifted = norm - 1.2
        soft = (shifted + math.sqrt(shifted ** 2 + 0.05)) * 0.5
        boost = (soft ** 1.5) * (ACCEL_MAX_MULTIPLIER * 0.6)

        mult = mid + boost
        self.momentum = self.momentum * 0.82 + min(norm, 3.0) * 0.18
        mult *= (1.0 + self.momentum * 0.85)

        self.target += value * WHEEL_TICK * mult

    def step(self, dev, current_window):
        # 动画循环中，如果鼠标移出边界，直接刹车
        if self.owner_window is not None and current_window != self.owner_window:
            win_str = hex(current_window) if isinstance(current_window, int) else "None"
            self.clear(f"鼠标飘走拦截 (当前处于 {win_str})")
            return False

        dist = self.target - self.current

        if abs(dist) < 0.5:
            self.target = 0.0
            self.current = 0.0
            self.accum = 0.0
            self.history.clear()
            self.momentum = 0.0
            self.owner_window = None
            return False

        easing = 0.04 + 0.22 * math.exp(-abs(dist) / 400.0)
        step = dist * easing

        self.current += step
        self.accum += step

        hi = int(self.accum)
        if hi != 0:
            self.accum -= hi
            dev.write(ecodes.EV_REL, self.hi_code, hi)
            return True

        return False


# ==========================================
# 🛠️ 滚轮驱动（双模式）
# ==========================================
class SmoothScroller:
    def __init__(self, device_path: str, fps: int):
        self.device_path = device_path
        self.fps = float(fps)
        self.phys_device = None
        self.virt_device = None

        self.axis_y = SmoothPhysics("Axis-Y", ecodes.REL_WHEEL_HI_RES, self.fps)
        self.axis_x = SmoothPhysics("Axis-X", ecodes.REL_HWHEEL_HI_RES, self.fps)

        self.running = False
        self.lock = threading.Lock()
        self.wake = threading.Event()

        self.last_scroll_time = 0
        self.scroll_history = deque()
        self.mode = "step"
        
        self.win_monitor = ActiveWindowMonitor()

    def setup(self):
        self.phys_device = InputDevice(self.device_path)
        caps = self.phys_device.capabilities()
        info = self.phys_device.info

        rel = caps.get(ecodes.EV_REL, [])
        rel.extend([
            ecodes.REL_WHEEL, ecodes.REL_WHEEL_HI_RES,
            ecodes.REL_HWHEEL, ecodes.REL_HWHEEL_HI_RES
        ])

        self.virt_device = UInput(
            events={
                ecodes.EV_KEY: caps.get(ecodes.EV_KEY, []),
                ecodes.EV_REL: list(set(rel))
            },
            name=f"Mac-Engine-{self.phys_device.name}",
            vendor=info.vendor,
            product=info.product
        )

        self.phys_device.grab()
        self.running = True
        self.win_monitor.start()

    def detect_mode(self, now):
        self.scroll_history.append(now)
        while self.scroll_history and (now - self.scroll_history[0]) > CONTINUOUS_WINDOW:
            self.scroll_history.popleft()
        if len(self.scroll_history) >= CONTINUOUS_COUNT:
            return "smooth"
        return "step"

    def event_reader(self):
        for event in self.phys_device.read_loop():
            if not self.running:
                break

            # 硬件点击中断也保留
            if event.type == ecodes.EV_KEY and event.value == 1:
                with self.lock:
                    self.axis_y.clear("鼠标点击强制截断")
                    self.axis_x.clear("鼠标点击强制截断")

            if event.type == ecodes.EV_REL:
                if event.code == ecodes.REL_WHEEL:
                    now = time.perf_counter()
                    dt = now - self.last_scroll_time
                    self.last_scroll_time = now

                    mode = self.detect_mode(now)

                    if mode == "step" and dt > STEP_DT_THRESHOLD:
                        with self.lock:
                            self.virt_device.write(ecodes.EV_REL, ecodes.REL_WHEEL, event.value)
                            self.virt_device.write(ecodes.EV_REL, ecodes.REL_WHEEL_HI_RES, event.value * 120)
                            self.virt_device.syn()
                        continue

                    active_win = self.win_monitor.get_window()
                    self.axis_y.push(event.value, now, active_win)
                    self.wake.set()
                    continue

                elif event.code == ecodes.REL_HWHEEL:
                    active_win = self.win_monitor.get_window()
                    self.axis_x.push(event.value, time.perf_counter(), active_win)
                    self.wake.set()
                    continue

                elif event.code in (ecodes.REL_WHEEL_HI_RES, ecodes.REL_HWHEEL_HI_RES):
                    continue

            with self.lock:
                self.virt_device.write(event.type, event.code, event.value)
                if event.type == ecodes.EV_SYN:
                    self.virt_device.syn()

    def animator(self):
        dt = 1.0 / self.fps
        while self.running:
            self.wake.wait()
            t0 = time.perf_counter()
            active_win = self.win_monitor.get_window()

            with self.lock:
                uy = self.axis_y.step(self.virt_device, active_win)
                ux = self.axis_x.step(self.virt_device, active_win)
                if uy or ux:
                    self.virt_device.syn()

            if not (uy or ux):
                self.wake.clear()
                continue

            t1 = time.perf_counter()
            sleep = dt - (t1 - t0)
            if sleep > 0:
                time.sleep(sleep)

    def stop(self):
        self.running = False
        self.wake.set()
        self.win_monitor.stop()
        if self.phys_device:
            self.phys_device.ungrab()
        if self.virt_device:
            self.virt_device.close()

def create_apple_style_icon(size=256):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    from PyQt6.QtGui import QLinearGradient
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#5ac8fa"))
    grad.setColorAt(0.5, QColor("#34c759"))
    grad.setColorAt(1.0, QColor("#ff9f0a"))
    p.setBrush(grad)
    p.setPen(Qt.PenStyle.NoPen)
    radius = size * 0.28
    p.drawRoundedRect(0, 0, size, size, radius, radius)
    p.setBrush(QColor(20, 20, 30, 220))
    w = size * 0.36
    h = size * 0.62
    x = (size - w) / 2
    y = (size - h) / 2
    p.drawRoundedRect(int(x), int(y), int(w), int(h), w/2, w/2)
    p.setBrush(QColor(255, 255, 255, 180))
    wheel_w = w * 0.18
    wheel_h = h * 0.22
    p.drawRoundedRect(int(size/2 - wheel_w/2), int(y + h*0.18), int(wheel_w), int(wheel_h), wheel_w/2, wheel_w/2)
    flow = QLinearGradient(0, size*0.4, size, size*0.6)
    flow.setColorAt(0.0, QColor(255,255,255,80))
    flow.setColorAt(0.5, QColor(255,255,255,180))
    flow.setColorAt(1.0, QColor(255,255,255,80))
    p.setBrush(flow)
    p.setPen(Qt.PenStyle.NoPen)
    path_y = int(size * 0.55)
    p.drawRoundedRect(0, path_y, size, int(size*0.12), size*0.06, size*0.06)
    p.end()
    return QIcon(pix)

# ==========================================
# 🖥️ UI
# ==========================================
class SmoothMouseApp(QWidget):
    def __init__(self):
        super().__init__()
        screen = QApplication.primaryScreen()
        self.hz = int(screen.refreshRate())
        self.setWindowTitle("Mac Engine Pro")
        self.setFixedSize(320, 180)
        layout = QVBoxLayout(self)
        self.info = QLabel(f"{self.hz}Hz\n准备就绪")
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.info)
        self.combo = QComboBox()
        layout.addWidget(self.combo)
        self.btn = QPushButton("开启")
        self.btn.clicked.connect(self.toggle)
        layout.addWidget(self.btn)
        self.app_icon = create_apple_style_icon()
        self.setWindowIcon(self.app_icon)
        QApplication.setWindowIcon(self.app_icon)
        self.scroller = None
        self.tray()
        self.scan()

    def tray(self):
        self.ticon = QSystemTrayIcon(self)
        self.ticon.setIcon(self.app_icon)
        m = QMenu()
        m.addAction("显示", self.showNormal)
        m.addAction("退出", QApplication.quit)
        self.ticon.setContextMenu(m)
        self.ticon.show()

    def scan(self):
        self.combo.clear()
        self.devs = []
        for p in evdev.list_devices():
            d = InputDevice(p)
            if ecodes.EV_REL in d.capabilities() and "Mac-Engine" not in d.name:
                self.devs.append(d.path)
                self.combo.addItem(d.name)

    def toggle(self):
        if self.scroller and self.scroller.running:
            self.scroller.stop()
            self.btn.setText("开启")
        else:
            path = self.devs[self.combo.currentIndex()]
            self.scroller = SmoothScroller(path, self.hz)
            self.scroller.setup()
            threading.Thread(target=self.scroller.event_reader, daemon=True).start()
            threading.Thread(target=self.scroller.animator, daemon=True).start()
            self.btn.setText("停止")

    def closeEvent(self, event):
        event.ignore()
        self.hide()

# ==========================================
# 🚀 主程序
# ==========================================
if __name__ == "__main__":
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.bind('\0mac_engine_lock')
    except:
        sys.exit(0)

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    w = SmoothMouseApp()
    w.show()
    sys.exit(app.exec())