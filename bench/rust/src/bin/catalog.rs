//! Catalog benchmark. The launcher checks the origin and robots rules for all four clients.
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use async_trait::async_trait;
use crawlee::http_client::{
    HttpClient, HttpClientError, HttpRequest, HttpResponse, RedirectMode, SendOptions, default_client,
};
use crawlee::{BasicContext, HtmlContext, HtmlCrawler, HttpCrawlerOptions, Request, Services};
use serde_json::json;
use tokio::sync::{Mutex, watch};
use tokio::time::{Instant, sleep_until};

const USER_AGENT: &str = "CrawleeBlood/1.0 (+https://github.com/apify-vibe/crawlee-blood)";

struct CatalogClient {
    inner: Arc<dyn HttpClient>,
    delay: Duration,
    next_start: Mutex<Instant>,
    blocked: watch::Sender<bool>,
}

fn challenge(body: &[u8]) -> bool {
    let text = String::from_utf8_lossy(body).to_ascii_lowercase();
    ["captcha", "robot check", "verify you are human", "just a moment", "cf-chl-", "access denied"]
        .iter()
        .any(|marker| text.contains(marker))
}

#[async_trait]
impl HttpClient for CatalogClient {
    async fn send_request(&self, request: HttpRequest, options: &SendOptions) -> Result<HttpResponse, HttpClientError> {
        // Share one start clock across downloads. Check again after sleeping in case a worker saw a block.
        if !self.delay.is_zero() {
            let mut next = self.next_start.lock().await;
            if !*self.blocked.borrow() && *next > Instant::now() {
                sleep_until(*next).await;
            }
            *next = Instant::now() + self.delay;
        }
        if *self.blocked.borrow() {
            return Err(HttpClientError::Other("stopped after a block".into()));
        }
        let options = SendOptions { redirect: RedirectMode::Error, cookie_jar: None, ..options.clone() };
        let mut response = self.inner.send_request(request, &options).await?;
        // Check before Crawlee handles status codes. Even a 503 can carry a challenge.
        if matches!(response.status.as_u16(), 403 | 429) {
            self.blocked.send_replace(true);
            return Err(HttpClientError::Other("blocked by status".into()));
        }
        let bytes = response.body.bytes().await?;
        if challenge(&bytes) {
            self.blocked.send_replace(true);
            return Err(HttpClientError::Other("challenge page".into()));
        }
        response.body = bytes.into();
        Ok(response)
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    for name in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"] {
        ensure!(std::env::var_os(name).is_none_or(|value| value.is_empty()), "proxy settings are not allowed");
    }
    let mut args = std::env::args().skip(1);
    let origin = args.next().context("missing origin")?;
    let limit: usize = args.next().context("missing concurrency")?.parse()?;
    let delay = Duration::from_millis(args.next().context("missing delay")?.parse()?);
    ensure!(matches!(limit, 1 | 4) && args.len() > 0, "usage: catalog ORIGIN 1|4 DELAY_MS PATH...");
    let pages: Vec<Request> = args
        .map(|path| {
            let mut request = Request::new(format!("{origin}{path}"));
            request.headers.insert("User-Agent".into(), USER_AGENT.into());
            request
        })
        .collect();

    let (blocked, mut signal) = watch::channel(false);
    let failed = signal.clone();
    let options = HttpCrawlerOptions { save_response_cookies: false, ..Default::default() };
    let crawler = HtmlCrawler::builder_with_options(options)
        .http_client(Arc::new(CatalogClient {
            inner: default_client(),
            delay,
            next_start: Mutex::new(Instant::now()),
            blocked,
        }))
        .services(Services::in_memory())
        .min_concurrency(limit)
        .max_concurrency(limit)
        .initial_concurrency(limit)
        .max_request_retries(0)
        .retry_on_blocked(false)
        .respect_robots_txt_file(false)
        .request_handler(|ctx: HtmlContext| async move {
            if ctx.status().as_u16() != 200 {
                println!("{}", json!({ "url": ctx.request().url, "error": format!("HTTP {}", ctx.status().as_u16()) }));
                return Ok(());
            }
            let (title, heading) = ctx
                .with_html(|doc| -> Result<_> {
                    let title = doc.select("title")?.first().map(|el| el.text()).unwrap_or_default();
                    let heading = doc.select("h1")?.first().map(|el| el.text()).unwrap_or_default();
                    Ok((title, heading))
                })
                .await??;
            println!("{}", json!({
                "url": ctx.request().url, "loaded": ctx.url().as_str(), "status": ctx.status().as_u16(),
                "title": title, "heading": heading,
            }));
            Ok(())
        })
        .failed_request_handler(move |ctx: BasicContext, error: Arc<anyhow::Error>| {
            let stopped = *failed.borrow();
            async move {
                if !stopped {
                    let message: String = format!("{error:#}").chars().take(300).collect();
                    println!("{}", json!({ "url": ctx.request().url, "error": message }));
                }
                Ok(())
            }
        })
        .build()?;

    let run = crawler.run(pages);
    tokio::pin!(run);
    tokio::select! {
        result = &mut run => result?,
        _ = signal.changed() => {
            crawler.stop(Some("site blocked the client"));
            run.await?
        }
    };
    if *signal.borrow() {
        println!("{}", json!({ "blocked": true }));
    }
    Ok(())
}
