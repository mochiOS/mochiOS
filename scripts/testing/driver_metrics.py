"""Driver VM の起動記録と、同じ負荷で採取した実機試験を別々に集計する。"""
import argparse
import hashlib
import json
import re
from pathlib import Path


BOOT_MARKERS = ("[mBoot] starting independent hypervisor", "[mBoot] UEFI SecureBoot=")
ACTIVE_NVME = re.compile(r"\[mBoot\] isolated NVMe ([0-9a-f]{4}) active for Driver (\d+) queue IRQ 0x[0-9a-f]+")


def queue_counts(lines):
    queues = {}
    owners = {}
    for line in lines:
        if line.startswith("NVMe interrupt "):
            match = re.fullmatch(r"NVMe interrupt requester=([0-9a-f]{4}) index=([01]) count=([1-9][0-9]*)", line.strip())
            if not match:
                raise ValueError("invalid NVMe interrupt count")
            device, index, count = match.groups()
            queue = ("admin", "io")[int(index)]
            counts = queues.setdefault(device, {})
            if queue in counts:
                raise ValueError("duplicate NVMe queue")
            counts[queue] = int(count)
            continue

        owner = ACTIVE_NVME.fullmatch(line.strip())
        if owner:
            device, driver = owner[1], int(owner[2])
            if driver in owners or device in owners.values():
                raise ValueError("duplicate NVMe assignment")
            owners[driver] = device

    if set(owners.values()) != queues.keys() or any(len(q) != 2 for q in queues.values()):
        raise ValueError("incomplete NVMe queue evidence")
    return {driver: dict(requester=device, **queues[device]) for driver, device in owners.items()}


def trial_events(batch, complete):
    # 同じ試験の変換回数とシリアル記録だけを結合する。
    if not any(line.startswith("NVMe interrupt ") for line in batch):
        yield from boot_events(batch)
        return
    if not complete:
        raise ValueError("unfinished NVMe test")

    counts = queue_counts(batch)
    events = list(boot_events(batch))
    for event in events:
        if event["event"] != "driver":
            continue
        driver = event.get("driver")
        if driver not in counts:
            raise ValueError("missing NVMe driver assignment")
        event["irq_remaps"] = counts.pop(driver)
    if counts:
        raise ValueError("missing NVMe driver counters")
    yield from events


def serial_events(lines):
    batch = []
    scenario = None
    for line in lines:
        if line.startswith(("Testing ", *BOOT_MARKERS)):
            yield from trial_events(batch, False)
            if line.startswith("Testing "):
                scenario = line
            batch = [scenario] if scenario else []
            continue
        if line.strip() == "test-device-io: PASS":
            yield from trial_events(batch, True)
            batch = []
            scenario = None
            continue
        batch.append(line)
    yield from trial_events(batch, False)


def renewal_event(lines):
    samples = []
    summary = None
    for line in lines:
        if not line.startswith("[mBoot] renewal"):
            continue
        if summary:
            raise ValueError("repeated renewal report")
        row = re.fullmatch(r"\[mBoot\] renewal serial=(\d+) elapsed=(\d+) ipm=(\d+)", line.strip())
        if row:
            serial, elapsed, ipm = map(int, row.groups())
            if serial != len(samples) + 1 or not 0 < ipm <= elapsed:
                raise ValueError("invalid renewal sample")
            samples.append(dict(serial=serial, elapsed=elapsed, ipm=ipm))
            continue
        summary = re.fullmatch(r"\[mBoot\] renewals ticks/ms=(\d+) accepted=(\d+) saved=(\d+)", line.strip())
        if not summary:
            raise ValueError("invalid renewal report")

    if not samples and not summary:
        return None
    if not summary:
        raise ValueError("missing renewal totals")
    rate, accepted, saved = map(int, summary.groups())
    if not rate or not saved or saved != len(samples) or saved != min(accepted, 32):
        raise ValueError("inconsistent renewal totals")

    # 上限を超えた試験では先頭の標本を全期間の分布として扱わない。
    result = dict(event="renewals", accepted=accepted, saved=saved, samples=samples,
                  complete=accepted == saved, **{"ticks/ms": rate})
    for key in ("elapsed", "ipm"):
        times = sorted(sample[key] for sample in samples)
        for q in (50, 99):
            result[f"{key}_p{q}_ms"] = percentile(times, q) / rate if result["complete"] else None
    return result


