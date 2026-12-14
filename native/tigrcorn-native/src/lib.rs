use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyBytes;

fn take(buf: &[u8], pos: &mut usize) -> Option<u64> {
    let first = *buf.get(*pos)?;
    let width = 1usize << (first >> 6);
    let end = pos.checked_add(width)?;
    let mut value = (first & 63) as u64;
    for b in buf.get(*pos + 1..end)? {
        value = value << 8 | *b as u64;
    }
    *pos = end;
    Some(value)
}

fn put(out: &mut Vec<u8>, value: u64) -> PyResult<()> {
    let (width, raw) = match value {
        0..64 => (1, value),
        64..16384 => (2, value | 0x4000),
        16384..1073741824 => (4, value | 0x80000000),
        1073741824..4611686018427387904 => (8, value | 0xc000000000000000),
        _ => return Err(PyValueError::new_err("varint too large")),
    };
    out.extend_from_slice(&raw.to_be_bytes()[8 - width..]);
    Ok(())
}

// The Python decoder diagnoses malformed inputs and handles extension frames.
#[pyfunction]
fn frame(data: &[u8], mut pos: usize) -> Option<(u64, u64, u64, usize, usize)> {
    let kind = take(data, &mut pos)?;
    let (stream, offset) = match kind {
        6 => (0, take(data, &mut pos)?),
        8..=15 => (
            take(data, &mut pos)?,
            if kind & 4 != 0 {
                take(data, &mut pos)?
            } else {
                0
            },
        ),
        _ => return None,
    };
    let end = if kind == 6 || kind & 2 != 0 {
        let len = usize::try_from(take(data, &mut pos)?).ok()?;
        pos.checked_add(len)?
    } else {
        data.len()
    };
    (end <= data.len()).then_some((kind, stream, offset, pos, end))
}

#[pyfunction]
fn stream<'py>(
    py: Python<'py>,
    id: u64,
    offset: u64,
    fin: bool,
    data: &[u8],
) -> PyResult<Bound<'py, PyBytes>> {
    let mut out = Vec::with_capacity(data.len() + 25);
    out.push(10 | fin as u8 | if offset != 0 { 4 } else { 0 });
    put(&mut out, id)?;
    if offset != 0 {
        put(&mut out, offset)?;
    }
    put(&mut out, data.len() as u64)?;
    out.extend_from_slice(data);
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
fn short_header<'py>(
    py: Python<'py>,
    cid: &[u8],
    number: &[u8],
    phase: bool,
    spin: bool,
) -> PyResult<Bound<'py, PyBytes>> {
    if !(1..=4).contains(&number.len()) {
        return Err(PyValueError::new_err("invalid packet number width"));
    }
    let mut out = Vec::with_capacity(1 + cid.len() + number.len());
    out.push(64 | ((spin as u8) << 5) | ((phase as u8) << 2) | (number.len() as u8 - 1));
    out.extend_from_slice(cid);
    out.extend_from_slice(number);
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
fn h3_frame(data: &[u8], mut pos: usize) -> Option<(u64, usize, usize)> {
    let kind = take(data, &mut pos)?;
    let length = usize::try_from(take(data, &mut pos)?).ok()?;
    let end = pos.checked_add(length)?;
    (end <= data.len()).then_some((kind, pos, end))
}

#[pyfunction]
fn h3_encode<'py>(py: Python<'py>, kind: u64, data: &[u8]) -> PyResult<Bound<'py, PyBytes>> {
    let mut out = Vec::with_capacity(data.len() + 16);
    put(&mut out, kind)?;
    put(&mut out, data.len() as u64)?;
    out.extend_from_slice(data);
    Ok(PyBytes::new(py, &out))
}

// Caller owns packet protection. Return the associated data and padding count.
#[pyfunction]
fn long_header<'py>(
    py: Python<'py>,
    kind: u8,
    version: u32,
    dcid: &[u8],
    scid: &[u8],
    number: &[u8],
    token: &[u8],
    size: u64,
    minimum: u32,
) -> PyResult<(Bound<'py, PyBytes>, u64)> {
    if kind > 2 || dcid.len() > 20 || scid.len() > 20 || number.len() != 4 || size >= (1 << 62) - 20
    {
        return Err(PyValueError::new_err("invalid protected long header"));
    }
    let mut out = Vec::with_capacity(68 + token.len());
    out.push(0xc3 | (kind << 4));
    out.extend_from_slice(&version.to_be_bytes());
    for cid in [dcid, scid] {
        out.push(cid.len() as u8);
        out.extend_from_slice(cid);
    }
    if kind == 0 {
        put(&mut out, token.len() as u64)?;
        out.extend_from_slice(token);
    }
    let size = size + 20;
    let needed = (minimum as u64).saturating_sub(out.len() as u64);
    let mut length = size;
    for (width, low, high) in [
        (1, 0, 64),
        (2, 64, 16384),
        (4, 16384, 1 << 30),
        (8, 1 << 30, 1 << 62),
    ] {
        length = size.max(low).max(needed.saturating_sub(width));
        if length < high {
            break;
        }
    }
    put(&mut out, length)?;
    out.extend_from_slice(number);
    Ok((PyBytes::new(py, &out), length - size))
}

#[pymodule]
fn tigrcorn_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("ABI_VERSION", 1)?;
    m.add_function(wrap_pyfunction!(long_header, m)?)?;
    m.add_function(wrap_pyfunction!(frame, m)?)?;
    m.add_function(wrap_pyfunction!(stream, m)?)?;
    m.add_function(wrap_pyfunction!(short_header, m)?)?;
    m.add_function(wrap_pyfunction!(h3_frame, m)?)?;
    m.add_function(wrap_pyfunction!(h3_encode, m)?)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn boundaries() {
        for v in [
            0,
            63,
            64,
            16383,
            16384,
            (1 << 30) - 1,
            1 << 30,
            (1 << 62) - 1,
        ] {
            let mut b = vec![];
            put(&mut b, v).unwrap();
            for i in 0..b.len() {
                assert_eq!(take(&b[..i], &mut 0), None);
            }
            let mut p = 0;
            assert_eq!(take(&b, &mut p), Some(v));
            assert_eq!(p, b.len());
        }
        assert!(frame(&[10, 1, 3, 1], 0).is_none());
        assert!(h3_frame(&[0, 2, 1], 0).is_none());
    }
}
