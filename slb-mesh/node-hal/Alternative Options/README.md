# G–T Socket 组网备选方案

该目录是完全独立的备选实现，不修改原有 G/T 节点、协议或界面代码。

组网角色调整为：

```text
T-01（飞行仿真/交互/运行识别编码） ─┐
T-02（飞行仿真/交互/运行识别编码） ─┼─ TCP ─→ G（接收/解析/三列轨迹展示）
T-03（飞行仿真/交互/运行识别编码） ─┘
```

## 数据格式

TCP 层只增加 4 字节无符号大端长度：

```text
+----------------+-----------------------------------------------+
| Length 4 bytes | Service Indication：03 + Len + 061A + GB46750 |
+----------------+-----------------------------------------------+
```

运行识别载荷仍复用项目现有的 GB 46750 编码、UUID `0x061A` 和消息类型
`0x03`。长度字段用于处理 TCP 粘包和拆包，不属于星闪空口格式。

发送和接收均在后台线程运行。网络断开时 T 节点保持界面和飞行仿真运行，并每秒
自动尝试重连；发送队列满时仅丢弃最旧状态，保证键鼠交互不会被网络阻塞。

## 本机一键演示

在项目根目录执行：

```bash
python "Alternative Options/demo_all.py"
```

程序会打开一个 G 接收界面和三个 T 飞行界面。三个 T 默认连接
`127.0.0.1:8890`。

## 分别启动

先启动 G：

```bash
python "Alternative Options/g_node.py" --host 0.0.0.0 --port 8890
```

再启动三个 T：

```bash
python "Alternative Options/t_node.py" --node-id 0 --host 127.0.0.1 --port 8890
python "Alternative Options/t_node.py" --node-id 1 --host 127.0.0.1 --port 8890
python "Alternative Options/t_node.py" --node-id 2 --host 127.0.0.1 --port 8890
```

## 多设备局域网组网

1. 在作为 G 的设备上执行 `g_node.py --host 0.0.0.0 --port 8890`。
2. 查询 G 设备的局域网 IP，例如 `192.168.1.100`。
3. 三台 T 设备分别使用不同 `--node-id`，并将 `--host` 指向 G 的 IP：

```bash
python "Alternative Options/t_node.py" --node-id 0 --host 192.168.1.100
python "Alternative Options/t_node.py" --node-id 1 --host 192.168.1.100
python "Alternative Options/t_node.py" --node-id 2 --host 192.168.1.100
```

需确保 G 设备防火墙允许 TCP 8890，且四台设备网络互通。服务端最多展示前三个
不同产品识别码；节点长时间未发送数据时会显示“无广播信号”。每个无人机列均可
单独清除轨迹；未手动清除时，无人机端和地面识别系统都会永久保留历史轨迹。
无广播信号的默认判定阈值为 3 秒，可通过 `--signal-timeout` 调整。

## 自检

```bash
python "Alternative Options/test_socket_transport.py"
```

自检会创建一个临时本地端口，验证三个 T 客户端并发连接到一个 G 服务端，随后
对收到的三帧执行 Service Indication 解封和 GB 46750 产品码校验。
