//! Where impit's direct connections go out.
//!
//! impit has no setting for name resolution. It would ask the system again, and could get another
//! address than the one that BLOOD checked. So it gets this SOCKS5 proxy on loopback. Every client has one
//! route, which is the addresses that BLOOD approved, and the relay connects it to nothing else, whatever
//! host it asks for. TLS runs through the relay unchanged, from impit to the page's server. Only clients of
//! this library know the password.

use std::collections::HashMap;
use std::io;
use std::net::{IpAddr, Ipv4Addr, SocketAddr};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Duration;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpSocket, TcpStream};

const SOCKS5: u8 = 5;
const WITH_LOGIN: u8 = 2;
const NOT_ALLOWED: u8 = 2;
const UNREACHABLE: u8 = 4;

struct Way {
    addresses: Vec<SocketAddr>,
    /// For each address.
    timeout: Duration,
}

pub struct Relay {
    port: u16,
    password: String,
    local_address: Option<IpAddr>,
    routes: Mutex<Routes>,
}

/// The way out of one client, for as long as this lives.
pub struct Route {
    id: u64,
    relay: Arc<Relay>,
}

impl Route {
    /// With `socks5h` impit doesn't look up the host.
    pub fn url(&self) -> String {
        format!("socks5h://{}:{}@127.0.0.1:{}", self.id, self.relay.password, self.relay.port)
    }
}

impl Drop for Route {
    fn drop(&mut self) {
        self.relay.routes().ways.remove(&self.id);
    }
}

#[derive(Default)]
struct Routes {
    last_id: u64,
    ways: HashMap<u64, Way>,
}

impl Relay {
    pub async fn listen(local_address: Option<IpAddr>) -> io::Result<Arc<Self>> {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).await?;
        let password = rand::random::<[u8; 32]>().iter().map(|byte| format!("{byte:02x}")).collect();
        let relay = Arc::new(Relay {
            port: listener.local_addr()?.port(),
            password,
            local_address,
            routes: Mutex::default(),
        });
        let serving = relay.clone();
        tokio::spawn(async move {
            loop {
                let Ok((stream, _)) = listener.accept().await else {
                    tokio::time::sleep(Duration::from_millis(50)).await;
                    continue;
                };
                let relay = serving.clone();
                tokio::spawn(async move {
                    let _ = relay.serve(stream).await;
                });
            }
        });
        Ok(relay)
    }

    fn routes(&self) -> MutexGuard<'_, Routes> {
        self.routes.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Tries the addresses in this order, within `limit` for all of them.
    pub fn route(self: &Arc<Self>, addresses: &[SocketAddr], limit: Duration) -> Route {
        let timeout = limit / u32::try_from(addresses.len().max(1)).unwrap_or(u32::MAX);
        let mut routes = self.routes();
        routes.last_id += 1;
        let id = routes.last_id;
        routes.ways.insert(id, Way { addresses: addresses.to_vec(), timeout });
        Route { id, relay: self.clone() }
    }

    async fn serve(&self, mut stream: TcpStream) -> io::Result<()> {
        stream.set_nodelay(true)?;
        let Some(id) = tokio::time::timeout(Duration::from_secs(10), self.greet(&mut stream)).await?? else {
            return Ok(());
        };
        let found = self.routes().ways.get(&id).map(|way| (way.addresses.clone(), way.timeout));
        let Some((addresses, timeout)) = found else { return reply(&mut stream, NOT_ALLOWED).await };
        for address in addresses {
            if let Ok(Ok(mut server)) = tokio::time::timeout(timeout, self.connect(address)).await {
                reply(&mut stream, 0).await?;
                tokio::io::copy_bidirectional(&mut stream, &mut server).await?;
                return Ok(());
            }
        }
        reply(&mut stream, UNREACHABLE).await
    }

    async fn connect(&self, address: SocketAddr) -> io::Result<TcpStream> {
        let socket = if address.is_ipv4() { TcpSocket::new_v4()? } else { TcpSocket::new_v6()? };
        if let Some(local) = self.local_address {
            socket.bind(SocketAddr::new(local, 0))?;
        }
        let stream = socket.connect(address).await?;
        stream.set_nodelay(true)?;
        Ok(stream)
    }

    /// Checks the login and returns whose it is. `None` for anyone else.
    async fn greet(&self, stream: &mut TcpStream) -> io::Result<Option<u64>> {
        if stream.read_u8().await? != SOCKS5 {
            return Ok(None);
        }
        let methods = read_counted(stream).await?;
        if !methods.contains(&WITH_LOGIN) {
            stream.write_all(&[SOCKS5, 0xff]).await?;
            return Ok(None);
        }
        stream.write_all(&[SOCKS5, WITH_LOGIN]).await?;
        stream.read_u8().await?;
        let client = String::from_utf8(read_counted(stream).await?).ok().and_then(|id| id.parse().ok());
        let password = read_counted(stream).await?;
        let Some(client) = client.filter(|_| same(&password, self.password.as_bytes())) else {
            stream.write_all(&[1, 1]).await?;
            return Ok(None);
        };
        stream.write_all(&[1, 0]).await?;
        let mut head = [0; 4];
        stream.read_exact(&mut head).await?;
        // The host and the port have to be read, but the route of the client counts.
        let host_len = match head[3] {
            1 => 4,
            4 => 16,
            3 => usize::from(stream.read_u8().await?),
            _ => return Ok(None),
        };
        stream.read_exact(&mut vec![0; host_len + 2]).await?;
        // Only connections, no listening and no UDP.
        Ok((head[1] == 1).then_some(client))
    }
}

async fn read_counted(stream: &mut TcpStream) -> io::Result<Vec<u8>> {
    let mut bytes = vec![0; usize::from(stream.read_u8().await?)];
    stream.read_exact(&mut bytes).await?;
    Ok(bytes)
}

fn same(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0, |all, (a, b)| all | (a ^ b)) == 0
}

async fn reply(stream: &mut TcpStream, code: u8) -> io::Result<()> {
    stream.write_all(&[SOCKS5, code, 0, 1, 0, 0, 0, 0, 0, 0]).await
}
