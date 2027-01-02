//! impit clients, and the browsers that they imitate.

use std::collections::HashMap;
use std::net::{IpAddr, SocketAddr};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use impit::fingerprint::database as browsers;
use impit::fingerprint::{BrowserFingerprint, Http2Fingerprint, KeyExchangeGroup};
use impit::impit::{ClientHook, Impit, RedirectBehavior};
use reqwest::dns::{Addrs, Name, Resolve, Resolving};
use serde::Deserialize;

use crate::relay::{Relay, Route};
use crate::turns::{self, Settings, Turn};
use crate::wire::Fault;

/// What holds for every request of a server. The same options as `ImpitTransport` in crawlee-rs.
#[derive(Debug, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Config {
    /// Imitates this browser for every request, whatever the session says.
    pub browser: Option<String>,
    pub ignore_tls_errors: bool,
    /// Lets impit try again without a browser if it can't connect with one.
    pub vanilla_fallback: bool,
    /// Leaves X25519MLKEM768 out of the ClientHello.
    pub classic_key_exchange: bool,
    /// How many clients to keep. Each has its own connections. With 0 every request gets a new one.
    pub max_clients: usize,
    pub local_address: Option<IpAddr>,
    /// Uses HTTP/3 once a server has offered it, but never through a proxy. Needs the feature `http3`.
    pub http3: bool,
    /// Sent with every request. The request's own headers win.
    pub headers: Vec<(String, String)>,
}

impl Default for Config {
    fn default() -> Self {
        Config {
            browser: None,
            ignore_tls_errors: false,
            vanilla_fallback: false,
            classic_key_exchange: false,
            max_clients: 256,
            local_address: None,
            http3: false,
            headers: Vec::new(),
        }
    }
}

impl Config {
    pub fn check(&self) -> Result<(), ()> {
        match &self.browser {
            Some(name) if fingerprint(name).is_none() => Err(()),
            _ => Ok(()),
        }
    }
}

pub fn fingerprint(name: &str) -> Option<BrowserFingerprint> {
    Some(match name {
        "chrome_100" => browsers::chrome_100::fingerprint(),
        "chrome_101" => browsers::chrome_101::fingerprint(),
        "chrome_104" => browsers::chrome_104::fingerprint(),
        "chrome_107" => browsers::chrome_107::fingerprint(),
        "chrome_110" => browsers::chrome_110::fingerprint(),
        "chrome_116" => browsers::chrome_116::fingerprint(),
        "chrome_124" => browsers::chrome_124::fingerprint(),
        "chrome_125" => browsers::chrome_125::fingerprint(),
        "chrome_131" => browsers::chrome_131::fingerprint(),
        "chrome_136" => browsers::chrome_136::fingerprint(),
        "chrome_142" => browsers::chrome_142::fingerprint(),
        "chrome_151" => browsers::chrome_151::fingerprint(),
        "chrome_155" => browsers::chrome_155::fingerprint(),
        "chrome_156" => browsers::chrome_156::fingerprint(),
        "chrome_157" => browsers::chrome_157::fingerprint(),
        "firefox_128" => browsers::firefox_128::fingerprint(),
        "firefox_133" => browsers::firefox_133::fingerprint(),
        "firefox_135" => browsers::firefox_135::fingerprint(),
        "firefox_144" => browsers::firefox_144::fingerprint(),
        "firefox_158" => browsers::firefox_158::fingerprint(),
        "safari_ios_18" => browsers::ios_18::fingerprint(),
        "okhttp_3" => browsers::okhttp3::fingerprint(),
        "okhttp_4" => browsers::okhttp4::fingerprint(),
        "okhttp_5" => browsers::okhttp5::fingerprint(),
        _ => return None,
    })
}

/// What impit puts into the environment for this browser, see `turns`. impit has this only inside
/// (`Http2Fingerprint::h2_settings_env` and `Impit::new`), and a test compares the two.
fn settings_of(http2: &Http2Fingerprint) -> Settings {
    let left_out = [
        (!http2.send_enable_push, "2"),
        (http2.max_frame_size.is_none(), "5"),
        (http2.max_header_list_size.is_none(), "6"),
    ];
    let left_out: Vec<&str> = left_out.into_iter().filter(|(is_left_out, _)| *is_left_out).map(|(_, id)| id).collect();
    let priorities = match http2.no_rfc7540_priorities {
        Some(true) => "1",
        Some(false) => "0",
        None => "",
    };
    let order = http2.pseudo_header_order.join(",");
    [(!order.is_empty()).then_some(order), Some(left_out.join(",")), Some(priorities.to_owned())]
}

/// Requests with the same key share connections.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Key {
    browser: Option<String>,
    is_https: bool,
    ignore_tls_errors: bool,
    way: Way,
}

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
enum Way {
    Proxy(String),
    /// Only these addresses, sorted, because DNS often gives the same ones in another order. A connection that is
    /// still open never serves a request whose lookup gave others.
    Direct { addresses: Vec<SocketAddr>, limit: Duration },
}

