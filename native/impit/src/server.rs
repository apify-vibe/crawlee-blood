//! Takes requests from BLOOD, see `wire`, and sends them with impit.

use std::net::Ipv4Addr;
use std::sync::Arc;
use std::time::Duration;

use impit::errors::ImpitError;
use impit::request::{ImpitBody, RequestOptions};
use reqwest::Response;
use tokio::io::{AsyncReadExt, AsyncWrite};
use tokio::net::{TcpListener, TcpStream};
use tokio::time::Instant;
use url::Url;

use crate::clients::{Client, Clients, Config};
use crate::relay::Relay;
use crate::turns::Turn;
use crate::wire::{read_call, write_end, write_head, write_part, write_result, Answer, Call, Failure, Fault};
use crate::KEY_LEN;

/// Stands for no limit. Also what the relay gives each address then.
const FOREVER: Duration = Duration::from_secs(u32::MAX as u64);
/// For telling BLOOD how a body in parts has ended.
const REPORT_LIMIT: Duration = Duration::from_millis(500);
/// For passing on a whole answer, from memory to the same machine.
const WHOLE_LIMIT: Duration = Duration::from_secs(30);

pub async fn listen(config: Config, key: [u8; KEY_LEN]) -> std::io::Result<u16> {
    let relay = Relay::listen(config.local_address).await?;
    let clients = Arc::new(Clients::new(config, relay));
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await?;
    let port = listener.local_addr()?.port();
    tokio::spawn(async move {
        loop {
            let Ok((stream, _)) = listener.accept().await else {
                tokio::time::sleep(Duration::from_millis(50)).await;
                continue;
            };
            let clients = clients.clone();
            tokio::spawn(async move {
                let _ = serve(stream, &clients, &key).await;
            });
        }
    });
    Ok(port)
}

async fn serve(mut stream: TcpStream, clients: &Clients, key: &[u8; KEY_LEN]) -> std::io::Result<()> {
    stream.set_nodelay(true)?;
    let Ok(Some((call, body))) = tokio::time::timeout(Duration::from_secs(30), read_call(&mut stream, key)).await else {
        return Ok(());
    };
    let (mut input, mut output) = stream.split();
    let mut rest = [0; 1];
    tokio::select! {
        written = async {
            if call.in_parts {
                pass_on(call, body, clients, &mut output).await
            } else {
                let result = exchange(call, body, clients).await;
                // BLOOD reads this at once, or it is stuck.
                tokio::time::timeout(WHOLE_LIMIT, write_result(&mut output, result)).await.unwrap_or(Ok(()))
            }
        } => written,
        // BLOOD sends nothing more, so it has given up and closed the connection.
        _ = input.read(&mut rest) => Ok(()),
    }
}

fn limit_of(call: &Call) -> Duration {
    if call.timeout_ms == 0 { FOREVER } else { Duration::from_millis(call.timeout_ms) }
}

/// The time limit holds for all of it, so a request that waits for its turn can't outlast it.
pub async fn exchange(call: Call, body: Vec<u8>, clients: &Clients) -> Result<Answer, Failure> {
    let limit = limit_of(&call);
    let answer = async {
        let response = try_routes(&call, &body, clients, limit).await?;
        receive(response, &call).await
    };
    tokio::time::timeout(limit, answer).await.unwrap_or_else(|_| Err(Fault::Timeout.into()))
}

/// The same for an answer in parts. The limit holds for the reader too: if it doesn't take the parts in time, the
/// connection ends in the middle of one.
async fn pass_on(call: Call, body: Vec<u8>, clients: &Clients, output: &mut (impl AsyncWrite + Unpin)) -> std::io::Result<()> {
    let deadline = Instant::now() + limit_of(&call);
    // A moment more, so that a server that is too slow still gets its error through.
    let passing = pass_parts(call, body, clients, output, deadline);
    tokio::time::timeout_at(deadline + REPORT_LIMIT, passing).await.unwrap_or(Ok(()))
}

