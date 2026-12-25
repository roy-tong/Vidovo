//! Fused bilinear sampling over caller-supplied LUT arrays.
//!
//! LUT coordinates and weights are computed by Python NumPy so libm/BLAS rounding
//! stays single-sourced. Products are wrapped in `black_box` to prevent LLVM FMA
//! contraction, preserving NumPy's separate multiply-then-add float32 order.

use std::hint::black_box;

#[no_mangle]
pub unsafe extern "C" fn uep_sample_bilinear_u8(
    image: *const u8,
    out: *mut u8,
    src_w: usize,
    src_h: usize,
    out_w: usize,
    out_h: usize,
    x0: *const i32,
    x1: *const i32,
    y0: *const i32,
    y1: *const i32,
    fx: *const f32,
    fy: *const f32,
) -> i32 {
    if image.is_null() || out.is_null() {
        return -1;
    }
    for row in 0..out_h {
        let base = row * out_w;
        for col in 0..out_w {
            let i = base + col;
            let ix0_raw = *x0.add(i);
            let ix1_raw = *x1.add(i);
            let iy0_raw = *y0.add(i);
            let iy1_raw = *y1.add(i);
            if ix0_raw < 0 || ix1_raw < 0 || iy0_raw < 0 || iy1_raw < 0 {
                return -2;
            }
            let ix0 = ix0_raw as usize;
            let ix1 = ix1_raw as usize;
            let iy0 = iy0_raw as usize;
            let iy1 = iy1_raw as usize;
            if ix0 >= src_w || ix1 >= src_w || iy0 >= src_h || iy1 >= src_h {
                return -2;
            }
            let f_x = *fx.add(i);
            let f_y = *fy.add(i);
            let omx = black_box(1.0f32) - f_x;
            let omy = black_box(1.0f32) - f_y;
            let p00 = (iy0 * src_w + ix0) * 3;
            let p01 = (iy0 * src_w + ix1) * 3;
            let p10 = (iy1 * src_w + ix0) * 3;
            let p11 = (iy1 * src_w + ix1) * 3;
            for c in 0..3 {
                let a = black_box(black_box(*image.add(p00 + c) as f32) * omx);
                let b = black_box(black_box(*image.add(p01 + c) as f32) * f_x);
                let top = a + b;
                let d = black_box(black_box(*image.add(p10 + c) as f32) * omx);
                let e = black_box(black_box(*image.add(p11 + c) as f32) * f_x);
                let bottom = d + e;
                let pt = black_box(top * omy);
                let pb = black_box(bottom * f_y);
                let rounded = (pt + pb).round_ties_even();
                let clipped = if rounded < 0.0 {
                    0.0
                } else if rounded > 255.0 {
                    255.0
                } else {
                    rounded
                };
                *out.add(i * 3 + c) = clipped as u8;
            }
        }
    }
    0
}
