#!/usr/bin/env python3
"""一键启动本机 Socket 仿真：1 个 G 接收端 + 3 个 T 发送端。"""

from __future__ import annotations

import os
import subprocess
import sys
import time


HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    processes = []
    try:
        g_process = subprocess.Popen([
            sys.executable, os.path.join(HERE, "g_node.py"),
            "--host", "127.0.0.1", "--port", "8890",
        ])
        processes.append(g_process)
        time.sleep(0.8)
        for node_id in range(3):
            processes.append(subprocess.Popen([
                sys.executable, os.path.join(HERE, "t_node.py"),
                "--node-id", str(node_id),
                "--host", "127.0.0.1", "--port", "8890",
            ]))
        g_process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    main()
