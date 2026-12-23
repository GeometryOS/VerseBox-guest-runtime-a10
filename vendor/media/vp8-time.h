/*
 * Android 10 VP8 uses 10 MHz ticks internally. Keep the original rounding
 * rule, but widen before the first operation in each direction. With a
 * validated timebase (both terms in 1..10^9), the products fit in 128 bits.
 */
#ifndef A10_VP8_TIME_H
#define A10_VP8_TIME_H

#include <stdint.h>
#include <limits.h>

static inline int vp8_frame_ticks(int64_t pts, unsigned long duration, int num,
                                  int den, int64_t *start, int64_t *end) {
    const __int128 scale = (__int128)10000000 * num;
    const __int128 first = (__int128)pts * scale / den;
    const __int128 last = ((__int128)pts + duration) * scale / den;
    if (first < INT64_MIN || last > INT64_MAX || last - first > INT64_MAX)
        return 0;
    *start = (int64_t)first;
    *end = (int64_t)last;
    return 1;
}

static inline int vp8_stream_pts(int64_t ticks, int num, int den, int invisible,
                                int64_t *pts) {
    const __int128 scale = (__int128)10000000 * num;
    const __int128 value = ((__int128)ticks * den + scale / 2 - 1) / scale + invisible;
    if (value < INT64_MIN || value > INT64_MAX) return 0;
    *pts = (int64_t)value;
    return 1;
}

static inline int vp8_stream_duration(int64_t start, int64_t end, int num,
                                      int den, unsigned long *duration) {
    const __int128 scale = (__int128)10000000 * num;
    const __int128 delta = (__int128)end - start;
    const __int128 value = (delta * den + scale / 2 - 1) / scale;
    if (delta < 0 || value > ULONG_MAX) return 0;
    *duration = (unsigned long)value;
    return 1;
}

#endif
