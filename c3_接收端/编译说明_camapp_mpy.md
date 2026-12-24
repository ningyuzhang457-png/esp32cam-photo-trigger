# camapp.mpy 编译与烧录说明（2026-12-24）

> 这是显示端（ESP32-C3）上线必须知道的一件事：**板上要放 `camapp.mpy`，不能只放 `camapp.py`。**

## 为什么

- `camapp.py` 约 80 KB。板上如果没有 `.mpy`，MicroPython 会在 `import camapp` 时现场编译整份源码。
- 实测（2026-12-23，COM19）这次现场编译会让 WiFi 驱动的连续内存不够用：`w.connect()` 静默失败（`status()` 停在 1000，或返回 202），表现为「扫描能扫到相机热点，但怎么都连不上」。
- 用 `mpy-cross` 预编译成 `camapp.mpy`（约 17 KB，字节码）后直接加载，问题消失：WiFi 1.2 秒拿 IP，TCP 98 ms 建连，后续稳定运行。
- 源码 `camapp.py` 继续保留在本目录用于维护；**改完源码要重新编译 `camapp.mpy` 并上传**。

## 编译

`mpy-cross` 必须和板上 MicroPython 版本一致。本机板上固件：`MicroPython v1.29.0`（ESP32-C3，mpy v6.3）。

```powershell
# 一次性的环境（Windows）
pip install mpy-cross      # 本次用的是 mpy-cross 1.29.0.post2
# 编译（在 c3_接收端 目录下）
mpy-cross -o camapp.mpy camapp.py
```

## 烧录到显示端（COM19，按实际端口替换）

```powershell
$mp = 'F:\WorkBuddy\venvs\mp\Scripts\mpremote.exe'
# 1) 上传 mpy
& $mp connect COM19 cp camapp.mpy :camapp.mpy
# 2) 板上不要留同名源码（避免被优先导入源码重新编译）
& $mp connect COM19 fs rm :camapp.py
# 3) 软复位
& $mp connect COM19 reset
```

## 验收要点（串口 115200 抓 COM19）

- `[net] wifi ok ip=192.168.4.2`
- `[net] tcp ok ...ms`
- `connected to 192.168.4.1 8888`
- 之后 `diag.log` 里 `[T] ... maxdt=..ms` 稳定（约 50~85 ms）

## 备注

- 调试时 `debug.on` 会让 `_log()` 往原生 USB 打印；**调试完必须删除 `debug.on` 并复位**，否则脱离电脑独立运行时可能因为打印阻塞。
- `camapp.py` 顶部 `HB_DIAG = True` 会每 500 ms 往 `diag.log` 写一行；验收完成后建议改 `False` 重新编译，减少 Flash 写入。
