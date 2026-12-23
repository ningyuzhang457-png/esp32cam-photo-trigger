# -*- coding: utf-8 -*-
"""_wifi_diag.py —— 不依赖串口的诊断：电脑连上模块热点，读它的内部状态包。

用途：U0T 串口线怎么都接触不良时，走 WiFi 直接问模块
      「MPU 认到没 / 光敏读到什么 / 状态机卡在哪一步」。

⚠ 前置：**先把 C6 断电**。CAM 端是单客户端 TCP，C6 占着槽位时
        电脑连上去只会排在等待队列里，收不到任何数据（脚本会提示）。

状态码（与固件 STATE_NAME 一致）：
   0=IDLE(待命)  1=DARK(安定计时)  2=ARMED  3=BURST(连拍)  4=SEND(推送)  5=LOCKED(锁定)
"""
import socket
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

SSID = 'BaconESP32-CAM'
PASS = '12345678'
HOST = '192.168.4.1'
PORT = 8888
HOME_SSID = 'MagicWoods'          # 诊断完连回来的网络

HDR_STAT = 0x03
HDR_PHOTO = 0x02
HDR_VIDEO = 0x01

SNAME = {0: 'IDLE 待命', 1: 'DARK 安定计时', 2: 'ARMED',
         3: 'BURST 连拍', 4: 'SEND 推送', 5: 'LOCKED 锁定'}

PROFILE_XML = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>{ssid}</name>
  <SSIDConfig><SSID><name>{ssid}</name></SSID></SSIDConfig>
  <connectionType>ESS</connectionType>
  <connectionMode>manual</connectionMode>
  <MSM><security>
    <authEncryption><authentication>WPA2PSK</authentication>
      <encryption>AES</encryption><useOneX>false</useOneX></authEncryption>
    <sharedKey><keyType>passPhrase</keyType>
      <protected>false</protected><keyMaterial>{pw}</keyMaterial></sharedKey>
  </security></MSM>
</WLANProfile>
"""


def sh(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True).stdout.decode(
        'utf-8', 'replace')


def connect_ap():
    print('[1] 断开当前 WiFi ...')
    sh('netsh wlan disconnect')
    time.sleep(2)
    print('[2] 写入并连接模块热点 %s ...' % SSID)
    xml = PROFILE_XML.format(ssid=SSID, pw=PASS)
    tmp = sys.path[0] or '.'
    path = tmp + r'\_ap_profile.xml'
    with open(path, 'w', encoding='utf-8') as f:
        f.write(xml)
    sh('netsh wlan add profile filename="%s"' % path)
    sh('netsh wlan connect name="%s"' % SSID)
    for i in range(12):
        time.sleep(1)
        out = sh('netsh wlan show interfaces')
        if SSID in out and ('已连接' in out or 'Connected' in out):
            print('    [OK] 已连上 %s（第 %ds）' % (SSID, i + 1))
            return True
    print('    !! 连不上热点。检查模块是否在广播（扫 WiFi 看 BaconESP32-CAM）')
    return True   # 仍然试一下 TCP


def restore():
    print('[9] 连回 %s ...' % HOME_SSID)
    sh('netsh wlan connect name="%s"' % HOME_SSID)


def main():
    connect_ap()
    time.sleep(1.5)

    print('[3] 连接 %s:%d ...' % (HOST, PORT))
    try:
        s = socket.create_connection((HOST, PORT), timeout=8)
    except Exception as e:
        print('    !! 连不上 TCP：', e)
        restore()
        return
    print('    [OK] TCP 已连')
    s.settimeout(6)

    # C6 占槽位时会先收到它在别处的连接；先收 3 秒看有没有状态包
    print('[4] 收 12 秒状态包 ...（C6 若没断电，这里会是空的）')
    t0 = time.time()
    got = 0
    last = None
    try:
        while time.time() - t0 < 12:
            hdr = s.recv(1)
            if not hdr:
                print('    连接被对端关闭')
                break
            h = hdr[0]
            if h == HDR_STAT:
                p = b''
                while len(p) < 9:
                    p += s.recv(9 - len(p))
                adc = (p[0] << 8) | p[1]
                thr = (p[2] << 8) | p[3]
                st = p[4]
                mpu_ok = p[5]
                vib = (p[6] << 8) | p[7]
                prog = p[8]
                got += 1
                line = ('状态包 #%d | 状态=%s | MPU=%s | 光敏原始=%d(0=亮,1=暗) | '
                        '震动=%d | 已拍=%d'
                        % (got, SNAME.get(st, st), '已认到 ✅' if mpu_ok else '★没认到★',
                           adc, vib, prog))
                if line != last:
                    print('   ', line)
                    last = line
            elif h in (HDR_PHOTO, HDR_VIDEO):
                n = 240 * 240 * 2
                seen = 0
                while seen < n:
                    d = s.recv(n - seen)
                    if not d:
                        break
                    seen += len(d)
                print('   [图] 收到%s帧 %d 字节'
                      % ('照片' if h == HDR_PHOTO else '视频', seen))
            else:
                print('   !! 未知包头 0x%02X' % h)
    except socket.timeout:
        print('    收包超时')
    except Exception as e:
        print('    出错:', e)
    s.close()

    if got == 0:
        print('')
        print('★ 一个状态包都没收到 → 极可能 **C6 还占着连接**（CAM 单客户端）。')
        print('  把 C6 断电（或拔它的 USB），再跑一次本脚本。')
    restore()
    print('[完成]')


if __name__ == '__main__':
    main()
