//! CarlEgid's optional native ports (engine/core/ports.py, docs/NATIVE.md): faster versions of pure functions whose
//! Python reference stays the definition of the result. Every function here returns exactly what its reference
//! returns; tests/unit/core/test_ports_contract.py and tests/unit/core/test_native_ports.py check it.
//!
//! Text arrives as UTF-32-LE bytes (one code point per 4 bytes, the way Python compares characters; the archive
//! tokenizer takes Latin-1 bytes, one per character, with Python's own character tables) and floats as
//! little-endian f64 bytes: the Python adapters (engine/core/native_ports.py, engine/agents/virtual_context/
//! native_tokens.py) do the packing, this crate never touches a Python object while it computes (the GIL is
//! released). Memory stays linear in the input.

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes};

mod cosine;
mod matching;
mod minhash;
mod tokens;

/// The contract version the Python loader requires (engine/core/native_library.py API): raised whenever a function
/// changes what it takes or returns, so a library built from older source is never used.
const API: u32 = 1;

fn code_points(bytes: &[u8]) -> PyResult<Vec<u32>> {
    if bytes.len() % 4 != 0 {
        return Err(PyValueError::new_err("UTF-32 text must be a multiple of 4 bytes"));
    }
    Ok(bytes.chunks_exact(4).map(|c| u32::from_le_bytes([c[0], c[1], c[2], c[3]])).collect())
}

fn floats(bytes: &[u8], what: &str) -> PyResult<Vec<f64>> {
    if bytes.len() % 8 != 0 {
        return Err(PyValueError::new_err(format!("{what} must be a multiple of 8 bytes")));
    }
    Ok(bytes.chunks_exact(8).map(|c| f64::from_le_bytes(c.try_into().unwrap())).collect())
}

/// Length of the longest common subsequence of two UTF-32-LE texts (echo_guard.lcs_length).
#[pyfunction]
fn lcs_length(py: Python<'_>, a: &[u8], b: &[u8]) -> PyResult<usize> {
    let (a, b) = (code_points(a)?, code_points(b)?);
    Ok(py.detach(|| matching::lcs_length(&a, &b)))
}

/// Total size of difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() (echo_guard.matched_chars).
#[pyfunction]
fn matched_chars(py: Python<'_>, a: &[u8], b: &[u8]) -> PyResult<usize> {
    let (a, b) = (code_points(a)?, code_points(b)?);
    Ok(py.detach(|| matching::matched_chars(&a, &b)))
}

/// The (rows, 64) MinHash signatures of near_index.signatures_reference, as little-endian u64 bytes: `codes` the rows'
/// UTF-32-LE texts one after the other, `sizes` each row's length in code points (little-endian u64).
#[pyfunction]
fn signatures<'py>(py: Python<'py>, codes: &[u8], sizes: &[u8]) -> PyResult<Bound<'py, PyByteArray>> {
    let codes = code_points(codes)?;
    if sizes.len() % 8 != 0 {
        return Err(PyValueError::new_err("sizes must be a multiple of 8 bytes"));
    }
    let sizes: Vec<usize> = sizes.chunks_exact(8).map(|c| u64::from_le_bytes(c.try_into().unwrap()) as usize).collect();
    if sizes.iter().try_fold(0usize, |total, &size| total.checked_add(size)) != Some(codes.len()) {
        return Err(PyValueError::new_err("the sizes do not add up to the text"));
    }
    let values = py.detach(|| minhash::signatures(&codes, &sizes));
    let bytes: Vec<u8> = values.iter().flat_map(|value| value.to_le_bytes()).collect();
    Ok(PyByteArray::new(py, &bytes))
}

/// similarity.cosine(query, row) of every row of a packed block, bit for bit (CPython 3.12's compensated sum()).
#[pyfunction]
fn cosine_rows(py: Python<'_>, query: &[u8], query_norm: f64, matrix: &[u8], norms: &[u8]) -> PyResult<Vec<f64>> {
    let (query, matrix, norms) = (floats(query, "query")?, floats(matrix, "matrix")?, floats(norms, "norms")?);
    if matrix.len() != query.len() * norms.len() {
        return Err(PyValueError::new_err("the matrix is not rows x the query's width"));
    }
    Ok(py.detach(|| cosine::cosine_rows(&query, query_norm, &matrix, &norms)))
}

/// The archive search's tokens of a Latin-1 text (index.tokenize_reference), joined by "\n": `classes` and `lower` the
/// 256-entry tables of Python's `\w`/`\d` and str.lower() (engine/agents/virtual_context/native_tokens.py),
/// `stopwords` joined by "\n".
#[pyfunction]
fn tokenize<'py>(py: Python<'py>, text: &[u8], classes: &[u8], lower: &[u8], stopwords: &[u8])
                 -> PyResult<Bound<'py, PyBytes>> {
    if classes.len() != 256 || lower.len() != 256 {
        return Err(PyValueError::new_err("the character tables must have 256 entries"));
    }
    let rules = tokens::Rules { classes, lower, stopwords: stopwords.split(|&byte| byte == b'\n').collect() };
    let joined = py.detach(|| tokens::tokenize(text, &rules));
    Ok(PyBytes::new(py, &joined))
}

#[pymodule]
fn carlegid_native(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API", API)?;
    module.add_function(wrap_pyfunction!(lcs_length, module)?)?;
    module.add_function(wrap_pyfunction!(matched_chars, module)?)?;
    module.add_function(wrap_pyfunction!(signatures, module)?)?;
    module.add_function(wrap_pyfunction!(cosine_rows, module)?)?;
    module.add_function(wrap_pyfunction!(tokenize, module)?)?;
    Ok(())
}