/// Answers every lookup with the addresses that BLOOD approved, so that a client without the relay reaches no
/// other. A host that is an address isn't looked up, and is then the only address that BLOOD approved.
struct Approved(Vec<SocketAddr>);

impl Resolve for Approved {
    fn resolve(&self, _: Name) -> Resolving {
        let addresses: Addrs = Box::new(self.0.clone().into_iter());
        Box::pin(std::future::ready(Ok(addresses)))
    }
}

/// What a request without a browser asks for. BLOOD unpacks these.
const ACCEPTED_CODINGS: &str = "gzip, deflate, br, zstd";

pub struct Client {
    pub impit: Impit<reqwest::cookie::Jar>,
    /// `None` for plain HTTP and without a browser. Such a client never speaks HTTP/2.
    settings: Option<Settings>,
    /// None with a proxy. It ends with the client.
    _route: Option<Route>,
}

#[derive(Default)]
struct Cache {
    /// Each with the time of its last use.
    clients: HashMap<Key, (Arc<Client>, u64)>,
    uses: u64,
}

pub struct Clients {
    config: Config,
    relay: Arc<Relay>,
    cache: Mutex<Cache>,
}

impl Clients {
    pub fn new(config: Config, relay: Arc<Relay>) -> Self {
        Clients { config, relay, cache: Mutex::default() }
    }

    fn key(&self, browser: &Option<String>, is_https: bool, ignore_tls_errors: bool, way: Way) -> Key {
        Key {
            browser: self.config.browser.clone().or_else(|| browser.clone()),
            is_https,
            ignore_tls_errors: self.config.ignore_tls_errors || ignore_tls_errors,
            way,
        }
    }

    pub fn proxy_key(&self, browser: &Option<String>, is_https: bool, ignore_tls_errors: bool, proxy: &str) -> Key {
        self.key(browser, is_https, ignore_tls_errors, Way::Proxy(proxy.to_owned()))
    }

    /// `limit` is for connecting to all the addresses together.
    pub fn direct_key(&self, browser: &Option<String>, is_https: bool, addresses: &[SocketAddr], limit: Duration) -> Key {
        let mut addresses = addresses.to_vec();
        addresses.sort();
        addresses.dedup();
        self.key(browser, is_https, false, Way::Direct { addresses, limit })
    }

    fn cached(&self, key: &Key) -> Option<Arc<Client>> {
        let mut cache = self.cache.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        cache.uses += 1;
        let now = cache.uses;
        let (client, used) = cache.clients.get_mut(key)?;
        *used = now;
        Some(client.clone())
    }

    fn keep(&self, key: Key, client: Arc<Client>) {
        if self.config.max_clients == 0 {
            return;
        }
        let mut cache = self.cache.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        cache.uses += 1;
        let now = cache.uses;
        cache.clients.insert(key, (client, now));
        if cache.clients.len() > self.config.max_clients {
            let oldest = cache.clients.iter().min_by_key(|(_, (_, used))| *used).map(|(key, _)| key.clone());
            oldest.and_then(|key| cache.clients.remove(&key));
        }
    }

    /// The client for this key, and the turn that an https request needs, see `turns`. Plain HTTP never
    /// waits here.
    pub async fn open(&self, key: Key) -> Result<(Arc<Client>, Option<Turn>), Fault> {
        if let Some(client) = self.cached(&key) {
            let turn = match &client.settings {
                Some(settings) => Some(turns::enter(settings.clone()).await),
                None => None,
            };
            return Ok((client, turn));
        }
        let fingerprint = match &key.browser {
            Some(name) => Some(fingerprint(name).ok_or(Fault::Invalid)?),
            None => None,
        };
        let settings = fingerprint.as_ref().filter(|_| key.is_https).map(|fingerprint| settings_of(&fingerprint.http2));
        // impit sets the variables when it builds a client with a browser. In its turn they have these values
        // already.
        let turn = match &settings {
            Some(settings) => Some(turns::enter(settings.clone()).await),
            None => None,
        };
        let client = Arc::new(self.build(&key, fingerprint, settings)?);
        self.keep(key, client.clone());
        Ok((client, turn))
    }

