注意：
1、把天线对正，面对面摆放（特别需要注意）
2、请把之前的版本删掉，再把B171下的固件用网络或者u盘全部拷贝到系统运行目录下
3、请在root权限下运行sh脚本，或者运行加上sudo权限
运行
ls -hl ./
会显示B171下的所有文件

以下命令，请参照《星闪模组使用说明书》使用

启动G节点
sh load_gt.sh gnode0 usb
sysctl -w net.core.rmem_max=2097152
sysctl -w net.core.wmem_max=2097152

*********************非必要操作****开始***************************
如果要改变信道，要进行如下操作：
ifconfig vap0 down
iwpriv vap0 cfg "channel 新的信道号"
ifconfig vap0 up
组网后后，设置T节点mcs范围为10-28
iwpriv vap0 alg "set_mcs_bound D4:A1:48:68:8F:00 10 28"
*********************非必要操作****结束***************************

启动T节点
sh load_gt.sh tnode0 usb
iwpriv vap0 cfg "scan 5.2G 5.4G 5.8G"
iwpriv vap0 cfg "show_bss"
iwpriv vap0 cfg "start_join 0"
或者（要看G节点的mac地址，用ifconfig可以看到）
iwpriv vap0 cfg "join_bssid 88:66:55:44:11:00"
iwpriv vap0 cfg "view_users"
sysctl -w net.core.rmem_max=2097152
sysctl -w net.core.wmem_max=2097152
到此G T节点加载完成

在G节点查看mcs命令：
iwpriv vap0 alg "view_mcs"
在G节点查看信号强度命令：
iwpriv vap0 cfg "get_rssi"

测带宽命令：
UDP：
server：
iperf3 -s -i 1
client：
iperf3 -c 192.168.1.213 -u -i 1 -l 1470 -t 10 -b 200M -P 1 -w 1M

TCP：
server：
iperf3 -s -i 1 
client：
iperf3 -c 192.168.1.213 -i 1 -l 1470 -t 1000 

本驱动为业务带宽20M，如果需要修改为业务带宽80M，需要自行修改load_gt.sh文件中的start_fisa_gnode()函数中的命令为：
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "tfc_bw $4"

1、改变带宽80M设置，以及修改符号配比。
G节点启动后运行如下命令：
iwpriv vap0 alg "fisa disable"
ifconfig vap0 down  //确信有超级用户权限，如果没有，该命名前加上sudo
iwpriv vap0 cfg "tfc_bw 80"
iwpriv vap0 cfg "set_mib_params 1 1 1 2" //该命令参数第二个可以修改符号配比，配置上、下行吞吐，当第一个参数为1时，第二个参数为1-5，值越大，下行突吞吐越高
ifconfig vap0 up

2、改变带宽40M设置，以及修改符号配比。
G节点启动后运行如下命令：
iwpriv vap0 alg "fisa disable"
ifconfig vap0 down  //确信有超级用户权限，如果没有，该命名前加上sudo
iwpriv vap0 cfg "tfc_bw 40"
iwpriv vap0 cfg "bw 40"
iwpriv vap0 cfg "set_mib_params 1 1 1 2" //该命令参数第二个可以修改符号配比，配置上、下行吞吐，当第一个参数为1时，第二个参数为1-5，值越大，下行突吞吐越高
ifconfig vap0 up

3、也可以直接修改load_gt.sh
80M带宽，符号配比为3时，修改如下：
# gt_cfg    | mac               | ip            | chn     |  bw     | symbol | cell_id | essid    | cp_type | sysmsg_period | s_cfg_idx | cc_start_pos
gnode0_cfg=" 88:66:55:44:11:00     192.168.1.213   1875      80        3       2        gnode_070      1          1              2         0"

start_fisa_gnode() {
    echo "GT0 create vap0 gnode" > /sys/hisys/hipriv_gt
    iwpriv vap0 cfg "channel $3"
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "tfc_bw $4"
......

40M带宽，符号配比为3时，修改如下：
# gt_cfg    | mac               | ip            | chn     |  bw     | symbol | cell_id | essid    | cp_type | sysmsg_period | s_cfg_idx | cc_start_pos
gnode0_cfg=" 88:66:55:44:11:00     192.168.1.213   1875      40        3       2        gnode_070      1          1              2         0"

start_fisa_gnode() {
    echo "GT0 create vap0 gnode" > /sys/hisys/hipriv_gt
    iwpriv vap0 cfg "channel $3"
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "tfc_bw $4"
......

//请按照实际需求，自行参照默认加载脚本修改，以上修改均可参照《模组使用说明书》。
以上修改，节点加载后可以查新是否修改成功
iwpriv vap0 cfg "get_mib_params"
iwpriv vap0 cfg "get_bw"
iwpriv vap0 cfg "get_tfc_bw"
