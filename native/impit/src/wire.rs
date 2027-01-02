//! One request and its answer per connection. All numbers are little-endian.
//!
//! Request: the key, `u32` length of the description, `u64` length of the body, the description as
//! JSON ([`Call`]) and the body.
//!
//! Answer: the byte [`ANSWER`] or [`FAILURE`], a [`Fault`] or 0, `u16` status, `u32` length of the
//! headers, `u64` length of the body or, in a failure, of what was seen of it. Then the header lines,
//! each with CRLF at its end, and the body as the server sent it. A failure has neither, and before the
//! headers its status is 0.

use serde::Deserialize;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};

use crate::KEY_LEN;

pub const ANSWER: u8 = 1;
pub const FAILURE: u8 = 2;

const MAX_CALL: u32 = 4 << 20;
const MAX_BODY: u64 = 1 << 30;

/// What to send, and how. BLOOD has checked the URL and the addresses.
#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Call {
    pub method: String,
    pub url: String,
    pub headers: Vec<(String, String)>,
    /// A name from `clients::fingerprint`, or none for impit without a browser.
    pub browser: Option<String>,
    /// For everything, with the wait for a turn. Zero means no limit.
    pub timeout_ms: u64,
    /// The most bytes of a body, compressed or not.
    pub max_bytes: u64,
    /// Nobody reads the body of an answer with one of these, so it can break or be of any size.
    pub skip_body: Vec<u16>,
    /// Where the host of the URL may be reached, as `ip:port`. Empty with a proxy.
    pub addresses: Vec<std::net::SocketAddr>,
    /// The same proxy, once for each of its addresses.
    pub proxies: Vec<String>,
}

/// Why a request failed. No text goes back, because those of impit can quote the login of a proxy.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Fault {
    /// The method, the URL or a header can't be sent.
    Invalid = 1,
    Connect = 2,
    /// The proxy refused, or can't be reached.
    Proxy = 3,
    Certificate = 4,
    Tls = 5,
    Timeout = 6,
    /// The connection broke before the answer.
    Lost = 7,
    /// The connection broke inside the body.
    Body = 8,
    Malformed = 9,
    TooLarge = 10,
}

#[derive(Debug, PartialEq, Eq)]
pub struct Failure {
    pub fault: Fault,
    pub status: u16,
    pub seen: u64,
}

impl From<Fault> for Failure {
    fn from(fault: Fault) -> Self {
        Failure { fault, status: 0, seen: 0 }
    }
}

pub struct Answer {
    pub status: u16,
    pub head: Vec<u8>,
    pub body: Vec<u8>,
}

/// `None` if the connection doesn't hold a request with the right key.
pub async fn read_call(stream: &mut (impl AsyncRead + Unpin), key: &[u8; KEY_LEN]) -> Option<(Call, Vec<u8>)> {
    let mut sent = [0; KEY_LEN];
    stream.read_exact(&mut sent).await.ok()?;
    // Looks at every byte, so that the time doesn't tell how many were right.
    if sent.iter().zip(key).fold(0, |all, (a, b)| all | (a ^ b)) != 0 {
        return None;
    }
    let call_len = stream.read_u32_le().await.ok()?;
    let body_len = stream.read_u64_le().await.ok()?;
    if call_len > MAX_CALL || body_len > MAX_BODY {
        return None;
    }
    let mut call = vec![0; call_len as usize];
    stream.read_exact(&mut call).await.ok()?;
    let mut body = vec![0; usize::try_from(body_len).ok()?];
    stream.read_exact(&mut body).await.ok()?;
    Some((serde_json::from_slice(&call).ok()?, body))
}

pub async fn write_result(stream: &mut (impl AsyncWrite + Unpin), result: Result<Answer, Failure>) -> std::io::Result<()> {
    let mut out = Vec::new();
    match result {
        Ok(answer) => {
            out.extend([ANSWER, 0]);
            out.extend(answer.status.to_le_bytes());
            out.extend((answer.head.len() as u32).to_le_bytes());
            out.extend((answer.body.len() as u64).to_le_bytes());
            out.extend(answer.head);
            out.extend(answer.body);
        }
        Err(failure) => {
            out.extend([FAILURE, failure.fault as u8]);
            out.extend(failure.status.to_le_bytes());
            out.extend(0u32.to_le_bytes());
            out.extend(failure.seen.to_le_bytes());
        }
    }
    stream.write_all(&out).await?;
    stream.shutdown().await
}
