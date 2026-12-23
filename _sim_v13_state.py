# -*- coding: utf-8 -*-
"""v13 状态机离线仿真：验证「变暗 + 摇晃停止 同时成立并保持 SETTLE_MS」的触发时机。

把 esp32cam_v13.py 的 NONE 路线逻辑原样搬过来，用 20ms 步长喂场景，看什么时候进 BURST。
"""
import sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

SETTLE_MS = 2000
DARK_DEBOUNCE = 200
VIB_THR = 4000
STEP = 20

IDLE, DARK, ARMED, BURST, SEND, LOCKED = range(6)


def sim(frames):
    """frames: [(is_dark, shake), ...] 每 STEP 毫秒一帧 → 返回 (burst_ms, 最后状态)"""
    state = IDLE
    dark_t0 = 0
    settle_t0 = 0
    vib_seen = False
    seen_bright = False
    for i, (isdark, vib) in enumerate(frames):
        t = i * STEP
        if state == IDLE:
            if isdark:
                if not seen_bright:
                    pass
                elif dark_t0 == 0:
                    dark_t0 = t
                elif t - dark_t0 >= DARK_DEBOUNCE:
                    state = DARK
                    settle_t0 = t
                    vib_seen = False
            else:
                dark_t0 = 0
                seen_bright = True
        elif state == DARK:
            if not isdark:
                state = IDLE
                dark_t0 = 0
                vib_seen = False
            elif vib > VIB_THR:
                settle_t0 = t
                vib_seen = True
            elif t - settle_t0 >= SETTLE_MS:
                return t, BURST
    return None, state


def rep(name, frames, expect_ms, expect_none=False):
    got, st = sim(frames)
    if expect_none:
        ok = (got is None)
        exp = "不触发"
        res = "不触发" if got is None else "%dms" % got
    else:
        ok = (got is not None) and abs(got - expect_ms) <= STEP
        exp = "%dms" % expect_ms
        res = "不触发" if got is None else "%dms" % got
    print("%s %-46s  期望 %-8s 实测 %-8s" % ("[OK]  " if ok else "[FAIL]", name, exp, res))
    return ok


N = 400
bright = [(False, 0)] * 50          # 前 1s：环境亮
quiet = [(True, 0)] * N             # 变暗后一直没震动
shaky = [(True, 9000)] * N          # 变暗后一直摇

print("=" * 96)
print("v13 状态机仿真（SETTLE_MS=%dms, DARK_DEBOUNCE=%dms, VIB_THR=%d）" % (SETTLE_MS, DARK_DEBOUNCE, VIB_THR))
print("=" * 96)

ok = True
# 1) 扣盅：变暗 + 立刻静止 → 暗确认 200ms + 安定 2000ms = 从变暗起 2200ms
ok &= rep("① 扣盅即静（变暗后无任何震动）", bright + quiet, 1000 + 200 + 2000)

# 2) 扣盅后还摇了 800ms 才停 → 从「最后一次震动」起算 2000ms
shake800 = [(True, 9000)] * 40
last_vib_ms = (50 + 20 + len(shake800) - 1) * STEP     # 最后一帧震动落在第几毫秒
ok &= rep("② 扣盅后余震 800ms 才停", bright + [(True, 0)] * 20 + shake800 + quiet,
          last_vib_ms + SETTLE_MS)

# 3) 一直摇不停 → 永远不触发
ok &= rep("③ 变暗后一直在摇 → 不应触发", bright + shaky, 0, expect_none=True)

# 4) 变暗一阵又变亮 → 本轮作废
ok &= rep("④ 变暗 1s 后又揭盅见光 → 不应触发",
          bright + [(True, 0)] * 50 + [(False, 0)] * 200, 0, expect_none=True)

# 5) 开机环境就是暗的（从没见过亮）→ 不应误拍
ok &= rep("⑤ 开机就在暗处（没见过亮）→ 不应触发", quiet, 0, expect_none=True)

# 6) 拍完锁定后再摇一次（盅还扣着）→ 不能重复触发（靠 LOCKED 挡）
print("-" * 96)
print("场景 6 说明：LOCKED 只在「揭盅见光」时回 IDLE，扣着盅再摇不会重拍 —— 这是防重复的设计。")

print("=" * 96)
print("总判定：" + ("全部通过 ✅" if ok else "有不符合项 ❌"))
