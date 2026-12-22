#!/usr/bin/env python3
"""按固定频率执行无线扫描命令。"""

import argparse
import subprocess
import time


def run_scan(interface: str, scan_request: str, timeout: float) -> None:
    """执行一次 iwpriv 扫描，并打印命令输出或错误。"""
    # scan_request 是一个参数，对应 Shell 中的：cfg "scan 5.2G 5.4G 5.8Gs"
    command = ["iwpriv", interface, "cfg", scan_request]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        raise RuntimeError("未找到 iwpriv；请确认无线工具已安装并在 PATH 中")
    except subprocess.TimeoutExpired:
        print(f"扫描超时（>{timeout:g} 秒）：{' '.join(command)}")
        return

    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if result.returncode == 0:
        message = result.stdout.strip()
        print(f"[{timestamp}] 扫描已执行" + (f"：{message}" if message else ""))
    else:
        message = result.stderr.strip() or result.stdout.strip() or "无错误输出"
        print(f"[{timestamp}] 扫描失败（退出码 {result.returncode}）：{message}")


def main() -> None:
    parser = argparse.ArgumentParser(description="定时执行 iwpriv 扫描")
    parser.add_argument("--interface", default="vap0", help="无线接口名，默认 vap0")
    parser.add_argument("--interval", type=float, default=1.0,
                        help="扫描间隔（秒），默认 1")
    parser.add_argument("--scan-request", default="scan 5.2G 5.4G 5.8G",
                        help="传给 cfg 的完整扫描参数")
    parser.add_argument("--timeout", type=float, default=5.0,
                        help="单次命令最长执行时间（秒），默认 5")
    args = parser.parse_args()

    if args.interval <= 0:
        parser.error("--interval 必须大于 0")
    if args.timeout <= 0:
        parser.error("--timeout 必须大于 0")

    print(f"每 {args.interval:g} 秒扫描一次接口 {args.interface}；按 Ctrl+C 停止。")
    next_run = time.monotonic()
    try:
        while True:
            run_scan(args.interface, args.scan_request, args.timeout)
            next_run += args.interval
            # 扫描本身耗时超过间隔时，下一轮立即开始，但不会并发执行扫描。
            next_run = max(next_run, time.monotonic())
            time.sleep(max(0.0, next_run - time.monotonic()))
    except KeyboardInterrupt:
        print("\n扫描已停止。")
    except RuntimeError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
