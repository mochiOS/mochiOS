#![no_std]
#![no_main]

// The native ARM64 console is intentionally unavailable. The runner checks
// the executed pass/fail symbol in QEMU's instruction trace.
#[path = "../../../core/crates/abi/src/domain.rs"]
mod domain;
use core::arch::asm;
use domain::{BOOT_CONNECTION, HEADER, Header};

#[inline(never)]
#[unsafe(no_mangle)]
pub extern "C" fn probe_pass() -> ! {
    loop {
        unsafe { asm!("yield") }
    }
}

#[inline(never)]
#[unsafe(no_mangle)]
pub extern "C" fn probe_fail() -> ! {
    loop {
        unsafe { asm!("nop") }
    }
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    probe_fail()
}

fn run() -> Option<()> {
    let mut endpoint = BOOT_CONNECTION;
    unsafe { asm!("svc #0", in("x8") 628u64, inout("x0") endpoint) }
    let mut generation = 0;
    let mut id = 0;
    let mut call = |op: u64, arg: u64, payload: &mut [u8], expected: i32| -> Option<u64> {
        id += 1;
        let mut input = [0u8; HEADER + 512];
        let mut output = [0u8; HEADER + 512];
        let length = HEADER + payload.len();
        Header {
            generation,
            request: id,
            status: 0,
            operation: op,
            argument: arg,
        }
        .write(&mut input[..length])?;
        input[HEADER..length].copy_from_slice(payload);
        let mut count = endpoint;
        unsafe {
            asm!("svc #0", in("x8") 588u64, inout("x0") count, in("x1") input.as_ptr(), in("x2") length,
                 in("x3") output.as_mut_ptr(), in("x4") length)
        }
        if count as u32 as usize != length {
            return None;
        }
        let reply = Header::read(&output[..length])?;
        if reply.request != id
            || reply.operation != op
            || reply.status != expected
            || reply.generation == 0
            || (generation != 0 && reply.generation != generation)
        {
            return None;
        }
        generation = reply.generation;
        payload.copy_from_slice(&output[HEADER..length]);
        Some(reply.argument)
    };
    if call(0, 0, &mut [], 0)? < 512 {
        return None;
    }
    let system = call(1, 0, &mut [], 0)? as u32;
    let data = call(6, 0, &mut [], 0)?;
    if system == 0 || data < 2 {
        return None;
    }
    let mut sector = [0; 512];
    call(2, 0, &mut sector, 0)?;
    let (marker, first, writable) = match env!("MCX_SLOT") {
        "legacy" => (b"MCX-TEST", 2048, 10240),
        "A" => (b"SYSTEM-A", 6144, 24576),
        "B" => (b"SYSTEM-B", 16384, 24576),
        _ => return None,
    };
    if &sector[..8] != marker
        || call(7, 0, &mut [], 0)? != first
        || call(8, 0, &mut [], 0)? != writable
    {
        return None;
    }
    call(2, u64::from(system - 1), &mut sector, 0)?;
    call(2, u64::from(system), &mut sector, -22)?;
    call(2, 0, &mut [], -22)?;
    let boundaries = [(0, 0x5a), (data - 1, 0xa5)];
    for (index, pattern) in boundaries {
        sector.fill(pattern);
        call(4, index, &mut sector, 0)?;
        call(5, 0, &mut [], 0)?;
    }
    for (index, pattern) in boundaries {
        sector.fill(0);
        call(3, index, &mut sector, 0)?;
        if sector != [pattern; 512] {
            return None;
        }
    }
    call(4, data, &mut sector, -22)?;
    call(20, 0, &mut sector, -38)?;
    Some(())
}

#[unsafe(no_mangle)]
pub extern "C" fn _start() -> ! {
    if run().is_some() {
        probe_pass()
    } else {
        probe_fail()
    }
}
