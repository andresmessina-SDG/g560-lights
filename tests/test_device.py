import unittest

from g560_lights import device


class ReportTests(unittest.TestCase):
    def test_static_matches_g560_led(self):
        # Byte-for-byte what g560-led sends for `solid 00ffff` to light 0 (the left small / front light).
        expected = bytes.fromhex("11ff043a" "00" "01" "00ffff" "0000000000" "000000000000")
        got = device.build_report(device.ZONE_LEFT_FRONT, device.MODE_STATIC, device.static_payload((0, 255, 255)))
        self.assertEqual(got, expected)

    def test_breathe_matches_g560_led(self):
        # `breathe ff0000 10000 100`: color, rate 0x2710, 00, brightness 0x64, 00
        expected = bytes.fromhex("11ff043a" "03" "04" "ff0000" "2710" "00" "64" "00" "000000000000")
        got = device.build_report(device.ZONE_RIGHT_REAR, device.MODE_BREATHE,
                                  device.breathe_payload((255, 0, 0), 10000, 100))
        self.assertEqual(got, expected)

    def test_cycle_matches_g560_led(self):
        expected = bytes.fromhex("11ff043a" "02" "02" "0000000000" "1388" "32" "000000000000")
        got = device.build_report(device.ZONE_LEFT_REAR, device.MODE_CYCLE, device.cycle_payload(5000, 50))
        self.assertEqual(got, expected)

    def test_zone_ids_and_names_match_the_hardware(self):
        # ids as the speakers number them: 0, 1 = the small round lights (front), 2, 3 = the big ones (rear)
        self.assertEqual((device.ZONE_LEFT_FRONT, device.ZONE_RIGHT_FRONT, device.ZONE_LEFT_REAR, device.ZONE_RIGHT_REAR), (0, 1, 2, 3))
        self.assertEqual([device.ZONE_NAMES[z] for z in device.ZONES], ["Left front", "Right front", "Left rear", "Right rear"])

    def test_reports_are_always_20_bytes(self):
        for payload in (device.static_payload((1, 2, 3)), device.cycle_payload(1, 1),
                        device.breathe_payload((0, 0, 0), 99999, 500)):
            self.assertEqual(len(device.build_report(0, 1, payload)), device.REPORT_LEN)

    def test_the_factory_look_matches_what_the_speakers_report(self):
        # read back from a real G560 just after it powered on
        factory = device.build_report(0, device.MODE_ONBOARD, device.FACTORY_LOOK)
        self.assertEqual(factory[4:16], bytes.fromhex("0003" "01000000001388000000"))

    def test_off_is_the_speakers_own_disabled_effect(self):
        self.assertEqual(device.build_report(1, device.MODE_DISABLED, b"")[4:16], bytes.fromhex("0100") + bytes(10))

    def test_the_save_flag_is_byte_16(self):
        self.assertEqual(device.build_report(0, 1, b"\1\2\3", persist=True)[16], 1)
        self.assertEqual(device.build_report(0, 1, b"\1\2\3")[16], 0)

    def test_values_are_clamped(self):
        self.assertEqual(device.static_payload((-5, 300, 7)), bytes([0, 255, 7]))
        self.assertEqual(device.cycle_payload(1, 0)[5:], (100).to_bytes(2, "big") + bytes([1]))