/// Each part goes to BLOOD before the next one is read, so a slow reader slows the server down and nothing
/// piles up here.
async fn pass_parts(call: Call, body: Vec<u8>, clients: &Clients, output: &mut (impl AsyncWrite + Unpin), deadline: Instant) -> std::io::Result<()> {
    let limit = limit_of(&call);
    let opened = tokio::time::timeout_at(deadline, try_routes(&call, &body, clients, limit)).await;
    let mut response = match opened.unwrap_or_else(|_| Err(Fault::Timeout.into())) {
        Ok(response) => response,
        Err(failure) => return write_result(output, Err(failure)).await,
    };
    let status = response.status().as_u16();
    write_head(output, status, &head_of(&response)).await?;
    if call.skip_body.contains(&status) {
        return write_end(output, None).await;
    }
    // A body that says it's too long isn't started.
    if response.content_length().is_some_and(|length| length > call.max_bytes) {
        return write_end(output, Some(Fault::TooLarge)).await;
    }
    let mut seen = 0;
    loop {
        match tokio::time::timeout_at(deadline, response.chunk()).await {
            Ok(Ok(Some(part))) => {
                seen += part.len() as u64;
                if seen > call.max_bytes {
                    return write_end(output, Some(Fault::TooLarge)).await;
                }
                write_part(output, &part).await?;
            }
            Ok(Ok(None)) => return write_end(output, None).await,
            Ok(Err(_)) => return write_end(output, Some(Fault::Body)).await,
            Err(_) => return write_end(output, Some(Fault::Timeout)).await,
        }
    }
}

/// Sends the request once. With several addresses for a proxy the next one is tried only if the last
/// couldn't be reached, so nothing was sent to it.
async fn try_routes(
    call: &Call,
    body: &[u8],
    clients: &Clients,
    limit: Duration,
) -> Result<Response, Failure> {
    let url = Url::parse(&call.url).map_err(|_| Fault::Invalid)?;
    let is_https = url.scheme() == "https";
    let routes: Vec<Option<&String>> =
        if call.proxies.is_empty() { vec![None] } else { call.proxies.iter().map(Some).collect() };
    if (!is_https && url.scheme() != "http") || (call.proxies.is_empty() && call.addresses.is_empty()) {
        return Err(Fault::Invalid.into());
    }
    let mut last = Failure::from(Fault::Proxy);
    for route in routes {
        let key = match route {
            Some(proxy) => clients.proxy_key(&call.browser, is_https, call.ignore_tls_errors, proxy),
            None => clients.direct_key(&call.browser, is_https, &call.addresses, limit),
        };
        let (client, turn) = clients.open(key).await?;
        let way = match route {
            None => Way::Direct,
            Some(proxy) if proxy.starts_with("https:") => Way::HttpsProxy { is_tunnel: is_https },
            Some(_) => Way::Proxy,
        };
        match send(&client, turn, call, body, way).await {
            Ok(response) => return Ok(response),
            Err((failure, true)) => last = failure,
            Err((failure, false)) => return Err(failure),
        }
    }
    Err(last)
}

/// How a request gets to the page's server.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Way {
    Direct,
    Proxy,
    HttpsProxy { is_tunnel: bool },
}

/// An error says whether another address of the proxy may be tried.
async fn send(client: &Client, turn: Option<Turn>, call: &Call, body: &[u8], way: Way) -> Result<Response, (Failure, bool)> {
    let url = call.url.clone();
    let body = (!body.is_empty()).then(|| ImpitBody::from(body.to_vec()));
    // `exchange` sets the time limit.
    let options = Some(RequestOptions { headers: call.headers.clone(), timeout: Some(None), ..Default::default() });
    let impit = &client.impit;
    let result = match call.method.as_str() {
        "GET" => impit.get(url, body, options).await,
        "HEAD" => impit.head(url, body, options).await,
        "POST" => impit.post(url, body, options).await,
        "PUT" => impit.put(url, body, options).await,
        "PATCH" => impit.patch(url, body, options).await,
        "DELETE" => impit.delete(url, body, options).await,
        "OPTIONS" => impit.options(url, body, options).await,
        _ => return Err((Fault::Invalid.into(), false)),
    };
    // The headers are in, so h2 doesn't need the variables any more.
    drop(turn);
    result.map_err(|error| {
        let (fault, is_unreachable) = classify(&error, way);
        (fault.into(), is_unreachable && way != Way::Direct)
    })
}

fn head_of(response: &Response) -> Vec<u8> {
    let mut head = Vec::new();
    for (name, value) in response.headers() {
        head.extend(name.as_str().as_bytes());
        head.extend(b": ");
        head.extend(value.as_bytes());
        head.extend(b"\r\n");
    }
    head
}

