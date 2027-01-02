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

enum { NONE = -1, FOLDER = -2, FIRST = 3, MOST = 1024 - FIRST };

/* A file or folder that the program made. It stays as long as something needs it. */
struct own {
    struct own *next;
    char *path; /* NULL if it was removed */
    char *data;
    int64_t size, room;
    int folder, users, mode;
    uint32_t number; /* stays the same under another name, and without one */
    struct timespec read, written;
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
static char closing[MOST]; /* whether another program would not get it, only to look at */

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
    return strcmp(name, "/tmp") && strcmp(name, "/") ? file_size(name) : FOLDER;
}

/* Why there is no such file. A name has to fit into ``struct dirent``. */
static int no_file(const char *name) {
    for (const char *part = name; *part; part += strcspn(part, "/")) {
        part += *part == '/';
        if (strcspn(part, "/") > NAME_MAX) {
            return -ENAMETOOLONG;
        }
    }
    if (strlen(name) >= PATH_MAX) {
        return -ENAMETOOLONG;
    }
    /* Something on the way can be a file instead of a folder. */
    char *start = strdup(name);
    int problem = -ENOENT;
    for (char *end = start; (end = strchr(end + 1, '/')); *end = '/') {
        struct own *own;
        *end = 0;
        int64_t size = look(start, &own);
        if (size != FOLDER) {
            problem = size == NONE ? -ENOENT : -ENOTDIR;
            break;
        }
    }
    free(start);
    return problem;
}

/* Whether a path can only be that of a folder, such as ``a/``. */
static int for_folder(const char *path) {
    size_t size = strlen(path);
    return size && (path[size - 1] == '/' || !strcmp(path, ".") || (size > 1 && !strcmp(path + size - 2, "/.")));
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
    return !exists ? no_file(name) : !below ? -EROFS : 0;
}

/* The time for a program that does not look at it, which would move it on. */
uint64_t pyshake_time(void);
static struct timespec now(void) {
    return (struct timespec){.tv_sec = pyshake_time() / 1000000000, .tv_nsec = pyshake_time() % 1000000000};
}

