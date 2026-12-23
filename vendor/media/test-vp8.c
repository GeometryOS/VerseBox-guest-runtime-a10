#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include "vp8-time.h"
#include "vpx/vpx_decoder.h"
#include "vpx/vp8cx.h"
#include "vpx/vp8dx.h"

static void encode_and_decode(int64_t first_pts) {
    vpx_codec_ctx_t encoder = {0}, decoder = {0};
    vpx_codec_enc_cfg_t cfg;
    vpx_image_t image;
    assert(vpx_codec_enc_config_default(vpx_codec_vp8_cx(), &cfg, 0) == VPX_CODEC_OK);
    cfg.g_w = 320;
    cfg.g_h = 240;
    cfg.g_timebase.num = 1;
    cfg.g_timebase.den = 1000000;
    cfg.g_lag_in_frames = 0;
    assert(vpx_codec_enc_init(&encoder, vpx_codec_vp8_cx(), &cfg, 0) == VPX_CODEC_OK);
    assert(vpx_codec_dec_init(&decoder, vpx_codec_vp8_dx(), NULL, 0) == VPX_CODEC_OK);
    assert(vpx_img_alloc(&image, VPX_IMG_FMT_I420, cfg.g_w, cfg.g_h, 1));
    for (int i = 0; i < 3; ++i) {
        const int64_t pts = first_pts + i * 33333;
        for (int p = 0; p < 3; ++p)
            memset(image.planes[p], p == 0 ? 32 + 50 * i : 128,
                   image.stride[p] * (p == 0 ? cfg.g_h : cfg.g_h / 2));
        assert(vpx_codec_encode(&encoder, &image, pts, 33333, 0, VPX_DL_REALTIME) == VPX_CODEC_OK);
        vpx_codec_iter_t packets = NULL;
        const vpx_codec_cx_pkt_t *pkt;
        int frames = 0;
        while ((pkt = vpx_codec_get_cx_data(&encoder, &packets)) != NULL) {
            if (pkt->kind != VPX_CODEC_CX_FRAME_PKT) continue;
            assert(pkt->data.frame.pts == pts && pkt->data.frame.duration == 33333);
            assert(vpx_codec_decode(&decoder, pkt->data.frame.buf, pkt->data.frame.sz,
                                    NULL, 0) == VPX_CODEC_OK);
            vpx_codec_iter_t images = NULL;
            vpx_image_t *result = vpx_codec_get_frame(&decoder, &images);
            assert(result && result->d_w == cfg.g_w && result->d_h == cfg.g_h);
            assert(abs((int)result->planes[0][0] - (32 + 50 * i)) < 8);
            ++frames;
        }
        assert(frames == 1);
    }
    vpx_img_free(&image);
    assert(vpx_codec_destroy(&encoder) == VPX_CODEC_OK);
    assert(vpx_codec_destroy(&decoder) == VPX_CODEC_OK);
}

static void fill_screen(vpx_image_t *image, int index, int width, int height) {
    const int block_width = 320, block_height = 420;
    const int block_x = (index * 31) % (width - block_width + 1);
    const int block_y = (index * 47) % (height - block_height + 1);
    int x, y;

    for (y = 0; y < height; ++y) {
        uint8_t *row = image->planes[0] + y * image->stride[0];
        for (x = 0; x < width; ++x) {
            int value = (x * 3 + y * 5 + (index / 30) * 41) & 255;
            if (x >= block_x && x < block_x + block_width &&
                y >= block_y && y < block_y + block_height)
                value = (x * 13 + y * 7 + index * 17) & 255;
            row[x] = (uint8_t)value;
        }
    }
    for (y = 0; y < height / 2; ++y) {
        uint8_t *u = image->planes[1] + y * image->stride[1];
        uint8_t *v = image->planes[2] + y * image->stride[2];
        for (x = 0; x < width / 2; ++x) {
            u[x] = (uint8_t)(64 + ((x + index) * 3) % 128);
            v[x] = (uint8_t)(64 + ((y + index) * 5) % 128);
        }
    }
}

