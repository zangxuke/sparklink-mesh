# SLB Mesh（8 节点方案）

基于 8 块 LubanCat 开发板与 GF61 星闪 USB 模组实现的多跳 Mesh 组网方案：G / T 分立，无线 + 有线混合骨干，3 条业务路径，50 ms RSSI 轮询判活与故障自动切换。

## 目录

| 目录 | 内容 |
|---|---|
| `runtime/` | 统一运行时：`slb_meshd.py`、`slb_common.py`、`slbctl.py`、`slb_topology_viewer.py`、`install.sh`、`config/`、`systemd/`、`docs/`、`tests/`、`tools/` |
| `firmware-gf61/` | GF61 驱动与固件基线文件 |
| `tt-fast-switch/` | Tt 快速切换补丁：`fast-join-v10`（G1→G2 直连快切）与 `session-release-v12`（G2 会话释放） |
| `node-hal/` | G / T 运行识别工程（LubanCat POC） |
| `pc-demo/` | 纯前端拓扑演示控制台 `topology-demo.html` 与操作说明 |
| `evidence/` | 切换与故障实测日志 |

## 快速开始

```bash
cd runtime
sudo ./install.sh <Tt|G1|T1|G2|T2|G3|T3|Tr> --reboot
```

详细设计见 `../docs/SLB_Mesh_技术说明.md` 与 `runtime/README.md`。