//! The agent offers' cosines (engine/domains/framework/similarity.py cosine): sum(map(mul, a, b)) / (norm_a * norm_b)
//! bit for bit. CPython 3.12's sum() of floats is compensated (Neumaier, bltinmodule.c builtin_sum_impl): it starts
//! from the int 0 (0 + the first product, no compensation), then t = s + x with the lost low part added to c, and
//! adds c at the end only when c is non-zero and finite. Rust never contracts a * b + c into a fused multiply-add,
//! so every product and sum rounds as Python's does.

fn python_sum_of_products(a: &[f64], b: &[f64]) -> f64 {
    let mut pairs = a.iter().zip(b);
    let Some((x, y)) = pairs.next() else {
        return 0.0; // the int 0: the caller's norm is 0 then, and the cosine 0.0
    };
    let mut total = 0.0 + x * y;
    let mut compensation = 0.0;
    for (x, y) in pairs {
        let product = x * y;
        let sum = total + product;
        if total.abs() >= product.abs() {
            compensation += (total - sum) + product;
        } else {
            compensation += (product - sum) + total;
        }
        total = sum;
    }
    if compensation != 0.0 && compensation.is_finite() {
        total += compensation;
    }
    total
}

/// cosine(query, row) for every row of `matrix` (rows of query.len() values; `norms` the rows' norms).
pub fn cosine_rows(query: &[f64], query_norm: f64, matrix: &[f64], norms: &[f64]) -> Vec<f64> {
    let width = query.len();
    norms
        .iter()
        .enumerate()
        .map(|(index, &norm)| {
            let dot = python_sum_of_products(query, &matrix[index * width..(index + 1) * width]);
            let product = query_norm * norm;
            if product != 0.0 { dot / product } else { 0.0 } // Python: dot / norm if norm else 0.0 (NaN is true)
        })
        .collect()
}