class FakeSpeakers:
    """Stands in for the hidraw node: answers requests the way the G560 does, and can send its own messages."""

    def __init__(self, brightness_index=8, level=100):
        self.writes, self.inbox = [], []
        self.brightness_index, self.level = brightness_index, level
        self.lights = {}  # zone -> the 12 bytes the speakers would report for it
        self.answer = True
        self.refuse = False

    def write(self, fd, data):
        self.writes.append(data)
        if not self.answer:
            return len(data)
        index, function = data[2], data[3]
        if self.refuse:
            self.inbox.append(bytes([0x11, 0xFF, 0xFF, index, function, 2]).ljust(20, b"\0"))
            return len(data)
        out = bytes(16)
        if index == 0x00:  # where is feature x?
            out = bytes([self.brightness_index if data[4:6] == b"\x80\x40" else 0]).ljust(16, b"\0")
        elif index == self.brightness_index and function >> 4 == 1:
            out = self.level.to_bytes(2, "big").ljust(16, b"\0")
        elif index == self.brightness_index and function >> 4 == 2:
            self.level = data[5]
        elif index == device.LIGHTS and function >> 4 == 3:
            self.lights[data[4]] = data[4:16]
        elif index == device.LIGHTS and function >> 4 == 0xE:
            out = self.lights.get(data[4], bytes(12)).ljust(16, b"\0")
        self.inbox.append(data[:4] + out)
        return len(data)

    def press_g_button(self, level):
        self.level = level
        self.inbox.append(bytes([0x11, 0xFF, self.brightness_index, 0x00, 0x00, level]).ljust(20, b"\0"))

    def select(self, read, write, error, timeout=None):
        return (read if self.inbox else []), [], []

    def read(self, fd, size):
        return self.inbox.pop(0)


