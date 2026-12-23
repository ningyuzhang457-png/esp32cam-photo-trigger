# main.py —— C3 SuperMini 上电自启（v16 遥控按键）
#
# ★ 逃生窗口：上电先等 2 秒，这 2 秒内按 Ctrl-C 就停在 REPL，
#   主程序不启动 —— 避免"自启把串口占死、mpremote 再也进不去"。
#
#   正常使用：什么都不用做，2 秒后自动开始连 AP
#   需要调试：连上串口立刻 Ctrl-C，回到 REPL 后手动：
#       >>> import c3_boot_remote

import time

try:
    time.sleep(2)
except KeyboardInterrupt:
    print('自启已取消 → REPL。手动启动：import c3_boot_remote')
    raise SystemExit

import c3_boot_remote
