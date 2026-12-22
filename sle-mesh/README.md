# SLE Mesh（5 节点方案，GT 同板）

基于 5 块星闪 SLE 芯片（3 × BearPi-Pico H3863 + 2 × WS63）实现的单芯片 GT 同板多跳 Mesh：静态端口表 + 静态出口表逐跳转发，支持中继失效绕行、整机消失重连与自动回切。

完整原理、截图与实测数据见根目录 [`../README.md`](../README.md) 与 [`../docs/SLE_Mesh_技术说明.md`](../docs/SLE_Mesh_技术说明.md)。

## 快速启动实时看板

```bash
cd dashboard
pip install -r requirements.txt
python mesh_dashboard.py --open
```

浏览器访问 `http://127.0.0.1:8766/`，串口自动识别约 3–10 s。

## 目录

| 目录 | 内容 |
|---|---|
| `dashboard/` | PC 实时看板：`mesh_dashboard.py` + `dashboard.html` |
| `firmware-M7/` | 当前实机固件：Tt、B1、B2、B3（监督超时 200 ms / 连接间隔 25 ms） |
| `firmware-Tr/` | Tr（0x65）纯 server 固件 |
| `source/` | WS63 `sle_uart` 源码快照 |
| `gt-unified/` | GT 同板设计：`src/`、`patches/`、`logs/`、`docs/` |
| `docs/` | 链路验证、三路径切换验证、设计单、时延表、技术报告 |
| `testdata/` | 时延测试原始 json 与串口日志 |