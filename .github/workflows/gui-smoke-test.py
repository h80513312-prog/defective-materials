# -*- coding: utf-8 -*-
"""不良品登记软件 Windows GUI 冒烟测试 (GitHub Actions 用, 真 Windows 上跑)。

只做只读操作: 登录 -> 料号三段输入 -> SQE 匹配 -> 截图。
不点保存、不点删除、不改任何数据, 所以不会污染数据库。
截图只裁主窗口上半部分 (登记表单区), 不含下面的数据表, 避免真实业务数据进 artifact。

重要限制 (已核实源码, 不是猜的):
正式版 exe 内置了云数据库地址 (db.go 里的 builtinCloudURL), 只要它非空就连云,
config.json 里 cloudUrl 留空也一样连云, 没有本地模式开关, 也没有环境变量开关。
本地模式只有把内置地址编成空才进得去。所以这次测试会连真实云库, 但全程只读
(登录校验 + 查表), 不写任何数据。截图也只裁表单区, 不含数据表。
要真正走本地 .db 做 CI, 需要软件加一个本地模式开关 (比如 config.json 里
local=true 时 openDB 走本地), 下个版本加上后再改这套测试。

用法:
  python gui-smoke-test.py --exe testbin/defective-materials.exe --out screenshots
  (默认账号 admin / admin123; 如果管理员改过密码, 登录那步会报 LOGIN_FAILED)
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from PIL import ImageGrab
from pywinauto import Application, Desktop

# Windows runner 上 Python 默认编码是 cp1252, log() 打中文会报 UnicodeEncodeError
# 直接崩掉; 强制 stdout/stderr 用 UTF-8 (修复 run #1 的失败)。
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

LOGIN_TITLE = "登录窗口"
MAIN_TITLE_RE = r"Defective Materials Registration System V1\.0 v\d+"  # 主窗口标题带版本号 (如 v66); 更新确认框标题是不带版本号的 appTitle, 不会误认
APP_TITLE = "Defective Materials Registration System V1.0"
LOGIN_FAIL_TEXT = "用户名或密码不对"
FORM_CROP_HEIGHT = 300  # 主窗口顶部裁这么多像素 (表单区), 不含数据表


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def wait_for(fn, timeout, interval=1.0, desc=""):
    """轮询 fn(), 返回真值或 None (超时)。"""
    end = time.time() + timeout
    while time.time() < end:
        try:
            r = fn()
            if r:
                return r
        except Exception:
            pass
        time.sleep(interval)
    log(f"等待超时 ({timeout}s): {desc}")
    return None


class SmokeTest:
    def __init__(self, exe, outdir, user, password):
        self.exe = str(Path(exe).resolve())
        self.outdir = Path(outdir)
        self.outdir.mkdir(parents=True, exist_ok=True)
        self.user = user
        self.password = password
        self.app = None
        self.main = None
        self.checks = []  # (name, ok, detail)

    def check(self, name, ok, detail=""):
        self.checks.append((name, bool(ok), str(detail)))
        log(f"CHECK {'PASS' if ok else 'FAIL'}: {name} {detail}")

    def shot(self, name, crop_rect=None):
        img = ImageGrab.grab()
        if crop_rect:
            img = img.crop(crop_rect)
        p = self.outdir / f"{name}.png"
        img.save(p)
        log(f"截图已保存: {p}")
        return p

    def form_crop(self):
        """主窗口上半部分 (登记表单区) 的裁剪框, 不含数据表。"""
        r = self.main.rectangle()
        return (r.left, r.top, r.right, min(r.bottom, r.top + FORM_CROP_HEIGHT))

    def dismiss_update_dialog(self):
        """如果弹出更新确认框 (老版本才会弹), 点 否, 不更新。"""
        try:
            desk = Desktop(backend="win32")
            for w in desk.windows(top_level_only=True):
                try:
                    if w.window_text() == APP_TITLE and w.class_name() == "#32770":
                        log("发现更新确认框, 点 否")
                        btn = w.child_window(title="否", class_name="Button")
                        if btn.exists(timeout=2):
                            btn.click_input()
                            time.sleep(1)
                            return True
                        w.type_keys("{ESC}")
                        return True
                except Exception:
                    continue
        except Exception as e:
            log(f"检查更新弹窗时出错 (忽略): {e}")
        return False

    def find_login(self):
        desk = Desktop(backend="win32")
        return wait_for(
            lambda: desk.window(title=LOGIN_TITLE).exists(timeout=1)
            and desk.window(title=LOGIN_TITLE),
            timeout=90, desc="登录窗口",
        )

    def find_main(self):
        desk = Desktop(backend="win32")
        return wait_for(
            lambda: desk.window(title_re=MAIN_TITLE_RE).exists(timeout=1)
            and desk.window(title_re=MAIN_TITLE_RE),
            timeout=90, desc="主窗口",
        )

    def code_segments(self):
        """主窗口里最上面一行、最靠左的三个 Edit 就是料号三段。"""
        edits = self.main.descendants(class_name="Edit")
        edits = sorted(edits, key=lambda e: (e.rectangle().top, e.rectangle().left))
        segs = edits[:3]
        for i, e in enumerate(segs):
            r = e.rectangle()
            log(f"料号第{i + 1}段: 位置=({r.left},{r.top}) 大小={r.width()}x{r.height()} 内容={e.window_text()!r}")
        return segs

    def sqe_combo(self):
        combos = self.main.descendants(class_name="ComboBox")
        if not combos:
            return None
        return combos[0]

    def run(self):
        log(f"启动: {self.exe}")
        self.app = Application(backend="win32").start(self.exe)

        # ---- 1. 登录窗口 ----
        login = self.find_login()
        self.check("login_window_shown", login is not None, "登录窗口出现")
        if login is None:
            self.shot("00-no-login-window")
            return False
        login.wait("visible", timeout=30)
        time.sleep(1)
        self.shot("01-login")

        edits = login.children(class_name="Edit")
        self.check("login_has_2_edits", len(edits) == 2, f"登录框输入框数={len(edits)}")
        if len(edits) < 2:
            return False
        edits[0].set_edit_text(self.user)
        edits[1].set_edit_text(self.password)
        # 只记长度, 不记值: 确认脚本拿到的是 4 位密码、5 位账号名
        log(f"已填账号长度={len(self.user)}, 密码长度={len(self.password)}")
        self.shot("01b-login-filled")
        login.child_window(title="确定", class_name="Button").click_input()
        log("已点 确定, 等主窗口")

        # ---- 2. 等主窗口 (中间可能弹更新确认框, 点否) ----
        main = None
        for _ in range(9):  # 约 90 秒
            main = self.find_main_once()
            if main is not None:
                break
            self.dismiss_update_dialog()
            time.sleep(10)
        self.check("main_window_shown", main is not None, "主窗口出现")
        if main is None:
            # 登录失败? 看登录窗口还在不在、是不是报用户名或密码不对
            try:
                if login.exists(timeout=2):
                    texts = [s.window_text() for s in login.descendants(class_name="Static")]
                    failed = any(LOGIN_FAIL_TEXT in t for t in texts)
                    self.check("login_failed", failed, "登录失败提示: " + LOGIN_FAIL_TEXT if failed else "登录窗口还在, 原因未知")
            except Exception:
                pass
            self.shot("02-no-main-window")
            return False
        self.main = main
        main.wait("visible", timeout=30)
        time.sleep(2)
        self.shot("02-main", self.form_crop())

        segs = self.code_segments()
        self.check("code_has_3_segments", len(segs) == 3, f"料号段数={len(segs)}")
        if len(segs) < 3:
            return False
        code1, code2, code3 = segs
        sqe = self.sqe_combo()
        self.check("sqe_combo_found", sqe is not None, "SQE 下拉框找到")
        if sqe is None:
            return False

        # ---- 3. 料号输 100 -> 自动跳第 2 段, SQE 匹配周纯廷 ----
        code1.click_input()
        code1.type_keys("100", with_spaces=True)
        time.sleep(1)
        self.check("seg1_100", code1.window_text() == "100", f"第1段={code1.window_text()!r}")
        self.check("auto_jump_to_seg2", code2.has_keyboard_focus(), "打满3位自动跳第2段")
        self.shot("03-code100", self.form_crop())

        # ---- 4. 输 01992 -> 自动跳第 3 段 ----
        code2.type_keys("01992", with_spaces=True)
        time.sleep(1)
        self.check("seg2_01992", code2.window_text() == "01992", f"第2段={code2.window_text()!r}")
        self.check("auto_jump_to_seg3", code3.has_keyboard_focus(), "打满5位自动跳第3段")
        self.shot("04-code01992", self.form_crop())

        # ---- 5. 输 01 完成, SQE 应为周纯廷 ----
        code3.type_keys("01", with_spaces=True)
        time.sleep(1)
        self.check("seg3_01", code3.window_text() == "01", f"第3段={code3.window_text()!r}")
        full = code1.window_text() + "-" + code2.window_text() + "-" + code3.window_text()
        self.check("full_code", full == "100-01992-01", f"完整料号={full!r}")
        self.check("sqe_100_zhouchunting", sqe.window_text() == "周纯廷", f"SQE={sqe.window_text()!r}")
        self.shot("05-code-full", self.form_crop())

        # ---- 6. 点清空, 输 300, SQE 应跳陆玲君 ----
        clear_btn = self.main.child_window(title="点击清空登记", class_name="Button")
        self.check("clear_button_found", clear_btn.exists(timeout=3), "清空按钮找到")
        if clear_btn.exists(timeout=1):
            clear_btn.click_input()
            time.sleep(1)
        self.check("cleared", code1.window_text() == "" and code2.window_text() == "" and code3.window_text() == "",
                   f"清空后三段={[code1.window_text(), code2.window_text(), code3.window_text()]}")
        code1.click_input()
        code1.type_keys("300", with_spaces=True)
        time.sleep(1)
        self.check("seg1_300", code1.window_text() == "300", f"第1段={code1.window_text()!r}")
        self.check("sqe_300_lulingjun", sqe.window_text() == "陆玲君", f"SQE={sqe.window_text()!r}")
        self.shot("06-code300-sqe", self.form_crop())

        return all(ok for _, ok, _ in self.checks)

    def find_main_once(self):
        try:
            desk = Desktop(backend="win32")
            w = desk.window(title_re=MAIN_TITLE_RE)
            return w if w.exists(timeout=1) else None
        except Exception:
            return None

    def kill(self):
        try:
            if self.app is not None:
                self.app.kill()
                log("已杀掉 exe 进程")
        except Exception as e:
            log(f"杀进程时出错 (忽略): {e}")


def main():
    ap = argparse.ArgumentParser(description="不良品登记软件 Windows GUI 冒烟测试")
    ap.add_argument("--exe", required=True, help="defective-materials.exe 路径")
    ap.add_argument("--out", default="screenshots", help="截图输出目录")
    # 账号密码优先从环境变量读 (GitHub Secrets 传进来: 账号 admin, 密码是 ADMIN secret),
    # 没设就用默认 admin/admin123。这样真实密码不会写进仓库、不会出现在日志里。
    ap.add_argument("--user", default=os.environ.get("CI_TEST_USER", "admin"), help="登录账号")
    ap.add_argument("--password", default=os.environ.get("CI_TEST_PASSWORD", "admin123"), help="登录密码")
    args = ap.parse_args()

    t = SmokeTest(args.exe, args.out, args.user, args.password)
    ok = False
    try:
        ok = t.run()
    except Exception as e:
        log(f"测试中途异常: {e!r}")
        try:
            t.shot("99-exception")
        except Exception:
            pass
    finally:
        (Path(args.out) / "results.json").write_text(
            json.dumps(
                {"passed": ok, "checks": [{"name": n, "ok": o, "detail": d} for n, o, d in t.checks]},
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
        t.kill()

    log("=" * 40)
    for name, passed, detail in t.checks:
        log(f"{'PASS' if passed else 'FAIL'}  {name}  {detail}")
    log(f"总结果: {'全部通过' if ok else '有失败项'}")
    log("=" * 40)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