static struct own *make(const char *name, int folder, int mode) {
    struct own *item = calloc(1, sizeof(*item));
    item->mode = mode & 0777 & ~022; /* the usual umask */
    item->read = item->written = now();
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

/* Programs tell by these whether two paths are the same file. */
static uint32_t number_of(const char *name, struct own *own) {
    uint32_t number = 2166136261u;
    for (const char *c = name; *c; c++) {
        number = (number ^ (unsigned char)*c) * 16777619u;
    }
    return own ? own->number : number | 0x80000000;
}

static int describe_as(const char *name, int64_t size, struct own *own, struct stat *result) {
    memset(result, 0, sizeof(*result));
    result->st_mode = size == FOLDER ? S_IFDIR : S_IFREG;
    result->st_mode |= own ? own->mode : size != FOLDER ? 0444 : strcmp(name, "/tmp") ? 0555 : 01777;
    result->st_size = size == FOLDER ? 0 : size;
    result->st_nlink = !own || own->path;
    if (own) {
        result->st_atim = own->read;
        result->st_mtim = result->st_ctim = own->written;
    }
    result->st_blksize = 4096;
    result->st_dev = 1;
    result->st_ino = number_of(name, own);
    return 0;
}

/* Where an open file or folder is now. The program can have given it another name. */
static const char *place_of(struct open_file *found) {
    return !found->own ? found->path : found->own->path ? found->own->path : "/tmp/\1removed";
}

static struct open_file *current; /* folder, or NULL for the first one */

/* The whole path, from the current folder, or from one that is open. NULL if it is not a
 * folder that is open. */
static char *locate(int folder, const char *path) {
    struct open_file *found = folder == AT_FDCWD ? current : find(folder);
    if (*path == '/' || (folder == AT_FDCWD && !found)) {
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

/* Why ``locate`` found nothing. */
static int no_folder(int folder) { return find(folder) ? -ENOTDIR : -EBADF; }

/* Look at what a path names. Returns why that is not possible, or 0. ``name`` is to be freed. */
static int follow(int folder, const char *path, char **name, int64_t *size, struct own **own) {
    *name = locate(folder, path);
    if (!*name) {
        return no_folder(folder);
    }
    if (!*path) {
        return -ENOENT;
    }
    *size = look(*name, own);
    return *size == NONE ? no_file(*name) : *size != FOLDER && for_folder(path) ? -ENOTDIR : 0;
}

static int describe_from(int folder, const char *path, struct stat *result) {
    struct own *own;
    int64_t size;
    char *name;
    int problem = follow(folder, path, &name, &size, &own);
    if (!problem) {
        describe_as(name, size, own, result);
    }
    free(name);
    return problem;
}

int __syscall_stat64(intptr_t path, intptr_t result) { return describe_from(AT_FDCWD, (char *)path, (struct stat *)result); }
int __syscall_lstat64(intptr_t path, intptr_t result) { return describe_from(AT_FDCWD, (char *)path, (struct stat *)result); }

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
    return (mode & 1) && !(found.st_mode & 0111) ? -EACCES : 0; /* to run */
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

/* Release what ``open_plain`` made, if nobody else has it. */
static void close_one(struct open_file *found) {
    if (--found->users) {
        return;
    }
    free(found->path);
    free(found->data);
    if (found->own) {
        found->own->users--;
        release(found->own);
    }
    free(found);
}

static int open_plain(const char *path, char *name, int flags, int mode) {
    struct own *own;
    int64_t size = look(name, &own);
    int writes = (flags & O_ACCMODE) != O_RDONLY;
    if (!*path) {
        return -ENOENT;
    }
    if (size == NONE) {
        if (!(flags & O_CREAT)) {
            return no_file(name);
        }
        int problem = can_make(name);
        if (problem || for_folder(path)) {
            return problem ? problem : -EISDIR;
        }
        own = make(name, 0, mode);
        size = 0;
    } else if ((flags & O_CREAT) && (flags & O_EXCL)) {
        return -EEXIST;
    } else if (size == FOLDER ? writes || (flags & O_CREAT) : writes && !own) {
        return size == FOLDER ? -EISDIR : -EROFS;
    } else if (size != FOLDER && ((flags & O_DIRECTORY) || for_folder(path))) {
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
        closing[i] = !!(flags & O_CLOEXEC);
        return i + FIRST;
    }
    return -EMFILE;
}

int __syscall_openat(int folder, intptr_t path, int flags, ...) {
    int mode = 0;
    if (flags & O_CREAT) {
        va_list more;
        va_start(more, flags);
        mode = va_arg(more, int);
        va_end(more);
    }
    char *name = locate(folder, (char *)path);
    int file = name ? open_plain((char *)path, name, flags, mode) : no_folder(folder);
    free(name);
    return file;
}

int __syscall_chdir(intptr_t path) {
    int file = __syscall_openat(AT_FDCWD, path, O_RDONLY | O_DIRECTORY);
    if (file < 0) {
        return file;
    }
    if (current) {
        close_one(current);
    }
    current = files[file - FIRST]; /* but not under a number */
    files[file - FIRST] = NULL;
    return 0;
}

int __syscall_fchdir(int file) {
    struct open_file *found = find(file);
    if (!found || !found->folder) {
        return found ? -ENOTDIR : -EBADF;
    }
    found->users++;
    if (current) {
        close_one(current);
    }
    current = found;
    return 0;
}

int __syscall_getcwd(intptr_t result, size_t size) {
    const char *name = current ? place_of(current) : "/";
    if (current && current->own && !current->own->path) {
        return -ENOENT;
    }
    if (strlen(name) >= size) {
        return -ERANGE;
    }
    strcpy((char *)result, name);
    return strlen(name) + 1;
}

/* The names in a folder: first those of files.js, then what the program made. */
static int name_in(struct open_file *folder, int place, char *target, int size) {
    const char *path = place_of(folder);
    int found = file_name(path, place, target, size), known = 0;
    if (found >= 0) {
        return found;
    }
    int temporary = strcmp(path, "/"); /* or else this has to name /tmp too */
    while (file_name(path, known, target, size) >= 0) {
        temporary |= !strcmp(target, "tmp");
        known++;
    }
    if (!temporary && known++ == place) {
        strcpy(target, "tmp");
        return 3;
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
        struct own *own;
        char *name = locate(file, entry->d_name);
        look(name, &own);
        entry->d_ino = number_of(name, own);
        free(name);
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
    int problem = !name ? no_folder(folder) : !*(char *)path ? -ENOENT : look(name, &own) != NONE ? -EEXIST : can_make(name);
    if (!problem) {
        make(name, 1, mode);
    }
    free(name);
    return problem;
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

static int remove_path(int start, const char *path, int folder) {
    struct own *own;
    int64_t size;
    char *name;
    int problem = follow(start, path, &name, &size, &own);
    size_t length = strlen(path);
    if (!problem) {
        problem = !own ? -EROFS : folder && !own->folder ? -ENOTDIR : !folder && own->folder ? -EISDIR
                  : folder && path[length - 1] == '.' && (length == 1 || path[length - 2] == '/') ? -EINVAL
                  : folder && !is_empty(name) ? -ENOTEMPTY : 0;
    }
    if (!problem) {
        forget(own);
    }
    free(name);
    return problem;
}

int __syscall_rmdir(intptr_t path) { return remove_path(AT_FDCWD, (char *)path, 1); }
int __syscall_unlinkat(int folder, intptr_t path, int flags) {
    return remove_path(folder, (char *)path, flags & AT_REMOVEDIR);
}

int __syscall_renameat(int folder, intptr_t path, int other_folder, intptr_t other_path) {
    struct own *own, *old;
    int64_t size;
    char *name, *target = locate(other_folder, (char *)other_path);
    int first = follow(folder, (char *)path, &name, &size, &own);
    if (first || !target) {
        free(name);
        free(target);
        return first ? first : no_folder(other_folder);
    }
    int64_t there = look(target, &old);
    size_t length = strlen(name);
    int inside = !strncmp(target, name, length) && target[length] == '/';
    int problem = !own ? -EROFS : inside ? -EINVAL : !own->folder && for_folder((char *)other_path) ? -ENOTDIR : there == NONE ? can_make(target) : !old ? -EROFS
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
    item->written = now();
    return 0;
}

int __syscall_ftruncate64(int file, off_t size) {
    struct open_file *found = find(file);
    return !found ? -EBADF : !found->own || (found->flags & O_ACCMODE) == O_RDONLY ? -EINVAL : resize(found->own, size);
}

int __syscall_truncate64(intptr_t path, off_t size) {
    struct own *own;
    int64_t there;
    char *name;
    int problem = follow(AT_FDCWD, (char *)path, &name, &there, &own);
    free(name);
    return problem ? problem : there == FOLDER ? -EISDIR : !own ? -EROFS : resize(own, size);
}

/* Files have rights and times to look at, but nothing depends on them. */
int __syscall_fchmodat2(int folder, intptr_t path, int mode, int flags) {
    struct own *own;
    int64_t size;
    char *name;
    int problem = follow(folder, (char *)path, &name, &size, &own);
    free(name);
    if (!problem && own) {
        own->mode = mode & 07777;
    }
    return problem ? problem : own ? 0 : -EROFS;
}
int __syscall_chmod(intptr_t path, int mode) { return __syscall_fchmodat2(AT_FDCWD, path, mode, 0); }
int __syscall_fchmod(int file, int mode) {
    struct open_file *found = find(file);
    if (found && found->own) {
        found->own->mode = mode & 07777;
    }
    return !found ? -EBADF : found->own ? 0 : -EROFS;
}

int __syscall_utimensat(int folder, intptr_t path, intptr_t times, int flags) {
    struct own *own = NULL;
    int problem = 0;
    if (path) {
        int64_t size;
        char *name;
        problem = follow(folder, (char *)path, &name, &size, &own);
        free(name);
    } else {
        struct open_file *found = find(folder);
        problem = found ? 0 : -EBADF;
        own = found ? found->own : NULL;
    }
    if (problem || !own) {
        return problem ? problem : -EROFS;
    }
    struct timespec *given = (struct timespec *)times, *own_times[] = {&own->read, &own->written};
    for (int i = 0; i < 2; i++) {
        if (!given || given[i].tv_nsec == UTIME_NOW) {
            *own_times[i] = now();
        } else if (given[i].tv_nsec != UTIME_OMIT) {
            *own_times[i] = given[i];
        }
    }
    return 0;
}

/* There are no links, so nothing that exists is one. */
int __syscall_readlinkat(int folder, intptr_t path, intptr_t result, size_t size) {
    struct stat found;
    int problem = describe_from(folder, (char *)path, &found);
    return problem ? problem : -EINVAL;
}
int __syscall_symlinkat(intptr_t target, int folder, intptr_t path) { return -EPERM; }

int __syscall_fdatasync(int file) { return find(file) ? 0 : -EBADF; }
__wasi_errno_t __wasi_fd_sync(__wasi_fd_t file) { return find(file) ? 0 : __WASI_ERRNO_BADF; }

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

static __wasi_errno_t write_parts(struct open_file *found, int file, const __wasi_ciovec_t *parts, size_t count, __wasi_size_t *written) {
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
            own->written = now();
        }
        *written += size;
    }
    return 0;
}

__wasi_errno_t __wasi_fd_write(__wasi_fd_t file, const __wasi_ciovec_t *parts, size_t count, __wasi_size_t *written) {
    return write_parts(find(file), file, parts, count, written);
}

/* The same at another place, which does not move the one of the file. */
__wasi_errno_t __wasi_fd_pwrite(__wasi_fd_t file, const __wasi_ciovec_t *parts, size_t count, __wasi_filesize_t at, __wasi_size_t *written) {
    struct open_file *found = find(file);
    if (!found || (int64_t)at < 0) {
        return found ? __WASI_ERRNO_INVAL : file < FIRST ? __WASI_ERRNO_SPIPE : __WASI_ERRNO_BADF;
    }
    int64_t before = found->place;
    found->place = at;
    __wasi_errno_t problem = write_parts(found, file, parts, count, written);
    found->place = before;
    return problem;
}

static int duplicate(struct open_file *found, int least, int closes) {
    if (least < 0 || least >= MOST + FIRST) {
        return -EINVAL;
    }
    for (int i = least < FIRST ? 0 : least - FIRST; i < MOST; i++) {
        if (!files[i]) {
            files[i] = found;
            closing[i] = closes;
            found->users++;
            return i + FIRST;
        }
    }
    return -EMFILE;
}

int __syscall_dup3(int file, int other, int flags) {
    struct open_file *found = find(file);
    if (!found || other < FIRST || other >= MOST + FIRST) {
        return -EBADF;
    }
    if (file == other) {
        return -EINVAL;
    }
    found->users++;
    if (files[other - FIRST]) {
        close_one(files[other - FIRST]);
    }
    files[other - FIRST] = found;
    closing[other - FIRST] = !!(flags & O_CLOEXEC);
    return other;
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
        return duplicate(found, least, command == F_DUPFD_CLOEXEC);
    }
    case F_GETFL:
        return found->flags & (O_ACCMODE | O_APPEND);
    case F_GETFD:
        return closing[file - FIRST] ? FD_CLOEXEC : 0;
    case F_SETFD: {
        va_list more;
        va_start(more, command);
        closing[file - FIRST] = va_arg(more, int) & FD_CLOEXEC;
        va_end(more);
        return 0;
    }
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

__wasi_errno_t __wasi_fd_pread(__wasi_fd_t file, const __wasi_iovec_t *parts, size_t count, __wasi_filesize_t at, __wasi_size_t *read) {
    struct open_file *found = find(file);
    if (!found || (int64_t)at < 0) {
        return found ? __WASI_ERRNO_INVAL : file < FIRST ? __WASI_ERRNO_SPIPE : __WASI_ERRNO_BADF;
    }
    int64_t before = found->place;
    found->place = at;
    __wasi_errno_t problem = __wasi_fd_read(file, parts, count, read);
    found->place = before;
    return problem;
}

__wasi_errno_t __wasi_fd_seek(__wasi_fd_t file, __wasi_filedelta_t offset, __wasi_whence_t whence, __wasi_filesize_t *place) {
    struct open_file *found = find(file);
    if (!found) {
        return file < FIRST ? __WASI_ERRNO_SPIPE : __WASI_ERRNO_BADF;
    }
    int64_t from = whence == __WASI_WHENCE_SET ? 0 : whence == __WASI_WHENCE_CUR ? found->place : found->own ? found->own->size : found->size;
    if (from + offset < 0 || whence > __WASI_WHENCE_END) {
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
    close_one(found);
    return 0;
}
