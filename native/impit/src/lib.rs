//! impit as a native library for BLOOD.
//!
//! BLOOD calls two C functions. `crawlee_impit_start` starts a small server in this process and
//! `crawlee_impit_stop` ends it. Requests go to the server over a loopback socket, see `wire`. So
//! no C call blocks a worker of BLOOD, and no memory changes hands: the caller owns every buffer,
//! and nothing here keeps a pointer after a call returns.
//!
//! The server takes requests only with the key that `crawlee_impit_start` hands out, because other
//! programs on the machine can reach the port too.

mod clients;
#[cfg(all(test, feature = "http3-tests"))]
mod http3_tests;
mod relay;
mod server;
mod turns;
mod wire;

use std::collections::HashMap;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::{Mutex, MutexGuard, OnceLock};
use std::time::Duration;

const OK: i32 = 0;
const BAD_ARGUMENT: i32 = 1;
const BAD_CONFIG: i32 = 2;
const CANNOT_LISTEN: i32 = 3;
const UNKNOWN_HANDLE: i32 = 4;
const PANICKED: i32 = 5;
const NO_HTTP3: i32 = 6;

/// What a connection has to send first.
pub const KEY_LEN: usize = 32;

#[derive(Default)]
struct Servers {
    last: u64,
    running: HashMap<u64, tokio::runtime::Runtime>,
}

fn servers() -> MutexGuard<'static, Servers> {
    static SERVERS: OnceLock<Mutex<Servers>> = OnceLock::new();
    SERVERS.get_or_init(Mutex::default).lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Starts a server. `config` is JSON, see [`clients::Config`]. Writes the key, which has to be
/// [`KEY_LEN`] bytes long, the port and a handle for `crawlee_impit_stop`. Returns 0, or an error
/// code, and then writes nothing.
///
/// # Safety
///
/// `config` has to point to `config_len` readable bytes, `key` to `key_len` writable ones, and
/// `port` and `handle` to writable numbers. None of them may overlap.
#[no_mangle]
pub unsafe extern "C" fn crawlee_impit_start(
    config: *const u8,
    config_len: usize,
    key: *mut u8,
    key_len: usize,
    port: *mut u16,
    handle: *mut u64,
) -> i32 {
    if config.is_null() || key.is_null() || port.is_null() || handle.is_null() || key_len != KEY_LEN {
        return BAD_ARGUMENT;
    }
    // SAFETY: the caller promises that these bytes are readable. They are copied before the call ends.
    let config = unsafe { std::slice::from_raw_parts(config, config_len) };
    match catch_unwind(AssertUnwindSafe(|| start(config))) {
        Ok(Ok((new_key, new_port, new_handle))) => {
            // SAFETY: the pointers aren't null, and the caller promises that they are writable.
            unsafe {
                std::ptr::copy_nonoverlapping(new_key.as_ptr(), key, KEY_LEN);
                port.write(new_port);
                handle.write(new_handle);
            }
            OK
        }
        Ok(Err(code)) => code,
        Err(_) => PANICKED,
    }
}

/// Ends the server and every request it still works on. A second call with the same handle returns an
/// error code and does nothing.
#[no_mangle]
pub extern "C" fn crawlee_impit_stop(handle: u64) -> i32 {
    let ended = catch_unwind(|| {
        let Some(runtime) = servers().running.remove(&handle) else { return UNKNOWN_HANDLE };
        runtime.shutdown_timeout(Duration::from_secs(2));
        OK
    });
    ended.unwrap_or(PANICKED)
}

fn start(config: &[u8]) -> Result<([u8; KEY_LEN], u16, u64), i32> {
    // serde would also take a list for the fields of the struct.
    let object: serde_json::Map<String, serde_json::Value> = serde_json::from_slice(config).map_err(|_| BAD_CONFIG)?;
    let config: clients::Config = serde_json::from_value(object.into()).map_err(|_| BAD_CONFIG)?;
    config.check().map_err(|()| BAD_CONFIG)?;
    if config.http3 && !cfg!(feature = "http3") {
        return Err(NO_HTTP3);
    }
    let runtime = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .thread_name("crawlee-impit")
        .on_thread_start(block_sigpipe)
        .enable_all()
        .build()
        .map_err(|_| CANNOT_LISTEN)?;
    let key: [u8; KEY_LEN] = rand::random();
    let port = runtime.block_on(server::listen(config, key)).map_err(|_| CANNOT_LISTEN)?;
    let mut servers = servers();
    servers.last += 1;
    let handle = servers.last;
    servers.running.insert(handle, runtime);
    Ok((key, port, handle))
}

