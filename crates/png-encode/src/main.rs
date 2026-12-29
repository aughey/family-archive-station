use anyhow::{bail, Context, Result};
use clap::{Parser, ValueEnum};
use std::io::{self, Read, Write};

#[derive(Clone, Copy, ValueEnum)]
enum Preset {
    Fast,
    Fastest,
}

#[derive(Parser)]
#[command(about = "Encode one exact RGB8 frame from stdin as a lossless PNG on stdout")]
struct Args {
    #[arg(long)]
    width: u32,
    #[arg(long)]
    height: u32,
    #[arg(long, value_enum, default_value = "fast")]
    preset: Preset,
}

fn frame_bytes(width: u32, height: u32) -> Result<usize> {
    let size = (width as usize)
        .checked_mul(height as usize)
        .and_then(|n| n.checked_mul(3))
        .context("image dimensions overflow")?;
    if size == 0 || size > 256 * 1024 * 1024 {
        bail!("RGB frame must be nonempty and at most 256 MiB");
    }
    Ok(size)
}

fn encode<W: Write>(
    width: u32,
    height: u32,
    pixels: &[u8],
    preset: Preset,
    output: W,
) -> Result<()> {
    if pixels.len() != frame_bytes(width, height)? {
        bail!("RGB frame length mismatch");
    }
    let mut encoder = png::Encoder::new(output, width, height);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    encoder.set_compression(match preset {
        Preset::Fast => png::Compression::Fast,
        Preset::Fastest => png::Compression::Fastest,
    });
    let mut writer = encoder.write_header()?;
    writer.write_image_data(pixels)?;
    writer.finish()?;
    Ok(())
}

fn main() -> Result<()> {
    let args = Args::parse();
    let size = frame_bytes(args.width, args.height)?;
    let mut pixels = vec![0; size];
    let mut input = io::stdin().lock();
    input
        .read_exact(&mut pixels)
        .context("incomplete RGB frame on stdin")?;
    let mut extra = [0];
    if input.read(&mut extra)? != 0 {
        bail!("unexpected bytes after RGB frame");
    }
    let mut output = io::stdout().lock();
    encode(args.width, args.height, &pixels, args.preset, &mut output)?;
    output.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;
    #[test]
    fn both_presets_preserve_all_rgb_bytes() -> Result<()> {
        let pixels: Vec<u8> = (0..64 * 48 * 3)
            .map(|i| ((i * 37 + i / 7) % 256) as u8)
            .collect();
        for preset in [Preset::Fast, Preset::Fastest] {
            let mut data = vec![];
            encode(64, 48, &pixels, preset, &mut data)?;
            let mut reader = png::Decoder::new(Cursor::new(data)).read_info()?;
            let mut decoded = vec![
                0;
                reader
                    .output_buffer_size()
                    .context("decoded size unavailable")?
            ];
            let info = reader.next_frame(&mut decoded)?;
            assert_eq!(info.color_type, png::ColorType::Rgb);
            assert_eq!(info.bit_depth, png::BitDepth::Eight);
            assert_eq!(&decoded[..info.buffer_size()], pixels.as_slice());
        }
        Ok(())
    }
    #[test]
    fn rejects_invalid_or_excessive_input() {
        assert!(frame_bytes(0, 1).is_err());
        assert!(frame_bytes(u32::MAX, u32::MAX).is_err());
        assert!(encode(2, 2, &[0; 3], Preset::Fast, vec![]).is_err());
    }
}
