/*
 * Non-dumpable three-phase launcher and bounded-stderr runner for actors/browser-pages.
 *
 * Isolates APIFY_TOKEN and other parent credentials from Chromium even when
 * Chromium falls back to --no-sandbox inside a container boundary:
 *   1. Calls prctl(PR_SET_DUMPABLE, 0) immediately so /proc/<launcher>/environ
 *      and /proc/<launcher>/mem are owned by root:root (EACCES to UID 1000).
 *   2. Phase 1 (--get-input): runs actor-bin with inherited env to fetch and
 *      validate Actor input, then waits for it to exit before any browser starts.
 *   3. Phase 2 (--crawl): runs actor-bin (and Chromium in the same process group)
 *      with an explicit minimal environment containing zero APIFY_* credentials
 *      and a launcher-owned 0700 temp profile directory. Input and NDJSON rows
 *      travel over anonymous pipes (never disk).
 *   4. Phase 3 (--push-data): runs actor-bin with inherited env to push rendered
 *      rows to the Apify dataset after Chromium has completely exited.
 *   5. On SIGTERM/SIGINT: kills the active phase process group (including all
 *      Chromium descendants), reaps the phase, removes the temp profile tree,
 *      and exits 128 + sig.
 *
 * Helper mode:
 *   actor --run-bounded-stderr <stderr_path> <program> [args...]
 *   Spawns <program> in the same process group (with PR_SET_PDEATHSIG=SIGKILL),
 *   drains its stderr pipe continuously into a fixed 4 KiB circular ring buffer
 *   so disk and RAM stay strictly bounded, and writes a 1-byte truncation flag
 *   ('0' = complete, '1' = wrapped) plus the latest <= 4096 bytes to <stderr_path>.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

#define ACTOR_BIN "/usr/local/bin/actor-bin"
#define MAX_INPUT_BYTES (256U * 1024U)
#define MAX_ROWS_BYTES (64U * 1024U * 1024U)
#define STDERR_RING_CAP 4096U

static volatile sig_atomic_t got_signal = 0;

static void handle_signal(int sig) {
    got_signal = sig;
}

static bool set_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0) return false;
    return fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}

static void remove_tree(const char *path) {
    struct stat st;
    if (lstat(path, &st) != 0) return;
    if (S_ISDIR(st.st_mode)) {
        DIR *dir = opendir(path);
        if (dir) {
            struct dirent *ent;
            while ((ent = readdir(dir)) != NULL) {
                if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
                size_t len = strlen(path) + 1 + strlen(ent->d_name) + 1;
                char *child = malloc(len);
                if (!child) continue;
                snprintf(child, len, "%s/%s", path, ent->d_name);
                remove_tree(child);
                free(child);
            }
            closedir(dir);
        }
        rmdir(path);
    } else {
        unlink(path);
    }
}

static bool create_temp_profile(char *out, size_t out_cap) {
    unsigned int seed = (unsigned int)getpid() ^ (unsigned int)time(NULL);
    int rfd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    uint64_t rnd = 0;
    for (int attempt = 0; attempt < 32; attempt++) {
        if (rfd >= 0 && read(rfd, &rnd, sizeof(rnd)) == (ssize_t)sizeof(rnd)) {
            /* use urandom */
        } else {
            rnd = ((uint64_t)seed << 32) ^ (uint64_t)attempt ^ (uint64_t)(uintptr_t)out;
        }
        int n = snprintf(out, out_cap, "/tmp/crawlee-chromium-%ld-%016llx",
                         (long)getpid(), (unsigned long long)rnd);
        if (n < 0 || (size_t)n >= out_cap) {
            if (rfd >= 0) close(rfd);
            return false;
        }
        if (mkdir(out, 0700) == 0) {
            if (rfd >= 0) close(rfd);
            return true;
        }
        if (errno != EEXIST) {
            if (rfd >= 0) close(rfd);
            return false;
        }
    }
    if (rfd >= 0) close(rfd);
    return false;
}

static void flush_ring(int fd, const char *ring, size_t head, size_t len, bool wrapped) {
    if (fd < 0) return;
    char out[1 + STDERR_RING_CAP];
    out[0] = wrapped ? '1' : '0';
    if (wrapped) {
        size_t first = STDERR_RING_CAP - head;
        memcpy(out + 1, ring + head, first);
        memcpy(out + 1 + first, ring, head);
        len = STDERR_RING_CAP;
    } else if (len > 0) {
        memcpy(out + 1, ring, len);
    }
    if (ftruncate(fd, 0) != 0) return;
    size_t total = 1 + len;
    size_t off = 0;
    while (off < total) {
        ssize_t w = pwrite(fd, out + off, total - off, (off_t)off);
        if (w <= 0) {
            if (w < 0 && errno == EINTR) continue;
            break;
        }
        off += (size_t)w;
    }
}

