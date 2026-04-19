#!/usr/bin/env bash

set -e

APP_NAME="mac-engine"
ENTRY="main.py"

echo "🚀 开始打包..."

# =========================
# 🧹 清理旧构建
# =========================
rm -rf build dist __pycache__ *.spec

# =========================
# 📦 安装依赖（如果没装）
# =========================
pip install --upgrade pyinstaller

# =========================
# 🎨 生成 icon（png）
# =========================
python3 - <<EOF
from PyQt6.QtGui import QPixmap, QPainter, QColor, QIcon, QLinearGradient
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
import sys

app = QApplication(sys.argv)

size = 512
pix = QPixmap(size, size)
pix.fill(Qt.GlobalColor.transparent)

p = QPainter(pix)
p.setRenderHint(QPainter.RenderHint.Antialiasing)

grad = QLinearGradient(0, 0, size, size)
grad.setColorAt(0.0, QColor("#5ac8fa"))
grad.setColorAt(0.5, QColor("#34c759"))
grad.setColorAt(1.0, QColor("#ff9f0a"))

p.setBrush(grad)
p.setPen(Qt.PenStyle.NoPen)
r = size * 0.28
p.drawRoundedRect(0, 0, size, size, r, r)

p.setBrush(QColor(20, 20, 30, 220))
w = size * 0.36
h = size * 0.62
x = (size - w) / 2
y = (size - h) / 2
p.drawRoundedRect(int(x), int(y), int(w), int(h), w/2, w/2)

p.setBrush(QColor(255, 255, 255, 180))
p.drawRoundedRect(int(size/2 - w*0.1), int(y + h*0.18), int(w*0.2), int(h*0.2), 10, 10)

p.end()

pix.save("icon.png")
EOF

echo "🎨 icon 已生成"

# =========================
# 📦 PyInstaller 打包
# =========================
pyinstaller \
  --noconfirm \
  --onefile \
  --windowed \
  --name "$APP_NAME" \
  --icon=icon.png \
  "$ENTRY"

# =========================
# ✅ 完成
# =========================
echo "✅ 打包完成！"
echo "📦 运行文件: dist/$APP_NAME"