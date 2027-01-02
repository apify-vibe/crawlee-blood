// Start each client from a small process. On Linux, wait4 can include the
// child's RSS before exec, which otherwise includes the Python fixture.
#include <errno.h>
#include <stdio.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

static int error(const char *operation) {
    perror(operation);
    return 125;
}

static double seconds(struct timeval value) {
    return value.tv_sec + value.tv_usec / 1e6;
}

int main(int argc, char **argv) {
    if (argc < 3) return 125;
    struct timespec start, end;
    struct rusage usage;
    int status;
    if (clock_gettime(CLOCK_MONOTONIC, &start)) return error("clock");
    pid_t pid = fork();
    if (pid < 0) return error("fork");
    if (pid == 0) {
        execvp(argv[2], &argv[2]);
        return error("execvp");
    }
    while (wait4(pid, &status, 0, &usage) < 0) {
        if (errno != EINTR) return error("wait4");
    }
    if (clock_gettime(CLOCK_MONOTONIC, &end)) return error("clock");
    if (!WIFEXITED(status)) return 128 + WTERMSIG(status);
    if (WEXITSTATUS(status)) return WEXITSTATUS(status);
    FILE *result = fopen(argv[1], "w");
    if (!result) return error("metrics");
    double wall = end.tv_sec - start.tv_sec + (end.tv_nsec - start.tv_nsec) / 1e9;
    fprintf(result, "%.9f %.6f %ld %lld\n", wall, seconds(usage.ru_utime) + seconds(usage.ru_stime),
            usage.ru_maxrss, start.tv_sec * 1000000000LL + start.tv_nsec);
    return fclose(result) ? error("write metrics") : 0;
}
