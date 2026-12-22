#!/bin/bash
# G-node extension only. Usage: sh load_gt_gext.sh [gnode0|gnode1|gnode2] [BUS]
# Example: sh load_gt.sh gnode0 pcie
# Description: 此脚本用来加载并配置驱动程序
SCRIPT_PATH=/data
FILES_LIST="cfg_hi5601_hi1161_asic.ini gt_asic_cfg gle_cfg wifi_cfg bfgx_and_wifi_cfg bfgx_cfg gt_gf61.ko \
        GT_RAM.bin plat_gf61.ko dsp0_data_image.bin dsp0_code_image.bin dsp1_data_image.bin dsp1_code_image.bin oam_hisi \
         load_gt.sh uspd "

# vap config #
# gt_cfg    | mac               | ip            | chn     |  bw     | symbol | cell_id | essid    | cp_type | sysmsg_period | s_cfg_idx | cc_start_pos
gnode0_cfg=" 88:66:55:44:11:00     192.168.1.213   1875      80        1       2        gnode_070      1          1              2         0"
gnode1_cfg=" 88:66:55:44:22:00     192.168.1.214   375       20        1       2        gnode_071      1          1              2         0"
gnode2_cfg=" 88:66:55:44:33:00     192.168.1.215   2563      20        1       2        gnode_072      1          1              2         0"

# Unified runtime safety helpers.  The GF61 driver can expose vap0 before its
# WEXT private ioctl table (cfg/alg) is registered.  Issuing configuration
# commands in that window produces a vap0 that has an IP/MAC but cannot be
# controlled by iwpriv.  Wait for the actual control plane instead of treating
# interface existence as readiness.
wait_for_hipriv() {
    local timeout_ds=${1:-80}
    local i=0
    while [ $i -lt $timeout_ds ]; do
        [ -w /sys/hisys/hipriv_gt ] && return 0
        sleep 0.1
        i=$((i+1))
    done
    echo "ERROR: /sys/hisys/hipriv_gt not ready" >&2
    return 1
}

wait_for_private_ioctls() {
    local timeout_ds=${1:-80}
    local i=0 out
    while [ $i -lt $timeout_ds ]; do
        if ip link show vap0 >/dev/null 2>&1; then
            out="$(iwpriv vap0 2>&1 || true)"
            if printf '%s\n' "$out" | grep -Eq '^[[:space:]]*cfg[[:space:]]' \
               && printf '%s\n' "$out" | grep -Eq '^[[:space:]]*alg[[:space:]]'; then
                return 0
            fi
        fi
        sleep 0.1
        i=$((i+1))
    done
    echo "ERROR: vap0 private ioctls cfg/alg not ready" >&2
    iwpriv vap0 >&2 2>&1 || true
    return 1
}

create_vap_and_wait() {
    local role="$1"
    wait_for_hipriv 80 || return 1
    echo "GT0 create vap0 $role" > /sys/hisys/hipriv_gt || return 1
    wait_for_private_ioctls 80 || return 1
}

# tnode     | mac               | ip            | chn     |  bw     | cellid
tnode0_cfg=" d4:a1:48:68:8f:00     192.168.1.100   2813      20        1"
tnode1_cfg=" d4:a1:48:68:8f:01     192.168.1.101   2813      20        1"
tnode2_cfg=" d4:a1:48:68:8f:02     192.168.1.102   2813      20        1"
tnode3_cfg=" d4:a1:48:68:8f:03     192.168.1.103   2813      20        1"
tnode4_cfg=" d4:a1:48:68:8f:04     192.168.1.104   2813      20        1"
tnode5_cfg=" d4:a1:48:68:8f:05     192.168.1.105   2813      20        1"
tnode6_cfg=" d4:a1:48:68:8f:06     192.168.1.106   2813      20        1"
tnode7_cfg=" d4:a1:48:68:8f:07     192.168.1.107   2813      20        1"
tnode8_cfg=" d4:a1:48:68:8f:08     192.168.1.108   2813      20        1"
tnode9_cfg=" d4:a1:48:68:8f:09     192.168.1.109   2813      20        1"
tnode10_cfg="d4:a1:48:68:8f:0a     192.168.1.110   2813      20        1"
tnode11_cfg="d4:a1:48:68:8f:0b     192.168.1.111   2813      20        1"
tnode12_cfg="d4:a1:48:68:8f:0c     192.168.1.112   2813      20        1"
tnode13_cfg="d4:a1:48:68:8f:0d     192.168.1.113   2813      20        1"
tnode14_cfg="d4:a1:48:68:8f:0e     192.168.1.114   2813      20        1"
tnode15_cfg="d4:a1:48:68:8f:0f      192.168.1.115   2813      20        1"
tnode16_cfg="d4:a1:48:68:8f:10      192.168.1.116   2813      20        1"
tnode17_cfg="d4:a1:48:68:8f:11      192.168.1.117   2813      20        1"

