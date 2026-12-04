import os
import socket
import threading
import time
import webbrowser

import uvicorn


def get_lan_ips():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except Exception:
        pass
    return sorted(ips)


def is_port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def open_url(url: str):
    try:
        os.startfile(url)  # Windows native ShellExecute, most reliable
        return
    except Exception:
        pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def open_browser_when_ready(url: str, port: int):
    for _ in range(50):
        if is_port_open(port):
            time.sleep(0.2)
            open_url(url)
            return
        time.sleep(0.2)
    open_url(url)


if __name__ == "__main__":
    port = 8000
    url = f"http://localhost:{port}"

    if is_port_open(port):
        print("==================================================")
        print("  检测到「智序」服务已在后台运行，正在为你直接打开网页...")
        print(f"  [电脑访问地址] {url}")
        print("==================================================")
        open_url(url)
        time.sleep(1.5)
        raise SystemExit(0)

    print("==================================================")
    print("  智序 SmartSchedule V1.0 正在启动...")
    print("==================================================")
    print()
    print(f"  [电脑访问地址] {url}")
    lan_ips = get_lan_ips()
    if lan_ips:
        for ip in lan_ips:
            print(f"  [安卓手机访问] http://{ip}:{port}")
    else:
        print("  [安卓手机访问] 未检测到局域网 IP，请检查 Wi-Fi 连接")
    print()
    print("  提示：")
    print("  1. 电脑浏览器将自动打开；使用期间请保持本窗口开启。")
    print("  2. 手机和电脑连同一 Wi-Fi，用手机浏览器打开上方地址即可同步。")
    print("==================================================")
    print()

    threading.Thread(
        target=open_browser_when_ready,
        args=(url, port),
        daemon=True,
    ).start()

    uvicorn.run("app.main:app", host="0.0.0.0", port=port)
