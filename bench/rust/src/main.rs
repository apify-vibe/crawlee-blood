use anyhow::{Context, Result, ensure};
use crawlee::{
    EnqueueLinksOptions, EnqueueStrategy, HtmlContext, HtmlCrawler, HttpCrawlerOptions, Services,
};

#[tokio::main]
async fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let start = args.next().context("missing start URL")?;
    let concurrency: usize = args.next().context("missing concurrency")?.parse()?;
    ensure!(matches!(concurrency, 1 | 4) && args.next().is_none(), "usage: crawl URL 1|4");

    let crawler = HtmlCrawler::builder_with_options(HttpCrawlerOptions {
        save_response_cookies: false,
        ..Default::default()
    })
    .services(Services::in_memory())
    .min_concurrency(concurrency)
    .max_concurrency(concurrency)
    .initial_concurrency(concurrency)
    .max_request_retries(0)
    .retry_on_blocked(false)
    .respect_robots_txt_file(false)
    .request_handler(|ctx: HtmlContext| async move {
        let (name, price) = ctx
            .with_html(|doc| -> Result<_> {
                let name = doc.select("h1")?.first().context("missing h1")?.text();
                let price = doc.select("span.price")?.first().context("missing price")?.text();
                Ok((name, price))
            })
            .await??;
        println!("{}\t{name}\t{price}", ctx.url().as_str());
        ctx.enqueue_links(
            EnqueueLinksOptions::new()
                .selector("a[href]")
                .strategy(EnqueueStrategy::SameHostname),
        )
        .await?;
        Ok(())
    })
    .build()?;

    let stats = crawler.run([start]).await?;
    ensure!(stats.requests_failed == 0, "{} failed requests", stats.requests_failed);
    Ok(())
}
