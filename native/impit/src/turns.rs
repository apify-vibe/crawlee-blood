//! Keeps the HTTP/2 fingerprints of different browsers apart.
//!
//! impit hands the order of the pseudo-headers and two of the SETTINGS to its fork of h2 in
//! environment variables, which belong to the whole process. h2 reads them while it opens a
//! connection and writes the headers of a request. Without more care a Firefox session gets the
//! values of a Chrome session that runs at the same time.
//!
//! So https requests take turns by these values: any number with the same values run together, others
//! wait until the headers of those answers are in. Waiting requests go in the order in which they came.
//! One that is cancelled, such as by its time limit, leaves the queue at once. Plain HTTP never comes
//! here, because it doesn't use HTTP/2.

use std::collections::VecDeque;
use std::sync::{Mutex, MutexGuard};

use tokio::sync::oneshot;

const NAMES: [&str; 3] = ["IMPIT_H2_PSEUDOHEADERS_ORDER", "IMPIT_H2_OMIT_SETTINGS", "IMPIT_H2_NO_RFC7540_PRIORITIES"];

/// The values of the variables, in the order of `NAMES`. `None` stands for no variable.
pub type Settings = [Option<String>; 3];

struct Waiting {
    id: u64,
    wanted: Settings,
    give: oneshot::Sender<Turn>,
}

struct State {
    active: usize,
    /// What the active requests need.
    current: Settings,
    waiting: VecDeque<Waiting>,
    last_id: u64,
}

static STATE: Mutex<State> =
    Mutex::new(State { active: 0, current: [None, None, None], waiting: VecDeque::new(), last_id: 0 });

fn state() -> MutexGuard<'static, State> {
    STATE.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl State {
    fn may_start(&self, wanted: &Settings) -> bool {
        self.active == 0 || self.current == *wanted
    }

    fn begin(&mut self, wanted: Settings) {
        if self.active == 0 {
            apply(&wanted);
            self.current = wanted;
        }
        self.active += 1;
    }

    /// Starts everyone in front who can go now.
    fn admit(&mut self) {
        while self.waiting.front().is_some_and(|first| self.may_start(&first.wanted)) {
            let Some(Waiting { wanted, give, .. }) = self.waiting.pop_front() else { return };
            self.begin(wanted);
            if let Err(turn) = give.send(Turn(())) {
                // Cancelled, but not out of the queue yet. Dropping the turn would take the lock again.
                self.active -= 1;
                std::mem::forget(turn);
            }
        }
    }
}

/// Ends when dropped.
#[derive(Debug)]
pub struct Turn(());

impl Drop for Turn {
    fn drop(&mut self) {
        let mut state = state();
        state.active -= 1;
        state.admit();
    }
}

/// A place in the queue. Dropped without a turn, it makes room for those behind it.
struct Place(u64);

impl Drop for Place {
    fn drop(&mut self) {
        let mut state = state();
        let before = state.waiting.len();
        state.waiting.retain(|waiting| waiting.id != self.0);
        if state.waiting.len() != before {
            state.admit();
        }
    }
}

/// Waits for a turn with these values.
pub async fn enter(wanted: Settings) -> Turn {
    let (_place, given) = {
        let mut state = state();
        if state.waiting.is_empty() && state.may_start(&wanted) {
            state.begin(wanted);
            return Turn(());
        }
        let (give, given) = oneshot::channel();
        state.last_id += 1;
        let id = state.last_id;
        state.waiting.push_back(Waiting { id, wanted, give });
        (Place(id), given)
    };
    given.await.expect("only a cancelled request leaves the queue without a turn")
}

/// Rust's own lock covers all readers in Rust, h2 among them.
fn apply(settings: &Settings) {
    for (name, value) in NAMES.iter().zip(settings) {
        match value {
            Some(value) => std::env::set_var(name, value),
            None => std::env::remove_var(name),
        }
    }
}

#[cfg(test)]
pub fn read() -> Settings {
    NAMES.map(|name| std::env::var(name).ok())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::future::Future;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;
    use std::time::Duration;

    fn settings(order: &str) -> Settings {
        [Some(order.to_owned()), None, None]
    }

    /// The active and the waiting ones. Two calls of `state` in one expression would wait for each other.
    fn counts() -> (usize, usize) {
        let state = state();
        (state.active, state.waiting.len())
    }

    async fn soon<T>(future: impl Future<Output = T>) -> T {
        tokio::time::timeout(Duration::from_secs(5), future).await.expect("a turn within 5 seconds")
    }

    async fn until_waiting(count: usize) {
        soon(async {
            while state().waiting.len() != count {
                tokio::time::sleep(Duration::from_millis(1)).await;
            }
        })
        .await;
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn nobody_sees_the_values_of_others() {
        let together = Arc::new(AtomicUsize::new(0));
        let most = Arc::new(AtomicUsize::new(0));
        let tasks: Vec<_> = (0..200)
            .map(|i| {
                let (together, most) = (together.clone(), most.clone());
                tokio::spawn(async move {
                    let wanted = settings(["m,a,s,p", "m,p,a,s", "m,s,a,p"][i % 7 % 3]);
                    // Some give up while they wait or right after they got their turn.
                    if i % 5 == 0 {
                        let _ = tokio::time::timeout(Duration::from_micros(i as u64 * 7), enter(wanted)).await;
                        return;
                    }
                    let _turn = enter(wanted.clone()).await;
                    most.fetch_max(together.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                    for _ in 0..3 {
                        assert_eq!(read(), wanted);
                        tokio::time::sleep(Duration::from_micros(200)).await;
                    }
                    together.fetch_sub(1, Ordering::SeqCst);
                })
            })
            .collect();
        for task in tasks {
            soon(task).await.unwrap();
        }
        assert!(most.load(Ordering::SeqCst) > 1, "requests with the same values run together");
        // Nobody kept a turn or a place.
        assert_eq!(counts(), (0, 0));
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn a_time_limit_ends_the_wait() {
        let first = soon(enter(settings("chrome"))).await;
        let late = tokio::time::timeout(Duration::from_millis(20), enter(settings("firefox"))).await;
        assert!(late.is_err());
        assert_eq!(counts(), (1, 0));
        // The values of the one that runs are still there.
        assert_eq!(read(), settings("chrome"));
        drop(first);
        drop(soon(enter(settings("firefox"))).await);
        assert_eq!(state().active, 0);
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn a_cancelled_request_makes_room_at_once() {
        let first = soon(enter(settings("chrome"))).await;
        let other = tokio::spawn(enter(settings("firefox")));
        until_waiting(1).await;
        // This one fits, but it came later, so it doesn't overtake.
        let same = tokio::spawn(enter(settings("chrome")));
        until_waiting(2).await;
        other.abort();
        // `first` still has its turn.
        let second = soon(same).await.unwrap();
        assert_eq!(counts(), (2, 0));
        assert_eq!(read(), settings("chrome"));
        drop((first, second));
        assert_eq!(state().active, 0);
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn those_who_wait_go_in_their_order() {
        let first = soon(enter(settings("chrome"))).await;
        let second = tokio::spawn(enter(settings("firefox")));
        until_waiting(1).await;
        let third = tokio::spawn(enter(settings("chrome")));
        until_waiting(2).await;
        drop(first);
        let second = soon(second).await.unwrap();
        assert_eq!(read(), settings("firefox"));
        until_waiting(1).await;
        drop(second);
        drop(soon(third).await.unwrap());
        assert_eq!(counts(), (0, 0));
    }
}