def boot_events(lines):
    scenario = None
    rate = None
    cutoff_rate = None
    devices = {}
    nvme = False
    detached = None
    renewals = renewal_event(lines)
    for line in lines:
        # 再検査の TSC 周波数は直前の遮断記録からだけ取得する。
        review_rate, cutoff_rate = cutoff_rate, None
        if line.startswith("Testing "):
            scenario = line.strip().split(maxsplit=1)[1]
            rate = None
        if line.startswith("[mBoot] isolated NVMe TSC kHz="):
            rate = int(line.split("=")[-1])
        if not line.startswith("[mBoot] "):
            continue

        if owner := ACTIVE_NVME.fullmatch(line.strip()):
            nvme = True
            devices[owner[1]] = int(owner[2])
        elif line.startswith("[mBoot] PCI DMA detached before reset: ") and devices:
            if int(line.split()[-1]) != len(devices) or detached is not None:
                raise ValueError("inconsistent NVMe shutdown group")
            detached = devices.copy()
        elif line.startswith("[mBoot] PCI requester ") and " retired until reboot;" in line:
            devices.pop(line.split()[3], None)

        values = {key: int(value) for key, value in re.findall(r"([\w/]+)=(\d+)", line)}
        if line.startswith("[mBoot] isolated NVMe exits="):
            # EOI にはハイパーコールと MSR 書き込みが含まれ、実割り込み数とは異なる。
            yield dict(scenario=scenario, event="driver", **values,
                       elapsed_ms=values["ticks"] / rate if rate else None)
        elif line.startswith("[mBoot] PCI shutdown ticks/ms="):
            if not re.fullmatch(r"\[mBoot\] PCI shutdown ticks/ms=[1-9][0-9]* start=[1-9][0-9]* "
                                r"irq=[0-9]+ dma=[0-9]+ shared=[0-9]+", line.strip()):
                raise ValueError("invalid shutdown counters")
            clock = values["ticks/ms"]
            if not values["irq"] <= values["dma"] <= values["shared"]:
                raise ValueError("invalid shutdown timing")
            event = dict(scenario=scenario, event="shutdown", **values,
                         irq_ms=values["irq"] / clock, dma_ms=values["dma"] / clock)
            if not nvme:
                event["shared_ms"] = values["shared"] / clock
            else:
                # NVMe は表示・入力の共有領域を持たない。障害時はリセット待ちも含み得る。
                if not detached or devices:
                    raise ValueError("incomplete NVMe retirement")
                event["nvme_drivers"] = detached
                event["post_dma_ms"] = (values["shared"] - values["dma"]) / clock
                detached = None
            yield event
        elif line.startswith(("[mBoot] cutoff ticks/ms=", "[mBoot] denied cutoff ticks/ms=")):
            denied = line.startswith("[mBoot] denied")
            stages = ("dma", "shared") if denied else ("detection", "dma", "shared")
            cutoff_rate = values.get("ticks/ms")
            if not cutoff_rate or any(stage not in values for stage in stages):
                raise ValueError("incomplete lease cutoff")
            # PCI shutdown の累積値と違い、各段階は直前の段階からの差分。
            yield dict(scenario=scenario, event="denied" if denied else "expiry", **values,
                       **{key + "_ms": values[key] / cutoff_rate for key in stages},
                       elapsed_ms=sum(values[key] for key in stages) / cutoff_rate)
        elif line.startswith("[mBoot] review timer="):
            mode = re.match(r"\[mBoot\] review timer=(\S+) ", line)
            durations = ("total", "longest", "last")
            if (not mode or not values.get("dispatches") or "period" not in values
                    or any(key not in values for key in durations)
                    or not values["last"] <= values["longest"] <= values["total"]
                    or values["total"] > values["longest"] * values["dispatches"]):
                raise ValueError("invalid review timing")
            yield dict(scenario=scenario, event="last_review", timer=mode[1], **values,
                       **{"ticks/ms": review_rate},
                       **{key + "_ms": values[key] / review_rate if review_rate else None
                          for key in durations})
    if renewals:
        yield dict(scenario=scenario, **renewals)


def positive(value):
    return type(value) is int and value > 0


