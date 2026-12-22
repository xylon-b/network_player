"""빌드할 때 exe 아이콘(icon.ico)을 만든다."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PySide6.QtCore import QSize  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from networkplayer.style import app_icon  # noqa: E402

app = QGuiApplication(sys.argv)
out = sys.argv[1] if len(sys.argv) > 1 else "icon.ico"
ok = app_icon().pixmap(QSize(256, 256)).save(out, "ICO")
print("icon", out, ok)
sys.exit(0 if ok else 1)
