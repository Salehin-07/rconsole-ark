/* rconsole procfd: answers readlink("/proc/self/fd/N") in VMs that have no /proc/self.
 *
 * The real calls always run first, and nothing changes where /proc/self works. Where it does not:
 *  - directory fd: a short-lived child does fchdir(N) + getcwd() and pipes the path back (the caller's
 *    own working directory is never touched);
 *  - realpath(): musl's own goes through /proc/self/fd internally (not interceptable), so it is replaced
 *    by a plain component-by-component resolver (same answers, no /proc needed);
 *  - /proc/self/exe (Bun starts copies of itself: bunx, create, init): the path the program was exec'd with
 *    (AT_EXECFN), made absolute, links followed, only if it is an ELF file.
 * Not possible: the path of a *file* fd (Bun opens files with raw system calls, so nothing can be recorded).
 * musl Bun needs that only when Bun itself runs a symlinked node_modules/.bin script, which is why
 * `vm setup bun` also installs Node.js on Alpine.
 * Nothing outside the VM becomes readable. No libc dependency except errno, getauxval and malloc, so one build per
 * CPU serves both musl (Alpine) and glibc.
 * Rebuild: sh vmtools/build-procfd.sh
 */
#include <stddef.h>
#include <sys/types.h>
#include <sys/syscall.h>

extern int *__errno_location(void);
#define ENOENT_ 2
#define AT_FDCWD_ (-100)
#define PATH_MAX_ 4096
#define WCLONE_ 0x80000000u

static long sys6(long n, long a, long b, long c, long d, long e, long f) {
#if defined(__x86_64__)
    long r;
    register long r10 __asm__("r10") = d, r8 __asm__("r8") = e, r9 __asm__("r9") = f;
    __asm__ volatile("syscall" : "=a"(r) : "a"(n), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9)
                     : "rcx", "r11", "memory");
    return r;
#elif defined(__aarch64__)
    register long x8 __asm__("x8") = n, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c,
                  x3 __asm__("x3") = d, x4 __asm__("x4") = e, x5 __asm__("x5") = f;
    __asm__ volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory");
    return x0;
#else
#error unsupported CPU
#endif
}

/* "/proc/self/fd/<N>" -> N, anything else -> -1 */
static int self_fd(const char *p) {
    const char *k = "/proc/self/fd/";
    while (*k) if (*p++ != *k++) return -1;
    long n = 0;
    if (!*p) return -1;
    for (; *p; p++) {
        if (*p < '0' || *p > '9' || n > 1000000) return -1;
        n = n * 10 + (*p - '0');
    }
    return (int)n;
}

