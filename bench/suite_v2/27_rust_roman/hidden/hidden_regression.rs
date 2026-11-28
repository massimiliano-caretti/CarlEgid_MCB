use roman::{format, parse};

#[test]
fn hidden_regression_basics() {
    assert_eq!(parse("MMMDCCCLXXXVIII"), Some(3888));
    assert_eq!(parse(" vii "), Some(7));
    assert_eq!(parse("X1"), None);
    assert_eq!(format(3999).as_deref(), Some("MMMCMXCIX"));
}
