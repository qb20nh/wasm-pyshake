/* The files of a program. It can read those that files.js has, which tells more. And
 * it can make its own below /tmp. They are in memory, so they are gone when the call
 * is over and memory goes back to its first state.
 *
 * An open file from files.js is a copy of all of it. */
#include <dirent.h>
#include <emscripten/console.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <wasi/api.h>
#include "services.h"

enum { NONE = -1, FOLDER = -2, FIRST = 3, MOST = 64 };

/* A file or folder that the program made. It stays as long as something needs it. */
struct own {
    struct own *next;
    char *path; /* NULL if it was removed */
    char *data;
    int64_t size, room;
    int folder, users;
    uint32_t number; /* stays the same under another name, and without one */
};
static struct own *own_files;

/* What ``open`` makes. Numbers that are copies of each other share it, with its place. */
static struct open_file {
    char *path;
    char *data; /* of a file from files.js, or NULL */
    struct own *own;
    int64_t size, place;
    int folder, flags, users;
} *files[MOST]; /* NULL if this number is not open */

/* The whole path without ``.``, ``..`` and what means nothing. The first folder is /. */
static char *plain(const char *path) {
    char *result = malloc(strlen(path) + 2), *end = result;
    while (*path) {
        size_t size = strcspn(path, "/");
        if (size == 2 && path[0] == '.' && path[1] == '.') {
            while (end > result && *--end != '/') {
            }
        } else if (size && !(size == 1 && *path == '.')) {
            *end++ = '/';
            memcpy(end, path, size);
            end += size;
        }
        path += size;
        path += *path == '/';
    }
    if (end == result) {
        *end++ = '/';
    }
    *end = 0;
    return result;
}

static struct own *find_own(const char *name) {
    for (struct own *item = own_files; item; item = item->next) {
        if (item->path && !strcmp(item->path, name)) {
            return item;
        }
    }
    return NULL;
}

/* The size of a file, or NONE or FOLDER. */
static int64_t look(const char *name, struct own **own) {
    *own = find_own(name);
    if (*own) {
        return (*own)->folder ? FOLDER : (*own)->size;
    }
    return strcmp(name, "/tmp") ? file_size(name) : FOLDER;
}

/* Why there is no such file. A name has to fit into ``struct dirent``. */
static int no_file(const char *name) {
    for (const char *part = name; *part; part += strcspn(part, "/")) {
        part += *part == '/';
        if (strcspn(part, "/") > NAME_MAX) {
            return -ENAMETOOLONG;
        }
    }
    return strlen(name) >= PATH_MAX ? -ENAMETOOLONG : -ENOENT;
}

static int can_make(const char *name) {
    if (no_file(name) == -ENAMETOOLONG) {
        return -ENAMETOOLONG;
    }
    struct own *own;
    char *folder = strdup(name);
    *strrchr(folder, '/') = 0;
    int below = !strncmp(name, "/tmp/", 5), exists = look(*folder ? folder : "/", &own) == FOLDER;
    free(folder);
    return !below ? -EROFS : exists ? 0 : -ENOENT;
}

static struct own *make(const char *name, int folder) {
    struct own *item = calloc(1, sizeof(*item));
    item->path = strdup(name);
    item->folder = folder;
    static uint32_t last;
    item->number = ++last;
    item->next = own_files;
    return own_files = item;
}

static struct open_file *find(int file) {
    file -= FIRST;
    return file >= 0 && file < MOST ? files[file] : NULL;
}

static int describe_as(const char *name, int64_t size, struct own *own, struct stat *result) {
    memset(result, 0, sizeof(*result));
    result->st_mode = (size == FOLDER ? S_IFDIR | 0555 : S_IFREG | 0444) | (own || !strcmp(name, "/tmp") ? 0222 : 0);
    result->st_size = size == FOLDER ? 0 : size;
    result->st_nlink = 1;
    result->st_blksize = 4096;
    /* Programs tell by these whether two paths are the same file. */
    uint32_t number = 2166136261u;
    for (const char *c = name; *c; c++) {
        number = (number ^ (unsigned char)*c) * 16777619u;
    }
    result->st_dev = 1;
    result->st_ino = own ? own->number : number | 0x80000000;
    return 0;
}

static int describe(const char *path, struct stat *result) {
    struct own *own;
    char *name = plain(path);
    int64_t size = look(name, &own);
    int done = size == NONE ? no_file(name) : describe_as(name, size, own, result);
    free(name);
    return done;
}

/* Where an open file or folder is now. The program can have given it another name. */
static const char *place_of(struct open_file *found) {
    return !found->own ? found->path : found->own->path ? found->own->path : "/tmp/\1removed";
}