/// A connection that the other end has closed answers a write with SIGPIPE, which ends the process. Programs in
/// Rust ignore it, programs in BLOOD don't, and tokio's `writev` can't leave it out. Blocked on this thread, the
/// write returns an error instead. The rest of the program keeps its own setting.
fn block_sigpipe() {
    // SAFETY: `sigemptyset` fills the set before anything reads it, and a null pointer asks for no old mask.
    unsafe {
        let mut signals = std::mem::zeroed();
        libc::sigemptyset(&mut signals);
        libc::sigaddset(&mut signals, libc::SIGPIPE);
        libc::pthread_sigmask(libc::SIG_BLOCK, &signals, std::ptr::null_mut());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn blocks_sigpipe() -> bool {
        // SAFETY: with a null pointer for the new mask the call only writes the current one.
        unsafe {
            let mut signals = std::mem::zeroed();
            libc::pthread_sigmask(libc::SIG_BLOCK, std::ptr::null(), &mut signals);
            libc::sigismember(&signals, libc::SIGPIPE) == 1
        }
    }

    #[test]
    fn only_the_threads_of_the_library_block_sigpipe() {
        let (code, _, handle) = call("{}", &mut [0; KEY_LEN]);
        assert_eq!(code, OK);
        let inside = servers().running[&handle].handle().clone();
        assert!(inside.block_on(async {
            let worker = tokio::spawn(async { blocks_sigpipe() }).await.unwrap();
            worker && tokio::task::spawn_blocking(blocks_sigpipe).await.unwrap()
        }));
        assert!(!blocks_sigpipe());
        assert_eq!(crawlee_impit_stop(handle), OK);
    }

    fn call(config: &str, key: &mut [u8]) -> (i32, u16, u64) {
        let (mut port, mut handle) = (0, 0);
        // SAFETY: all pointers come from live Rust values.
        let code = unsafe {
            crawlee_impit_start(config.as_ptr(), config.len(), key.as_mut_ptr(), key.len(), &mut port, &mut handle)
        };
        (code, port, handle)
    }

    #[test]
    fn starts_and_stops_once() {
        let (mut one, mut two) = ([0; KEY_LEN], [0; KEY_LEN]);
        let (code, port, first) = call("{}", &mut one);
        assert!(code == OK && port != 0 && first != 0);
        let (code, other, second) = call("{}", &mut two);
        assert!(code == OK && other != port && second != first && one != two);
        assert_eq!(crawlee_impit_stop(first), OK);
        assert_eq!(crawlee_impit_stop(first), UNKNOWN_HANDLE);
        assert_eq!(crawlee_impit_stop(second), OK);
        assert_eq!(crawlee_impit_stop(0), UNKNOWN_HANDLE);
    }

    #[test]
    fn refuses_bad_arguments_and_writes_nothing() {
        let mut key = [7; KEY_LEN];
        for config in ["", "[]", "{\"browser\":\"netscape\"}", "{\"local_address\":\"here\"}", "{\"unknown\":1}"] {
            assert_eq!(call(config, &mut key), (BAD_CONFIG, 0, 0), "{config}");
        }
        assert_eq!(call("{}", &mut key[..16]), (BAD_ARGUMENT, 0, 0));
        assert_eq!(key, [7; KEY_LEN]);
        // SAFETY: null pointers are refused before anything is read.
        let code = unsafe {
            crawlee_impit_start(std::ptr::null(), 0, std::ptr::null_mut(), 0, std::ptr::null_mut(), std::ptr::null_mut())
        };
        assert_eq!(code, BAD_ARGUMENT);
    }
}
