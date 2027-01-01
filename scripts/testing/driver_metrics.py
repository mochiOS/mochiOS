"""Driver VM の起動記録と、同じ負荷で採取した実機試験を別々に集計する。"""
import argparse
import hashlib
import json
import re
from pathlib import Path


def serial_events(lines):
    scenario = None
    rate = None
    cutoff_rate = None
    for line in lines:
        # 再検査の TSC 周波数は直前の遮断記録からだけ取得する。
        review_rate, cutoff_rate = cutoff_rate, None
        if line.startswith("Testing "):
            scenario = line.strip().split(maxsplit=1)[1]
            rate = None
        if line.startswith(("[mBoot] starting independent hypervisor", "[mBoot] UEFI SecureBoot=")):
            rate = None
        if line.startswith("[mBoot] isolated NVMe TSC kHz="):
            rate = int(line.split("=")[-1])
        if not line.startswith("[mBoot] "):
            continue

        values = {key: int(value) for key, value in re.findall(r"([\w/]+)=(\d+)", line)}
        if line.startswith("[mBoot] isolated NVMe exits="):
            # EOI にはハイパーコールと MSR 書き込みが含まれ、実割り込み数とは異なる。
            yield dict(scenario=scenario, event="driver", **values,
                       elapsed_ms=values["ticks"] / rate if rate else None)
        elif line.startswith("[mBoot] PCI shutdown ticks/ms="):
            clock = values["ticks/ms"]
            if not clock or not values["irq"] <= values["dma"] <= values["shared"]:
                raise ValueError("invalid shutdown timing")
            yield dict(scenario=scenario, event="shutdown", **values,
                       **{k + "_ms": values[k] / clock for k in ("irq", "dma", "shared")})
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


def positive(value):
    return type(value) is int and value > 0


def percentile(samples, percent):
    ordered = sorted(samples)
    return ordered[(len(ordered) * percent - 1) // 100]


COUNTERS = ("cpu_ns", "peak_rss_bytes", "vmexits", "interrupts", "copied_bytes", "revocation_ns")
CONDITIONS = ("machine", "device", "firmware", "kernel", "workload", "affinity",
              "cpus", "queues", "depth", "block_bytes", "warmup_s", "duration_s", "trials")


def summarize(data):
    rows = data["samples"]
    conditions = data["conditions"]
    if len(rows) != conditions["trials"]:
        raise ValueError("incomplete trial set")

    result = {}
    for key in COUNTERS:
        values = [row.get(key) for row in rows]
        if any(v is not None and (type(v) is not int or v < 0) for v in values):
            raise ValueError(key)
        result[key] = None if None in values else percentile(values, 50)

    if data["phase"] == "io":
        rates = []
        for row in rows:
            times = row["latency_ns"]
            if not times or not all(map(positive, times)) or not positive(row["elapsed_ns"]):
                raise ValueError("invalid I/O samples")
            rates.append(len(times) * conditions["block_bytes"] * 1e9 / row["elapsed_ns"])
        result["bytes_per_s"] = percentile(rates, 50)

    if data["phase"] != "revocation":
        times = [v for row in rows for v in row["latency_ns"]]
        if not all(row["latency_ns"] for row in rows) or not all(map(positive, times)):
            raise ValueError("missing operation times")
        result.update({f"p{q}_ns": percentile(times, q) for q in (50, 99)})
    elif result["revocation_ns"] is None:
        raise ValueError("missing revocation times")
    return result


def compare(native, guest):
    if (native["mode"], guest["mode"]) != ("native", "driver-vm"):
        raise ValueError("expected native Linux and Driver VM")
    if native["phase"] != guest["phase"] or native["phase"] not in ("io", "renewal", "revocation"):
        raise ValueError("different measurement phases")
    conditions = native["conditions"]
    if conditions != guest["conditions"] or any(not conditions.get(k) for k in CONDITIONS):
        raise ValueError("incomplete or different conditions")
    for key in ("cpus", "queues", "depth", "block_bytes", "warmup_s", "duration_s", "trials"):
        if not positive(conditions[key]):
            raise ValueError(key)
    baseline, test = summarize(native), summarize(guest)
    ratios = {k: test[k] / v if v and test[k] is not None else None for k, v in baseline.items()}
    return dict(conditions=conditions, phase=native["phase"], native=baseline,
                driver_vm=test, vm_over_native=ratios)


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