static size_t length(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static void copy(char *to, const char *from, size_t n) { while (n--) *to++ = *from++; }

static long dir_path(int fd, char *out, size_t size) {
    int pipefd[2];
    if (sys6(SYS_pipe2, (long)pipefd, 02000000 /* O_CLOEXEC */, 0, 0, 0, 0) < 0) return -1;
    /* exit signal 0: the program's SIGCHLD handler and waitpid(-1) never see this child */
    long pid = sys6(SYS_clone, 0, 0, 0, 0, 0, 0);
    if (pid == 0) {
        char cwd[PATH_MAX_];
        if (sys6(SYS_fchdir, fd, 0, 0, 0, 0, 0) == 0) {
            long len = sys6(SYS_getcwd, (long)cwd, sizeof cwd, 0, 0, 0, 0);
            if (len > 1 && cwd[0] == '/') sys6(SYS_write, pipefd[1], (long)cwd, len - 1, 0, 0, 0);
        }
        sys6(SYS_exit_group, 0, 0, 0, 0, 0, 0);
    }
    sys6(SYS_close, pipefd[1], 0, 0, 0, 0, 0);
    long got = 0, n;
    while (pid > 0 && (size_t)got < size) {
        n = sys6(SYS_read, pipefd[0], (long)(out + got), size - got, 0, 0, 0);
        if (n == -4 /* EINTR */) continue;
        if (n <= 0) break;
        got += n;
    }
    sys6(SYS_close, pipefd[0], 0, 0, 0, 0, 0);
    if (pid > 0)
        while (sys6(SYS_wait4, pid, 0, WCLONE_, 0, 0, 0) == -4) {}
    return got > 0 ? got : -1;
}

extern unsigned long getauxval(unsigned long);
#define AT_EXECFN_ 31
static char start_cwd[PATH_MAX_];          /* cwd at program start, for a relative AT_EXECFN */

__attribute__((constructor)) static void remember_cwd(void) {
    if (sys6(SYS_getcwd, (long)start_cwd, sizeof start_cwd, 0, 0, 0, 0) < 0) start_cwd[0] = 0;
}

/* Follow every symlink in an absolute path (in place, PATH_MAX_ buffer): a small realpath(). */
static int resolve(char *path) {
    char out[PATH_MAX_], rest[PATH_MAX_], link[PATH_MAX_];
    size_t o = 0, r = 0, hops = 0, total = length(path);
    if (path[0] != '/' || total >= PATH_MAX_) return -1;
    copy(rest, path, total + 1);
    while (rest[r]) {
        while (rest[r] == '/') r++;
        size_t n = 0;
        while (rest[r + n] && rest[r + n] != '/') n++;
        if (!n) break;
        if (n == 1 && rest[r] == '.') { r += n; continue; }
        if (n == 2 && rest[r] == '.' && rest[r + 1] == '.') {
            while (o && out[--o] != '/') {}
            r += n;
            continue;
        }
        if (o + n + 2 >= PATH_MAX_) return -1;
        size_t parent = o;
        out[o++] = '/';
        copy(out + o, rest + r, n);
        o += n;
        out[o] = 0;
        r += n;
        long len = sys6(SYS_readlinkat, AT_FDCWD_, (long)out, (long)link, sizeof link - 1, 0, 0);
        if (len <= 0) continue;                        /* not a link */
        size_t left = length(rest + r);
        if (++hops > 40 || len + left + 1 >= PATH_MAX_) return -1;
        copy(link + len, rest + r, left + 1);          /* target + what was still to walk */
        copy(rest, link, len + left + 1);
        r = 0;
        o = rest[0] == '/' ? 0 : parent;
    }
    if (!o) out[o++] = '/';
    out[o] = 0;
    copy(path, out, o + 1);
    return 0;
}

static long exe_path(char *out, size_t size) {
    const char *fn = (const char *)getauxval(AT_EXECFN_);
    char path[PATH_MAX_], link[PATH_MAX_];
    if (!fn || !*fn) return -1;
    size_t n = length(fn), at = 0;
    if (fn[0] != '/') {
        if (!start_cwd[0]) return -1;
        at = length(start_cwd);
        if (at + 1 + n >= sizeof path) return -1;
        copy(path, start_cwd, at);
        path[at++] = '/';
        if (n > 2 && fn[0] == '.' && fn[1] == '/') fn += 2, n -= 2;
    }
    if (at + n >= sizeof path) return -1;
    copy(path + at, fn, n + 1);
    if (resolve(path) < 0) return -1;
    char magic[4] = {0};
    long fd = sys6(SYS_openat, AT_FDCWD_, (long)path, 02000000 /* O_CLOEXEC */, 0, 0, 0);
    if (fd < 0) return -1;
    sys6(SYS_read, fd, (long)magic, 4, 0, 0, 0);
    sys6(SYS_close, fd, 0, 0, 0, 0, 0);
    if (magic[0] != 0x7f || magic[1] != 'E' || magic[2] != 'L' || magic[3] != 'F') return -1;
    n = length(path);
    if (n > size) n = size;              /* readlink truncates, without a NUL */
    copy(out, path, n);
    return (long)n;
}

static int is_self_exe(const char *p) {
    const char *k = "/proc/self/exe";
    while (*k) if (*p++ != *k++) return 0;
    return !*p;
}

extern void *malloc(size_t);

char *realpath(const char *name, char *result) {
    char path[PATH_MAX_];
    long st[32];
    int err = 22 /* EINVAL */;
    if (!name) goto fail;
    err = ENOENT_;
    if (!*name) goto fail;
    size_t n = length(name), at = 0;
    err = 36 /* ENAMETOOLONG */;
    if (name[0] != '/') {
        long len = sys6(SYS_getcwd, (long)path, sizeof path, 0, 0, 0, 0);
        if (len <= 1 || path[0] != '/') { err = ENOENT_; goto fail; }
        at = len - 1;
        if (at + 1 + n >= sizeof path) goto fail;
        path[at++] = '/';
    }
    if (at + n >= sizeof path) goto fail;
    copy(path + at, name, n + 1);
    /* the kernel reports the exact error (ENOENT, ENOTDIR, ELOOP, EACCES) */
    long r = sys6(SYS_newfstatat, AT_FDCWD_, (long)name, (long)st, 0, 0, 0);
    if (r < 0) { err = (int)-r; goto fail; }
    err = 40 /* ELOOP */;
    if (resolve(path) < 0) goto fail;
    if (!result && !(result = malloc(length(path) + 1))) { err = 12 /* ENOMEM */; goto fail; }
    copy(result, path, length(path) + 1);
    return result;
fail:
    *__errno_location() = err;
    return 0;
}

static ssize_t do_readlink(int dirfd, const char *path, char *buf, size_t size) {
    long r = sys6(SYS_readlinkat, dirfd, (long)path, (long)buf, size, 0, 0);
    if (r == -ENOENT_ && path) {
        if (is_self_exe(path)) {
            long got = exe_path(buf, size);
            if (got > 0) return got;
        }
        int fd = self_fd(path);
        if (fd >= 0) {
            long got = dir_path(fd, buf, size);
            if (got > 0) return got;
        }
    }
    if (r < 0) { *__errno_location() = (int)-r; return -1; }
    return r;
}

ssize_t readlink(const char *path, char *buf, size_t size) { return do_readlink(AT_FDCWD_, path, buf, size); }
ssize_t readlinkat(int dirfd, const char *path, char *buf, size_t size) { return do_readlink(dirfd, path, buf, size); }