start_gnode() {
    create_vap_and_wait gnode || return 1
#    echo "vap0 setcountry 70" > /sys/hisys/hipriv_gt
    iwpriv vap0 cfg "channel $3"
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "tfc_bw $4"
    # 2563信道起始的80M物理带宽包括的信道为[2563,2645,2729,2813];
    # cc_start_pos配置为3,业务带宽(默认)为20M,当前业务使用的信道为[2813]
    iwpriv vap0 cfg "cc_start_pos ${11}"
    iwpriv vap0 cfg "cell_id $6"
    iwpriv vap0 cfg "essid $7"
    iwpriv vap0 cfg "set_mib_params $8 $5 $9 ${10}"
    pwd
    iwpriv vap0 cfg "set_sec_auth_pwd 12345678"
    iwpriv vap0 cfg "set_lce_mode 0"
    iwpriv vap0 alg "set_mcs_bound 00:00:00:00:00:00 0 28"
    iwpriv vap0 cfg "rx_thread_switch on"

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    sleep 1
}

start_fisa_gnode() {
    create_vap_and_wait gnode || return 1
#    echo "vap0 setcountry 70" > /sys/hisys/hipriv_gt
    iwpriv vap0 cfg "channel $3"
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "tfc_bw $4"
    # 2563信道起始的80M物理带宽包括的信道为[2563,2645,2729,2813];
    # cc_start_pos配置为3,业务带宽(默认)为20M,当前业务使用的信道为[2813]
    iwpriv vap0 cfg "cc_start_pos ${11}"
    iwpriv vap0 cfg "cell_id $6"
    iwpriv vap0 cfg "essid $7"
    iwpriv vap0 cfg "set_mib_params $8 $5 $9 ${10}"
    pwd
    iwpriv vap0 cfg "set_sec_auth_pwd 12345678"
    iwpriv vap0 cfg "set_lce_mode 0"
    iwpriv vap0 alg "set_mcs_bound 00:00:00:00:00:00 0 28"
    iwpriv vap0 cfg "rx_thread_switch on"

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    sleep 1
    iwpriv vap0 alg "fisa enable"
}

start_gtxd_gnode() {
    echo "GT0 create vap0 gnode" > /sys/hisys/hipriv_gt
    echo "vap0 setcountry 99" > /sys/hisys/hipriv_gt

    chmod +x uspd
    ./uspd &

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    chmod +x gtxd
    ./gtxd gtad.conf &
    sleep 1
}

start_gta_gnode() {
    echo "GT0 create vap0 gnode" > /sys/hisys/hipriv_gt
    echo "vap0 setcountry 99" > /sys/hisys/hipriv_gt

    chmod +x uspd
    ./uspd &

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    ifconfig lo up
    echo "start master gta gnode $8"
    chmod +x gtxd_master
    chmod +x gta_master
    chmod +x gta_cli_master
    ./gta_master dev_master.conf &
    sleep 1
}

start_tnode() {
    create_vap_and_wait tnode || return 1
    iwpriv vap0 cfg "channel $3"
    iwpriv vap0 cfg "bw $4"
    iwpriv vap0 cfg "cell_id $5"

    iwpriv vap0 cfg "set_sec_auth_pwd 12345678"
    iwpriv vap0 cfg "rx_thread_switch on"

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    sleep 1
}

