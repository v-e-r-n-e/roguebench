#define _GNU_SOURCE
#include <dlfcn.h>
#include <dirent.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/*
 * Lightweight user-space asset path relocator for Debian/Ubuntu game binaries
 * extracted into $ROGUEBENCH_SYSROOT without sudo. Only remaps missing host
 * game data paths (/etc/nethack, /usr/lib/games/nethack, /usr/share/crawl).
 */
static const char *remap_path(const char *path, char *buf, size_t bufsz) {
    if (!path || path[0] != '/') return path;

    if (strncmp(path, "/var/games/angband", 18) == 0) {
        const char *angvar = getenv("ROGUEBENCH_ANGBAND_VAR");
        if (angvar && angvar[0]) {
            int n = snprintf(buf, bufsz, "%s%s", angvar, path + 18);
            if (n > 0 && (size_t)n < bufsz) return buf;
        }
    }

    const char *sysroot = getenv("ROGUEBENCH_SYSROOT");
    if (!sysroot || !sysroot[0]) return path;

    if (strncmp(path, "/etc/nethack", 12) == 0 ||
        strncmp(path, "/usr/lib/games/nethack", 22) == 0 ||
        strncmp(path, "/usr/share/crawl", 16) == 0 ||
        strncmp(path, "/var/games/nethack", 18) == 0 ||
        strncmp(path, "/var/games/angband", 18) == 0) {
        int (*real_access)(const char *, int) = dlsym(RTLD_NEXT, "access");
        if (real_access && real_access(path, F_OK) == 0) {
            return path;
        }
        int n = snprintf(buf, bufsz, "%s%s", sysroot, path);
        if (n > 0 && (size_t)n < bufsz) {
            return buf;
        }
    }
    return path;
}

int mkdir(const char *pathname, mode_t mode) {
    static int (*real_mkdir)(const char *, mode_t) = NULL;
    if (!real_mkdir) real_mkdir = dlsym(RTLD_NEXT, "mkdir");
    char buf[PATH_MAX];
    return real_mkdir(remap_path(pathname, buf, sizeof(buf)), mode);
}

int open(const char *pathname, int flags, ...) {
    static int (*real_open)(const char *, int, ...) = NULL;
    if (!real_open) real_open = dlsym(RTLD_NEXT, "open");
    char buf[PATH_MAX];
    const char *p = remap_path(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode_t mode = va_arg(ap, mode_t);
        va_end(ap);
        return real_open(p, flags, mode);
    }
    return real_open(p, flags);
}

int open64(const char *pathname, int flags, ...) {
    static int (*real_open64)(const char *, int, ...) = NULL;
    if (!real_open64) real_open64 = dlsym(RTLD_NEXT, "open64");
    char buf[PATH_MAX];
    const char *p = remap_path(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode_t mode = va_arg(ap, mode_t);
        va_end(ap);
        return real_open64(p, flags, mode);
    }
    return real_open64(p, flags);
}

int openat(int dirfd, const char *pathname, int flags, ...) {
    static int (*real_openat)(int, const char *, int, ...) = NULL;
    if (!real_openat) real_openat = dlsym(RTLD_NEXT, "openat");
    char buf[PATH_MAX];
    const char *p = remap_path(pathname, buf, sizeof(buf));
    if (flags & O_CREAT) {
        va_list ap;
        va_start(ap, flags);
        mode_t mode = va_arg(ap, mode_t);
        va_end(ap);
        return real_openat(dirfd, p, flags, mode);
    }
    return real_openat(dirfd, p, flags);
}

FILE *fopen(const char *pathname, const char *mode) {
    static FILE *(*real_fopen)(const char *, const char *) = NULL;
    if (!real_fopen) real_fopen = dlsym(RTLD_NEXT, "fopen");
    char buf[PATH_MAX];
    return real_fopen(remap_path(pathname, buf, sizeof(buf)), mode);
}

FILE *fopen64(const char *pathname, const char *mode) {
    static FILE *(*real_fopen64)(const char *, const char *) = NULL;
    if (!real_fopen64) real_fopen64 = dlsym(RTLD_NEXT, "fopen64");
    char buf[PATH_MAX];
    return real_fopen64(remap_path(pathname, buf, sizeof(buf)), mode);
}

int access(const char *pathname, int mode) {
    static int (*real_access)(const char *, int) = NULL;
    if (!real_access) real_access = dlsym(RTLD_NEXT, "access");
    char buf[PATH_MAX];
    return real_access(remap_path(pathname, buf, sizeof(buf)), mode);
}

int stat(const char *pathname, struct stat *statbuf) {
    static int (*real_stat)(const char *, struct stat *) = NULL;
    if (!real_stat) real_stat = dlsym(RTLD_NEXT, "stat");
    char buf[PATH_MAX];
    return real_stat(remap_path(pathname, buf, sizeof(buf)), statbuf);
}

int stat64(const char *pathname, struct stat64 *statbuf) {
    static int (*real_stat64)(const char *, struct stat64 *) = NULL;
    if (!real_stat64) real_stat64 = dlsym(RTLD_NEXT, "stat64");
    char buf[PATH_MAX];
    return real_stat64(remap_path(pathname, buf, sizeof(buf)), statbuf);
}

int lstat(const char *pathname, struct stat *statbuf) {
    static int (*real_lstat)(const char *, struct stat *) = NULL;
    if (!real_lstat) real_lstat = dlsym(RTLD_NEXT, "lstat");
    char buf[PATH_MAX];
    return real_lstat(remap_path(pathname, buf, sizeof(buf)), statbuf);
}

DIR *opendir(const char *name) {
    static DIR *(*real_opendir)(const char *) = NULL;
    if (!real_opendir) real_opendir = dlsym(RTLD_NEXT, "opendir");
    char buf[PATH_MAX];
    return real_opendir(remap_path(name, buf, sizeof(buf)));
}