static int run_bounded_stderr(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "Usage: %s --run-bounded-stderr <stderr_path> <program> [args...]\n", argv[0]);
        return 1;
    }
    const char *stderr_path = argv[2];
    const char *program = argv[3];

    int err_pipe[2];
    if (pipe2(err_pipe, O_CLOEXEC) != 0) {
        fprintf(stderr, "Could not create stderr pipe\n");
        return 1;
    }

    int out_fd = open(stderr_path, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (out_fd < 0) {
        close(err_pipe[0]);
        close(err_pipe[1]);
        fprintf(stderr, "Could not open stderr capture file\n");
        return 1;
    }

    pid_t pid = fork();
    if (pid < 0) {
        close(out_fd);
        close(err_pipe[0]);
        close(err_pipe[1]);
        return 1;
    }
    if (pid == 0) {
        /* If the wrapper is aborted/killed, ensure Chromium dies immediately too. */
        prctl(PR_SET_PDEATHSIG, SIGKILL, 0, 0, 0);
        if (getppid() == 1) _exit(127);
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDOUT_FILENO);
            if (devnull > 2) close(devnull);
        }
        if (dup2(err_pipe[1], STDERR_FILENO) < 0) _exit(127);
        close(err_pipe[0]);
        close(err_pipe[1]);
        execve(program, &argv[3], environ);
        _exit(127);
    }

    close(err_pipe[1]);
    char ring[STDERR_RING_CAP];
    size_t head = 0;
    size_t len = 0;
    bool wrapped = false;
    struct timespec start_ts;
    clock_gettime(CLOCK_MONOTONIC, &start_ts);
    bool flushing = true;

    char chunk[1024];
    for (;;) {
        ssize_t n = read(err_pipe[0], chunk, sizeof(chunk));
        if (n > 0) {
            if (flushing) {
                struct timespec now_ts;
                clock_gettime(CLOCK_MONOTONIC, &now_ts);
                if (now_ts.tv_sec - start_ts.tv_sec > 20) {
                    /* After the startup window, keep draining to avoid pipe backpressure without touching disk. */
                    flushing = false;
                    close(out_fd);
                    out_fd = -1;
                }
            }
            if (flushing) {
                for (ssize_t i = 0; i < n; i++) {
                    ring[head] = chunk[i];
                    head = (head + 1) % STDERR_RING_CAP;
                    if (len < STDERR_RING_CAP) {
                        len++;
                    } else {
                        wrapped = true;
                    }
                }
                flush_ring(out_fd, ring, head, len, wrapped);
            }
        } else if (n == 0) {
            break;
        } else if (errno == EINTR) {
            continue;
        } else {
            break;
        }
    }
    close(err_pipe[0]);
    if (out_fd >= 0) close(out_fd);

    int status = 0;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno != EINTR) break;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    return 1;
}

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} Buffer;

static bool buf_append(Buffer *buf, const char *chunk, size_t n, size_t limit) {
    if (n > limit || buf->len > limit - n) return false;
    if (buf->len + n + 1 > buf->cap) {
        size_t next = buf->cap == 0 ? 4096U : buf->cap * 2U;
        while (next < buf->len + n + 1) {
            if (next > limit + 1) {
                next = limit + 1;
                break;
            }
            next *= 2U;
        }
        char *grown = realloc(buf->data, next);
        if (!grown) return false;
        buf->data = grown;
        buf->cap = next;
    }
    memcpy(buf->data + buf->len, chunk, n);
    buf->len += n;
    buf->data[buf->len] = '\0';
    return true;
}

