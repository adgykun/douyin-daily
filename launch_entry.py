"""打包入口：PyInstaller 从这里启动，内部调用 launcher 的逻辑。

打包环境下不能用 `from main import main`（因为 main.py 被打进 PYZ 了），
所以这里用 importlib 动态导入，并处理 Chromium 路径。
"""
import os
import sys
import importlib


def _setup_bundle_env():
    """打包环境下修正路径。"""
    if getattr(sys, "frozen", False):
        # PyInstaller onedir：exe 旁边就是资源目录
        base = os.path.dirname(sys.executable)
        os.chdir(base)
        # Playwright 浏览器路径
        pw = os.path.join(base, "ms-playwright")
        if os.path.isdir(pw):
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = pw
        # 把 base 加进 sys.path，方便 import 同级模块
        if base not in sys.path:
            sys.path.insert(0, base)


def main():
    _setup_bundle_env()

    # 优先走 launcher 的完整流程（环境检查 + 欢迎界面）
    try:
        launcher = importlib.import_module("launcher")
        launcher.main_wrapper()
    except Exception as e:
        # launcher 失败就退回到直接跑 main
        print(f"[warn] launcher failed: {e}", file=sys.stderr)
        try:
            m = importlib.import_module("main")
            m.main()
        except Exception as e2:
            print(f"[error] main failed: {e2}", file=sys.stderr)
            import traceback
            traceback.print_exc()
            # 给用户看清错误再退出
            if os.name == "nt":
                input("\n按回车退出...")
            sys.exit(1)


if __name__ == "__main__":
    main()
