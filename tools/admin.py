# -*- coding: utf-8 -*-
"""作品集本地管理后台：改作品 / 换视频 / 改履历，保存后自动 commit，一键推送上线。

用法：python tools/admin.py [端口]
默认 http://127.0.0.1:9000
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import winreg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GH = os.path.join(ROOT, "gh") if os.path.exists(os.path.join(ROOT, "gh", ".git")) else ROOT
ASSETS = os.path.join(ROOT, "assets")
WORKDIR = os.path.join(ASSETS, "works")
CONTENT = os.path.join(ROOT, "content.json")


def find_git():
    """GitHub Desktop 自带的 git（版本号会变，按最新目录找），其次系统 git。"""
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "GitHubDesktop")
    if os.path.isdir(base):
        apps = sorted([d for d in os.listdir(base) if d.startswith("app-")], reverse=True)
        for a in apps:
            p = os.path.join(base, a, "resources", "app", "git", "cmd", "git.exe")
            if os.path.exists(p):
                return p
    import shutil as _sh
    return _sh.which("git") or "git"


def find_ffmpeg():
    """优先 PATH，其次本机常见位置。"""
    import shutil as _sh
    p = _sh.which("ffmpeg")
    if p:
        return p
    cands = [
        os.path.join(ROOT, "tools", "ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\ffmpeg\ffmpeg.exe",
    ]
    jianying = r"D:\JianyingPro"
    if os.path.isdir(jianying):
        for d in sorted(os.listdir(jianying), reverse=True):
            cands.append(os.path.join(jianying, d, "ffmpeg.exe"))
    for c in cands:
        if os.path.exists(c):
            return c
    return "ffmpeg"


FFMPEG = find_ffmpeg()
GIT = find_git()


def run(cmd, cwd=None, timeout=3600, extra_env=None):
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as e:
        return 1, str(e)


def proxy_env():
    """读 Windows 系统代理，给 git 用（VPN 客户端换端口也能跟上）。"""
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                           r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        enable, _ = winreg.QueryValueEx(k, "ProxyEnable")
        server, _ = winreg.QueryValueEx(k, "ProxyServer")
        if enable and server:
            url = "http://" + server
            return {"HTTP_PROXY": url, "HTTPS_PROXY": url, "http_proxy": url, "https_proxy": url}
    except Exception:
        pass
    return {}


def probe(path):
    """返回 (时长秒, 宽, 高)，用 ffmpeg -i 的文本解析（这版没有 ffprobe）。"""
    _, out = run([FFMPEG, "-hide_banner", "-i", path], timeout=120)
    dur = w = h = None
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m2 = re.search(r"Video:.*?(\d{2,5})x(\d{2,5})", out)
    if m2:
        w, h = int(m2.group(1)), int(m2.group(2))
    return dur, w, h


def make_cover(video, cover_path, at=None):
    """从视频抽一帧做成 16:9 的 webp 封面。"""
    dur, _, _ = probe(video)
    if at is None:
        at = max(1.0, (dur or 10) * 0.1)
    jpg = cover_path + ".tmp.jpg"
    rc, out = run([FFMPEG, "-hide_banner", "-loglevel", "error", "-ss", str(at), "-i", video,
                   "-frames:v", "1",
                   "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720",
                   "-q:v", "3", "-update", "1", "-y", jpg], timeout=180)
    if not os.path.exists(jpg):
        return False, out
    try:
        from PIL import Image
        Image.open(jpg).convert("RGB").save(cover_path, "WEBP", quality=86, method=6)
    finally:
        try:
            os.remove(jpg)
        except OSError:
            pass
    return True, ""


def read_content():
    with open(CONTENT, "r", encoding="utf-8") as f:
        return json.load(f)


def write_content(data):
    raw = json.dumps(data, ensure_ascii=False, indent=2)
    for p in (CONTENT, os.path.join(GH, "content.json")):
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(raw)


def sync_to_gh(rel):
    src = os.path.join(ROOT, rel)
    dst = os.path.join(GH, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(src):
        shutil.copy2(src, dst)


def git_commit(msg):
    run([GIT, "-C", GH, "add", "-A"], timeout=600)
    rc, out = run([GIT, "-C", GH, "commit", "-m", msg], timeout=600)
    if rc != 0 and "nothing to commit" in out:
        return 0, "没有变化，跳过提交"
    return rc, out


def git_push():
    # 让 git 走系统代理（VPN）
    for k, v in proxy_env().items():
        run([GIT, "-C", GH, "config", "http.proxy", v], timeout=30)
        run([GIT, "-C", GH, "config", "https.proxy", v], timeout=30)
        break
    rc, out = run([GIT, "-C", GH, "push", "origin", "main"], timeout=3600)
    return rc, out


class Handler(SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _text(self, text, code=200, ctype="text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "tools", "admin.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/api/data":
            return self._json(read_content())
        if u.path == "/api/status":
            rc, out = run([GIT, "-C", GH, "status", "--porcelain"], timeout=60)
            rc2, ahead = run([GIT, "-C", GH, "rev-list", "--count", "origin/main..main"], timeout=60)
            return self._json({"dirty": out.splitlines(), "ahead": (ahead or "0").strip()})
        if u.path == "/media":
            # 给后台预览文件（/media?p=assets/works/xxx.mp4）
            rel = parse_qs(u.query).get("p", [""])[0]
            full = os.path.normpath(os.path.join(ROOT, rel))
            if not full.startswith(ROOT) or not os.path.exists(full):
                return self._text("not found", 404)
            with open(full, "rb") as f:
                data = f.read()
            ctype = "video/mp4" if full.endswith(".mp4") else ("image/webp" if full.endswith(".webp") else "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        return self._text("not found", 404)

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        n = int(self.headers.get("Content-Length") or 0)

        if u.path == "/api/upload":
            name = q.get("name", ["video.mp4"])[0]
            safe = re.sub(r"[^\w.\-]", "_", os.path.basename(name)) or "video.mp4"
            os.makedirs(WORKDIR, exist_ok=True)
            dst = os.path.join(WORKDIR, safe)
            with open(dst, "wb") as f:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            dur, w, h = probe(dst)
            cover_rel = "assets/works/" + os.path.splitext(safe)[0] + "-cover.webp"
            cover_abs = os.path.join(ROOT, cover_rel)
            ok, err = make_cover(dst, cover_abs, at=max(1.0, (dur or 10) * 0.1))
            rel = "assets/works/" + safe
            sync_to_gh(rel)
            if ok:
                sync_to_gh(cover_rel)
            return self._json({"ok": True, "v": rel, "p": cover_rel if ok else "", "d": round(dur or 0, 2),
                               "aw": w or 16, "ah": h or 9, "cover_ok": ok, "err": err[:300]})

        if u.path == "/api/cover":
            # 给已有视频重抽封面（可用 ?at=秒）
            rel = q.get("v", [""])[0]
            at = q.get("at", [""])[0]
            full = os.path.normpath(os.path.join(ROOT, rel))
            if not os.path.exists(full):
                return self._json({"ok": False, "err": "视频不存在"}, 400)
            cover_rel = os.path.splitext(rel)[0] + "-cover.webp"
            ok, err = make_cover(full, os.path.join(ROOT, cover_rel),
                                 at=float(at) if at else None)
            if ok:
                sync_to_gh(cover_rel)
            return self._json({"ok": ok, "p": cover_rel, "err": err[:300]})

        if u.path == "/api/save":
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            except Exception as e:
                return self._json({"ok": False, "err": str(e)}, 400)
            try:
                write_content(data)
                rc, out = git_commit("后台更新：作品/履历")
                return self._json({"ok": rc == 0, "git": out[-2000:]})
            except Exception as e:
                return self._json({"ok": False, "err": str(e)}, 500)

        if u.path == "/api/push":
            rc, out = git_push()
            return self._json({"ok": rc == 0, "git": out[-4000:]})

        if u.path == "/api/delete":
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            except Exception:
                data = {}
            for rel in data.get("paths", []):
                for base in (ROOT, GH):
                    full = os.path.normpath(os.path.join(base, rel))
                    if full.startswith(base) and os.path.exists(full):
                        try:
                            os.remove(full)
                        except OSError:
                            pass
            return self._json({"ok": True})

        return self._text("not found", 404)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    os.chdir(ROOT)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("管理后台: " + url, flush=True)
    try:
        webbrowser.open(url)
    except Exception:
        pass
    httpd.serve_forever()


if __name__ == "__main__":
    main()
