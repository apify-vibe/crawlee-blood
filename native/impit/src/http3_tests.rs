//! HTTP/3 against a server on loopback that speaks HTTP/1.1 over TCP and HTTP/3 over QUIC on the same port.

use std::net::{IpAddr, SocketAddr};
use std::sync::Arc;
use std::time::Duration;

use bytes::Bytes;
use quinn::crypto::rustls::QuicServerConfig;
use rustls::pki_types::PrivatePkcs8KeyDer;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use tokio_rustls::TlsAcceptor;

use crate::clients::{Clients, Config};
use crate::relay::Relay;
use crate::server::exchange;
use crate::wire::Call;

fn tls(protocol: &[u8]) -> rustls::ServerConfig {
    let made = rcgen::generate_simple_self_signed(vec!["shop.example".to_owned()]).unwrap();
    let key = PrivatePkcs8KeyDer::from(made.key_pair.serialize_der());
    let mut config = rustls::ServerConfig::builder_with_provider(Arc::new(rustls::crypto::aws_lc_rs::default_provider()))
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_no_client_auth()
        .with_single_cert(vec![made.cert.der().clone()], key.into())
        .unwrap();
    config.alpn_protocols = vec![protocol.to_vec()];
    config
}

/// Answers with its name and how it was asked. Over TCP it offers HTTP/3.
async fn serve(name: &'static str, ip: &str, port: u16) -> u16 {
    let ip: IpAddr = ip.parse().unwrap();
    let listener = TcpListener::bind((ip, port)).await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let acceptor = TlsAcceptor::from(Arc::new(tls(b"http/1.1")));
    tokio::spawn(async move {
        while let Ok((stream, _)) = listener.accept().await {
            let acceptor = acceptor.clone();
            tokio::spawn(async move {
                let Ok(mut stream) = acceptor.accept(stream).await else { return };
                // Each of these short requests comes in one piece.
                while stream.read(&mut [0; 4096]).await.is_ok_and(|size| size > 0) {
                    let body = format!("{name} over TCP");
                    let reply = format!(
                        "HTTP/1.1 200 OK\r\nAlt-Svc: h3=\":{port}\"\r\nContent-Length: {}\r\n\r\n{body}",
                        body.len()
                    );
                    if stream.write_all(reply.as_bytes()).await.is_err() {
                        return;
                    }
                }
            });
        }
    });
    let quic = quinn::ServerConfig::with_crypto(Arc::new(QuicServerConfig::try_from(tls(b"h3")).unwrap()));
    let endpoint = quinn::Endpoint::server(quic, SocketAddr::new(ip, port)).unwrap();
    tokio::spawn(async move {
        while let Some(incoming) = endpoint.accept().await {
            tokio::spawn(async move {
                let Ok(connection) = incoming.await else { return };
                let mut connection = h3::server::Connection::new(h3_quinn::Connection::new(connection)).await.unwrap();
                while let Ok(Some(resolver)) = connection.accept().await {
                    let (request, mut stream) = resolver.resolve_request().await.unwrap();
                    let agent = request.headers().get("user-agent").map_or("", |value| value.to_str().unwrap());
                    let browser = if agent.contains("Chrome/142.") { "Chrome 142" } else { "nobody" };
                    stream.send_response(http::Response::new(())).await.unwrap();
                    stream.send_data(Bytes::from(format!("{name} over QUIC to {browser}"))).await.unwrap();
                    stream.finish().await.unwrap();
                }
            });
        }
    });
    port
}

async fn ask(clients: &Clients, host: &str, address: SocketAddr) -> String {
    let call = Call {
        method: "GET".into(),
        url: format!("https://{host}:{}/", address.port()),
        headers: Vec::new(),
        browser: Some("chrome_142".into()),
        timeout_ms: 20_000,
        max_bytes: 1000,
        skip_body: Vec::new(),
        in_parts: false,
        addresses: vec![address],
        proxies: Vec::new(),
    };
    match exchange(call, Vec::new(), clients).await {
        Ok(answer) => String::from_utf8(answer.body).unwrap(),
        Err(failure) => format!("{:?}", failure.fault),
    }
}

async fn clients(http3: bool, ignore_tls_errors: bool) -> Clients {
    let config = Config { http3, ignore_tls_errors, ..Config::default() };
    Clients::new(config, Relay::listen(None).await.unwrap())
}

/// No system knows this host, so only the addresses of the call can lead to a server, on both ways.
#[tokio::test(flavor = "multi_thread")]
async fn http3_is_used_once_offered_and_keeps_to_the_approved_addresses() {
    let port = serve("one", "127.0.0.1", 0).await;
    assert_eq!(serve("two", "127.0.0.2", port).await, port);
    let (one, two) = (SocketAddr::from(([127, 0, 0, 1], port)), SocketAddr::from(([127, 0, 0, 2], port)));
    let with = clients(true, true).await;
    assert_eq!(ask(&with, "shop.example", one).await, "one over TCP");
    assert_eq!(ask(&with, "shop.example", one).await, "one over QUIC to Chrome 142");
    // Another lookup of the same host gave another address, while the connections to the first are open.
    assert_eq!(ask(&with, "shop.example", two).await, "two over TCP");
    assert_eq!(ask(&with, "shop.example", two).await, "two over QUIC to Chrome 142");
    assert_eq!(ask(&with, "shop.example", one).await, "one over QUIC to Chrome 142");
    // Off unless asked for.
    let without = clients(false, true).await;
    for _ in 0..3 {
        assert_eq!(ask(&without, "shop.example", one).await, "one over TCP");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn http3_still_checks_certificates() {
    let port = serve("one", "127.0.0.1", 0).await;
    let strict = clients(true, false).await;
    let address = SocketAddr::from(([127, 0, 0, 1], port));
    for _ in 0..2 {
        assert_eq!(ask(&strict, "shop.example", address).await, "Certificate");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}