def percentile(ordered, percent):
    return ordered[(len(ordered) * percent - 1) // 100]


COUNTERS = ("cpu_ns", "peak_rss_bytes", "vmexits", "interrupts", "copied_bytes")
LABELS = ("machine", "device", "firmware", "kernel", "workload", "affinity")
COUNTS = ("cpus", "queues", "depth", "block_bytes", "warmup_s", "duration_s", "trials")


def validate_conditions(conditions):
    for key in LABELS:
        value = conditions.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(key)
    for key in COUNTS:
        if not positive(conditions.get(key)):
            raise ValueError(key)


def summarize(data):
    rows = data["samples"]
    conditions = data["conditions"]
    if len(rows) != conditions["trials"]:
        raise ValueError("incomplete trial set")

    reasons = data.get("unavailable", {})
    if not isinstance(reasons, dict) or reasons.keys() - set(COUNTERS):
        raise ValueError("invalid missing counter reasons")

    result = {}
    for key in COUNTERS:
        values = [row.get(key) for row in rows]
        if any(v is not None and (type(v) is not int or v < 0) for v in values):
            raise ValueError(key)
        if None in values:
            reason = reasons.get(key)
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"missing counter reason: {key}")
            result[key] = None
        elif key in reasons:
            raise ValueError(f"counter already measured: {key}")
        else:
            result[key] = percentile(sorted(values), 50)

    times = []
    rates = []
    for row in rows:
        if data["phase"] == "revocation":
            elapsed = row.get("revocation_ns")
            if not positive(elapsed):
                raise ValueError("missing revocation times")
            times.append(elapsed)
            continue

        samples = row.get("latency_ns")
        if not isinstance(samples, list) or not samples or not all(map(positive, samples)):
            raise ValueError("missing operation times")
        times.extend(samples)

        if data["phase"] == "io":
            elapsed = row.get("elapsed_ns")
            if not positive(elapsed) or elapsed < conditions["duration_s"] * 10**9:
                raise ValueError("incomplete I/O interval")
            rates.append(len(samples) * conditions["block_bytes"] * 1e9 / elapsed)

    if rates:
        result["bytes_per_s"] = percentile(sorted(rates), 50)

    times.sort()
    result["operations"] = len(times)
    result["revocation_ns"] = percentile(times, 50) if data["phase"] == "revocation" else None
    result.update({f"p{q}_ns": percentile(times, q) for q in (50, 99)})
    return result


def compare(native, guest):
    if (native["mode"], guest["mode"]) != ("native", "driver-vm"):
        raise ValueError("expected native Linux and Driver VM")
    if native["phase"] != guest["phase"] or native["phase"] not in ("io", "renewal", "revocation"):
        raise ValueError("different measurement phases")
    conditions = native["conditions"]
    validate_conditions(conditions)
    validate_conditions(guest["conditions"])
    if conditions != guest["conditions"]:
        raise ValueError("different conditions")

    report = dict(conditions=conditions, phase=native["phase"])
    unsupported = {}
    for key, data in (("native", native), ("driver_vm", guest)):
        status = data.get("status", "measured")
        if status == "unsupported":
            reason = data.get("reason")
            if not isinstance(reason, str) or not reason.strip() or data.get("samples", []) != []:
                raise ValueError("expected unsupported reason without samples")
            unsupported[key] = reason
        elif status == "measured":
            report[key] = summarize(data)
            if data.get("unavailable"):
                report.setdefault("unavailable", {})[key] = data["unavailable"]
        else:
            raise ValueError("unknown measurement status")

    if unsupported:
        return dict(report, unsupported=unsupported, vm_over_native=None)

    baseline, test = report["native"], report["driver_vm"]
    ratios = {k: test[k] / v if v and test[k] is not None else None for k, v in baseline.items()}
    return dict(report, vm_over_native=ratios)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("guest", type=Path, nargs="?")
    args = parser.parse_args()
    files = {"source": args.source.read_bytes()}
    if args.guest:
        files["guest"] = args.guest.read_bytes()
        report = compare(json.loads(files["source"]), json.loads(files["guest"]))
    else:
        events = list(serial_events(files["source"].decode(errors="replace").splitlines()))
        if not events:
            parser.error("no mBoot counters")
        report = dict(events=events)

    report["sha256"] = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    args.output.mkdir(parents=True, exist_ok=False)
    for key, content in files.items():
        (args.output / (key + ".raw")).write_bytes(content)
    (args.output / "summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