/* The whole path, from the current folder, which is always the first one, or from one
 * that is open. NULL if it is not open. */
static char *locate(int folder, const char *path) {
    struct open_file *found = find(folder);
    if (folder == AT_FDCWD || *path == '/') {
        return plain(path);
    }
    if (!found || !found->folder) {
        return NULL;
    }
    const char *start = place_of(found);
    char *joined = malloc(strlen(start) + strlen(path) + 2);
    strcat(strcat(strcpy(joined, start), "/"), path);
    char *name = plain(joined);
    free(joined);
    return name;
}

static int describe_from(int folder, const char *path, struct stat *result) {
    char *name = locate(folder, path);
    int problem = name ? describe(name, result) : -EBADF;
    free(name);
    return problem;
}

int __syscall_stat64(intptr_t path, intptr_t result) { return describe((char *)path, (struct stat *)result); }
int __syscall_lstat64(intptr_t path, intptr_t result) { return describe((char *)path, (struct stat *)result); }

int __syscall_fstat64(int file, intptr_t result) {
    struct open_file *found = find(file);
    if (!found) {
        return -EBADF;
    }
    int64_t size = found->folder ? FOLDER : found->own ? found->own->size : found->size;
    return describe_as(place_of(found), size, found->own, (struct stat *)result);
}

int __syscall_newfstatat(int folder, intptr_t path, intptr_t result, int flags) {
    if ((flags & AT_EMPTY_PATH) && !*(char *)path) {
        return __syscall_fstat64(folder, result);
    }
    return describe_from(folder, (char *)path, (struct stat *)result);
}

int __syscall_faccessat(int folder, intptr_t path, int mode, int flags) {
    struct stat found;
    int problem = describe_from(folder, (char *)path, &found);
    if (problem) {
        return problem;
    }
    if ((mode & 2) && !(found.st_mode & 0222)) { /* to write */
        return -EROFS;
    }
    return (mode & 1) && !S_ISDIR(found.st_mode) ? -EACCES : 0; /* to run */
}

static int open_plain(char *name, int flags) {
    struct own *own;
    int64_t size = look(name, &own);
    int writes = (flags & O_ACCMODE) != O_RDONLY;
    if (size == NONE) {
        if (!(flags & O_CREAT)) {
            return no_file(name);
        }
        int problem = can_make(name);
        if (problem) {
            return problem;
        }
        own = make(name, 0);
        size = 0;
    } else if ((flags & O_CREAT) && (flags & O_EXCL)) {
        return -EEXIST;
    } else if (size == FOLDER ? writes : writes && !own) {
        return size == FOLDER ? -EISDIR : -EROFS;
    } else if (size != FOLDER && (flags & O_DIRECTORY)) {
        return -ENOTDIR;
    }
    for (int i = 0; i < MOST; i++) {
        if (files[i]) {
            continue;
        }
        struct open_file *opened = malloc(sizeof(*opened));
        *opened = (struct open_file){.own = own, .size = size, .folder = size == FOLDER, .flags = flags, .users = 1};
        if (own) {
            own->users++;
            own->size = writes && (flags & O_TRUNC) ? 0 : own->size;
        } else if (size != FOLDER) {
            opened->data = malloc(size + 1);
            answer(file_take(name, opened->data));
        }
        opened->path = strdup(name);
        files[i] = opened;
        return i + FIRST;
    }
    return -EMFILE;
}

int __syscall_openat(int folder, intptr_t path, int flags, ...) {
    char *name = locate(folder, (char *)path);
    int file = name ? open_plain(name, flags) : -EBADF;
    free(name);
    return file;
}

/* The names in a folder: first those of files.js, then what the program made. */
static int name_in(struct open_file *folder, int place, char *target, int size) {
    const char *path = place_of(folder);
    int found = file_name(path, place, target, size), known = 0;
    if (found >= 0) {
        return found;
    }
    while (file_name(path, known, target, size) >= 0) {
        known++;
    }
    size_t start = strlen(path);
    start = start == 1 ? 0 : start;
    for (struct own *item = own_files; item; item = item->next) {
        if (item->path && !strncmp(item->path, path, start) && item->path[start] == '/'
            && !strchr(item->path + start + 1, '/') && known++ == place) {
            strncpy(target, item->path + start + 1, size); /* can_make checked that it fits */
            target[size - 1] = 0;
            return strlen(target);
        }
    }
    return -1;
}

