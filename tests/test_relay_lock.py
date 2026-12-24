import time
import unittest

from doorlink.door_client import RelayLock

ON, OFF = "on", "off"


class FakePort:
    def __init__(self):
        self.sent, self.closed = [], False

    def write(self, b):
        self.sent.append(ON if b == RelayLock.ON else OFF if b == RelayLock.OFF else b)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class RelayLockTest(unittest.TestCase):
    def test_unlock_then_auto_lock(self):
        port = FakePort()
        lock = RelayLock("/dev/ttyUSB0", 0.05, opener=lambda p: port)
        lock.write(b"unlock\n")
        lock.write(b"unlock\n")   # 開著時再收到只延長，不重複切換
        time.sleep(0.15)
        lock.close()
        # 啟動先上鎖 → 開鎖 → 時間到上鎖 → 結束時再確定上鎖
        self.assertEqual(port.sent, [OFF, ON, OFF, OFF])
        self.assertTrue(port.closed)

    def test_close_while_open_locks(self):
        port = FakePort()
        lock = RelayLock("x", 10, opener=lambda p: port)
        lock.write(b"unlock\n")
        lock.close()
        self.assertEqual(port.sent, [OFF, ON, OFF])


if __name__ == "__main__":
    unittest.main()