static int run_phase(
    const char *flag,
    char *const envp[],
    const char *stdin_data,
    size_t stdin_len,
    Buffer *stdout_buf,
    size_t max_stdout
) {
    int in_pipe[2] = {-1, -1};
    int out_pipe[2] = {-1, -1};
    if (pipe(in_pipe) != 0) return 1;
    if (stdout_buf && pipe(out_pipe) != 0) {
        close(in_pipe[0]);
        close(in_pipe[1]);
        return 1;
    }

    pid_t pid = fork();
    if (pid < 0) {
        close(in_pipe[0]);
        close(in_pipe[1]);
        if (stdout_buf) {
            close(out_pipe[0]);
            close(out_pipe[1]);
        }
        return 1;
    }

    if (pid == 0) {
        setpgid(0, 0);
        signal(SIGTERM, SIG_DFL);
        signal(SIGINT, SIG_DFL);
        signal(SIGPIPE, SIG_DFL);
        if (dup2(in_pipe[0], STDIN_FILENO) < 0) _exit(127);
        close(in_pipe[0]);
        close(in_pipe[1]);
        if (stdout_buf) {
            if (dup2(out_pipe[1], STDOUT_FILENO) < 0) _exit(127);
            close(out_pipe[0]);
            close(out_pipe[1]);
        }
        char *argv[] = { ACTOR_BIN, (char *)flag, NULL };
        execve(ACTOR_BIN, argv, envp);
        _exit(127);
    }

    setpgid(pid, pid);
    close(in_pipe[0]);
    if (stdout_buf) close(out_pipe[1]);

    int wfd = in_pipe[1];
    int rfd = stdout_buf ? out_pipe[0] : -1;
    bool write_failed = false;
    if (stdin_len == 0) {
        close(wfd);
        wfd = -1;
    } else if (!set_nonblocking(wfd)) {
        write_failed = true;
        close(wfd);
        wfd = -1;
    }
    if (rfd >= 0 && !set_nonblocking(rfd)) {
        close(rfd);
        rfd = -1;
    }

    size_t sent = 0;
    bool overflow = false;
    while (!got_signal && (wfd >= 0 || rfd >= 0)) {
        struct pollfd fds[2];
        nfds_t nfds = 0;
        int w_idx = -1, r_idx = -1;
        if (wfd >= 0) {
            w_idx = (int)nfds;
            fds[nfds].fd = wfd;
            fds[nfds].events = POLLOUT;
            fds[nfds].revents = 0;
            nfds++;
        }
        if (rfd >= 0) {
            r_idx = (int)nfds;
            fds[nfds].fd = rfd;
            fds[nfds].events = POLLIN;
            fds[nfds].revents = 0;
            nfds++;
        }

        int rc = poll(fds, nfds, 200);
        if (rc < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (rc == 0) continue;

        if (w_idx >= 0 && (fds[w_idx].revents & (POLLOUT | POLLERR | POLLHUP))) {
            ssize_t n = write(wfd, stdin_data + sent, stdin_len - sent);
            if (n > 0) {
                sent += (size_t)n;
                if (sent >= stdin_len) {
                    close(wfd);
                    wfd = -1;
                }
            } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
                /* retry */
            } else {
                write_failed = true;
                close(wfd);
                wfd = -1;
            }
        }

        if (r_idx >= 0 && (fds[r_idx].revents & (POLLIN | POLLHUP | POLLERR))) {
            char tmp[16384];
            for (;;) {
                ssize_t n = read(rfd, tmp, sizeof(tmp));
                if (n > 0) {
                    if (!buf_append(stdout_buf, tmp, (size_t)n, max_stdout)) {
                        overflow = true;
                        close(rfd);
                        rfd = -1;
                        break;
                    }
                } else if (n == 0) {
                    close(rfd);
                    rfd = -1;
                    break;
                } else if (errno == EAGAIN || errno == EWOULDBLOCK) {
                    break;
                } else if (errno == EINTR) {
                    continue;
                } else {
                    close(rfd);
                    rfd = -1;
                    break;
                }
            }
        }
    }

    if (wfd >= 0) {
        if (sent < stdin_len) write_failed = true;
        close(wfd);
    }
    if (rfd >= 0) close(rfd);
    if (overflow || got_signal) {
        kill(-pid, SIGKILL);
    }

    int status = 0;
    for (;;) {
        pid_t w = waitpid(pid, &status, 0);
        if (w == pid) break;
        if (w < 0 && errno == EINTR) {
            if (got_signal) kill(-pid, SIGKILL);
            continue;
        }
        break;
    }
    /* Ensure every descendant in the phase's process group (including Chromium) is gone. */
    kill(-pid, SIGKILL);

    if (got_signal) {
        if (stdout_buf) stdout_buf->len = 0;
        return 128 + (int)got_signal;
    }
    if (overflow) {
        if (stdout_buf) stdout_buf->len = 0;
        fprintf(stderr, "Phase %s exceeded output limit\n", flag);
        return 1;
    }
    if (write_failed || sent < stdin_len) {
        if (stdout_buf) stdout_buf->len = 0;
        fprintf(stderr, "Phase %s did not consume full input\n", flag);
        return 1;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    return 1;
}

static char *make_kv(const char *key, const char *val) {
    size_t kl = strlen(key);
    size_t vl = strlen(val);
    char *s = malloc(kl + 1 + vl + 1);
    if (!s) return NULL;
    memcpy(s, key, kl);
    s[kl] = '=';
    memcpy(s + kl + 1, val, vl + 1);
    return s;
}

int main(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[1], "--run-bounded-stderr") == 0) {
        return run_bounded_stderr(argc, argv);
    }

    if (geteuid() == 0) {
        fprintf(stderr, "Refusing to run browser-pages Actor as root\n");
        return 1;
    }
    /* Hide /proc/<self>/environ and /proc/<self>/mem from same-UID children. */
    if (prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0) {
        fprintf(stderr, "Could not mark launcher process non-dumpable\n");
        return 1;
    }

    signal(SIGPIPE, SIG_IGN);
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_signal;
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);

    /* Phase 1: fetch and validate input while no browser exists. */
    Buffer input_buf = {0};
    int input_rc = run_phase("--get-input", environ, NULL, 0, &input_buf, MAX_INPUT_BYTES);
    if (input_rc != 0 || got_signal) {
        free(input_buf.data);
        return got_signal ? (128 + (int)got_signal) : input_rc;
    }

    /* Own the Chromium profile dir in the launcher so cancellation always cleans it up. */
    char profile_dir[128];
    if (!create_temp_profile(profile_dir, sizeof(profile_dir))) {
        fprintf(stderr, "Could not create Chromium profile directory\n");
        free(input_buf.data);
        return 1;
    }

    /* Phase 2: run crawl & Chromium with an explicit scrubbed environment (zero APIFY_* creds). */
    char *crawl_env[12];
    size_t n_env = 0;
    crawl_env[n_env++] = make_kv("HOME", "/tmp");
    crawl_env[n_env++] = make_kv("TMPDIR", "/tmp");
    crawl_env[n_env++] = make_kv("PATH", "/usr/local/bin:/usr/bin:/bin");
    crawl_env[n_env++] = make_kv("LANG", "C.UTF-8");
    crawl_env[n_env++] = make_kv("CRAWLEE_PROFILE_DIR", profile_dir);

    const char *at_home = getenv("APIFY_IS_AT_HOME");
    bool is_at_home = (at_home && strcmp(at_home, "1") == 0);
    if (!is_at_home) {
        const char *loopback = getenv("APIFY_TEST_LOOPBACK");
        if (loopback && strcmp(loopback, "1") == 0) {
            crawl_env[n_env++] = make_kv("APIFY_TEST_LOOPBACK", "1");
        }
        const char *timeout = getenv("APIFY_TEST_PAGE_TIMEOUT_MS");
        if (timeout && *timeout) {
            crawl_env[n_env++] = make_kv("APIFY_TEST_PAGE_TIMEOUT_MS", timeout);
        }
    }
    crawl_env[n_env] = NULL;
    for (size_t i = 0; i < n_env; i++) {
        if (!crawl_env[i]) {
            fprintf(stderr, "Out of memory building scrubbed environment\n");
            for (size_t j = 0; j < n_env; j++) free(crawl_env[j]);
            free(input_buf.data);
            remove_tree(profile_dir);
            return 1;
        }
    }

    Buffer rows_buf = {0};
    int crawl_rc = run_phase("--crawl", crawl_env, input_buf.data, input_buf.len, &rows_buf, MAX_ROWS_BYTES);
    for (size_t i = 0; i < n_env; i++) free(crawl_env[i]);
    free(input_buf.data);
    remove_tree(profile_dir);

    if (got_signal) {
        free(rows_buf.data);
        return 128 + (int)got_signal;
    }

    /* Phase 3: after Chromium has exited, push any rendered rows to Apify storage. */
    int push_rc = 0;
    if (rows_buf.len > 0) {
        push_rc = run_phase("--push-data", environ, rows_buf.data, rows_buf.len, NULL, 0);
    }
    free(rows_buf.data);

    if (got_signal) return 128 + (int)got_signal;
    return push_rc != 0 ? push_rc : crawl_rc;
}
