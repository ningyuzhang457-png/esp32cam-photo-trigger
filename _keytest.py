from machine import Pin
import time

bl = Pin(10, Pin.OUT)
for _ in range(3):
    bl.value(1); time.sleep_ms(180); bl.value(0); time.sleep_ms(180)
bl.value(1)

ks = [('A', 5), ('B', 7), ('C', 20), ('D', 21)]
ps = [(n, Pin(g, Pin.IN, Pin.PULL_UP)) for n, g in ks]
last = {}
for n, p in ps:
    last[n] = p.value()
    print('init %s gpio%d = %d' % (n, p and 0 or 0, last[n]))
print('READY - press A B C D now (20s)')
t0 = time.ticks_ms()
cnt = 0
while time.ticks_diff(time.ticks_ms(), t0) < 20000:
    now = time.ticks_diff(time.ticks_ms(), t0)
    for n, p in ps:
        v = p.value()
        if v != last[n]:
            print('%6dms  %s -> %d' % (now, n, v))
            last[n] = v
            cnt += 1
    time.sleep_ms(3)
print('DONE, edges =', cnt)
