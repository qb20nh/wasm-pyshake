/* What JavaScript does for C code: see services.lib.js. Any of these can say that the
 * call has to run again later. Then it must stop here, and at once. */
#pragma once
#include <stdint.h>

int file_size(const char *path);
int file_take(const char *path, void *target);
int file_name(const char *path, int place, char *target, int size);
int webp_start(int width, int height);
int webp_frame(const void *pixels, int time, float quality);
int webp_finish(int end, int loop, uint32_t background, int still);
int webp_take(void *target);

static inline int answer(int value) {
    if (value == -1000) {
        __builtin_trap();
    }
    return value;
}
