#!/usr/bin/env python3
"""Derive the VP8 encoder interface and the exact ARM64 source list from AOSP Q."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError("VP8 source changed: " + old.splitlines()[0])
    return source.replace(old, new, 1)


def replace_between(source, start, end, replacement):
    first = source.index(start)
    last = source.index(end, first)
    return source[:first] + replacement + source[last:]


def verified(path, expected):
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != expected:
        raise ValueError(f"Review the VP8 time conversion against the new source: {path}")
    return text


def derive(source):
    def replace_block(start, end, replacement):
        nonlocal source
        first = source.index(start)
        last = source.index(end, first)
        source = source[:first] + replacement + source[last:]

    source = source.replace('#include "./vpx_config.h"',
                            '#include "./vpx_config.h"\n#include "vp8-time.h"', 1)
    replace_block("    dst_time_stamp =\n", "    if (img != NULL)", """\
    const vpx_rational_t tb = ctx->cfg.g_timebase;
    if (!vp8_frame_ticks(pts, duration, tb.num, tb.den,
                         &dst_time_stamp, &dst_end_time_stamp))
      return VPX_CODEC_INVALID_PARAM;

""")
    source = source.replace("        vpx_codec_pts_t round, delta;\n", "")
    replace_block("        round = ", "        pkt.data.frame.flags =", """\
        pkt.kind = VPX_CODEC_CX_FRAME_PKT;
        if (!vp8_stream_pts(dst_time_stamp, tb.num, tb.den, 0, &pkt.data.frame.pts) ||
            !vp8_stream_duration(dst_time_stamp, dst_end_time_stamp,
                                 tb.num, tb.den, &pkt.data.frame.duration))
          return VPX_CODEC_INVALID_PARAM;
""")
    replace_block("          pkt.data.frame.pts =\n", "          pkt.data.frame.duration = 0;", """\
          if (!vp8_stream_pts(cpi->last_time_stamp_seen, tb.num, tb.den, 1,
                              &pkt.data.frame.pts))
            return VPX_CODEC_INVALID_PARAM;
""")
    return source


def derive_ratectrl(source):
    patches = (
        ("""    target = cpi->oxcf.starting_buffer_level / 2;
""",
         """    target = (uint64_t)cpi->oxcf.starting_buffer_level / 2;
"""),
        ("""      kf_boost = VPXMAX(initial_boost, (int)(2 * cpi->output_framerate - 16));
""",
         """      kf_boost =
          VPXMAX(initial_boost, (int)round(2 * cpi->output_framerate - 16));
      // Bound the frame rate factor so the Q table product cannot overflow.
      if (kf_boost > 2000) kf_boost = 2000;
"""),
        ("""    target = ((16 + kf_boost) * cpi->per_frame_bandwidth) >> 4;
""",
         """    target = ((uint64_t)(16 + kf_boost) * cpi->per_frame_bandwidth) >> 4;
    target = VPXMIN(INT_MAX, target);
"""),
        ("""  if (cpi->oxcf.rc_max_intra_bitrate_pct) {
    unsigned int max_rate =
        cpi->per_frame_bandwidth * cpi->oxcf.rc_max_intra_bitrate_pct / 100;

    if (target > max_rate) target = max_rate;
  }
""",
         """  if (cpi->oxcf.rc_max_intra_bitrate_pct) {
    uint64_t product = cpi->per_frame_bandwidth;
    product *= cpi->oxcf.rc_max_intra_bitrate_pct;
    product /= 100;
    const unsigned int max_rate = (unsigned int)VPXMIN(INT_MAX, product);

    if (target > max_rate) target = max_rate;
  }
"""),
        ("""        /* Convert to bits */
        Adjustment = (cpi->this_frame_target * Adjustment) / 100;
""",
         """        /* Convert to bits */
        Adjustment = (int)VPXMIN(
            (int64_t)cpi->this_frame_target * Adjustment / 100, INT_MAX);
"""),
        ("""          Adjustment = (cpi->current_gf_interval - 1) * Adjustment;
          // Limit adjustment to 10% of current target.
          if (Adjustment > (10 * cpi->this_frame_target) / 100) {
            Adjustment = (10 * cpi->this_frame_target) / 100;
          }
          cpi->this_frame_target += Adjustment;
""",
         """          Adjustment = (int)VPXMIN(
              (int64_t)(cpi->current_gf_interval - 1) * Adjustment, INT_MAX);
          // Limit adjustment to 10% of current target.
          const int max_adjustment =
              (int)VPXMIN((int64_t)10 * cpi->this_frame_target / 100, INT_MAX);
          if (Adjustment > max_adjustment) Adjustment = max_adjustment;
          cpi->this_frame_target = (int)VPXMIN(
              (int64_t)cpi->this_frame_target + Adjustment, INT_MAX);
