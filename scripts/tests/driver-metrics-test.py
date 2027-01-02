#!/usr/bin/env python3
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from testing.driver_metrics import compare, serial_events


class DriverMetricsTest(unittest.TestCase):
    def setUp(self):
        self.native = {
            "mode": "native", "phase": "io",
            "conditions": dict(machine="fixture", device="unit", firmware="a", kernel="b",
                               workload="read", affinity="0", cpus=1, queues=1, depth=1,
                               block_bytes=4096, warmup_s=5, duration_s=1, trials=1),
            "unavailable": dict(peak_rss_bytes="未採取", vmexits="未採取",
                                interrupts="未採取", copied_bytes="未採取"),
            "samples": [dict(elapsed_ns=10**9, latency_ns=list(range(1, 101)), cpu_ns=1)],
        }
        self.vm = copy.deepcopy(self.native)
        self.vm["mode"] = "driver-vm"

    def test_units_and_missing_counters(self):
        self.vm["samples"][0]["cpu_ns"] = 2
        report = compare(self.native, self.vm)
        self.assertEqual(report["native"]["p50_ns"], 50)
        self.assertEqual(report["native"]["p99_ns"], 99)
        self.assertEqual(report["native"]["bytes_per_s"], 409600)
        self.assertEqual(report["vm_over_native"]["cpu_ns"], 2)
        self.assertIsNone(report["vm_over_native"]["interrupts"])

    def test_unsupported_configuration(self):
        self.vm.update(status="unsupported", reason="single queue only")
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)
        del self.vm["samples"]
        report = compare(self.native, self.vm)
        self.assertEqual(report["unsupported"]["driver_vm"], "single queue only")
        self.assertNotIn("driver_vm", report)
        self.assertIsNone(report["vm_over_native"])
        self.assertEqual(report["native"]["p50_ns"], 50)
        self.vm["reason"] = " "
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)

    def test_unavailable_counter(self):
        self.native["unavailable"]["vmexits"] = "native Linux"
        report = compare(self.native, self.vm)
        self.assertEqual(report["unavailable"]["native"], self.native["unavailable"])
        self.native["unavailable"]["cpu_ns"] = "unknown"
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)

    def test_missing_counter_needs_a_reason(self):
        for reason in (None, "", "  "):
            self.vm["unavailable"]["interrupts"] = reason
            with self.assertRaisesRegex(ValueError, "interrupts"):
                compare(self.native, self.vm)
        del self.vm["unavailable"]["interrupts"]
        with self.assertRaisesRegex(ValueError, "interrupts"):
            compare(self.native, self.vm)
        self.vm["samples"][0]["interrupts"] = 0
        self.assertEqual(compare(self.native, self.vm)["driver_vm"]["interrupts"], 0)

    def test_conditions(self):
        for key in self.vm["conditions"]:
            with self.subTest(key=key):
                self.vm["conditions"][key] = None
                with self.assertRaises(ValueError):
                    compare(self.native, self.vm)
                self.vm["conditions"][key] = self.native["conditions"][key]

    def test_condition_types(self):
        for value in (True, 1.0):
            self.vm["conditions"]["queues"] = value
            with self.assertRaises(ValueError):
                compare(self.native, self.vm)
        self.vm["conditions"]["queues"] = 1
        for value in ("  ", 1):
            for data in (self.native, self.vm):
                data["conditions"]["device"] = value
            with self.assertRaises(ValueError):
                compare(self.native, self.vm)

    def test_unequal_trial_sizes(self):
        for data in (self.native, self.vm):
            data["conditions"]["trials"] = 2
            data["samples"].append(dict(elapsed_ns=10**9, latency_ns=[300], cpu_ns=1))
        result = compare(self.native, self.vm)["driver_vm"]
        self.assertEqual(result["operations"], 101)
        self.assertEqual(result["p50_ns"], 51)
        self.assertEqual(result["p99_ns"], 100)
        self.assertEqual(result["bytes_per_s"], 4096)

    def test_short_io_trial(self):
        self.vm["samples"][0]["elapsed_ns"] -= 1
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)

    def test_partial_measurement(self):
        self.vm["samples"].clear()
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)

    def test_revocation(self):
        for data in (self.native, self.vm):
            data["phase"] = "revocation"
            data["conditions"]["trials"] = 3
            data["samples"] = [dict(revocation_ns=value, cpu_ns=1) for value in (22, 10, 70)]
        self.vm["samples"][2]["revocation_ns"] = 140
        report = compare(self.native, self.vm)
        self.assertNotIn("bytes_per_s", report["native"])
        self.assertEqual(report["native"]["revocation_ns"], 22)
        self.assertEqual(report["native"]["p50_ns"], 22)
        self.assertEqual(report["native"]["p99_ns"], 70)
        self.assertEqual(report["vm_over_native"]["p99_ns"], 2)
        self.vm["samples"][0].clear()
        with self.assertRaises(ValueError):
            compare(self.native, self.vm)

    def test_renewal_distribution(self):
        rows = [f"[mBoot] renewal serial={i} elapsed={i * 10} ipm={i}" for i in range(1, 33)]
        totals = "[mBoot] renewals ticks/ms=10 accepted=32 saved=32"
        event, = serial_events([*rows, totals])
        self.assertTrue(event["complete"])
        self.assertEqual(event["elapsed_p50_ms"], 16)
        self.assertEqual(event["elapsed_p99_ms"], 32)
        self.assertEqual(event["ipm_p99_ms"], 3.2)
        event, = serial_events([*rows, totals.replace("accepted=32", "accepted=33")])
        self.assertFalse(event["complete"])
        self.assertIsNone(event["ipm_p50_ms"])
        self.assertIsNone(event["elapsed_p99_ms"])
        self.assertEqual(event["samples"][-1]["elapsed"], 320)

    def test_invalid_renewal_evidence(self):
        row = "[mBoot] renewal serial=1 elapsed=10 ipm=7"
        totals = "[mBoot] renewals ticks/ms=10 accepted=1 saved=1"
        for lines in ([row], [totals], [row, row, totals], [row, totals, totals],
                      [row.replace("ipm=7", "ipm=11"), totals], [row, "Testing other", totals],
                      [row, totals.replace("ms=10", "ms=0")], [row, totals.replace("saved=1", "saved=2")]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                list(serial_events(lines))

    def test_lease_intervals_and_review(self):
        review = "[mBoot] review timer=apic period=700 dispatches=2 total=9 longest=6 last=3"
        events = list(serial_events([
            "[mBoot] PCI shutdown ticks/ms=10 start=42 irq=1 dma=3 shared=7",
            "[mBoot] cutoff ticks/ms=10 detection=2 dma=5 shared=4",
            review,
            "[mBoot] denied cutoff ticks/ms=20 dma=5 shared=4",
            "Testing next",
            review,
        ]))
        self.assertEqual([e["event"] for e in events],
                         ["shutdown", "expiry", "last_review", "denied", "last_review"])
        self.assertEqual(events[0]["shared_ms"], 0.7)
        self.assertEqual(events[1]["elapsed_ms"], 1.1)
        self.assertEqual(events[2]["total_ms"], 0.9)
        self.assertEqual(events[2]["longest_ms"], 0.6)
        self.assertEqual(events[3]["elapsed_ms"], 0.45)
        self.assertNotIn("detection_ms", events[3])
        self.assertIsNone(events[4]["total_ms"])

    def test_nvme_shutdown_excludes_released_peer_and_separates_reset_wait(self):
        lines = [
            "[mBoot] isolated NVMe 0028 active for Driver 6 queue IRQ 0x51",
            "[mBoot] isolated NVMe 0018 active for Driver 5 queue IRQ 0x53",
            "[mBoot] PCI requester 0028 retired until reboot; FLR Responsive",
            "[mBoot] PCI DMA detached before reset: 1",
            "[mBoot] PCI requester 0018 retired until reboot; FLR Responsive",
            "[mBoot] PCI shutdown ticks/ms=10 start=42 irq=1 dma=3 shared=1003",
        ]
        event, = serial_events(lines)
        self.assertEqual(event["nvme_drivers"], {"0018": 5})
        self.assertEqual(event["dma_ms"], 0.3)
        self.assertEqual(event["post_dma_ms"], 100)
        self.assertNotIn("shared_ms", event)
        for index in [2, 3, 4]:
            with self.assertRaises(ValueError):
                list(serial_events(lines[:index] + lines[index + 1:]))

    def test_invalid_shutdown_counters(self):
        for record in ("irq=-2 dma=3 shared=10", "irq=3 dma=1 shared=5",
                       "irq=1 dma=2 shared=3 dma=2", "irq=1 shared=4"):
            with self.assertRaises(ValueError):
                list(serial_events(["[mBoot] PCI shutdown ticks/ms=10 start=42 " + record]))

    def test_incomplete_lease_record(self):
        for line in ("[mBoot] cutoff ticks/ms=10 dma=5 shared=4",
                     "[mBoot] denied cutoff ticks/ms=0 dma=5 shared=4",
                     "[mBoot] review timer=apic period=7 dispatches=2 total=9 longest=3 last=1"):
            with self.assertRaises(ValueError):
                list(serial_events([line]))

    def test_queue_counts_follow_driver_assignment(self):
        events = list(serial_events([
            "Testing pair",
            "NVMe interrupt requester=0018 index=0 count=3",
            "NVMe interrupt requester=0018 index=1 count=9",
            "NVMe interrupt requester=0028 index=1 count=8",
            "NVMe interrupt requester=0028 index=0 count=7",
            "[mBoot] isolated NVMe 0028 active for Driver 6 queue IRQ 0x51",
            "[mBoot] isolated NVMe 0018 active for Driver 5 queue IRQ 0x53",
            "[mBoot] isolated NVMe exits=4 eoi=1 driver=6 ticks=1500",
            "[mBoot] isolated NVMe exits=3 eoi=2 driver=5 ticks=1500",
            "test-device-io: PASS",
            "[mBoot] isolated NVMe exits=3 eoi=2 driver=5 ticks=1500",
        ]))
        self.assertEqual(events[0]["irq_remaps"], dict(requester="0028", admin=7, io=8))
        self.assertEqual(events[1]["irq_remaps"], dict(requester="0018", admin=3, io=9))
        self.assertNotIn("irq_remaps", events[2])

    def test_incomplete_queue_evidence(self):
        admin = "NVMe interrupt requester=0018 index=0 count=3"
        io = "NVMe interrupt requester=0018 index=1 count=9"
        active = "[mBoot] isolated NVMe 0018 active for Driver 5 queue IRQ 0x51"
        exits = "[mBoot] isolated NVMe exits=3 eoi=2 driver=5 ticks=1500"
        for lines in ([admin], [admin, admin, io], [admin, io, active],
                      [admin, io, exits], [admin, io, "Testing next"],
                      [admin, io, "[mBoot] UEFI SecureBoot=1"],
                      [admin, io.replace("0018", "0028")], [admin, io, exits, exits]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                list(serial_events([*lines, active, exits, "test-device-io: PASS"]))
        with self.assertRaises(ValueError):
            list(serial_events([admin, io, active, exits]))

    def test_serial(self):
        events = list(serial_events([
            "Testing first",
            "[mBoot] isolated NVMe TSC kHz=1000",
            "[mBoot] isolated NVMe exits=3 eoi=2 driver=5 ticks=1500",
            "Testing second",
            "[mBoot] isolated NVMe exits=4 eoi=1 driver=6 ticks=1500",
            "[mBoot] PCI shutdown ticks/ms=10 start=42 irq=1 dma=3 shared=7",
        ]))
        self.assertEqual(events[0]["elapsed_ms"], 1.5)
        self.assertIsNone(events[1]["elapsed_ms"])
        self.assertEqual(events[2]["shared_ms"], 0.7)
        self.assertNotIn("interrupts", events[0])


if __name__ == "__main__":
    unittest.main()