/// Nothing unpacks the body, see the hook in `clients.rs`. BLOOD does that, after it has looked at the status.
async fn receive(mut response: Response, call: &Call) -> Result<Answer, Failure> {
    let status = response.status().as_u16();
    let head = head_of(&response);
    let mut body: Vec<u8> = Vec::new();
    if call.skip_body.contains(&status) {
        return Ok(Answer { status, head, body });
    }
    loop {
        match response.chunk().await {
            Ok(Some(chunk)) => {
                let seen = body.len() as u64 + chunk.len() as u64;
                if seen > call.max_bytes {
                    return Err(Failure { fault: Fault::TooLarge, status, seen });
                }
                body.extend(chunk);
            }
            Ok(None) => return Ok(Answer { status, head, body }),
            Err(_) => return Err(Failure { fault: Fault::Body, status, seen: body.len() as u64 }),
        }
    }
}

/// impit keeps the cause of most errors only as text, with the names that rustls, hyper and hyper-util use.
/// The second value says whether the connection was never made.
fn classify(error: &ImpitError, way: Way) -> (Fault, bool) {
    // quinn has only the message of the second one. The server's own reason for closing is in `ConnectionClosed`.
    const CERTIFICATE: &str = "InvalidCertificate";
    const QUIC_CERTIFICATE: &str = "reason: \"invalid peer certificate: ";
    const TLS: [&str; 7] = [
        "AlertReceived", "PeerIncompatible", "PeerMisbehaved", "InvalidMessage", "InappropriateMessage",
        "InappropriateHandshakeMessage", "DecryptError",
    ];
    let unreachable = if way == Way::Direct { Fault::Connect } else { Fault::Proxy };
    match error {
        ImpitError::TimeoutException(_) | ImpitError::ReadTimeout | ImpitError::WriteTimeout | ImpitError::PoolTimeout => {
            (Fault::Timeout, false)
        }
        ImpitError::ProxyTunnelError(_) | ImpitError::ProxyAuthRequired => (Fault::Proxy, false),
        ImpitError::ConnectTimeout | ImpitError::NetworkError => (unreachable, true),
        ImpitError::ProxyError(_)
        | ImpitError::InvalidURL
        | ImpitError::InvalidMethod(_)
        | ImpitError::InvalidHeaderName(_)
        | ImpitError::InvalidHeaderValue(_)
        | ImpitError::UrlParsingError(_)
        | ImpitError::UrlMissingHostnameError(_)
        | ImpitError::UrlProtocolError(_) => (Fault::Invalid, false),
        ImpitError::ConnectError(detail) | ImpitError::ReqwestError(detail) => {
            let certificate = detail.find(CERTIFICATE).or_else(|| detail.find(QUIC_CERTIFICATE));
            let tls = certificate.or_else(|| TLS.iter().filter_map(|name| detail.find(name)).min());
            let is_tls_of_proxy = match way {
                Way::Direct | Way::Proxy => false,
                // The page has no TLS.
                Way::HttpsProxy { is_tunnel: false } => true,
                // `TunnelError::ConnectFailed` of hyper-util holds what went wrong before CONNECT, so also the
                // handshake with the proxy. The one with the page comes later and isn't in it. Text from a
                // certificate could only follow the name of the TLS error.
                Way::HttpsProxy { is_tunnel: true } => detail.find("ConnectFailed(").is_some_and(|at| Some(at) < tls),
            };
            if tls.is_some() && is_tls_of_proxy {
                (Fault::Proxy, false)
            } else if certificate.is_some() {
                (Fault::Certificate, false)
            } else if tls.is_some() {
                (Fault::Tls, false)
            } else if matches!(error, ImpitError::ConnectError(_)) {
                // With TLS the other end was reached and may have hung up in the handshake.
                (unreachable, !detail.contains("UnexpectedEof"))
            } else if detail.contains("Parse(") {
                (Fault::Malformed, false)
            } else {
                (Fault::Lost, false)
            }
        }
        _ => (Fault::Lost, false),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::time::Instant;
    use tokio::io::AsyncWriteExt;

    #[test]
    fn errors_keep_their_meaning_and_lose_their_text() {
        let connect = |text: &str| ImpitError::ConnectError(text.to_owned());
        let refused = || connect("Custom { kind: Other, error: Error(ConnectionRefused) }");
        let bad_page = || connect("legacy::Error(Connect, Custom { kind: InvalidData, error: InvalidCertificate(UnknownIssuer) })");
        let bad_proxy = || connect("legacy::Error(Connect, ConnectFailed(Custom { error: InvalidCertificate(UnknownIssuer) }))");
        // The names in a certificate come from whoever made it.
        let liar = || connect("legacy::Error(Connect, InvalidCertificate(NotValidForNameContext { presented: [\"ConnectFailed(\"] }))");
        let (tunnel, forward) = (Way::HttpsProxy { is_tunnel: true }, Way::HttpsProxy { is_tunnel: false });
        let cases = [
            (refused(), Way::Direct, Fault::Connect),
            (refused(), Way::Proxy, Fault::Proxy),
            (refused(), tunnel, Fault::Proxy),
            (bad_page(), Way::Direct, Fault::Certificate),
            (bad_page(), Way::Proxy, Fault::Certificate),
            (bad_page(), tunnel, Fault::Certificate),
            (liar(), tunnel, Fault::Certificate),
            (bad_proxy(), tunnel, Fault::Proxy),
            (bad_page(), forward, Fault::Proxy),
            (connect("ConnectFailed(AlertReceived(HandshakeFailure))"), tunnel, Fault::Proxy),
            (connect("AlertReceived(HandshakeFailure)"), tunnel, Fault::Tls),
            (connect("AlertReceived(HandshakeFailure)"), Way::Direct, Fault::Tls),
            (ImpitError::ProxyTunnelError(Some(407)), Way::Proxy, Fault::Proxy),
            (ImpitError::ProxyError("http://user:secret@proxy".into()), Way::Proxy, Fault::Invalid),
            (ImpitError::ReqwestError("hyper::Error(Parse(Version))".into()), Way::Direct, Fault::Malformed),
            (ImpitError::RemoteProtocolError, Way::Proxy, Fault::Lost),
            (ImpitError::TimeoutException(None), Way::Direct, Fault::Timeout),
        ];
        for (error, way, fault) in cases {
            assert_eq!(classify(&error, way).0, fault, "{error:?} {way:?}");
        }
    }

    /// Takes connections and never answers.
    async fn silent() -> std::net::SocketAddr {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let address = listener.local_addr().unwrap();
        tokio::spawn(async move {
            let mut held = Vec::new();
            while let Ok((stream, _)) = listener.accept().await {
                held.push(stream);
            }
        });
        address
    }

    fn call(url: String, browser: &str, address: std::net::SocketAddr, timeout_ms: u64) -> Call {
        Call {
            method: "GET".into(),
            url,
            headers: Vec::new(),
            browser: Some(browser.into()),
            timeout_ms,
            max_bytes: 1000,
            skip_body: Vec::new(),
            in_parts: false,
            addresses: vec![address],
            proxies: Vec::new(),
            ignore_tls_errors: false,
        }
    }

    /// Answers every request with this body and keeps the connections open. Counts them too.
    async fn answering(body: &'static str) -> (std::net::SocketAddr, Arc<AtomicUsize>) {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await.unwrap();
        let address = listener.local_addr().unwrap();
        let count = Arc::new(AtomicUsize::new(0));
        let counter = count.clone();
        tokio::spawn(async move {
            while let Ok((mut stream, _)) = listener.accept().await {
                counter.fetch_add(1, Ordering::SeqCst);
                tokio::spawn(async move {
                    // Each of these short requests comes in one piece.
                    while stream.read(&mut [0; 4096]).await.is_ok_and(|size| size > 0) {
                        let reply = format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{body}", body.len());
                        let _ = stream.write_all(reply.as_bytes()).await;
                    }
                });
            }
        });
        (address, count)
    }

    /// Two lookups of one host can differ, such as after a change in DNS.
    #[tokio::test(flavor = "multi_thread")]
    async fn requests_keep_to_their_own_addresses() {
        let never = silent().await;
        let ((one, ones), (two, twos)) = (answering("one").await, answering("two").await);
        let relay = Relay::listen(None).await.unwrap();
        let clients = Arc::new(Clients::new(Config::default(), relay));
        let send = |addresses: &[std::net::SocketAddr], timeout_ms| {
            let clients = clients.clone();
            let mut call = call("http://shop.example/".into(), "chrome_142", addresses[0], timeout_ms);
            call.addresses = addresses.to_vec();
            async move {
                // The last connection needs a moment until others can use it.
                tokio::time::sleep(Duration::from_millis(30)).await;
                exchange(call, Vec::new(), &clients).await.map(|answer| answer.body)
            }
        };
        for holds_another in [false, true] {
            let held = holds_another.then(|| tokio::spawn(send(&[never], 5000)));
            tokio::time::sleep(Duration::from_millis(100)).await;
            // One after the other, while the connection to the last address is still open.
            for (address, body) in [(one, b"one"), (two, b"two"), (one, b"one"), (two, b"two")] {
                assert_eq!(send(&[address], 5000).await, Ok(body.to_vec()));
            }
            // And at the same time.
            let (a, b) = tokio::join!(send(&[one], 5000), send(&[two], 5000));
            assert_eq!((a, b), (Ok(b"one".to_vec()), Ok(b"two".to_vec())));
            if let Some(held) = held {
                assert!(!held.is_finished());
                held.abort();
            }
        }
        // The same address still means the same connection.
        assert_eq!((ones.load(Ordering::SeqCst), twos.load(Ordering::SeqCst)), (1, 1));
        // In any order, and with the first one that answers.
        let both = send(&[one, two], 5000).await;
        assert!(both.is_ok());
        assert_eq!(send(&[two, one], 5000).await, both);
        assert_eq!(ones.load(Ordering::SeqCst) + twos.load(Ordering::SeqCst), 3);
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn without_kept_clients_every_request_has_its_own_connection() {
        for (max_clients, connections) in [(1, 1), (0, 3)] {
            let (address, count) = answering("one").await;
            let config = Config { max_clients, ..Config::default() };
            let clients = Clients::new(config, Relay::listen(None).await.unwrap());
            for _ in 0..3 {
                let answer = exchange(call(format!("http://{address}/"), "chrome_142", address, 5000), Vec::new(), &clients).await;
                assert!(answer.is_ok());
                // The connection needs a moment until others can use it.
                tokio::time::sleep(Duration::from_millis(30)).await;
            }
            assert_eq!(count.load(Ordering::SeqCst), connections);
        }
    }

    /// A reader that stops takes no more than what fits in between, and a limit ends the body early.
    #[tokio::test(flavor = "multi_thread")]
    async fn a_body_in_parts_keeps_to_the_limits() {
        let (address, _) = answering("0123456789").await;
        let clients = Clients::new(Config::default(), Relay::listen(None).await.unwrap());
        for (max_bytes, end) in [(10, vec![10, 0, 0, 0].into_iter().chain(*b"0123456789").chain([0; 5]).collect::<Vec<u8>>()), (9, vec![0, 0, 0, 0, Fault::TooLarge as u8])] {
            let call = Call { in_parts: true, max_bytes, ..call(format!("http://{address}/"), "chrome_142", address, 5000) };
            let mut output = Vec::new();
            pass_on(call, Vec::new(), &clients, &mut output).await.unwrap();
            assert_eq!(output[0], crate::wire::ANSWER);
            assert!(output.ends_with(&end), "{output:?}");
        }
        let never = silent().await;
        let call = Call { in_parts: true, ..call(format!("http://{never}/"), "chrome_142", never, 150) };
        let mut output = Vec::new();
        pass_on(call, Vec::new(), &clients, &mut output).await.unwrap();
        assert_eq!(output[..2], [crate::wire::FAILURE, Fault::Timeout as u8]);
    }

    /// It stays connected, but reads nothing.
    #[tokio::test(flavor = "multi_thread")]
    async fn a_reader_that_stalls_ends_with_the_time_limit() {
        let (address, _) = answering(Box::leak("x".repeat(900).into_boxed_str())).await;
        let clients = Clients::new(Config::default(), Relay::listen(None).await.unwrap());
        // Too small for the head, and for the body after the head.
        for room in [16, 200] {
            let (mut output, _reader) = tokio::io::duplex(room);
            let call = Call { in_parts: true, ..call(format!("http://{address}/"), "chrome_142", address, 300) };
            let began = Instant::now();
            let passing = pass_on(call, Vec::new(), &clients, &mut output);
            let ended = tokio::time::timeout(Duration::from_secs(5), passing).await;
            assert!(ended.is_ok(), "room for {room}");
            assert!(began.elapsed() >= Duration::from_millis(300));
        }
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn the_wait_for_a_turn_counts_as_time_of_the_request() {
        let address = silent().await;
        let relay = Relay::listen(None).await.unwrap();
        let clients = Arc::new(Clients::new(Config::default(), relay));
        let held = clients.clone();
        // Without a limit this one would keep its turn for good.
        let slow = call(format!("https://{address}/"), "chrome_142", address, 0);
        let slow = tokio::spawn(async move { exchange(slow, Vec::new(), &held).await.is_ok() });
        tokio::time::sleep(Duration::from_millis(300)).await;
        for scheme in ["https", "http"] {
            let began = Instant::now();
            let late = call(format!("{scheme}://{address}/"), "firefox_144", address, 150);
            let failure = exchange(late, Vec::new(), &clients).await.err().expect("no answer");
            assert_eq!(failure.fault, Fault::Timeout);
            assert!(began.elapsed() < Duration::from_secs(2), "{scheme} took {:?}", began.elapsed());
        }
        slow.abort();
        let _ = slow.await;
    }
}
