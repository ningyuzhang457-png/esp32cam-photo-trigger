# 烧录脚本 —— 色盅拍照 v18（相机端）+ v10（C6 接收端）
# 用法（PowerShell）：
#   powershell -ExecutionPolicy Bypass -File .\flash.ps1 -Cam COM5 -C6 COM4
#
# 端口怎么认：
#   ESP32-CAM  → CH340  → VID_1A86 PID_7523（COM5 就是它）
#   C6         → 原生USB → VID_303A PID_1001
#   ⚠ 别插错。插错端口会把固件刷到别的板上。

param(
    [string]$Cam = "COM5",     # ESP32-CAM（相机端，CH340）
    [string]$C6  = "COM4"      # C6 小屏（接收端，原生 USB）
)

$ErrorActionPreference = "Stop"
$MP  = "F:\WorkBuddy\venvs\mp\Scripts\mpremote.exe"

if (-not (Test-Path $MP)) {
    Write-Host "ERROR: mpremote not found at $MP"
    exit 1
}

function Flash-One {
    param([string]$Port, [string]$Role, [string]$File)

    Write-Host ""
    Write-Host "================================================================"
    Write-Host "  烧 $Role  →  $Port"
    Write-Host "  文件: $File"
    Write-Host "================================================================"

    if (-not (Test-Path $File)) {
        Write-Host "ERROR: 找不到 $File"
        exit 1
    }

    $size = (Get-Item $File).Length
    Write-Host ("  大小: {0} 字节" -f $size)

    # ★ 用 fs cp 写到 /main.py —— C6 和 ESP32-CAM 都是靠 main.py 自启
    & $MP connect $Port fs cp $File :main.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: 上传失败（端口对吗？板子插好了吗？）"
        exit 1
    }

    # 软复位，让 main.py 立刻跑起来
    & $MP connect $Port reset 2>$null

    Write-Host "  OK. 软复位完成。"
}

# ---------------- 相机端 ----------------
Flash-One -Port $Cam -Role "ESP32-CAM 相机端 v18" `
          -File (Join-Path $PSScriptRoot "esp32cam_v18.py")

# ---------------- C6 接收端 ----------------
Flash-One -Port $C6 -Role "C6 接收端 v10" `
          -File (Join-Path $PSScriptRoot "esp32c6_viewer_v10.py")

Write-Host ""
Write-Host "================================================================"
Write-Host "  两个都烧完了。"
Write-Host ""
Write-Host "  相机端应该："
Write-Host "    1) 补光灯走一遍 弱 → 中 → 强（这是自检）"
Write-Host "       ⚠ 如果灯完全不亮 → 上电时按着键了，进了烧录模式，拔了重插"
Write-Host "    2) 串口打印 'v18 就绪 · ESP32-CAM 双模式'"
Write-Host "       注意看 '补光灯：pwm10' 还是 'pwm16' —— 这决定亮度能不能调"
Write-Host "    3) 看到 'AP ready: BaconESP32-CAM' 就 OK"
Write-Host ""
Write-Host "  C6 应该："
Write-Host "    1) 屏底出现「模式 自动|按键」和「弱 中 强」两条控制条"
Write-Host "    2) 连上后显示「待命中」"
Write-Host "    3) 按一下键，控制条会立刻响应"
Write-Host ""
Write-Host "  调试看日志："
Write-Host "    相机端:  mpremote connect $Cam  （Ctrl-] 退出）"
Write-Host "    C6:      mpremote connect $C6"
Write-Host "================================================================"