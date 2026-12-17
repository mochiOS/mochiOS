<div align="center">

# mochiOS

##### This is an OS. Do not eat.

The computer, made personal again.

[Website](https://www.mochios.org) · [Developer](https://developer.mochios.org) · [Contribute](./contributing.md)

</div>

## Built differently.

mochiOS is an operating system built from the ground up with isolation, least privilege, and recoverability at its core.

Applications, services, and drivers are separated from one another and given only the capabilities they need.

A failure should stay where it happened.

## Made to feel like one system.

The kernel, system services, application framework, interface, and development tools are designed together as one cohesive system.

## Build

Building mochiOS requires x86-64 Ubuntu 24.04, Git, and sudo.

```sh
git clone https://github.com/mochiOS/mochiOS.git
cd mochiOS
bash scripts/dev/build-image.sh --install-host-tools
```

The resulting disk image is written to `out/images/system/disk.img`.

## Run

Start mochiOS in QEMU with KVM:

```sh
mmake run
```

Without KVM:

```sh
QEMU_ACCELERATOR=tcg mmake run
```

## Desktop Preview

Run the mochiOS desktop and standard applications on Linux without building or booting the OS image.

```sh
mmake ui
```

Press `Ctrl+Alt+G` to release the pointer.

## Status

mochiOS is under active development and is not yet intended for everyday use.

Unexpected failures or data loss may occur. Use a virtual machine or dedicated test machine.

## Contributing

mochiOS is open source and contributions are welcome.

Explore our repositories on [GitHub](https://github.com/mochiOS) and read [contributing.md](./contributing.md) before submitting changes.

<small>Copyright © 2026 mochiOS team.</small>