int __syscall_getdents64(int file, intptr_t result, size_t size) {
    struct open_file *found = find(file);
    if (!found) {
        return -EBADF;
    }
    if (!found->folder) {
        return -ENOTDIR;
    }
    size_t used = 0;
    while (used + sizeof(struct dirent) <= size) {
        struct dirent *entry = (struct dirent *)(result + used);
        if (name_in(found, found->place, entry->d_name, sizeof(entry->d_name)) < 0) {
            break;
        }
        entry->d_ino = found->place + 1;
        entry->d_off = ++found->place;
        entry->d_reclen = sizeof(struct dirent);
        entry->d_type = DT_UNKNOWN; /* So programs ask for it. */
        used += sizeof(struct dirent);
    }
    return used;
}

int __syscall_mkdirat(int folder, intptr_t path, int mode) {
    struct own *own;
    char *name = locate(folder, (char *)path);
    int problem = !name ? -EBADF : look(name, &own) != NONE ? -EEXIST : can_make(name);
    if (!problem) {
        make(name, 1);
    }
    free(name);
    return problem;
}

static void release(struct own *item) {
    if (item->path || item->users) {
        return;
    }
    for (struct own **link = &own_files; *link; link = &(*link)->next) {
        if (*link == item) {
            *link = item->next;
            break;
        }
    }
    free(item->data);
    free(item);
}

static void forget(struct own *item) {
    free(item->path);
    item->path = NULL;
    release(item);
}

static int is_empty(const char *name) {
    size_t size = strlen(name);
    for (struct own *item = own_files; item; item = item->next) {
        if (item->path && !strncmp(item->path, name, size) && item->path[size] == '/') {
            return 0;
        }
    }
    return 1;
}

static int remove_path(char *name, int folder) {
    struct own *own;
    if (!name) {
        return -EBADF;
    }
    int64_t size = look(name, &own);
    int problem = size == NONE ? no_file(name) : !own ? -EROFS : folder && !own->folder ? -ENOTDIR
                  : !folder && own->folder ? -EISDIR : folder && !is_empty(name) ? -ENOTEMPTY : 0;
    if (!problem) {
        forget(own);
    }
    free(name);
    return problem;
}

int __syscall_rmdir(intptr_t path) { return remove_path(plain((char *)path), 1); }
int __syscall_unlinkat(int folder, intptr_t path, int flags) {
    return remove_path(locate(folder, (char *)path), flags & AT_REMOVEDIR);
}

int __syscall_renameat(int folder, intptr_t path, int other_folder, intptr_t other_path) {
    struct own *own, *old;
    char *name = locate(folder, (char *)path), *target = locate(other_folder, (char *)other_path);
    if (!name || !target) {
        free(name);
        free(target);
        return -EBADF;
    }
    int64_t size = look(name, &own), there = look(target, &old);
    size_t length = strlen(name);
    int inside = !strncmp(target, name, length) && target[length] == '/';
    int problem = size == NONE ? no_file(name) : !own ? -EROFS : inside ? -EINVAL : there == NONE ? can_make(target) : !old ? -EROFS
                  : old == own ? 0 : old->folder && !own->folder ? -EISDIR : !old->folder && own->folder ? -ENOTDIR
                  : old->folder && !is_empty(target) ? -ENOTEMPTY : 0;
    if (!problem && old != own) {
        if (old) {
            forget(old);
        }
        /* All that is in a folder goes with it. */
        for (struct own *item = own_files; item; item = item->next) {
            if (item->path && !strncmp(item->path, name, length) && (!item->path[length] || item->path[length] == '/')) {
                char *path = malloc(strlen(target) + strlen(item->path) - length + 1);
                strcat(strcpy(path, target), item->path + length);
                free(item->path);
                item->path = path;
            }
        }
    }
    free(name);
    free(target);
    return problem;
}

static int resize(struct own *item, int64_t size) {
    if (size < 0) {
        return -EINVAL;
    }
    if (size > INT32_MAX / 2) {
        return -EFBIG; /* more than there can be, also in the sums below */
    }
    if (size > item->room) {
        int64_t room = size + size / 2 + 64;
        char *data = realloc(item->data, room);
        if (!data) {
            return -ENOSPC;
        }
        item->data = data;
        item->room = room;
    }
    if (size > item->size) {
        memset(item->data + item->size, 0, size - item->size);
    }
    item->size = size;
    return 0;
}

int __syscall_ftruncate64(int file, off_t size) {
    struct open_file *found = find(file);
    return !found ? -EBADF : !found->own || (found->flags & O_ACCMODE) == O_RDONLY ? -EINVAL : resize(found->own, size);
}

int __syscall_truncate64(intptr_t path, off_t size) {
    struct own *own;
    char *name = plain((char *)path);
    int64_t now = look(name, &own);
    int problem = now == NONE ? no_file(name) : now == FOLDER ? -EISDIR : !own ? -EROFS : resize(own, size);
    free(name);
    return problem;
}

