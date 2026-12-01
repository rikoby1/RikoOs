//! Bounded command-line adapter for the separately supplied bcpack-rs library.
use std::io::{self, Read, Write};

use bcpack::{bc1, decode_chunk, format::Mode, pixels};

const LIMIT: usize = 32 << 20;
const DIMENSION_LIMIT: usize = 2048;

fn dimension(text: &str) -> Result<usize, Box<dyn std::error::Error>> {
    let value = text.parse()?;
    if !(1..=DIMENSION_LIMIT).contains(&value) {
        return Err("BCPack dimension exceeds the supported range".into());
    }
    Ok(value)
}

fn decode(width: usize, height: usize, encoded: &[u8]) -> Result<Vec<u8>, Box<dyn std::error::Error>> {
    if encoded.is_empty() || encoded.len() > LIMIT {
        return Err("BCPack input exceeds the supported size".into());
    }
    let (columns, rows) = (width.div_ceil(4), height.div_ceil(4));
    let decoded = decode_chunk(Mode::Bc1, encoded, columns * rows,
        &bc1::Window::default_table(), &bc1::QuadTable::default_table())?;
    if decoded.unfitted_blocks != 0 || decoded.blocks.len() != columns * rows * 8 {
        return Err("BCPack reconstruction used unknown references or returned an invalid block count".into());
    }
    Ok(pixels::blocks_to_rgba(Mode::Bc1, false, &decoded.blocks, columns, rows, width, height)?)
}

fn run() -> Result<(), Box<dyn std::error::Error>> {
    let arguments: Vec<String> = std::env::args().skip(1).collect();
    let [width, height] = arguments.as_slice() else {
        return Err("Usage: riko_bcpack WIDTH HEIGHT < bc1-linear-packed.bin > rgba8.bin".into());
    };
    let (width, height) = (dimension(width)?, dimension(height)?);
    let mut encoded = Vec::new();
    io::stdin().take((LIMIT + 1) as u64).read_to_end(&mut encoded)?;
    io::stdout().write_all(&decode(width, height, &encoded)?)?;
    Ok(())
}

fn main() {
    if let Err(error) = run() {
        eprintln!("{error}");
        std::process::exit(1);
    }
}
