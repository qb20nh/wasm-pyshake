/* The files that a program can read. files.js has them, and tells more. An open file
 * is a copy of all of it. There is nothing that a program can change or make. */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <wasi/api.h>

int file_size(const char *path);
void file_take(const char *path, void *target);
int file_name(const char *path, int place, char *target, int size);

enum { NONE = -1, FOLDER = -2, FIRST = 3, MOST = 64 };

static struct open_file {
    char *path; /* NULL if this is not open */
    char *data; /* NULL for a folder */
    int64_t size, place;
} files[MOST];

static struct open_file *find(int file) {
    file -= FIRST;
    return file >= 0 && file < MOST && files[file].path ? &files[file] : NULL;
}

/* A path from the current folder, which is always the first one, is the same. */
static int describe(const char *path, struct stat *result) {
    int size = file_size(path);
    if (size == NONE) {
        return -ENOENT;
    }
    memset(result, 0, sizeof(*result));
    result->st_mode = size == FOLDER ? S_IFDIR | 0555 : S_IFREG | 0444;
    result->st_size = size == FOLDER ? 0 : size;
    result->st_nlink = 1;
    result->st_blksize = 4096;
    /* Programs tell by these whether two paths are the same file. */
    uint32_t number = 2166136261u;
    for (const char *c = path; *c; c++) {
        number = (number ^ (unsigned char)*c) * 16777619u;
    }
    result->st_dev = 1;
    result->st_ino = number;
    return 0;
}

int __syscall_stat64(intptr_t path, intptr_t result) { return describe((char *)path, (struct stat *)result); }
int __syscall_lstat64(intptr_t path, intptr_t result) { return describe((char *)path, (struct stat *)result); }

int __syscall_fstat64(int file, intptr_t result) {
    struct open_file *found = find(file);
    return found ? describe(found->path, (struct stat *)result) : -EBADF;
}

int __syscall_newfstatat(int folder, intptr_t path, intptr_t result, int flags) {
    if ((flags & AT_EMPTY_PATH) && !*(char *)path) {
        return __syscall_fstat64(folder, result);
    }
    return folder == AT_FDCWD || *(char *)path == '/' ? describe((char *)path, (struct stat *)result) : -ENOENT;
}

int __syscall_faccessat(int folder, intptr_t path, int mode, int flags) {
    int size = file_size((char *)path);
    if (size == NONE) {
        return -ENOENT;
    }
    if (mode & 2) { /* to write */
        return -EROFS;
    }
    return (mode & 1) && size != FOLDER ? -EACCES : 0; /* to run */
}

int __syscall_openat(int folder, intptr_t path, int flags, ...) {
    const char *name = (const char *)path;
    int size = file_size(name);
    if (size == NONE) {
        return flags & O_CREAT ? -EROFS : -ENOENT;
    }
    if ((flags & O_ACCMODE) != O_RDONLY) {
        return size == FOLDER ? -EISDIR : -EROFS;
    }
    if (size != FOLDER && (flags & O_DIRECTORY)) {
        return -ENOTDIR;
    }
    for (int i = 0; i < MOST; i++) {
        if (!files[i].path) {
            struct open_file opened = {strdup(name), NULL, size == FOLDER ? 0 : size, 0};
            if (size != FOLDER) {
                opened.data = malloc(size + 1);
                file_take(name, opened.data);
            }
            files[i] = opened;
            return i + FIRST;
        }
    }
    return -EMFILE;
}

int __syscall_getdents64(int file, intptr_t result, size_t size) {
    struct open_file *found = find(file);
    if (!found) {
        return -EBADF;
    }
    if (found->data) {
        return -ENOTDIR;
    }
    size_t used = 0;
    while (used + sizeof(struct dirent) <= size) {
        struct dirent *entry = (struct dirent *)(result + used);
        if (file_name(found->path, found->place, entry->d_name, sizeof(entry->d_name)) < 0) {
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

int __syscall_fcntl64(int file, int command, ...) {
    if (!find(file)) {
        return -EBADF;
    }
    return command == F_GETFD || command == F_SETFD || command == F_GETFL ? 0 : -EINVAL;
}

__wasi_errno_t __wasi_fd_read(__wasi_fd_t file, const __wasi_iovec_t *parts, size_t count, __wasi_size_t *read) {
    struct open_file *found = find(file);
    if (!found) {
        return __WASI_ERRNO_BADF;
    }
    if (!found->data) {
        return __WASI_ERRNO_ISDIR;
    }
    *read = 0;
    for (size_t i = 0; i < count; i++) {
        int64_t left = found->size - found->place;
        size_t size = left <= 0 ? 0 : (int64_t)parts[i].buf_len < left ? parts[i].buf_len : (size_t)left;
        memcpy(parts[i].buf, found->data + found->place, size);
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
    int64_t from = whence == __WASI_WHENCE_SET ? 0 : whence == __WASI_WHENCE_CUR ? found->place : found->size;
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
    free(found->path);
    free(found->data);
    *found = (struct open_file){0};
    return 0;
}