/* Rights mean nothing here. */
int __syscall_chmod(intptr_t path, int mode) {
    struct stat found;
    return describe((char *)path, &found);
}
int __syscall_fchmod(int file, int mode) { return find(file) ? 0 : -EBADF; }
int __syscall_fdatasync(int file) { return find(file) ? 0 : -EBADF; }

/* What C code prints. Lines go to the console. */
static void print(const char *text, size_t size) {
    static char line[1024];
    static size_t used;
    for (size_t i = 0; i < size; i++) {
        if (text[i] != '\n') {
            line[used++] = text[i];
        }
        if (text[i] == '\n' || used == sizeof(line)) {
            emscripten_errn(line, used);
            used = 0;
        }
    }
}

__wasi_errno_t __wasi_fd_write(__wasi_fd_t file, const __wasi_ciovec_t *parts, size_t count, __wasi_size_t *written) {
    struct open_file *found = find(file);
    if (!found && file != 1 && file != 2) {
        return __WASI_ERRNO_BADF;
    }
    if (found && (!found->own || (found->flags & O_ACCMODE) == O_RDONLY)) {
        return __WASI_ERRNO_BADF;
    }
    *written = 0;
    for (size_t i = 0; i < count; i++) {
        size_t size = parts[i].buf_len;
        if (!found) {
            print((const char *)parts[i].buf, size);
        } else if (size) {
            struct own *own = found->own;
            if (found->flags & O_APPEND) {
                found->place = own->size;
            }
            if (found->place + (int64_t)size > own->size && resize(own, found->place + size)) {
                return __WASI_ERRNO_NOSPC;
            }
            memcpy(own->data + found->place, parts[i].buf, size);
            found->place += size;
        }
        *written += size;
    }
    return 0;
}

static int duplicate(struct open_file *found, int least) {
    if (least < 0 || least >= MOST + FIRST) {
        return -EINVAL;
    }
    for (int i = least < FIRST ? 0 : least - FIRST; i < MOST; i++) {
        if (!files[i]) {
            files[i] = found;
            found->users++;
            return i + FIRST;
        }
    }
    return -EMFILE;
}

int __syscall_fcntl64(int file, int command, ...) {
    struct open_file *found = find(file);
    if (!found) {
        return -EBADF;
    }
    switch (command) {
    case F_DUPFD:
    case F_DUPFD_CLOEXEC: {
        va_list more;
        va_start(more, command);
        int least = va_arg(more, int);
        va_end(more);
        return duplicate(found, least);
    }
    case F_GETFL:
        return found->flags & (O_ACCMODE | O_APPEND);
    case F_GETFD:
    case F_SETFD:
        return 0;
    }
    return -EINVAL;
}

__wasi_errno_t __wasi_fd_read(__wasi_fd_t file, const __wasi_iovec_t *parts, size_t count, __wasi_size_t *read) {
    struct open_file *found = find(file);
    if (!found) {
        return __WASI_ERRNO_BADF;
    }
    if (found->folder) {
        return __WASI_ERRNO_ISDIR;
    }
    if ((found->flags & O_ACCMODE) == O_WRONLY) {
        return __WASI_ERRNO_BADF;
    }
    const char *data = found->own ? found->own->data : found->data;
    int64_t end = found->own ? found->own->size : found->size;
    *read = 0;
    for (size_t i = 0; i < count; i++) {
        int64_t left = end - found->place;
        size_t size = left <= 0 ? 0 : (int64_t)parts[i].buf_len < left ? parts[i].buf_len : (size_t)left;
        if (size) {
            memcpy(parts[i].buf, data + found->place, size);
        }
        found->place += size;
        *read += size;
    }
    return 0;
}

__wasi_errno_t __wasi_fd_seek(__wasi_fd_t file, __wasi_filedelta_t offset, __wasi_whence_t whence, __wasi_filesize_t *place) {
    struct open_file *found = find(file);
    if (!found) {
        return file < FIRST ? __WASI_ERRNO_SPIPE : __WASI_ERRNO_BADF;
    }
    int64_t from = whence == __WASI_WHENCE_SET ? 0 : whence == __WASI_WHENCE_CUR ? found->place : found->own ? found->own->size : found->size;
    if (from + offset < 0) {
        return __WASI_ERRNO_INVAL;
    }
    *place = found->place = from + offset;
    return 0;
}

__wasi_errno_t __wasi_fd_close(__wasi_fd_t file) {
    struct open_file *found = find(file);
    if (!found) {
        return __WASI_ERRNO_BADF;
    }
    files[file - FIRST] = NULL;
    if (--found->users) {
        return 0;
    }
    free(found->path);
    free(found->data);
    if (found->own) {
        found->own->users--;
        release(found->own);
    }
    free(found);
    return 0;
}