static void encode_screen_sequence(void) {
    const int width = 920, height = 2044;
    const int total_frames = 170, pause_frame = 165;
    const unsigned frame_duration = 50000, pause = 1500000;
    const int64_t first_pts = 1290191263000LL;
    vpx_codec_ctx_t encoder = {0}, decoder = {0};
    vpx_codec_enc_cfg_t cfg;
    vpx_image_t image;
    int64_t pts = first_pts;
    int i;

    assert(vpx_codec_enc_config_default(vpx_codec_vp8_cx(), &cfg, 0) == VPX_CODEC_OK);
    cfg.g_w = width;
    cfg.g_h = height;
    cfg.g_threads = 0;
    cfg.g_error_resilient = 0;
    cfg.g_timebase.num = 1;
    cfg.g_timebase.den = 1000000;
    cfg.rc_target_bitrate = 10000;
    cfg.rc_end_usage = VPX_VBR;
    cfg.rc_dropframe_thresh = 0;
    cfg.g_lag_in_frames = 0;
    cfg.kf_max_dist = 600;
    cfg.kf_min_dist = 600;
    cfg.kf_mode = VPX_KF_AUTO;
    assert(vpx_codec_enc_init(&encoder, vpx_codec_vp8_cx(), &cfg, 0) == VPX_CODEC_OK);
    assert(vpx_codec_dec_init(&decoder, vpx_codec_vp8_dx(), NULL, 0) == VPX_CODEC_OK);
    assert(vpx_img_alloc(&image, VPX_IMG_FMT_I420, width, height, 1));

    for (i = 0; i < total_frames; ++i) {
        const unsigned duration = i == pause_frame ? pause : frame_duration;
        vpx_codec_iter_t packets = NULL;
        const vpx_codec_cx_pkt_t *pkt;
        int output = 0;
        if (i > 0) pts += duration;
        fill_screen(&image, i, width, height);
        assert(vpx_codec_encode(&encoder, &image, pts, duration, 0, VPX_DL_REALTIME) ==
               VPX_CODEC_OK);
        while ((pkt = vpx_codec_get_cx_data(&encoder, &packets)) != NULL) {
            vpx_codec_iter_t images = NULL;
            vpx_image_t *decoded;
            if (pkt->kind != VPX_CODEC_CX_FRAME_PKT) continue;
            assert(pkt->data.frame.pts == pts);
            assert(pkt->data.frame.duration == duration);
            assert(vpx_codec_decode(&decoder, pkt->data.frame.buf, pkt->data.frame.sz,
                                    NULL, 0) == VPX_CODEC_OK);
            decoded = vpx_codec_get_frame(&decoder, &images);
            assert(decoded && decoded->d_w == width && decoded->d_h == height);
            ++output;
        }
        assert(output == 1);
    }
    vpx_img_free(&image);
    assert(vpx_codec_destroy(&encoder) == VPX_CODEC_OK);
    assert(vpx_codec_destroy(&decoder) == VPX_CODEC_OK);
}

int main(void) {
    const int64_t boundary = INT64_MAX / 10000000;
    const int64_t samples[] = {0, 1, boundary - 1, boundary, boundary + 1,
                               1290191263000LL, 5410020754000LL, INT64_MAX / 10 - 33333};
    int64_t start, end, pts;
    unsigned long duration;
    for (size_t i = 0; i < sizeof(samples) / sizeof(samples[0]); ++i) {
        assert(vp8_frame_ticks(samples[i], 33333, 1, 1000000, &start, &end));
        assert(start == samples[i] * 10 && end == start + 333330);
        assert(vp8_stream_pts(start, 1, 1000000, 0, &pts) && pts == samples[i]);
        assert(vp8_stream_pts(start, 1, 1000000, 1, &pts) && pts == samples[i] + 1);
        assert(vp8_stream_duration(start, end, 1, 1000000, &duration) && duration == 33333);
    }
    assert(vp8_frame_ticks(3, 1, 1001, 30000, &start, &end));
    assert(start == 1001000 && end == 1334666);
    assert(vp8_stream_pts(start, 1001, 30000, 0, &pts) && pts == 3);
    assert(!vp8_frame_ticks(INT64_MAX / 10, 1, 1, 1000000, &start, &end));
    assert(!vp8_frame_ticks(INT64_MIN, 0, 1, 1, &start, &end));
    assert(!vp8_frame_ticks(INT64_MAX, ULONG_MAX, 1000000000, 1, &start, &end));
    assert(!vp8_stream_pts(INT64_MAX, 1, 10000000, 1, &pts));
    assert(!vp8_stream_duration(2, 1, 1, 1000000, &duration));
    encode_and_decode(0);
    encode_and_decode(boundary - 1);
    encode_and_decode(1290191263000LL);
    encode_and_decode(5410020754000LL);
    encode_screen_sequence();
    return 0;
}
