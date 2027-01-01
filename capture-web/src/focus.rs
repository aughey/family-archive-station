//! Same unpadded four-neighbour Laplacian as station/focus.py.
//! Input is an unscaled center crop of the negotiated browser video frame.

pub fn laplacian_variance(rgba: &[u8], width: usize, height: usize) -> Option<f64> {
    if width < 3 || height < 3 || rgba.len() != width.checked_mul(height)?.checked_mul(4)? {
        return None;
    }
    let gray: Vec<f64> = rgba
        .chunks_exact(4)
        .map(|p| {
            // Pillow's RGB -> L integer luminance conversion, in 8-bit units.
            ((19595 * p[0] as u32 + 38470 * p[1] as u32 + 7471 * p[2] as u32 + 32768) >> 16) as f64
        })
        .collect();
    let (mut mean, mut m2, mut n) = (0.0, 0.0, 0_u32);
    for y in 1..height - 1 {
        for x in 1..width - 1 {
            let i = y * width + x;
            let lap = gray[i - width] + gray[i + width] + gray[i - 1] + gray[i + 1] - 4.0 * gray[i];
            n += 1;
            let delta = lap - mean;
            mean += delta / n as f64;
            m2 += delta * (lap - mean);
        }
    }
    Some(m2 / n as f64)
}

pub fn audio_levels(samples: &[f32]) -> (f64, f64) {
    if samples.is_empty() {
        return (-120.0, -120.0);
    }
    let peak = samples
        .iter()
        .fold(0.0_f64, |a, &v| a.max((v as f64).abs()));
    let rms =
        (samples.iter().map(|&v| (v as f64).powi(2)).sum::<f64>() / samples.len() as f64).sqrt();
    let db = |v: f64| 20.0 * v.max(0.000001).log10();
    (db(rms), db(peak))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn image(w: usize, h: usize, pixel: impl Fn(usize, usize) -> u8) -> Vec<u8> {
        let mut result = Vec::new();
        for y in 0..h {
            for x in 0..w {
                let v = pixel(x, y);
                result.extend_from_slice(&[v, v, v, 255]);
            }
        }
        result
    }

    #[test]
    fn uniform_and_linear_ramp_have_no_artificial_border_contrast() {
        assert_eq!(laplacian_variance(&image(9, 9, |_, _| 80), 9, 9), Some(0.0));
        assert_eq!(
            laplacian_variance(&image(9, 9, |x, y| (x + y) as u8), 9, 9),
            Some(0.0)
        );
    }

    #[test]
    fn checkerboard_has_known_population_variance() {
        // Four-neighbour responses are alternating +1020 and -1020.
        let pixels = image(6, 6, |x, y| if (x + y) % 2 == 0 { 255 } else { 0 });
        assert_eq!(laplacian_variance(&pixels, 6, 6), Some(1_040_400.0));
    }

    #[test]
    fn invalid_images_and_calibrated_audio_levels() {
        assert_eq!(laplacian_variance(&[], 512, 512), None);
        assert_eq!(laplacian_variance(&[0; 16], 2, 2), None);
        assert_eq!(audio_levels(&[0.0; 32]), (-120.0, -120.0));
        let (rms, peak) = audio_levels(&[-0.5, 0.5]);
        assert!((rms + 6.0206).abs() < 0.0001);
        assert_eq!(rms, peak);
    }
}
