//! Host integration only. All data is non-secret.
use cext::{Operation, Request, Response, Service, TestHost};
use mboot::protected::{Gate, Route};
use protected::{Context, Error, Handler, InitError, Transfer, Transport};
use protected_deck::{Deck, DeckClient};
use std::{
    cell::RefCell,
    sync::atomic::{AtomicUsize, Ordering},
};

unsafe extern "C" {
    fn start() -> bool;
    fn accept_call(ticket: u64, op: u32, bytes: *const u8, len: usize) -> u32;
    fn release_call(ticket: u64, bytes: *const u8, len: usize) -> bool;
    fn published(ticket: u64) -> bool;
}

static DRAWS: AtomicUsize = AtomicUsize::new(0);
struct Cards(u8);

#[protected::entry(Deck)]
fn open(_: &mut Context) -> Result<Cards, InitError> {
    Ok(Cards(52))
}

impl Deck for Cards {
    fn draw(&mut self) -> Option<u8> {
        DRAWS.fetch_add(1, Ordering::Relaxed);
        self.0 = self.0.checked_sub(1)?;
        Some(self.0)
    }
    fn remaining(&self) -> u8 {
        self.0
    }
}

const ROUTE: Route = Route {
    boot: 145,
    system: 1,
    monitor: 1,
    guest: 1,
    image: [7; 32],
};

type Exchange = Box<dyn FnMut(u32, &mut [u8]) -> Option<()>>;
fn boot() -> Exchange {
    let mut gate = Gate::new(ROUTE, 1, 100).unwrap();
    let mut guest = domain();
    // SAFETY: this executable runs a single serial client. C retains no buffers.
    assert!(unsafe { start() });
    Box::new(move |op, body| {
        gate.submit(4096, op, body)?;
        let ticket = gate.ticket();
        let input = gate.receive()?.to_vec();
        let mut output = vec![0; input.len()];
        guest
            .dispatch(
                &mut Context::new(0, None),
                op.into(),
                &input,
                &mut output,
                |_| {
                    gate.review().ok_or(Error::OutcomeUnknown)?;
                    let data = gate.frame();
                    let status =
                        unsafe { accept_call(ticket, op, data.as_ptr(), data.len()) } as u16;
                    gate.decide(ticket, status).ok_or(Error::OutcomeUnknown)?;
                    Error::decode(status)?;
                    Ok(73)
                },
            )
            .ok()?;
        let approved = gate.reply(&output)?;
        if approved && !unsafe { release_call(ticket, gate.frame().as_ptr(), body.len()) } {
            return None;
        }
        gate.publish(ROUTE, ticket * 2 + 2, ticket, 4096, body)?;
        if approved && !unsafe { published(ticket) } {
            return None;
        }
        Some(())
    })
}

thread_local! {static BRIDGE: RefCell<Exchange> = RefCell::new(boot());}

#[cext::service(id = "org.example.gateway", version = 1)]
struct Adapter;
impl Service for Adapter {
    fn handle(&self, _: &cext::Context, req: Request<'_>) -> Result<Response, cext::Error> {
        if req.argument() != 0 {
            return Err(cext::Error::InvalidArgument);
        }
        BRIDGE
            .with_borrow_mut(|call| call(req.operation().code() as u32, req.payload()))
            .ok_or(cext::Error::Io)?;
        Ok(Response::value(0))
    }
}

struct Link(TestHost<Adapter>);
impl Transport for Link {
    fn maximum(&self) -> usize {
        4096
    }
    fn exchange(&mut self, op: u64, body: &mut [u8]) -> Result<(), Transfer> {
        self.0
            .call(Operation::new(op), 0, body)
            .map(|_| ())
            .map_err(|_| Transfer::Unknown)
    }
}

fn main() {
    let image = std::fs::read(std::env::args().nth(1).unwrap()).unwrap();
    assert!(mboot::image::native_code(&image).is_ok());
    protected::install(|_| Ok(Box::new(Link(TestHost::new())))).unwrap();
    let mut deck = DeckClient::open().unwrap();
    assert_eq!(deck.remaining(), Ok(52));
    assert_eq!(deck.draw(), Ok(Some(51)));
    assert_eq!(deck.draw(), Err(Error::LimitExceeded));
    assert_eq!(DRAWS.load(Ordering::Relaxed), 1);
    assert_eq!(deck.remaining(), Ok(51));
    assert_eq!(deck.remaining(), Err(Error::LimitExceeded));
    deck.close().unwrap();
    println!("PASS CEXT V1 + IPM + mBoot gate, one draw and two queries");
}