"""),
        ("""        /* lower the target bandwidth for this frame. */
        cpi->this_frame_target -= (cpi->this_frame_target * percent_low) / 200;
""",
         """        /* lower the target bandwidth for this frame. */
        cpi->this_frame_target -= (int)((int64_t)cpi->this_frame_target *
                                        percent_low / 200);
"""),
        ("""      } else {
        int percent_high = 0;

        if ((cpi->oxcf.end_usage == USAGE_STREAM_FROM_SERVER) &&
""",
         """      } else {
        int percent_high = 0;
        int64_t target = cpi->this_frame_target;

        if ((cpi->oxcf.end_usage == USAGE_STREAM_FROM_SERVER) &&
"""),
        ("""        } else if (cpi->bits_off_target > cpi->oxcf.optimal_buffer_level) {
          percent_high =
              (int)((100 * cpi->bits_off_target) / (cpi->total_byte_count * 8));
        }
""",
         """        } else if (cpi->bits_off_target > cpi->oxcf.optimal_buffer_level) {
          if (cpi->total_byte_count > 0) {
            percent_high = (int)((100 * cpi->bits_off_target) /
                                 (cpi->total_byte_count * 8));
          } else {
            percent_high = cpi->oxcf.over_shoot_pct;
          }
        }
"""),
        ("""        cpi->this_frame_target += (cpi->this_frame_target * percent_high) / 200;
""",
         """        target += (target * percent_high) / 200;
        target = VPXMIN(target, INT_MAX);
        cpi->this_frame_target = (int)target;
"""),
        ("""              int bits_in_section = cpi->inter_frame_target * frames_in_section;
""",
         """              int bits_in_section =
                  (int)VPXMIN(INT_MAX, (int64_t)cpi->inter_frame_target *
                                           frames_in_section);
"""),
        ("""        cpi->this_frame_target =
            (cpi->this_frame_target * (100 + cpi->oxcf.gf_cbr_boost_pct)) / 100;
""",
         """        cpi->this_frame_target = (int)VPXMIN(
            INT_MAX, (int64_t)cpi->this_frame_target *
                         (100 + cpi->oxcf.gf_cbr_boost_pct) / 100);
"""),
        ("""    correction_factor =
        (100 * cpi->projected_frame_size) / projected_size_based_on_q;
""",
         """    correction_factor = (int)((100 * (int64_t)cpi->projected_frame_size) /
                              projected_size_based_on_q);
"""),
        ("""    if (target_bits_per_frame >= (INT_MAX >> BPER_MB_NORMBITS)) {
      /* Case where we would overflow int */
      target_bits_per_mb = (target_bits_per_frame / cpi->common.MBs)
                           << BPER_MB_NORMBITS;
""",
         """    if (target_bits_per_frame > (INT_MAX >> BPER_MB_NORMBITS)) {
      int temp = target_bits_per_frame / cpi->common.MBs;
      if (temp > (INT_MAX >> BPER_MB_NORMBITS)) {
        target_bits_per_mb = INT_MAX;
      } else {
        target_bits_per_mb = temp << BPER_MB_NORMBITS;
      }
"""),
        ("""      if (target_size >= (INT_MAX >> BPER_MB_NORMBITS)) {
        target_bits_per_mb = (target_size / cpi->common.MBs)
                             << BPER_MB_NORMBITS;
      } else {
""",
         """      if (target_size > (INT_MAX >> BPER_MB_NORMBITS)) {
        int temp = target_size / cpi->common.MBs;
        if (temp > (INT_MAX >> BPER_MB_NORMBITS)) {
          target_bits_per_mb = INT_MAX;
        } else {
          target_bits_per_mb = temp << BPER_MB_NORMBITS;
        }
      } else {
"""),
    )
    for old, new in patches:
        source = replace_once(source, old, new)
    source = replace_between(
        source,
        """    if (cpi->common.frame_type == KEY_FRAME) {
      *frame_over_shoot_limit = cpi->this_frame_target * 9 / 8;
""",
        "/* return of 0 means drop frame */",
        """    const int64_t this_frame_target = cpi->this_frame_target;
    int64_t over_shoot_limit, under_shoot_limit;

    if (cpi->common.frame_type == KEY_FRAME) {
      over_shoot_limit = this_frame_target * 9 / 8;
      under_shoot_limit = this_frame_target * 7 / 8;
    } else {
      if (cpi->oxcf.number_of_layers > 1 || cpi->common.refresh_alt_ref_frame ||
          cpi->common.refresh_golden_frame) {
        over_shoot_limit = this_frame_target * 9 / 8;
        under_shoot_limit = this_frame_target * 7 / 8;
      } else {
        /* For CBR take buffer fullness into account */
        if (cpi->oxcf.end_usage == USAGE_STREAM_FROM_SERVER) {
          if (cpi->buffer_level >= ((cpi->oxcf.optimal_buffer_level +
                                     cpi->oxcf.maximum_buffer_size) >>
                                    1)) {
            /* Buffer is too full so relax overshoot and tighten
             * undershoot
             */
            over_shoot_limit = this_frame_target * 12 / 8;
            under_shoot_limit = this_frame_target * 6 / 8;
          } else if (cpi->buffer_level <=
                     (cpi->oxcf.optimal_buffer_level >> 1)) {
            /* Buffer is too low so relax undershoot and tighten
             * overshoot
             */
            over_shoot_limit = this_frame_target * 10 / 8;
            under_shoot_limit = this_frame_target * 4 / 8;
          } else {
            over_shoot_limit = this_frame_target * 11 / 8;
            under_shoot_limit = this_frame_target * 5 / 8;
          }
        }
        /* VBR and CQ mode */
        /* Note that tighter restrictions here can help quality
         * but hurt encode speed
         */
        else {
          /* Stron overshoot limit for constrained quality */
          if (cpi->oxcf.end_usage == USAGE_CONSTRAINED_QUALITY) {
            over_shoot_limit = this_frame_target * 11 / 8;
            under_shoot_limit = this_frame_target * 2 / 8;
          } else {
            over_shoot_limit = this_frame_target * 11 / 8;
            under_shoot_limit = this_frame_target * 5 / 8;
          }
        }
      }
    }

    /* For very small rate targets where the fractional adjustment
     * (eg * 7/8) may be tiny make sure there is at least a minimum
     * range.
     */
    over_shoot_limit += 200;
    under_shoot_limit -= 200;
    if (under_shoot_limit < 0) under_shoot_limit = 0;
    if (under_shoot_limit > INT_MAX) under_shoot_limit = INT_MAX;
    if (over_shoot_limit > INT_MAX) over_shoot_limit = INT_MAX;
    *frame_under_shoot_limit = (int)under_shoot_limit;
    *frame_over_shoot_limit = (int)over_shoot_limit;
  }
}

""")
    return source


def derive_onyx(source):
    patches = (
        ("""static int rescale(int val, int num, int denom) {
  int64_t llnum = num;
  int64_t llden = denom;
  int64_t llval = val;

  return (int)(llval * llnum / llden);
}
""",
         """static int rescale(int val, int num, int denom) {
  int64_t llnum = num;
  int64_t llden = denom;
  int64_t llval = val;
  const int64_t result = llval * llnum / llden;

  return (int)VPXMIN(result, INT_MAX);
}
"""),
        ("""void vp8_new_framerate(VP8_COMP *cpi, double framerate) {
  if (framerate < .1) framerate = 30;

  cpi->framerate = framerate;
  cpi->output_framerate = framerate;
  cpi->per_frame_bandwidth =
      (int)(cpi->oxcf.target_bandwidth / cpi->output_framerate);
  cpi->av_per_frame_bandwidth = cpi->per_frame_bandwidth;
  cpi->min_frame_bandwidth = (int)(cpi->av_per_frame_bandwidth *
                                   cpi->oxcf.two_pass_vbrmin_section / 100);
""",
         """static double clamp_framerate(double framerate) {
  if (framerate < .1)
    return 30.0;
  else
    return framerate;
}

void vp8_new_framerate(VP8_COMP *cpi, double framerate) {
  framerate = clamp_framerate(framerate);

  cpi->framerate = framerate;
  cpi->output_framerate = framerate;
  const double per_frame_bandwidth =
      round(cpi->oxcf.target_bandwidth / cpi->output_framerate);
  cpi->per_frame_bandwidth = (int)VPXMIN(per_frame_bandwidth, INT_MAX);
  cpi->av_per_frame_bandwidth = cpi->per_frame_bandwidth;
  const int64_t vbr_min_bits = (int64_t)cpi->av_per_frame_bandwidth *
                               cpi->oxcf.two_pass_vbrmin_section / 100;
  cpi->min_frame_bandwidth = (int)VPXMIN(vbr_min_bits, INT_MAX);
"""),
        ("""    default:
      cpi->per_frame_bandwidth =
          (int)(cpi->target_bandwidth / cpi->output_framerate);
      break;
""",
         """    default: {
      const double per_frame_bandwidth =
          round(cpi->target_bandwidth / cpi->output_framerate);
      cpi->per_frame_bandwidth = (int)VPXMIN(per_frame_bandwidth, INT_MAX);
      break;
    }
"""),
        ("""      this_duration = cpi->source->ts_end - cpi->last_end_time_stamp_seen;
      last_duration = cpi->last_end_time_stamp_seen - cpi->last_time_stamp_seen;
""",
         """      this_duration = cpi->source->ts_end - cpi->last_end_time_stamp_seen;
      last_duration = cpi->last_end_time_stamp_seen - cpi->last_time_stamp_seen;
      this_duration = VPXMIN(this_duration, INT64_MAX / 10);
"""),
        ("""#endif
      if (cpi->oxcf.number_of_layers > 1) {
        unsigned int i;

        /* Update frame rates for each layer */
""",
         """#endif
      cpi->ref_framerate = clamp_framerate(cpi->ref_framerate);
      if (cpi->oxcf.number_of_layers > 1) {
        unsigned int i;

        /* Update frame rates for each layer */
"""),
        ("""  cpi->rolling_target_bits =
      ((cpi->rolling_target_bits * 3) + cpi->this_frame_target + 2) / 4;
  cpi->rolling_actual_bits =
      ((cpi->rolling_actual_bits * 3) + cpi->projected_frame_size + 2) / 4;
  cpi->long_rolling_target_bits =
      ((cpi->long_rolling_target_bits * 31) + cpi->this_frame_target + 16) / 32;
  cpi->long_rolling_actual_bits =
      ((cpi->long_rolling_actual_bits * 31) + cpi->projected_frame_size + 16) /
      32;
""",
         """  cpi->rolling_target_bits = (int)(((int64_t)cpi->rolling_target_bits * 3 +
                                    cpi->this_frame_target + 2) / 4);
  cpi->rolling_actual_bits = (int)(((int64_t)cpi->rolling_actual_bits * 3 +
                                    cpi->projected_frame_size + 2) / 4);
  cpi->long_rolling_target_bits =
      (int)(((int64_t)cpi->long_rolling_target_bits * 31 +
             cpi->this_frame_target + 16) / 32);
  cpi->long_rolling_actual_bits =
      (int)(((int64_t)cpi->long_rolling_actual_bits * 31 +
             cpi->projected_frame_size + 16) / 32);
"""),
    )
    for old, new in patches:
        source = replace_once(source, old, new)
    return source


def source_list(bp, arch):
    entries = re.search(rf"^libvpx_{arch}_c_srcs = \[(.*?)^\]", bp, re.M | re.S).group(1)
    sources = json.loads("[" + entries.rstrip().rstrip(",") + "]")
    interface = "libvpx/vp8/vp8_cx_iface.c"
    if sources.count(interface) != 1 or len(set(sources)) != len(sources):
        raise ValueError("unexpected libvpx source list")
    derived = {
        interface: "bridges/media/obj/vp8_cx_iface.c",
        "libvpx/vp8/encoder/ratectrl.c": "bridges/media/obj/ratectrl.c",
        "libvpx/vp8/encoder/onyx_if.c": "bridges/media/obj/onyx_if.c",
    }
    for path in derived:
        if path not in sources:
            raise ValueError("unexpected libvpx source list")
    return [derived.get(path, "runtime/upstream/external/libvpx/" + path)
            for path in sources]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true", help="run the portable codec on the build host")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    upstream = root / "runtime/upstream/external/libvpx"
    out = root / "bridges/media/obj"
    out.mkdir(parents=True, exist_ok=True)
    bp = verified(upstream / "Android.bp",
                  "08aa933e63a86b182ac5172fa496b8af462b6c1b2690b927616d0fd52b0cb6fd")
    source = verified(upstream / "libvpx/vp8/vp8_cx_iface.c",
                      "9438167a4776fa2c3a20a96770eabcf4ae074e621d9986c129ed336ba6607bea")
    ratectrl = verified(upstream / "libvpx/vp8/encoder/ratectrl.c",
                        "63f171cb3de458a9e381c58cc9527676ad82bd805616db40e275d1a7eee8cdcc")
    onyx = verified(upstream / "libvpx/vp8/encoder/onyx_if.c",
                    "d01f24f4102ef1fce692f406e768af9ab5c33e62eb723748a6a804042f31e47e")
    (out / "vp8_cx_iface.c").write_bytes(derive(source).encode())
    (out / "ratectrl.c").write_bytes(derive_ratectrl(ratectrl).encode())
    (out / "onyx_if.c").write_bytes(derive_onyx(onyx).encode())
    if args.test:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "test-vp8"
            subprocess.run(["clang", "-std=gnu99", "-O1", "-pthread", "-Ivendor/media",
                            "-I" + str(upstream / "config/generic"), "-I" + str(upstream / "libvpx"),
                            "-I" + str(upstream / "libvpx/vp8/encoder"),
                            "-fsanitize=signed-integer-overflow,unsigned-integer-overflow,bounds",
                            "-fno-sanitize-recover=all",
                            *source_list(bp, "generic"), "vendor/media/test-vp8.c", "-lm", "-o", exe],
                           check=True, cwd=root)
            subprocess.run([exe], check=True)
    else:
        lines = source_list(bp, "arm64")
        (out / "vpx-sources.txt").write_bytes(("\n".join(lines) + "\n").encode())


if __name__ == "__main__":
    main()