    fn build(&self, key: &Key, fingerprint: Option<BrowserFingerprint>, settings: Option<Settings>) -> Result<Client, Fault> {
        // The relay is a proxy for impit, and QUIC doesn't go through proxies.
        let approved = match &key.way {
            Way::Direct { addresses, .. } if self.config.http3 && key.is_https => Some(Arc::new(Approved(addresses.clone()))),
            _ => None,
        };
        let (proxy, route) = match &key.way {
            _ if approved.is_some() => (None, None),
            Way::Proxy(url) => (Some(url.clone()), None),
            Way::Direct { addresses, limit } => {
                let route = self.relay.route(addresses, *limit);
                (Some(route.url()), Some(route))
            }
        };
        let hook = ClientHook(Arc::new({
            let approved = approved.clone();
            move |client| {
                // BLOOD unpacks bodies itself. The headers stay those of the browser.
                let client = client.no_gzip().no_brotli().no_zstd().no_deflate();
                match &approved {
                    Some(approved) => client.dns_resolver(approved.clone()),
                    None => client,
                }
            }
        }));
        let mut headers = self.config.headers.clone();
        // BLOOD follows redirects and keeps the cookies. impit never takes a proxy from the environment: either one
        // is set here, or the client ignores the variables, which would turn HTTP/3 off too.
        let mut builder = Impit::<reqwest::cookie::Jar>::builder()
            .with_redirect(RedirectBehavior::ManualRedirect)
            .with_ignore_tls_errors(key.ignore_tls_errors)
            .with_fallback_to_vanilla(self.config.vanilla_fallback)
            .with_client_hook(hook);
        builder = match proxy {
            Some(proxy) => builder.with_proxy(proxy),
            None => builder.without_proxy_variables(),
        };
        #[cfg(feature = "http3")]
        if approved.is_some() {
            builder = builder.with_http3();
        }
        if let Some(mut fingerprint) = fingerprint {
            if key.is_https {
                if self.config.classic_key_exchange {
                    fingerprint.tls.key_exchange_groups.retain(|group| *group != KeyExchangeGroup::X25519MLKEM768);
                }
                builder = builder.with_fingerprint(fingerprint);
            } else {
                // Plain HTTP shows nothing of a browser but its headers. With the whole fingerprint impit would
                // change the variables under the https requests that run now. The first of two with the same
                // name wins, as in impit.
                headers.extend(fingerprint.headers);
            }
        } else {
            headers.push(("Accept-Encoding".into(), ACCEPTED_CODINGS.into()));
        }
        // Without a proxy the relay uses the address.
        if let (Some(address), None) = (self.config.local_address, &route) {
            builder = builder.with_local_address(address.to_string()).map_err(|_| Fault::Invalid)?;
        }
        let impit = builder.with_headers(headers).build().map_err(|_| Fault::Invalid)?;
        Ok(Client { impit, settings, _route: route })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NAMES: [&str; 24] = [
        "chrome_100", "chrome_101", "chrome_104", "chrome_107", "chrome_110", "chrome_116", "chrome_124", "chrome_125",
        "chrome_131", "chrome_136", "chrome_142", "chrome_151", "chrome_155", "chrome_156", "chrome_157", "firefox_128",
        "firefox_133", "firefox_135", "firefox_144", "firefox_158", "safari_ios_18", "okhttp_3", "okhttp_4", "okhttp_5",
    ];

    /// Chrome and Firefox differ, so a turn with the wrong values would show.
    #[tokio::test]
    async fn the_settings_are_those_that_impit_sets() {
        let mut seen = Vec::new();
        for name in NAMES {
            let fingerprint = fingerprint(name).expect(name);
            let expected = settings_of(&fingerprint.http2);
            // Clears what the last browser left.
            let _turn = turns::enter([None, None, None]).await;
            let client = Impit::<reqwest::cookie::Jar>::builder().with_fingerprint(fingerprint).build();
            assert!(client.is_ok(), "{name}");
            assert_eq!(turns::read(), expected, "{name}");
            seen.push(expected);
        }
        assert_ne!(seen[10], seen[17]);
    }

    #[tokio::test]
    async fn plain_http_neither_waits_nor_touches_the_settings() {
        let relay = Relay::listen(None).await.unwrap();
        let clients = Clients::new(Config::default(), relay);
        let firefox = settings_of(&fingerprint("firefox_144").unwrap().http2);
        let turn = turns::enter(firefox.clone()).await;
        let key = |is_https| clients.proxy_key(&Some("chrome_142".into()), is_https, false, "http://127.0.0.1:1");
        let short = std::time::Duration::from_millis(200);
        // A new client and then the same again.
        for _ in 0..2 {
            let (_, none) = tokio::time::timeout(short, clients.open(key(false))).await.expect("no wait").unwrap();
            assert!(none.is_none());
            assert_eq!(turns::read(), firefox);
        }
        assert!(tokio::time::timeout(short, clients.open(key(true))).await.is_err(), "https waits for its turn");
        assert_eq!(turns::read(), firefox);
        drop(turn);
        let (_, own) = clients.open(key(true)).await.unwrap();
        assert!(own.is_some());
    }

    #[tokio::test]
    async fn proxy_tls_bypass_clients_stay_isolated() {
        let relay = Relay::listen(None).await.unwrap();
        let clients = Clients::new(Config::default(), relay);
        let verified = clients.proxy_key(&None, true, false, "http://127.0.0.1:1");
        let bypassed = clients.proxy_key(&None, true, true, "http://127.0.0.1:1");
        assert_ne!(verified, bypassed);
        let (first, _) = clients.open(verified).await.unwrap();
        let (second, _) = clients.open(bypassed).await.unwrap();
        assert!(!Arc::ptr_eq(&first, &second));
    }
}