class G560WriteTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSpeakers()
        self.writes = self.fake.writes
        self._orig = (device.os.write, device.os.read, device.os.open, device.os.close, device.find_hidraw,
                      device.select.select, device.ACK_TIMEOUT)
        device.os.write = self.fake.write
        device.os.read = self.fake.read
        device.select.select = self.fake.select
        device.os.open = lambda path, flags: 99
        device.os.close = lambda fd: None
        device.find_hidraw = lambda: "/dev/hidraw-test"
        device.ACK_TIMEOUT = 0.05

    def tearDown(self):
        (device.os.write, device.os.read, device.os.open, device.os.close, device.find_hidraw,
         device.select.select, device.ACK_TIMEOUT) = self._orig

    def light_writes(self):
        return [w for w in self.writes if w[2] == device.LIGHTS and w[3] >> 4 == 3]

    def test_unchanged_frames_are_not_resent(self):
        dev = device.G560()
        colors = [(1, 2, 3)] * 4
        dev.set_static(colors)
        dev.set_static(colors)
        self.assertEqual(len(self.light_writes()), 4)
        dev.set_static([(9, 9, 9)] + colors[1:])
        self.assertEqual(len(self.light_writes()), 5)  # only the changed zone

    def test_invalidate_forces_resend(self):
        dev = device.G560()
        dev.set_off()
        dev.invalidate()
        dev.set_off()
        self.assertEqual(len(self.light_writes()), 8)

    def test_replug_is_detected_when_the_speakers_come_back_as_a_new_device(self):
        ident = {"now": "/sys/devices/usb/0003:046D:0A78.0047"}
        orig = device._identity
        device._identity = lambda path: ident["now"]
        try:
            dev = device.G560()
            self.assertFalse(dev.was_replugged())  # not open: nothing to compare
            dev.open()
            self.assertFalse(dev.was_replugged())
            ident["now"] = "/sys/devices/usb/0003:046D:0A78.0049"  # re-enumerated, same /dev/hidraw name
            self.assertTrue(dev.was_replugged())
            device.find_hidraw = lambda: None  # gone altogether
            self.assertTrue(dev.was_replugged())
        finally:
            device._identity = orig

    def test_each_change_waits_for_the_speakers_answer(self):
        dev = device.G560()
        dev.set_static([(1, 1, 1)] * 4)
        self.assertEqual(self.fake.inbox, [])  # every answer was read before the next request

    def test_speakers_that_stop_answering_are_reported_and_closed(self):
        dev = device.G560()
        dev.open()
        self.fake.answer = False
        with self.assertRaises(device.DeviceError):
            dev.set_static([(1, 1, 1)] * 4)
        self.assertFalse(dev.is_open)

    def test_a_refused_request_is_an_error(self):
        dev = device.G560()
        dev.open()
        self.fake.refuse = True
        with self.assertRaises(device.DeviceError):
            dev.set_static([(1, 1, 1)] * 4)

    def test_the_g_button_is_followed(self):
        dev = device.G560()
        dev.open()
        self.assertEqual(dev.speaker_brightness(), 100)
        self.fake.press_g_button(50)
        dev.drain()
        self.assertEqual(dev.speaker_brightness(), 50)
        self.fake.press_g_button(25)
        dev.set_static([(1, 1, 1)] * 4)  # also noticed while waiting for an answer
        self.assertEqual(dev.speaker_brightness(), 25)

    def test_speaker_brightness_snaps_to_the_levels_the_speakers_accept(self):
        dev = device.G560()
        dev.set_speaker_brightness(40)
        self.assertEqual((self.fake.level, dev.speaker_brightness()), (50, 50))

    def test_speakers_without_brightness(self):
        self.fake.brightness_index = 0
        dev = device.G560()
        dev.open()
        self.assertIsNone(dev.speaker_brightness())
        with self.assertRaises(device.DeviceError):
            dev.set_speaker_brightness(100)

    def test_verify_notices_lights_the_speakers_changed_by_themselves(self):
        dev = device.G560()
        dev.set_breathe((1, 2, 3), 3000, 50)
        self.assertTrue(dev.verify())
        self.fake.lights[2] = bytes(12)  # e.g. back to their start-up look after standby
        self.assertFalse(dev.verify())

    def test_verify_rereads_the_brightness(self):
        dev = device.G560()
        dev.open()
        self.fake.level = 0  # changed without a message reaching us
        dev.verify()
        self.assertEqual(dev.speaker_brightness(), 0)

    def test_saving_is_never_skipped_and_sets_the_flag(self):
        dev = device.G560()
        dev.set_static([(1, 1, 1)] * 4)
        dev.set_static([(1, 1, 1)] * 4, persist=True)
        saved = self.light_writes()[4:]
        self.assertEqual(len(saved), 4)
        self.assertTrue(all(w[16] == 1 for w in saved))
        self.assertTrue(all(w[16] == 0 for w in self.light_writes()[:4]))

    def test_breathe_accepts_one_color_or_one_per_light(self):
        dev = device.G560()
        dev.set_breathe((1, 2, 3), 3000, 50)
        same = self.light_writes()
        self.assertEqual(len(same), 4)
        self.assertTrue(all(w[6:9] == bytes([1, 2, 3]) for w in same))
        self.writes.clear()
        dev.invalidate()
        dev.set_breathe([(1, 0, 0), (0, 2, 0), (0, 0, 3), (4, 4, 4)], 3000, 50)
        self.assertEqual([w[6:9] for w in self.light_writes()], [b"\x01\x00\x00", b"\x00\x02\x00", b"\x00\x00\x03", b"\x04\x04\x04"])

    def test_busy_speakers_are_retried(self):
        import errno
        calls = []

        def flaky(fd, data):
            calls.append(data)
            if len(calls) == 2:
                raise OSError(errno.EPROTO, "Protocol error")
            return self.fake.write(fd, data)

        device.os.write = flaky
        dev = device.G560()
        dev.open()
        calls.clear()
        dev.set_static([(1, 1, 1)] * 4)  # must not raise
        self.assertEqual(len(calls), 5)
        self.assertEqual(calls[1], calls[2])  # same report sent again

    def test_persistent_protocol_error_is_reported(self):
        import errno

        def broken(fd, data):
            raise OSError(errno.EPROTO, "Protocol error")

        dev = device.G560()
        dev.open()
        device.os.write = broken
        with self.assertRaises(device.DeviceError):
            dev.set_off()

    def test_missing_device(self):
        device.find_hidraw = lambda: None
        with self.assertRaises(device.NoDevice):
            device.G560().set_off()

    def test_permission_error(self):
        def deny(path, flags):
            raise PermissionError()
        device.os.open = deny
        with self.assertRaises(device.NoPermission):
            device.G560().set_off()


if __name__ == "__main__":
    unittest.main()
