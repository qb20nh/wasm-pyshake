/* There are no files here. Emscripten's own versions of these functions do nothing
 * and report success, so a program would find any file it looks for, with garbage
 * for its size. These say what is true: no such file, and no such open file. */
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#define NO_FILE(name, ...) int __syscall_##name(__VA_ARGS__) { return -ENOENT; }
#define NOT_OPEN(name, ...) int __syscall_##name(__VA_ARGS__) { return -EBADF; }

NO_FILE(chdir, intptr_t path)
NO_FILE(chmod, intptr_t path, int mode)
NO_FILE(faccessat, int folder, intptr_t path, int mode, int flags)
NO_FILE(fchmodat2, int folder, intptr_t path, int mode, int flags)
NO_FILE(fchownat, int folder, intptr_t path, int owner, int group, int flags)
NO_FILE(lstat64, intptr_t path, intptr_t result)
NO_FILE(mkdirat, int folder, intptr_t path, int mode)
NO_FILE(newfstatat, int folder, intptr_t path, intptr_t result, int flags)
NO_FILE(openat, int folder, intptr_t path, int flags, ...)
NO_FILE(readlinkat, int folder, intptr_t path, intptr_t result, size_t size)
NO_FILE(renameat, int folder, intptr_t path, int other_folder, intptr_t other_path)
NO_FILE(rmdir, intptr_t path)
NO_FILE(stat64, intptr_t path, intptr_t result)
NO_FILE(statfs64, intptr_t path, size_t size, intptr_t result)
NO_FILE(symlinkat, intptr_t target, int folder, intptr_t path)
NO_FILE(truncate64, intptr_t path, off_t size)
NO_FILE(unlinkat, int folder, intptr_t path, int flags)
NO_FILE(utimensat, int folder, intptr_t path, intptr_t times, int flags)

NOT_OPEN(dup3, int file, int other, int flags)
NOT_OPEN(fadvise64, int file, off_t start, off_t size, int advice)
NOT_OPEN(fchdir, int file)
NOT_OPEN(fchmod, int file, int mode)
NOT_OPEN(fchown32, int file, int owner, int group)
NOT_OPEN(fcntl64, int file, int command, ...)
NOT_OPEN(fdatasync, int file)
NOT_OPEN(fstat64, int file, intptr_t result)
NOT_OPEN(fstatfs64, int file, size_t size, intptr_t result)
NOT_OPEN(ftruncate64, int file, off_t size)
NOT_OPEN(getdents64, int file, intptr_t result, size_t size)
NOT_OPEN(ioctl, int file, int command, ...)

int __syscall_pipe(intptr_t files) { return -ENOSYS; }
int __syscall_poll(intptr_t files, int count, int timeout) { return -ENOSYS; }

int isatty(int file) {
    errno = EBADF;
    return 0;
}

int __syscall_getcwd(intptr_t result, size_t size) {
    if (size < 2) {
        return -ERANGE;
    }
    ((char *)result)[0] = '/';
    ((char *)result)[1] = 0;
    return 2;
}