start_gtxd_tnode() {
    echo "GT0 create vap0 tnode" > /sys/hisys/hipriv_gt
    chmod +x uspd
    ./uspd &

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    chmod +x gtxd
    ./gtxd gtsd.conf &
    sleep 1
}

start_gta_tnode() {
    echo "GT0 create vap0 tnode" > /sys/hisys/hipriv_gt
    chmod +x uspd
    ./uspd &

    ifconfig vap0 hw ether $1
    ifconfig vap0 $2
    ifconfig lo up

    echo "stat camera gta tnode $6"
    chmod +x gtxd_camera
    chmod +x gta_camera
    chmod +x gta_cli_camera
    ./gta_camera dev_slave.conf &
    sleep 1
}

ko_load(){
    echo "bustype : usb"

    if ! lsmod | grep -q "^ksecurec"; then
      insmod "$SCRIPT_PATH/ksecurec.ko" || return 1
    fi

    if ! lsmod | grep -q "^plat_gf61"; then
      insmod "$SCRIPT_PATH/plat_gf61.ko" || return 1
    fi

    if ! lsmod | grep -q "^gt_gf61"; then
      insmod "$SCRIPT_PATH/gt_gf61.ko" || return 1
    fi

    # Allow sysfs control hooks to settle after module insertion.  On the
    # LubanCat boot path this is the race that did not occur during manual
    # startup several seconds later.
    wait_for_hipriv 80 || return 1

    chmod +x "$SCRIPT_PATH/uspd"
    if ! pgrep -x uspd >/dev/null 2>&1; then
        (cd "$SCRIPT_PATH" && ./uspd) &
    fi
    sleep 0.3
    return 0
}

help(){
    echo "Usage:";
    echo "load.sh [-d] [gnode0 | tnode0~11] [gtxd]";
}

files_check(){
    for file in $FILES_LIST
    do
        if ! test -f $file;then
            echo $file not found
            exit 1;
        fi
    done
}

main(){
#    cp -f ./* /tmp/
#    cd /tmp
    #if [ $# -ne 1 ] && [ $# -ne 2 ];then help;exit 1;fi
    # files list check
    
    #files_check
 local usb_wait=0
    while ! lsusb | grep -q "12d1:1443"; do
        usb_wait=$((usb_wait+1))
        if [ $usb_wait -ge 80 ]; then
            echo "****************please insert usb dongle*****************" >&2
            exit 1
        fi
        sleep 0.1
    done
    
    # This extension is deliberately G-only. T profiles MUST use the original /data/load_gt.sh.
    case "$1" in
      gnode0|gnode1|gnode2) ;;
      *) echo "ERROR: load_gt_gext.sh only supports gnode0/gnode1/gnode2" >&2; exit 2 ;;
    esac

    # node_name white list check
    cfg=$(eval echo "\$$1_cfg")
    if [[ "$cfg" == "" ]];then
        echo "\"$1\" not support";exit 1;
    fi


    if ! ko_load;then
        echo "load KOs failed";exit 1;
    fi

    if echo "$1" | grep "gnode" > /dev/null;then
        if echo "$2" | grep "gta" > /dev/null;then
            start_gta_gnode $cfg
        elif echo "$2" | grep "gtxd" > /dev/null;then
            start_gtxd_gnode $cfg
        elif echo "$2" | grep "normal" > /dev/null;then
            start_gnode $cfg
        else
            start_fisa_gnode $cfg
        fi
    elif echo "$1" | grep "tnode" > /dev/null;then
        if echo "$2" | grep "gta" > /dev/null;then
            start_gta_tnode $cfg
        elif echo "$2" | grep "gtxd" > /dev/null;then
            start_gtxd_tnode $cfg
        else
            start_tnode $cfg
        fi
    else
        echo "\"$1\" not support";exit 1;
    fi

    echo "$1" > "$SCRIPT_PATH/node_cfg"
}

cd $SCRIPT_PATH
main $@
cd -
