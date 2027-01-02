//! The Crawlee Rust client of bench/public.py. Same arguments and lines as bench/blood/public.blood.
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail};
use async_trait::async_trait;
use crawlee::http_client::{
    HttpClient, HttpClientError, HttpRequest, HttpResponse, RedirectMode, SendOptions, default_client,
};
use crawlee::{BasicContext, HtmlContext, HtmlCrawler, HttpCrawlerOptions, Request, Services};
use serde_json::json;

/// Crawlee's own client, but a redirect is an error. It could lead to another site or to a page that robots.txt forbids.
struct OneHopClient(Arc<dyn HttpClient>);

#[async_trait]
impl HttpClient for OneHopClient {
    async fn send_request(&self, request: HttpRequest, options: &SendOptions) -> Result<HttpResponse, HttpClientError> {
        let options = SendOptions { redirect: RedirectMode::Error, ..options.clone() };
        self.0.send_request(request, &options).await
    }
}

/// One page at a time, so these always belong to the current one.
#[derive(Default)]
struct Pace {
    started: Option<Instant>,
    on_pages: Duration,
    refused: bool,
}

impl Pace {
    fn end(&mut self) {
        self.on_pages += self.started.map(|at| at.elapsed()).unwrap_or_default();
    }
}

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let origin = args.next().context("missing origin")?;
    let delay = Duration::from_millis(args.next().context("missing delay")?.parse()?);
    let pages: Vec<Request> = args
        .map(|path| {
            let mut request = Request::new(format!("{origin}{path}"));
            request.headers.insert("User-Agent".into(), "CrawleeBlood".into());
            request
        })
        .collect();

    let pace = Arc::new(Mutex::new(Pace::default()));
    let (before, handled, failed) = (pace.clone(), pace.clone(), pace.clone());
    let options = HttpCrawlerOptions { save_response_cookies: false, ..Default::default() }.pre_navigation_hook(
        move |ctx: BasicContext| {
            let pace = before.clone();
            async move {
                let (refused, last) = {
                    let pace = pace.lock().unwrap();
                    (pace.refused, pace.started)
                };
                if refused {
                    bail!("not requested, because the site has answered with status 429");
                }
                if let Some(last) = last {
                    tokio::time::sleep_until((last + delay).into()).await;
                }
                pace.lock().unwrap().started = Some(Instant::now());
                Ok(ctx)
            }
        },
    );

    let crawler = HtmlCrawler::builder_with_options(options)
        .http_client(Arc::new(OneHopClient(default_client())))
        .services(Services::in_memory())
        .min_concurrency(1)
        .max_concurrency(1)
        .initial_concurrency(1)
        .max_request_retries(0)
        .retry_on_blocked(false)
        // bench/public.py looks the rules up once for all clients.
        .respect_robots_txt_file(false)
        .request_handler(move |ctx: HtmlContext| {
            let pace = handled.clone();
            async move {
                let products = ctx.with_html(|doc| doc.select("article.product_pod").map(|found| found.len())).await??;
                pace.lock().unwrap().end();
                let (url, loaded, status) = (&ctx.request().url, ctx.url().as_str(), ctx.status().as_u16());
                println!("{}", json!({ "url": url, "loaded": loaded, "status": status, "products": products }));
                Ok(())
            }
        })
        .failed_request_handler(move |ctx: BasicContext, error: Arc<anyhow::Error>| {
            let pace = failed.clone();
            async move {
                let message: String = format!("{error:#}").chars().take(300).collect();
                let mut pace = pace.lock().unwrap();
                if !pace.refused {
                    pace.end();
                }
                // The port in an address can have these digits in it too.
                pace.refused |= message.split(|c: char| !c.is_alphanumeric()).any(|word| word == "429");
                println!("{}", json!({ "url": ctx.request().url, "error": message }));
                Ok(())
            }
        })
        .build()?;

    crawler.run(pages).await?;
    let on_pages = pace.lock().unwrap().on_pages;
    println!("{}", json!({ "pages_ms": on_pages.as_millis() as u64 }));
    Ok(())
}
